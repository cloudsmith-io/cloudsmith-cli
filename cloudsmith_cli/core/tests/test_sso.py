"""Tests for shared SAML session renewal."""

from datetime import UTC, datetime
from functools import wraps
from unittest.mock import MagicMock, call, patch

import httpretty
import jwt
import pytest
import requests
from freezegun import freeze_time

from cloudsmith_cli.core.api.exceptions import ApiException
from cloudsmith_cli.core.session import create_requests_session
from cloudsmith_cli.core.sso import get_access_token_expiry, renew_sso_session

API_HOST = "https://api.example.com"


def test_malformed_base64_token_has_no_readable_expiry():
    assert get_access_token_expiry("header.%%%invalid%%%.signature") is None


@pytest.mark.parametrize("profile", [None, "default"])
def test_host_only_readers_can_renew_default_session(profile):
    with (
        patch("cloudsmith_cli.core.keyring.get_access_token", lambda host: "access"),
        patch("cloudsmith_cli.core.keyring.get_refresh_token", lambda host: "refresh"),
        patch(
            "cloudsmith_cli.core.sso.refresh_access_token",
            return_value=("new-access", "new-refresh"),
        ) as refresh,
        patch("cloudsmith_cli.core.keyring.store_sso_tokens"),
    ):
        session = MagicMock()
        result = renew_sso_session(API_HOST, session, profile=profile)

    assert result.status == "renewed"
    refresh.assert_called_once_with(API_HOST, "access", "refresh", session=session)


def test_named_profile_never_uses_host_only_tokens():
    def host_only(host):
        pytest.fail("A named profile must not call a host-only reader")

    with patch("cloudsmith_cli.core.keyring.get_access_token", host_only):
        result = renew_sso_session(API_HOST, MagicMock(), profile="work")

    assert result.status == "missing"


@pytest.mark.parametrize("profile", [None, "work"])
@pytest.mark.parametrize("decorated", [False, True])
def test_profile_aware_reader_errors_propagate(profile, decorated):
    calls = []

    def broken_reader(host, profile=None):
        calls.append((host, profile))
        raise TypeError("broken reader")

    if decorated:
        broken_reader = wraps(lambda host: None)(broken_reader)

    with (
        patch("cloudsmith_cli.core.keyring.get_access_token", broken_reader),
        pytest.raises(TypeError, match="broken reader"),
    ):
        renew_sso_session(API_HOST, MagicMock(), profile=profile)
    assert calls == [(API_HOST, profile)]


def test_successful_renewal_stores_rotated_tokens():
    with (
        patch(
            "cloudsmith_cli.core.sso.keyring.get_access_token",
            return_value="old-access",
        ) as get_access,
        patch(
            "cloudsmith_cli.core.sso.keyring.get_refresh_token",
            return_value="old-refresh",
        ) as get_refresh,
        patch(
            "cloudsmith_cli.core.sso.refresh_access_token",
            return_value=("new-access", "new-refresh"),
        ),
        patch("cloudsmith_cli.core.sso.keyring.store_sso_tokens") as store,
    ):
        result = renew_sso_session(API_HOST, MagicMock(), profile="work")

    assert (result.status, result.access_token) == ("renewed", "new-access")
    get_access.assert_called_once_with(API_HOST, profile="work")
    get_refresh.assert_called_once_with(API_HOST, profile="work")
    store.assert_called_once_with(API_HOST, "new-access", "new-refresh", profile="work")


@freeze_time("2024-06-01 10:00:00")
def test_transient_failure_reuses_usable_access_token():
    access_token = jwt.encode(
        {"exp": datetime(2024, 6, 1, 9, 59, 31, tzinfo=UTC)},
        "not-used-for-verification",
        algorithm="HS256",
    )
    error = requests.ConnectionError("offline")
    with (
        patch(
            "cloudsmith_cli.core.sso.keyring.get_access_token",
            return_value=access_token,
        ),
        patch(
            "cloudsmith_cli.core.sso.keyring.get_refresh_token",
            return_value="old-refresh",
        ),
        patch("cloudsmith_cli.core.sso.refresh_access_token", side_effect=error),
        patch(
            "cloudsmith_cli.core.sso.keyring.update_refresh_attempted_at"
        ) as attempted,
    ):
        result = renew_sso_session(API_HOST, MagicMock(), profile="work")

    assert (result.status, result.access_token, result.error) == (
        "current",
        access_token,
        error,
    )
    attempted.assert_called_once_with(API_HOST, profile="work")


def test_rejected_renewal_reuses_concurrently_rotated_tokens():
    with (
        patch(
            "cloudsmith_cli.core.sso.keyring.get_access_token",
            side_effect=["old-access", "new-access"],
        ),
        patch(
            "cloudsmith_cli.core.sso.keyring.get_refresh_token",
            side_effect=["old-refresh", "new-refresh"],
        ),
        patch(
            "cloudsmith_cli.core.sso.refresh_access_token",
            side_effect=ApiException(400, detail="Already rotated"),
        ),
        patch("cloudsmith_cli.core.sso.keyring.delete_sso_tokens") as delete,
    ):
        result = renew_sso_session(API_HOST, MagicMock())

    assert (result.status, result.access_token) == ("current", "new-access")
    delete.assert_not_called()


def test_definitive_rejection_cleans_up_profile_then_legacy_tokens():
    with (
        patch(
            "cloudsmith_cli.core.sso.keyring.get_access_token",
            return_value="old-access",
        ),
        patch(
            "cloudsmith_cli.core.sso.keyring.get_refresh_token",
            return_value="old-refresh",
        ),
        patch(
            "cloudsmith_cli.core.sso.refresh_access_token",
            side_effect=ApiException(401, detail="Rejected"),
        ),
        patch(
            "cloudsmith_cli.core.sso.keyring.delete_sso_tokens",
            side_effect=[False, True],
        ) as delete,
    ):
        result = renew_sso_session(API_HOST, MagicMock(), profile="work")

    assert result.status == "rejected"
    assert delete.call_args_list == [
        call(API_HOST, profile="work", include_legacy=False),
        call(API_HOST),
    ]


@pytest.mark.parametrize(
    "status, retry_after",
    [
        pytest.param(429, "3600", id="throttled-past-the-limit"),
        pytest.param(429, "1", id="throttled-on-every-retry"),
        pytest.param(503, "3600", id="unavailable-past-the-limit"),
    ],
)
@httpretty.activate(allow_net_connect=False)
def test_renewal_stopped_by_retry_after_keeps_the_response_status(
    monkeypatch, status, retry_after
) -> None:
    monkeypatch.setattr(
        httpretty.core.fakesock.socket,
        "shutdown",
        lambda self, how: None,
        raising=False,
    )
    httpretty.register_uri(
        httpretty.POST,
        f"{API_HOST}/user/refresh-token/",
        status=status,
        body='{"detail": "Request was throttled."}',
        adding_headers={"Retry-After": retry_after},
    )
    expired_access_token = jwt.encode(
        {"exp": datetime(2024, 1, 1, tzinfo=UTC)}, "secret", algorithm="HS256"
    )
    session = create_requests_session(
        retry_after_budget=60, status_forcelist=[429, 500, 502, 503, 504]
    )
    with (
        patch(
            "cloudsmith_cli.core.sso.keyring.get_access_token",
            return_value=expired_access_token,
        ),
        patch(
            "cloudsmith_cli.core.sso.keyring.get_refresh_token",
            return_value="old-refresh",
        ),
        patch("cloudsmith_cli.core.sso.keyring.update_refresh_attempted_at"),
        patch("cloudsmith_cli.core.session.time.sleep") as sleep,
    ):
        result = renew_sso_session(API_HOST, session)

    assert result.status == "failed"
    assert isinstance(result.error, ApiException)
    assert result.error.status == status
    assert result.error.headers["Retry-After"] == retry_after
    assert sum(sleep_call.args[0] for sleep_call in sleep.call_args_list) <= 60
