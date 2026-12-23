from unittest.mock import MagicMock, patch

import pytest
import requests
from urllib3.exceptions import MaxRetryError

from ...core.api.exceptions import ApiException
from ...core.session import (
    CABundleNotFoundError,
    RetryAfterLimitError,
    create_requests_session,
)
from ..saml import exchange_2fa_token, get_idp_url, refresh_access_token


@pytest.fixture
def mock_response():
    with patch("requests.Response", autospec=True) as MockResponse:
        yield MockResponse.return_value


@pytest.fixture
def mock_session():
    import requests

    session = MagicMock(spec=requests.sessions.Session)
    return session


class TestSaml:
    api_host = "https://example.com"

    # urlencoded params {"redirect_url": "http://localhost:12400"}
    query_params = "redirect_url=http%3A%2F%2Flocalhost%3A12400"

    def test_get_idp_url(self, mock_response, mock_session):
        mock_response.json.return_value = {"redirect_url": "response_redirect_url"}
        mock_session.get.return_value = mock_response

        assert (
            get_idp_url(
                self.api_host,
                "test_org",
                redirect_url="http://localhost:12400",
                session=mock_session,
            )
            == "response_redirect_url"
        )
        mock_session.get.assert_called_once_with(
            f"{self.api_host}/orgs/test_org/saml/?{self.query_params}", timeout=30
        )

    def test_get_idp_url_with_request_error(self, mock_response, mock_session):
        import requests

        mock_session.get.return_value = mock_response
        mock_response.status_code = 500
        mock_response.headers = {"foo": "bar"}
        mock_response.content = "Error body"
        mock_response.raise_for_status.side_effect = requests.HTTPError(
            "An error occurred", response=mock_response
        )

        with pytest.raises(ApiException) as exc:
            get_idp_url(
                self.api_host,
                "test_org",
                redirect_url="http://localhost:12400",
                session=mock_session,
            )

        assert exc.value.status == 500
        assert exc.value.headers == {"foo": "bar"}
        assert exc.value.body == "Error body"
        mock_session.get.assert_called_once_with(
            f"{self.api_host}/orgs/test_org/saml/?{self.query_params}", timeout=30
        )

    @pytest.mark.parametrize(
        "body",
        [
            requests.JSONDecodeError("Expecting value", "<html>", 0),
            ["unexpected"],
            {},
        ],
        ids=["html", "list", "no-redirect-url"],
    )
    def test_get_idp_url_without_redirect_url_raises(
        self, body, mock_response, mock_session
    ):
        mock_session.get.return_value = mock_response
        mock_response.json.side_effect = [body]

        with pytest.raises(ApiException) as exc_info:
            get_idp_url(
                self.api_host,
                "test_org",
                redirect_url="http://localhost:12400",
                session=mock_session,
            )

        assert exc_info.value.status == 0
        assert exc_info.value.detail == "The API did not return a SAML IdP URL."

    @pytest.mark.parametrize(
        "token_function", [exchange_2fa_token, refresh_access_token]
    )
    def test_tokens_from_non_object_body_raise(
        self, token_function, mock_response, mock_session
    ):
        mock_session.post.return_value = mock_response
        mock_response.json.return_value = ["unexpected"]

        with pytest.raises(ApiException) as exc_info:
            token_function(self.api_host, "token", "other_token", session=mock_session)

        assert exc_info.value.detail == "The API did not return SAML tokens."

    def test_error_carries_the_api_detail(self, mock_response, mock_session):
        import requests

        """Verify the API's own explanation reaches the message the user reads."""
        mock_session.post.return_value = mock_response
        mock_response.status_code = 401
        mock_response.headers = {}
        mock_response.content = b'{"detail": "Your session has expired."}'
        mock_response.json.return_value = {"detail": "Your session has expired."}
        mock_response.raise_for_status.side_effect = requests.HTTPError(
            "An error occurred", response=mock_response
        )

        with pytest.raises(ApiException) as exc_info:
            exchange_2fa_token(
                self.api_host, "two_factor_token", "123456", session=mock_session
            )

        assert exc_info.value.detail == "Your session has expired."
        assert str(exc_info.value) == "401 - Your session has expired."

    def test_error_carries_a_list_detail(self, mock_response, mock_session):
        import requests

        mock_session.post.return_value = mock_response
        mock_response.status_code = 400
        mock_response.headers = {}
        mock_response.json.return_value = ["The token is not valid."]
        mock_response.raise_for_status.side_effect = requests.HTTPError(
            "An error occurred", response=mock_response
        )

        with pytest.raises(ApiException) as exc_info:
            exchange_2fa_token(
                self.api_host, "two_factor_token", "123456", session=mock_session
            )

        assert exc_info.value.detail == "The token is not valid."

    def test_error_without_json_body_still_raises(self, mock_response, mock_session):
        import requests

        """Verify a non-JSON error body falls back to the status description."""
        mock_session.post.return_value = mock_response
        mock_response.status_code = 502
        mock_response.headers = {}
        mock_response.content = b"<html>Bad Gateway</html>"
        mock_response.json.side_effect = ValueError("no json")
        mock_response.raise_for_status.side_effect = requests.HTTPError(
            "An error occurred", response=mock_response
        )

        with pytest.raises(ApiException) as exc_info:
            exchange_2fa_token(
                self.api_host, "two_factor_token", "123456", session=mock_session
            )

        assert exc_info.value.detail is None
        assert str(exc_info.value) == "502 - Bad Gateway"

    def test_exchange_2fa_token(self, mock_response, mock_session):
        mock_session.post.return_value = mock_response
        mock_response.json.return_value = {
            "access_token": "access_token",
            "refresh_token": "refresh_token",
        }

        assert exchange_2fa_token(
            self.api_host,
            "two_factor_token",
            "totp_token",
            session=mock_session,
        ) == (
            "access_token",
            "refresh_token",
        )
        mock_session.post.assert_called_once_with(
            f"{self.api_host}/user/two-factor/",
            data={"two_factor_token": "two_factor_token", "totp_token": "totp_token"},
            headers={"Authorization": "Bearer two_factor_token"},
            timeout=30,
        )

    def test_exchange_2fa_token_without_access_token_raises(
        self, mock_response, mock_session
    ):
        mock_session.post.return_value = mock_response
        mock_response.json.return_value = {}

        with pytest.raises(ApiException) as exc_info:
            exchange_2fa_token(self.api_host, "token", "123456", session=mock_session)

        assert exc_info.value.detail == "The API did not return SAML tokens."

    def test_exchange_2fa_token_with_request_error(self, mock_response, mock_session):
        import requests

        mock_session.post.return_value = mock_response
        mock_response.status_code = 500
        mock_response.headers = {"foo": "bar"}
        mock_response.content = "Error body"
        mock_response.raise_for_status.side_effect = requests.HTTPError(
            "An error occurred", response=mock_response
        )

        with pytest.raises(ApiException) as exc:
            exchange_2fa_token(
                self.api_host,
                "two_factor_token",
                "totp_token",
                session=mock_session,
            )

            assert exc == ApiException(
                status=500, headers={"foo": "bar"}, body="Error body"
            )
            mock_session.post.assert_called_once_with(
                f"{self.api_host}/user/two-factor/",
                data={
                    "two_factor_token": "two_factor_token",
                    "totp_token": "totp_token",
                },
                headers={"Authorization": "Bearer two_factor_token"},
                timeout=30,
            )

    def test_refresh_access_token(self, mock_response, mock_session):
        mock_session.post.return_value = mock_response
        mock_response.json.return_value = {
            "access_token": "access_token",
            "refresh_token": "refresh_token",
        }

        assert refresh_access_token(
            self.api_host,
            "access_token",
            "refresh_token",
            session=mock_session,
        ) == (
            "access_token",
            "refresh_token",
        )
        mock_session.post.assert_called_once_with(
            f"{self.api_host}/user/refresh-token/",
            data={"refresh_token": "refresh_token"},
            headers={"Authorization": "Bearer access_token"},
            timeout=30,
        )

    def test_refresh_access_token_with_request_error(self, mock_response, mock_session):
        import requests

        mock_session.post.return_value = mock_response
        mock_response.status_code = 500
        mock_response.headers = {"foo": "bar"}
        mock_response.content = "Error body"
        mock_response.raise_for_status.side_effect = requests.HTTPError(
            "An error occurred", response=mock_response
        )
        mock_response.json.return_value = {
            "access_token": "access_token",
            "refresh_token": "refresh_token",
        }

        with pytest.raises(ApiException) as exc:
            exchange_2fa_token(
                self.api_host,
                "two_factor_token",
                "totp_token",
                session=mock_session,
            )

            assert exc == ApiException(
                status=500, headers={"foo": "bar"}, body="Error body"
            )
            mock_session.post.assert_called_once_with(
                f"{self.api_host}/user/refresh-token/",
                data={"refresh_token": "refresh_token"},
                headers={"Authorization": "Bearer access_token"},
                timeout=30,
            )

    @pytest.mark.parametrize(
        "method, call",
        [
            pytest.param(
                "get",
                lambda session: get_idp_url(
                    "https://example.com", "acme", session, "http://localhost"
                ),
                id="idp-url",
            ),
            pytest.param(
                "post",
                lambda session: exchange_2fa_token(
                    "https://example.com", "token", "123456", session
                ),
                id="2fa-exchange",
            ),
            pytest.param(
                "post",
                lambda session: refresh_access_token(
                    "https://example.com", "access", "refresh", session
                ),
                id="refresh",
            ),
        ],
    )
    def test_retry_after_over_the_limit_raises_a_429(
        self, mock_session, method, call
    ) -> None:
        limit_error = RetryAfterLimitError(
            "The server asked to retry after 3600 seconds.", status=429
        )
        getattr(mock_session, method).side_effect = requests.exceptions.RetryError(
            MaxRetryError(None, "/", limit_error)
        )

        with pytest.raises(ApiException) as exc_info:
            call(mock_session)

        assert (exc_info.value.status, exc_info.value.detail) == (
            429,
            "The server asked to retry after 3600 seconds.",
        )

    @pytest.mark.parametrize(
        "method, call",
        [
            pytest.param(
                "get",
                lambda session: get_idp_url(
                    "https://example.com", "acme", session, "http://localhost"
                ),
                id="idp-url",
            ),
            pytest.param(
                "post",
                lambda session: exchange_2fa_token(
                    "https://example.com", "token", "123456", session
                ),
                id="2fa-exchange",
            ),
        ],
    )
    def test_network_failure_raises_a_status_0_api_error(
        self, mock_session, method, call
    ) -> None:
        getattr(mock_session, method).side_effect = requests.exceptions.ConnectionError(
            "Failed to resolve 'example.com'"
        )

        with pytest.raises(ApiException) as exc_info:
            call(mock_session)

        assert (exc_info.value.status, exc_info.value.detail) == (
            0,
            "ConnectionError\nFailed to resolve 'example.com'",
        )

    def test_missing_ca_bundle_raises_a_status_0_api_error(
        self, monkeypatch, tmp_path
    ) -> None:
        path = str(tmp_path / "missing.pem")
        monkeypatch.delenv("CURL_CA_BUNDLE", raising=False)
        monkeypatch.setenv("REQUESTS_CA_BUNDLE", path)

        with pytest.raises(ApiException) as exc_info:
            get_idp_url(
                "https://api.example.com",
                "acme",
                create_requests_session(retries=0),
                "http://localhost",
            )

        assert (exc_info.value.status, exc_info.value.detail) == (
            0,
            (
                f"{CABundleNotFoundError.__name__}\nThe CA bundle {path} does not "
                "exist. The REQUESTS_CA_BUNDLE environment variable sets it; fix or "
                "unset it."
            ),
        )
