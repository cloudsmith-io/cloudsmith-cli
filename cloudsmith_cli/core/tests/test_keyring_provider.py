"""Tests for the keyring credential provider."""

import os
from unittest.mock import MagicMock, patch

import pytest
import requests

from cloudsmith_cli.core import keyring
from cloudsmith_cli.core.credentials.models import CredentialContext
from cloudsmith_cli.core.credentials.providers import KeyringProvider, keyring_provider
from cloudsmith_cli.core.sso import SsoRenewalResult, SsoRenewalStatus


@pytest.fixture(autouse=True)
def mock_get_keyring():
    import keyring as keyring_backend

    with patch.object(keyring_backend, "get_keyring") as get_keyring_mock:
        yield get_keyring_mock


class TestKeyringProvider:
    def test_returns_none_when_keyring_disabled(self):
        provider = KeyringProvider()
        keyring.configure(keyring.KeyringSettings(no_keyring=True))
        result = provider.resolve(CredentialContext())
        assert result is None

    def test_returns_none_when_no_token(self):
        provider = KeyringProvider()
        env = os.environ.copy()
        with (
            patch.dict(os.environ, env, clear=True),
            patch.object(keyring, "should_use_keyring", return_value=True),
            patch.object(keyring, "get_access_token", return_value=None),
        ):
            result = provider.resolve(CredentialContext())
            assert result is None

    def test_host_only_reader_respects_profile_scope(self):
        provider = KeyringProvider()
        with patch.object(keyring, "get_access_token", lambda host: "token"):
            result = provider.resolve(CredentialContext(skip_keyring_refresh=True))
            assert result.api_key == "token"
            assert provider.resolve(CredentialContext(profile="work")) is None

    def test_returns_bearer_token(self):
        provider = KeyringProvider()
        env = os.environ.copy()
        with (
            patch.dict(os.environ, env, clear=True),
            patch.object(keyring, "should_use_keyring", return_value=True),
            patch.object(keyring, "get_access_token", return_value="sso_token"),
            patch.object(keyring, "should_refresh_access_token", return_value=False),
        ):
            result = provider.resolve(CredentialContext())
            assert result is not None
            assert result.api_key == "sso_token"
            assert result.auth_type == "bearer"
            assert result.source_name == "keyring"

    def test_uses_existing_token_when_session_is_unavailable(self):
        provider = KeyringProvider()
        with (
            patch.object(keyring, "should_use_keyring", return_value=True),
            patch.object(keyring, "get_access_token", return_value="sso-token"),
            patch.object(keyring, "should_refresh_access_token", return_value=True),
            patch.object(keyring_provider, "renew_sso_session") as renew_mock,
        ):
            result = provider.resolve(CredentialContext())

        assert result is not None
        assert result.api_key == "sso-token"
        renew_mock.assert_not_called()

    def test_uses_renewed_token_and_profile(self):
        provider = KeyringProvider()
        context = CredentialContext(session=MagicMock(), profile="staging")
        renewal = SsoRenewalResult(
            status=SsoRenewalStatus.RENEWED,
            access_token="new-token",
        )
        with (
            patch.object(keyring, "should_use_keyring", return_value=True),
            patch.object(
                keyring, "get_access_token", return_value="old-token"
            ) as get_access_mock,
            patch.object(
                keyring, "should_refresh_access_token", return_value=True
            ) as should_refresh_mock,
            patch.object(
                keyring_provider, "renew_sso_session", return_value=renewal
            ) as renew_mock,
        ):
            result = provider.resolve(context)

        assert result is not None
        assert result.api_key == "new-token"
        get_access_mock.assert_called_once_with(context.api_host, profile="staging")
        should_refresh_mock.assert_called_once_with(
            context.api_host, access_token="old-token", profile="staging"
        )
        renew_mock.assert_called_once_with(
            context.api_host, context.session, profile="staging"
        )

    @pytest.mark.parametrize(
        "error",
        [
            RuntimeError("temporarily unavailable"),
            ValueError("Cloudsmith did not return a new SAML access token."),
        ],
        ids=["transient-error", "missing-access-response"],
    )
    def test_renewal_failure_uses_still_valid_token(self, error):
        provider = KeyringProvider()
        context = CredentialContext(session=MagicMock())
        renewal = SsoRenewalResult(
            status=SsoRenewalStatus.CURRENT,
            access_token="old-token",
            error=error,
        )
        with (
            patch.object(keyring, "should_use_keyring", return_value=True),
            patch.object(keyring, "get_access_token", return_value="old-token"),
            patch.object(keyring, "should_refresh_access_token", return_value=True),
            patch.object(keyring_provider, "renew_sso_session", return_value=renewal),
        ):
            result = provider.resolve(context)

        assert result is not None
        assert result.api_key == "old-token"
        assert context.keyring_refresh_failed is True

    def test_failed_renewal_keeps_the_error(self):
        provider = KeyringProvider()
        context = CredentialContext(session=MagicMock())
        error = requests.ConnectionError("offline")
        renewal = SsoRenewalResult(status=SsoRenewalStatus.FAILED, error=error)
        with (
            patch.object(keyring, "should_use_keyring", return_value=True),
            patch.object(keyring, "get_access_token", return_value="old-token"),
            patch.object(keyring, "should_refresh_access_token", return_value=True),
            patch.object(keyring_provider, "renew_sso_session", return_value=renewal),
        ):
            result = provider.resolve(context)

        assert result is None
        assert context.keyring_refresh_error is error

    def test_unrenewable_session_uses_still_valid_token(self):
        provider = KeyringProvider()
        context = CredentialContext(session=MagicMock())
        renewal = SsoRenewalResult(
            status=SsoRenewalStatus.UNRENEWABLE,
            access_token="old-token",
        )
        with (
            patch.object(keyring, "should_use_keyring", return_value=True),
            patch.object(keyring, "get_access_token", return_value="old-token"),
            patch.object(keyring, "should_refresh_access_token", return_value=True),
            patch.object(keyring_provider, "renew_sso_session", return_value=renewal),
        ):
            result = provider.resolve(context)

        assert result is not None
        assert result.api_key == "old-token"
        assert context.keyring_refresh_failed is True
        assert context.keyring_refresh_unrenewable is True

    def test_rejected_dead_session_returns_no_credential(self):
        provider = KeyringProvider()
        context = CredentialContext(session=MagicMock())
        renewal = SsoRenewalResult(status=SsoRenewalStatus.REJECTED)
        with (
            patch.object(keyring, "should_use_keyring", return_value=True),
            patch.object(keyring, "get_access_token", return_value="old-token"),
            patch.object(keyring, "should_refresh_access_token", return_value=True),
            patch.object(keyring_provider, "renew_sso_session", return_value=renewal),
        ):
            result = provider.resolve(context)

        assert result is None
        assert context.keyring_refresh_failed is True
        assert context.keyring_refresh_rejected is True
