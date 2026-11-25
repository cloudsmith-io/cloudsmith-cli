import getpass
import importlib
import os
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from unittest.mock import ANY, Mock, call, patch

import jwt
import pytest
from freezegun import freeze_time
from keyring.backends.chainer import ChainerBackend
from keyrings.alt.file import EncryptedKeyring as AltEncryptedKeyring
from keyrings.cryptfile.cryptfile import CryptFileKeyring

from .. import keyring as core_keyring
from ..keyring import (
    KeyringSettings,
    delete_oidc_token,
    delete_sso_tokens,
    get_access_token,
    get_oidc_token,
    get_refresh_attempted_at,
    get_refresh_token,
    has_sso_tokens,
    should_refresh_access_token,
    should_use_keyring,
    store_access_token,
    store_oidc_token,
    store_refresh_token,
    store_sso_tokens,
    update_refresh_attempted_at,
)
from ..utils import TTYMode


@pytest.fixture
def mock_get_user():
    with patch.object(getpass, "getuser", return_value="test_user") as get_user_mock:
        yield get_user_mock


@pytest.fixture
def mock_get_password():
    import keyring

    with patch.object(keyring, "get_password") as get_password_mock:
        yield get_password_mock


@pytest.fixture
def mock_set_password():
    import keyring

    with patch.object(keyring, "set_password") as set_password_mock:
        yield set_password_mock


@pytest.fixture
def mock_delete_password():
    import keyring

    with patch.object(keyring, "delete_password") as delete_password_mock:
        yield delete_password_mock


@pytest.fixture(autouse=True)
def mock_get_keyring():
    import keyring

    core_keyring._prepare_keyring_backend.cache_clear()
    with patch.object(keyring, "get_keyring") as get_keyring_mock:
        get_keyring_mock.return_value.backends = []
        yield get_keyring_mock


class TestKeyring:
    api_host = "https://example.com"

    def test_store_access_token(self, mock_get_user, mock_set_password):
        store_access_token(self.api_host, "access_token")

        mock_set_password.assert_called_once_with(
            "cloudsmith_cli-access_token-https://example.com",
            "test_user",
            "access_token",
        )

    def test_get_access_token(self, mock_get_user, mock_get_password):
        mock_get_password.return_value = "access_token"

        assert get_access_token(self.api_host) == "access_token"
        mock_get_password.assert_called_once_with(
            "cloudsmith_cli-access_token-https://example.com", "test_user"
        )

    def test_get_access_token_when_error_raised(self, mock_get_user, mock_get_password):
        from keyring.errors import KeyringError

        mock_get_password.side_effect = KeyringError("A keyring error occurred")

        assert get_access_token(self.api_host) is None
        mock_get_password.assert_called_once_with(
            "cloudsmith_cli-access_token-https://example.com", "test_user"
        )

    @freeze_time("2024-06-01 10:00:00")
    def test_update_refresh_attempted_at(self, mock_get_user, mock_set_password):
        attempted_at = datetime.now(tz=UTC).isoformat()

        update_refresh_attempted_at(self.api_host)

        mock_set_password.assert_called_once_with(
            "cloudsmith_cli-access_token_refresh_attempted_at-https://example.com",
            "test_user",
            attempted_at,
        )

    def test_get_refresh_attempted_at(self, mock_get_user, mock_get_password):
        mock_get_password.return_value = datetime(
            2024, 6, 1, 10, 0, tzinfo=UTC
        ).isoformat()

        assert get_refresh_attempted_at(self.api_host) == datetime(
            2024, 6, 1, hour=10, minute=0, tzinfo=UTC
        )
        mock_get_password.assert_called_once_with(
            "cloudsmith_cli-access_token_refresh_attempted_at-https://example.com",
            "test_user",
        )

    def test_get_refresh_attempted_at_when_keyring_error_raised(
        self, mock_get_user, mock_get_password
    ):
        from keyring.errors import KeyringError

        mock_get_password.side_effect = KeyringError("A keyring error occurred")

        assert get_refresh_attempted_at(self.api_host) is None
        mock_get_password.assert_called_once_with(
            "cloudsmith_cli-access_token_refresh_attempted_at-https://example.com",
            "test_user",
        )

    def test_get_refresh_attempted_at_when_invalid_datetime_returned(
        self, mock_get_user, mock_get_password
    ):
        mock_get_password.return_value = "invalid_datetime"

        assert get_refresh_attempted_at(self.api_host) is None
        mock_get_password.assert_called_once_with(
            "cloudsmith_cli-access_token_refresh_attempted_at-https://example.com",
            "test_user",
        )

    @freeze_time("2024-06-01 10:00:00")
    def test_should_refresh_access_token_with_new_token(
        self, mock_get_user, mock_get_password
    ):
        mock_get_password.return_value = datetime.now(tz=UTC).isoformat()

        assert not should_refresh_access_token(self.api_host)
        mock_get_password.assert_called_once_with(
            "cloudsmith_cli-access_token_refresh_attempted_at-https://example.com",
            "test_user",
        )

    @freeze_time("2024-06-01 10:00:00")
    def test_should_refresh_access_token_with_token_about_to_expire(
        self, mock_get_user, mock_get_password
    ):
        mock_get_password.return_value = (
            datetime.now(tz=UTC) - timedelta(minutes=30)
        ).isoformat()

        assert not should_refresh_access_token(self.api_host)
        mock_get_password.assert_called_once_with(
            "cloudsmith_cli-access_token_refresh_attempted_at-https://example.com",
            "test_user",
        )

    @freeze_time("2024-06-01 10:00:00")
    def test_should_refresh_access_token_with_expired_token(
        self, mock_get_user, mock_get_password
    ):
        mock_get_password.return_value = (
            datetime.now(tz=UTC) - timedelta(minutes=31)
        ).isoformat()

        assert should_refresh_access_token(self.api_host)
        mock_get_password.assert_called_once_with(
            "cloudsmith_cli-access_token_refresh_attempted_at-https://example.com",
            "test_user",
        )

    @freeze_time("2024-06-01 10:00:00")
    @pytest.mark.parametrize(
        "expires_at,attempted_at,expected",
        [
            ("2024-06-01 10:31:00", None, False),
            ("2024-06-01 10:30:00", None, True),
            ("2024-06-01 09:59:00", "2024-06-01T09:59:00+00:00", True),
        ],
    )
    def test_jwt_refresh_uses_expiry_and_ignores_throttle_after_expiration(
        self, mock_get_password, expires_at, attempted_at, expected
    ):
        mock_get_password.return_value = attempted_at
        access_token = jwt.encode(
            {"exp": datetime.fromisoformat(expires_at).replace(tzinfo=UTC)},
            "not-used-for-verification",
            algorithm="HS256",
        )

        assert (
            should_refresh_access_token(self.api_host, access_token=access_token)
            is expected
        )

    def test_store_refresh_token(self, mock_get_user, mock_set_password):
        store_refresh_token(self.api_host, "refresh_token")

        mock_set_password.assert_called_once_with(
            "cloudsmith_cli-refresh_token-https://example.com",
            "test_user",
            "refresh_token",
        )

    def test_get_refresh_token(self, mock_get_user, mock_get_password):
        mock_get_password.return_value = "refresh_token"

        assert get_refresh_token(self.api_host) == "refresh_token"
        mock_get_password.assert_called_once_with(
            "cloudsmith_cli-refresh_token-https://example.com", "test_user"
        )

    def test_get_refresh_token_when_error_raised(
        self, mock_get_user, mock_get_password
    ):
        from keyring.errors import KeyringError

        mock_get_password.side_effect = KeyringError("A keyring error occurred")

        assert get_refresh_token(self.api_host) is None
        mock_get_password.assert_called_once_with(
            "cloudsmith_cli-refresh_token-https://example.com", "test_user"
        )

    @freeze_time("2024-06-01 10:00:00")
    def test_store_sso_tokens(self, mock_get_user, mock_set_password):
        result = store_sso_tokens(self.api_host, "access_token", "refresh_token")

        assert result is True
        refresh_key = (
            "cloudsmith_cli-access_token_refresh_attempted_at-https://example.com"
        )
        assert mock_set_password.call_args_list == [
            call(
                "cloudsmith_cli-refresh_token-https://example.com",
                "test_user",
                "refresh_token",
            ),
            call(
                "cloudsmith_cli-access_token-https://example.com",
                "test_user",
                "access_token",
            ),
            call(refresh_key, "test_user", ANY),
        ]

    def test_store_sso_tokens_returns_false_when_keyring_disabled(
        self, mock_get_user, mock_set_password
    ):
        """Verify store_sso_tokens returns False when keyring disabled."""
        core_keyring.configure(KeyringSettings(no_keyring=True))
        result = store_sso_tokens(self.api_host, "access_token", "refresh_token")

        assert result is False
        mock_set_password.assert_not_called()


class TestProfileScopedKeys:
    """Tests for profile-scoped keyring service names."""

    api_host = "https://example.com"

    def test_store_access_token_with_profile(self, mock_get_user, mock_set_password):
        store_access_token(self.api_host, "access_token", profile="staging")

        mock_set_password.assert_called_once_with(
            "cloudsmith_cli-access_token-https://example.com-profile-staging",
            "test_user",
            "access_token",
        )

    def test_store_access_token_with_default_profile_uses_legacy_key(
        self, mock_get_user, mock_set_password
    ):
        store_access_token(self.api_host, "access_token", profile="default")

        mock_set_password.assert_called_once_with(
            "cloudsmith_cli-access_token-https://example.com",
            "test_user",
            "access_token",
        )

    def test_get_access_token_with_profile(self, mock_get_user, mock_get_password):
        mock_get_password.return_value = "access_token"

        assert get_access_token(self.api_host, profile="staging") == "access_token"
        mock_get_password.assert_called_once_with(
            "cloudsmith_cli-access_token-https://example.com-profile-staging",
            "test_user",
        )

    def test_get_refresh_token_with_profile(self, mock_get_user, mock_get_password):
        mock_get_password.return_value = "refresh_token"

        assert get_refresh_token(self.api_host, profile="staging") == "refresh_token"
        mock_get_password.assert_called_once_with(
            "cloudsmith_cli-refresh_token-https://example.com-profile-staging",
            "test_user",
        )

    @freeze_time("2024-06-01 10:00:00")
    def test_store_sso_tokens_with_profile(self, mock_get_user, mock_set_password):
        result = store_sso_tokens(
            self.api_host, "access_token", "refresh_token", profile="staging"
        )

        assert result is True
        assert mock_set_password.call_count == 3
        mock_set_password.assert_any_call(
            "cloudsmith_cli-access_token-https://example.com-profile-staging",
            "test_user",
            "access_token",
        )
        mock_set_password.assert_any_call(
            "cloudsmith_cli-access_token_refresh_attempted_at-https://example.com"
            "-profile-staging",
            "test_user",
            ANY,
        )
        mock_set_password.assert_any_call(
            "cloudsmith_cli-refresh_token-https://example.com-profile-staging",
            "test_user",
            "refresh_token",
        )

    def test_has_sso_tokens_with_profile(self, mock_get_user, mock_get_password):
        mock_get_password.return_value = "some_token"

        assert has_sso_tokens(self.api_host, profile="staging") is True
        first_key = mock_get_password.call_args_list[0].args[0]
        assert first_key == (
            "cloudsmith_cli-access_token-https://example.com-profile-staging"
        )

    def test_delete_sso_tokens_with_profile_removes_legacy_entries(
        self, mock_get_user, mock_delete_password
    ):
        assert delete_sso_tokens(self.api_host, profile="staging") is True

        deleted_keys = [call.args[0] for call in mock_delete_password.call_args_list]
        assert deleted_keys == [
            "cloudsmith_cli-access_token-https://example.com-profile-staging",
            "cloudsmith_cli-refresh_token-https://example.com-profile-staging",
            (
                "cloudsmith_cli-access_token_refresh_attempted_at-https://example.com"
                "-profile-staging"
            ),
            "cloudsmith_cli-access_token-https://example.com",
            "cloudsmith_cli-refresh_token-https://example.com",
            "cloudsmith_cli-access_token_refresh_attempted_at-https://example.com",
        ]

    def test_delete_sso_tokens_without_legacy_keeps_unscoped_entries(
        self, mock_get_user, mock_delete_password
    ):
        assert (
            delete_sso_tokens(self.api_host, profile="staging", include_legacy=False)
            is True
        )

        deleted_keys = [call.args[0] for call in mock_delete_password.call_args_list]
        assert deleted_keys == [
            "cloudsmith_cli-access_token-https://example.com-profile-staging",
            "cloudsmith_cli-refresh_token-https://example.com-profile-staging",
            (
                "cloudsmith_cli-access_token_refresh_attempted_at-https://example.com"
                "-profile-staging"
            ),
        ]

    def test_get_access_token_with_profile_falls_back_to_legacy_key(
        self, mock_get_user, mock_get_password
    ):
        mock_get_password.side_effect = [None, "legacy_token"]

        assert get_access_token(self.api_host, profile="staging") == "legacy_token"
        requested_keys = [call.args[0] for call in mock_get_password.call_args_list]
        assert requested_keys == [
            "cloudsmith_cli-access_token-https://example.com-profile-staging",
            "cloudsmith_cli-access_token-https://example.com",
        ]

    def test_get_access_token_with_default_profile_does_not_fall_back(
        self, mock_get_user, mock_get_password
    ):
        mock_get_password.return_value = None

        assert get_access_token(self.api_host, profile="default") is None
        mock_get_password.assert_called_once_with(
            "cloudsmith_cli-access_token-https://example.com", "test_user"
        )

    def test_get_refresh_token_with_profile_falls_back_to_legacy_key(
        self, mock_get_user, mock_get_password
    ):
        mock_get_password.side_effect = [None, "legacy_refresh"]

        assert get_refresh_token(self.api_host, profile="staging") == "legacy_refresh"
        requested_keys = [call.args[0] for call in mock_get_password.call_args_list]
        assert requested_keys == [
            "cloudsmith_cli-refresh_token-https://example.com-profile-staging",
            "cloudsmith_cli-refresh_token-https://example.com",
        ]

    @freeze_time("2024-06-01 10:00:00")
    def test_should_refresh_access_token_with_profile(
        self, mock_get_user, mock_get_password
    ):
        mock_get_password.return_value = (
            datetime.now(tz=UTC) - timedelta(minutes=31)
        ).isoformat()

        assert should_refresh_access_token(self.api_host, profile="staging")
        mock_get_password.assert_called_once_with(
            "cloudsmith_cli-access_token_refresh_attempted_at-https://example.com"
            "-profile-staging",
            "test_user",
        )


def test_macos_keychain_imports_on_every_platform():
    """The binary build imports every bundled module on Linux."""
    module = importlib.import_module("cloudsmith_cli.core.macos_keychain")
    result = module.update_generic_password(
        "cloudsmith_cli-import-check", "nobody", "value"
    )
    assert result is False


class FakeMacosBackend:
    pass


FakeMacosBackend.__module__ = "keyring.backends.macOS"


class FakeChainerBackend:
    def __init__(self, backends):
        self.backends = backends


class TestUpdateKeychainItemInPlace:
    """Tests for the in-place update path that keeps the access control list."""

    api_host = "https://example.com"

    def test_set_value_skips_set_password_when_update_succeeds(
        self, mock_get_user, mock_set_password
    ):
        with patch.object(
            core_keyring, "_update_keychain_item_in_place", return_value=True
        ):
            store_access_token(self.api_host, "access_token")
        mock_set_password.assert_not_called()

    def test_set_value_falls_back_when_update_fails(
        self, mock_get_user, mock_set_password
    ):
        with patch.object(
            core_keyring, "_update_keychain_item_in_place", return_value=False
        ):
            store_access_token(self.api_host, "access_token")
        mock_set_password.assert_called_once_with(
            "cloudsmith_cli-access_token-https://example.com",
            "test_user",
            "access_token",
        )

    def test_update_returns_false_off_macos(self, mock_get_keyring):
        importer = Mock()
        with (
            patch("sys.platform", "linux"),
            patch.object(core_keyring, "_import_macos_keychain", importer),
        ):
            result = core_keyring._update_keychain_item_in_place(
                "service", "user", "value"
            )
        assert result is False
        importer.assert_not_called()

    def test_update_returns_false_for_non_macos_backend(self, mock_get_keyring):
        importer = Mock()
        with (
            patch("sys.platform", "darwin"),
            patch.object(core_keyring, "_import_macos_keychain", importer),
        ):
            result = core_keyring._update_keychain_item_in_place(
                "service", "user", "value"
            )
        assert result is False
        importer.assert_not_called()

    def test_update_uses_macos_module_for_macos_backend(self, mock_get_keyring):
        mock_get_keyring.return_value = FakeMacosBackend()
        macos_module = Mock()
        macos_module.update_generic_password.return_value = True
        with (
            patch("sys.platform", "darwin"),
            patch.object(
                core_keyring, "_import_macos_keychain", return_value=macos_module
            ),
        ):
            result = core_keyring._update_keychain_item_in_place(
                "service", "user", "value"
            )
        assert result is True
        macos_module.update_generic_password.assert_called_once_with(
            "service", "user", "value"
        )

    def test_update_uses_macos_module_when_chainer_delegates_to_macos(
        self, mock_get_keyring
    ):
        mock_get_keyring.return_value = FakeChainerBackend([FakeMacosBackend(), Mock()])
        macos_module = Mock()
        macos_module.update_generic_password.return_value = True
        with (
            patch("sys.platform", "darwin"),
            patch.object(
                core_keyring, "_import_macos_keychain", return_value=macos_module
            ),
        ):
            result = core_keyring._update_keychain_item_in_place(
                "service", "user", "value"
            )
        assert result is True
        macos_module.update_generic_password.assert_called_once_with(
            "service", "user", "value"
        )

    def test_update_returns_false_when_chainer_prefers_other_backend(
        self, mock_get_keyring
    ):
        mock_get_keyring.return_value = FakeChainerBackend([Mock(), FakeMacosBackend()])
        importer = Mock()
        with (
            patch("sys.platform", "darwin"),
            patch.object(core_keyring, "_import_macos_keychain", importer),
        ):
            result = core_keyring._update_keychain_item_in_place(
                "service", "user", "value"
            )
        assert result is False
        importer.assert_not_called()

    def test_update_returns_false_when_module_unavailable(self, mock_get_keyring):
        mock_get_keyring.return_value = FakeMacosBackend()
        with (
            patch("sys.platform", "darwin"),
            patch.object(core_keyring, "_import_macos_keychain", return_value=None),
        ):
            result = core_keyring._update_keychain_item_in_place(
                "service", "user", "value"
            )
        assert result is False


class TestShouldUseKeyring:
    """Tests for the should_use_keyring function."""

    def test_returns_true_by_default(self):
        assert should_use_keyring() is True

    def test_returns_false_when_disabled(self):
        core_keyring.configure(KeyringSettings(no_keyring=True))
        assert should_use_keyring() is False


class TestKeyringBackendAlias:
    """Tests for CLOUDSMITH_KEYRING_BACKEND aliasing PYTHON_KEYRING_BACKEND."""

    api_host = "https://example.com"

    def test_sets_python_keyring_backend_when_unset(
        self, mock_get_user, mock_get_password
    ):
        core_keyring.configure(KeyringSettings(backend="keyring.backends.null.Keyring"))
        env = os.environ.copy()
        env.pop("PYTHON_KEYRING_BACKEND", None)
        with patch.dict(os.environ, env, clear=True):
            get_access_token(self.api_host)
            assert (
                os.environ["PYTHON_KEYRING_BACKEND"] == "keyring.backends.null.Keyring"
            )

    def test_does_not_override_existing_python_keyring_backend(
        self, mock_get_user, mock_get_password
    ):
        core_keyring.configure(KeyringSettings(backend="keyring.backends.null.Keyring"))
        env = os.environ.copy()
        env["PYTHON_KEYRING_BACKEND"] = "keyring.backends.SecretService.Keyring"
        with patch.dict(os.environ, env, clear=True):
            get_access_token(self.api_host)
            assert (
                os.environ["PYTHON_KEYRING_BACKEND"]
                == "keyring.backends.SecretService.Keyring"
            )

    def test_no_op_when_alias_not_set(self, mock_get_user, mock_get_password):
        env = os.environ.copy()
        env.pop("PYTHON_KEYRING_BACKEND", None)
        with patch.dict(os.environ, env, clear=True):
            get_access_token(self.api_host)
            assert "PYTHON_KEYRING_BACKEND" not in os.environ


class TestKeyringPropertyAlias:
    """Tests for CLOUDSMITH_KEYRING_KEY aliasing KEYRING_PROPERTY_KEYRING_KEY.

    keyrings.cryptfile and keyrings.alt override KeyringBackend.__init__
    without calling super(), so KEYRING_PROPERTY_* env vars never reach
    those backends via the library's own documented mechanism; we apply
    them ourselves by calling set_properties_from_env() on the resolved
    backend.
    """

    api_host = "https://example.com"

    def test_sets_keyring_property_when_unset(
        self, mock_get_user, mock_get_password, mock_get_keyring
    ):
        core_keyring.configure(KeyringSettings(key="super-secret"))
        env = os.environ.copy()
        env.pop("KEYRING_PROPERTY_KEYRING_KEY", None)
        with patch.dict(os.environ, env, clear=True):
            get_access_token(self.api_host)
            assert os.environ["KEYRING_PROPERTY_KEYRING_KEY"] == "super-secret"

    def test_does_not_override_existing_keyring_property(
        self, mock_get_user, mock_get_password, mock_get_keyring
    ):
        core_keyring.configure(KeyringSettings(key="alias-secret"))
        env = os.environ.copy()
        env["KEYRING_PROPERTY_KEYRING_KEY"] = "native-secret"
        with patch.dict(os.environ, env, clear=True):
            get_access_token(self.api_host)
            assert os.environ["KEYRING_PROPERTY_KEYRING_KEY"] == "native-secret"

    def test_no_op_when_alias_not_set(
        self, mock_get_user, mock_get_password, mock_get_keyring
    ):
        env = os.environ.copy()
        env.pop("KEYRING_PROPERTY_KEYRING_KEY", None)
        with patch.dict(os.environ, env, clear=True):
            get_access_token(self.api_host)
            assert "KEYRING_PROPERTY_KEYRING_KEY" not in os.environ

    def test_applies_properties_to_resolved_backend(
        self, mock_get_user, mock_get_password, mock_get_keyring
    ):
        get_access_token(self.api_host)
        mock_get_keyring.return_value.set_properties_from_env.assert_called_once()


class TestKeyringFilePathAlias:
    """Tests for CLOUDSMITH_KEYRING_FILE_PATH aliasing KEYRING_PROPERTY_FILE_PATH."""

    api_host = "https://example.com"

    def test_sets_keyring_property_when_unset(self, mock_get_user, mock_get_password):
        core_keyring.configure(KeyringSettings(file_path="/secure/path/keyring.cfg"))
        env = os.environ.copy()
        env.pop("KEYRING_PROPERTY_FILE_PATH", None)
        with patch.dict(os.environ, env, clear=True):
            get_access_token(self.api_host)
            assert (
                os.environ["KEYRING_PROPERTY_FILE_PATH"] == "/secure/path/keyring.cfg"
            )

    def test_does_not_override_existing_keyring_property(
        self, mock_get_user, mock_get_password
    ):
        core_keyring.configure(KeyringSettings(file_path="/alias/path/keyring.cfg"))
        env = os.environ.copy()
        env["KEYRING_PROPERTY_FILE_PATH"] = "/native/path/keyring.cfg"
        with patch.dict(os.environ, env, clear=True):
            get_access_token(self.api_host)
            assert (
                os.environ["KEYRING_PROPERTY_FILE_PATH"] == "/native/path/keyring.cfg"
            )

    def test_no_op_when_alias_not_set(self, mock_get_user, mock_get_password):
        env = os.environ.copy()
        env.pop("KEYRING_PROPERTY_FILE_PATH", None)
        with patch.dict(os.environ, env, clear=True):
            get_access_token(self.api_host)
            assert "KEYRING_PROPERTY_FILE_PATH" not in os.environ


class TestKeyringDirEnv:
    """Tests for CLOUDSMITH_KEYRING_DIR redirecting file-backed backends."""

    api_host = "https://example.com"

    def test_sets_backend_file_path(
        self, mock_get_user, mock_get_password, mock_get_keyring
    ):
        backend = mock_get_keyring.return_value
        backend.filename = "cryptfile_pass.cfg"
        core_keyring.configure(KeyringSettings(directory="/secure/dir"))
        env = os.environ.copy()
        env.pop("KEYRING_PROPERTY_FILE_PATH", None)
        with patch.dict(os.environ, env, clear=True):
            get_access_token(self.api_host)
            assert backend.file_path == os.path.join(
                "/secure/dir", "cryptfile_pass.cfg"
            )

    def test_native_file_path_wins_over_dir(
        self, mock_get_user, mock_get_password, mock_get_keyring
    ):
        backend = mock_get_keyring.return_value
        backend.filename = "cryptfile_pass.cfg"
        core_keyring.configure(KeyringSettings(directory="/secure/dir"))
        env = os.environ.copy()
        env["KEYRING_PROPERTY_FILE_PATH"] = "/native/path/keyring.cfg"
        with patch.dict(os.environ, env, clear=True):
            get_access_token(self.api_host)
            assert backend.file_path == "/native/path/keyring.cfg"

    def test_alias_file_path_wins_over_dir(
        self, mock_get_user, mock_get_password, mock_get_keyring
    ):
        backend = mock_get_keyring.return_value
        backend.filename = "cryptfile_pass.cfg"
        core_keyring.configure(
            KeyringSettings(
                file_path="/alias/path/keyring.cfg", directory="/secure/dir"
            )
        )
        env = os.environ.copy()
        env.pop("KEYRING_PROPERTY_FILE_PATH", None)
        with patch.dict(os.environ, env, clear=True):
            get_access_token(self.api_host)
            assert backend.file_path == "/alias/path/keyring.cfg"

    def test_no_op_for_backends_without_filename(
        self, mock_get_user, mock_get_password, mock_get_keyring
    ):
        backend = mock_get_keyring.return_value
        del backend.filename
        backend.file_path = "untouched"
        core_keyring.configure(KeyringSettings(directory="/secure/dir"))
        env = os.environ.copy()
        env.pop("KEYRING_PROPERTY_FILE_PATH", None)
        with patch.dict(os.environ, env, clear=True):
            get_access_token(self.api_host)
            assert backend.file_path == "untouched"

    def test_no_op_when_dir_not_set(
        self, mock_get_user, mock_get_password, mock_get_keyring
    ):
        backend = mock_get_keyring.return_value
        backend.filename = "cryptfile_pass.cfg"
        backend.file_path = "untouched"
        env = os.environ.copy()
        env.pop("KEYRING_PROPERTY_FILE_PATH", None)
        with patch.dict(os.environ, env, clear=True):
            get_access_token(self.api_host)
            assert backend.file_path == "untouched"


class TestKeyringFileRelocation:
    """Tests for file relocation with a real cryptfile backend."""

    api_host = "https://example.com"

    @staticmethod
    def _relocation_env(tmp_path):
        env = os.environ.copy()
        for var in ("KEYRING_PROPERTY_FILE_PATH", "KEYRING_PROPERTY_KEYRING_KEY"):
            env.pop(var, None)
        env["XDG_DATA_HOME"] = str(tmp_path / "default")
        return env

    def _roundtrip_token(self, backend, env):
        import keyring

        with (
            patch.dict(os.environ, env, clear=True),
            patch.object(keyring, "set_password", side_effect=backend.set_password),
            patch.object(keyring, "get_password", side_effect=backend.get_password),
        ):
            store_access_token(self.api_host, "token-value")
            assert get_access_token(self.api_host) == "token-value"

    def test_dir_relocates_storage_before_unlock(
        self, tmp_path, mock_get_user, mock_get_keyring
    ):
        backend = CryptFileKeyring()
        mock_get_keyring.return_value = backend
        core_keyring.configure(
            KeyringSettings(key="test-password", directory=str(tmp_path / "secure"))
        )

        self._roundtrip_token(backend, self._relocation_env(tmp_path))

        assert (tmp_path / "secure" / backend.filename).is_file()
        assert not (tmp_path / "default").exists()

    def test_file_path_alias_relocates_storage_before_unlock(
        self, tmp_path, mock_get_user, mock_get_keyring
    ):
        backend = CryptFileKeyring()
        mock_get_keyring.return_value = backend
        target = tmp_path / "secure" / "tokens.cfg"
        core_keyring.configure(
            KeyringSettings(key="test-password", file_path=str(target))
        )

        self._roundtrip_token(backend, self._relocation_env(tmp_path))

        assert target.is_file()
        assert not (tmp_path / "default").exists()


class TestDeleteSsoTokens:
    """Tests for the delete_sso_tokens and has_sso_tokens functions."""

    from keyring.errors import KeyringError

    api_host = "https://example.com"

    def test_delete_sso_tokens(self, mock_get_user, mock_delete_password):
        assert delete_sso_tokens(self.api_host) is True
        assert mock_delete_password.call_count == 3

    def test_delete_sso_tokens_handles_keyring_error(
        self, mock_get_user, mock_delete_password
    ):
        from keyring.errors import KeyringError

        mock_delete_password.side_effect = KeyringError("err")
        assert delete_sso_tokens(self.api_host) is False

    @pytest.mark.parametrize(
        "return_value, expected",
        [
            ("some_token", True),
            (None, False),
            (KeyringError("err"), False),
        ],
    )
    def test_has_sso_tokens(
        self, mock_get_user, mock_get_password, return_value, expected
    ):
        if isinstance(return_value, Exception):
            mock_get_password.side_effect = return_value
        else:
            mock_get_password.return_value = return_value
        assert has_sso_tokens(self.api_host) is expected

    def test_has_sso_tokens_returns_false_when_keyring_disabled(
        self, mock_get_user, mock_get_password
    ):
        """has_sso_tokens should short-circuit when keyring is disabled."""
        mock_get_password.return_value = "some_token"
        core_keyring.configure(KeyringSettings(no_keyring=True))
        assert has_sso_tokens(self.api_host) is False
        mock_get_password.assert_not_called()

    def test_delete_oidc_token_returns_false_when_keyring_disabled(
        self, mock_get_user, mock_delete_password
    ):
        core_keyring.configure(KeyringSettings(no_keyring=True))
        assert delete_oidc_token(*OIDC_ARGS) is False
        mock_delete_password.assert_not_called()


OIDC_ARGS = ("https://example.com", "my-org", "my-service")


def _keyring_env(tmp_path):
    return {"XDG_DATA_HOME": str(tmp_path)}


@contextmanager
def _keyring_session(backend, env, has_terminal=False, typed_password=None):
    import keyring

    if typed_password is None:
        prompt = {"side_effect": AssertionError("prompted for a keyring password")}
    else:
        prompt = {"return_value": typed_password}
    with (
        patch.dict(os.environ, env, clear=True),
        patch.object(keyring, "get_keyring", return_value=backend),
        patch.object(keyring.core, "_keyring_backend", backend),
        patch.object(
            core_keyring,
            "controlling_terminal_mode",
            return_value=TTYMode.ENABLED if has_terminal else TTYMode.DISABLED,
        ),
        patch.object(getpass, "getpass", **prompt) as getpass_mock,
    ):
        yield getpass_mock
    if typed_password is None:
        getpass_mock.assert_not_called()


def _write_oidc_entry(backend, tmp_path):
    oidc_key = core_keyring.OIDC_TOKEN_KEY.format(
        api_host=OIDC_ARGS[0], org=OIDC_ARGS[1], service_slug=OIDC_ARGS[2]
    )
    with patch.dict(os.environ, _keyring_env(tmp_path), clear=True):
        backend.keyring_key = "earlier-password"
        backend.set_password(oidc_key, "test_user", "token-data")


def _chain(*members):
    class Chain(ChainerBackend):
        backends = list(members)  # noqa: RUF012

    return Chain()


class TestNonInteractivePasswordPrompt:
    """Tests that a run without a user never prompts for a keyring password."""

    @pytest.mark.parametrize("backend_cls", [CryptFileKeyring, AltEncryptedKeyring])
    def test_store_without_terminal_skips_keyring(
        self, tmp_path, mock_get_user, backend_cls
    ):
        backend = backend_cls()
        with _keyring_session(backend, _keyring_env(tmp_path)):
            assert store_oidc_token(*OIDC_ARGS, "token-data") is False
            assert not os.path.exists(backend.file_path)

    @pytest.mark.parametrize("backend_cls", [CryptFileKeyring, AltEncryptedKeyring])
    def test_supplied_key_uses_keyring_without_terminal(
        self, tmp_path, mock_get_user, backend_cls
    ):
        core_keyring.configure(KeyringSettings(key="supplied-password"))
        with _keyring_session(backend_cls(), _keyring_env(tmp_path)):
            assert store_oidc_token(*OIDC_ARGS, "token-data") is True
            assert get_oidc_token(*OIDC_ARGS) == "token-data"

    def test_forbidden_prompts_skip_keyring_at_a_terminal(
        self, tmp_path, mock_get_user
    ):
        """A caller that must not prompt, such as NuGet, stops a terminal prompt too."""
        core_keyring.forbid_password_prompts()
        backend = CryptFileKeyring()
        with _keyring_session(backend, _keyring_env(tmp_path), has_terminal=True):
            assert store_oidc_token(*OIDC_ARGS, "token-data") is False

    def test_wrong_key_reports_not_found(self, tmp_path, mock_get_user):
        _write_oidc_entry(CryptFileKeyring(), tmp_path)
        core_keyring.configure(KeyringSettings(key="wrong-password"))
        with _keyring_session(CryptFileKeyring(), _keyring_env(tmp_path)):
            assert get_oidc_token(*OIDC_ARGS) is None
            assert delete_oidc_token(*OIDC_ARGS) is False

    def test_undecryptable_entry_reports_not_found(self, tmp_path, mock_get_user):
        """An entry that the unlocked file cannot decrypt reads as missing.

        keyrings.cryptfile raises ValueError ("MAC check failed") for an entry
        written under another key, for example one copied in from another
        keyring file, even though the key unlocks the file itself.
        """
        import configparser

        access_key = core_keyring.ACCESS_TOKEN_KEY.format(api_host=OIDC_ARGS[0])
        other_env = _keyring_env(tmp_path / "other")
        with patch.dict(os.environ, other_env, clear=True):
            other = CryptFileKeyring()
            other.keyring_key = "other-password"
            other.set_password(access_key, "test_user", "token-data")
        _write_oidc_entry(CryptFileKeyring(), tmp_path)
        backend = CryptFileKeyring()
        with patch.dict(os.environ, _keyring_env(tmp_path), clear=True):
            target_path = backend.file_path
        with patch.dict(os.environ, other_env, clear=True):
            source_path = CryptFileKeyring().file_path
        source, target = configparser.RawConfigParser(), configparser.RawConfigParser()
        source.read(source_path)
        target.read(target_path)
        (section,) = (name for name in source.sections() if "access_5Ftoken" in name)
        target.read_dict({section: dict(source.items(section))})
        with open(target_path, "w", encoding="utf-8") as config_file:
            target.write(config_file)

        core_keyring.configure(KeyringSettings(key="earlier-password"))
        with _keyring_session(backend, _keyring_env(tmp_path)):
            assert get_oidc_token(*OIDC_ARGS) == "token-data"
            assert get_access_token(OIDC_ARGS[0]) is None

    def test_key_unlocks_once_per_process(self, tmp_path, mock_get_user):
        _write_oidc_entry(CryptFileKeyring(), tmp_path)
        backend = CryptFileKeyring()
        core_keyring.configure(KeyringSettings(key="earlier-password"))
        with (
            _keyring_session(backend, _keyring_env(tmp_path)),
            patch.object(backend, "_unlock", wraps=backend._unlock) as unlock_mock,
        ):
            store_oidc_token(*OIDC_ARGS, "token-data")
            get_oidc_token(*OIDC_ARGS)
            get_oidc_token(*OIDC_ARGS)
        assert unlock_mock.call_count == 1

    def test_terminal_without_ci_prompts_as_before(self, tmp_path, mock_get_user):
        with _keyring_session(
            CryptFileKeyring(),
            _keyring_env(tmp_path),
            has_terminal=True,
            typed_password="typed-password",
        ) as getpass_mock:
            assert store_oidc_token(*OIDC_ARGS, "token-data") is True
        assert getpass_mock.called


class TestChainedBackendProperties:
    """Tests for keyring settings and password prompts in a chain backend."""

    def test_settings_reach_the_storage_member(self, tmp_path, mock_get_user):
        _write_oidc_entry(AltEncryptedKeyring(), tmp_path)
        storage_member = CryptFileKeyring()
        chain = _chain(storage_member, AltEncryptedKeyring())
        core_keyring.configure(
            KeyringSettings(key="supplied-password", directory=str(tmp_path / "secure"))
        )
        with _keyring_session(chain, _keyring_env(tmp_path)):
            assert store_oidc_token(*OIDC_ARGS, "token-data") is True
            assert get_oidc_token(*OIDC_ARGS) == "token-data"
        assert (tmp_path / "secure" / storage_member.filename).is_file()

    def test_lower_member_with_an_existing_file_is_skipped(
        self, tmp_path, mock_get_user
    ):
        _write_oidc_entry(AltEncryptedKeyring(), tmp_path)
        chain = _chain(CryptFileKeyring(), AltEncryptedKeyring())
        core_keyring.configure(KeyringSettings(key="supplied-password"))
        with _keyring_session(chain, _keyring_env(tmp_path)):
            assert get_oidc_token(*OIDC_ARGS) is None

    def test_write_fallback_cannot_prompt_for_a_new_file(self, tmp_path, mock_get_user):
        primary = Mock()
        primary.set_password.side_effect = NotImplementedError
        fallback = CryptFileKeyring()
        with _keyring_session(_chain(primary, fallback), _keyring_env(tmp_path)):
            assert store_oidc_token(*OIDC_ARGS, "token-data") is False
            assert not os.path.exists(fallback.file_path)


class FakeWin32Error(Exception):
    """Stands in for pywintypes.error, which is not a KeyringError."""

    winerror = 1312


def _backend_from(module):
    return type("Backend", (), {"__module__": module})()


class TestBackendErrors:
    """Backend errors that are not KeyringError reach callers as KeyringError."""

    api_host = "https://example.com"

    def test_set_raises_keyring_error(self, mock_get_user, mock_set_password):
        from keyring.errors import KeyringError

        mock_set_password.side_effect = FakeWin32Error(
            1312, "CredWrite", "A specified logon session does not exist."
        )

        with pytest.raises(KeyringError, match="isn't available") as exc_info:
            store_refresh_token(self.api_host, "refresh_token")
        assert isinstance(exc_info.value.__cause__, FakeWin32Error)

    def test_store_sso_tokens_raises_keyring_error(
        self, mock_get_user, mock_set_password
    ):
        from keyring.errors import KeyringError

        mock_set_password.side_effect = FakeWin32Error()

        with pytest.raises(KeyringError):
            store_sso_tokens(self.api_host, "access_token", "refresh_token")

    def test_update_refresh_attempted_at_ignores_backend_error(
        self, mock_get_user, mock_set_password
    ):
        mock_set_password.side_effect = FakeWin32Error()

        update_refresh_attempted_at(self.api_host)

    def test_get_returns_none(self, mock_get_user, mock_get_password):
        mock_get_password.side_effect = FakeWin32Error()

        assert get_access_token(self.api_host) is None

    def test_delete_returns_false(self, mock_get_user, mock_delete_password):
        mock_delete_password.side_effect = FakeWin32Error()

        assert delete_sso_tokens(self.api_host) is False

    def test_oidc_store_returns_false(self, mock_get_user, mock_set_password):
        mock_set_password.side_effect = OSError("D-Bus is not running")

        assert store_oidc_token(self.api_host, "org", "svc", "data") is False

    def test_keyring_error_passes_through(self, mock_get_user, mock_set_password):
        from keyring.errors import PasswordSetError

        original = PasswordSetError("locked")
        mock_set_password.side_effect = original

        with pytest.raises(PasswordSetError) as exc_info:
            store_access_token(self.api_host, "access_token")
        assert exc_info.value is original

    @pytest.mark.parametrize(
        "module,name",
        [
            ("keyring.backends.Windows", "Windows Credential Manager"),
            ("keyring.backends.macOS", "The macOS Keychain"),
            ("keyring.backends.SecretService", "The Secret Service keyring"),
            ("keyring.backends.libsecret", "The Secret Service keyring"),
            ("keyring.backends.kwallet", "KWallet"),
            ("keyrings.cryptfile.cryptfile", "The keyring"),
        ],
    )
    def test_message_names_the_keyring(
        self, mock_get_user, mock_set_password, module, name
    ):
        from keyring.errors import KeyringError

        mock_set_password.side_effect = FakeWin32Error()

        with (
            patch.object(
                core_keyring, "_effective_backend", return_value=_backend_from(module)
            ),
            patch.object(core_keyring, "_prepare_keyring_backend"),
            patch.object(
                core_keyring, "_update_keychain_item_in_place", return_value=False
            ),
            pytest.raises(KeyringError) as exc_info,
        ):
            store_access_token(self.api_host, "access_token")
        assert str(exc_info.value) == (
            f"{name} isn't available. To use a different keyring, "
            "set CLOUDSMITH_KEYRING_BACKEND."
        )
