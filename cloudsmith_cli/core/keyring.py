import dataclasses
import functools
import getpass
import os
import sys
from datetime import UTC, datetime, timedelta

from .utils import controlling_terminal_mode, is_interactive

ACCESS_TOKEN_KEY = "cloudsmith_cli-access_token-{api_host}"


@dataclasses.dataclass(frozen=True)
class KeyringSettings:
    """The CLOUDSMITH_*KEYRING* settings that the CLI parsed, and the prompt policy."""

    no_keyring: bool = False
    backend: str | None = None
    key: str | None = None
    file_path: str | None = None
    directory: str | None = None
    no_prompt: bool = False


class _Current:
    """The keyring settings of this process."""

    settings = KeyringSettings()


def configure(settings):
    """Use *settings* for the keyring in this process."""
    _Current.settings = settings
    _prepare_keyring_backend.cache_clear()


def current_settings():
    """Return the keyring settings of this process."""
    return _Current.settings


def forbid_password_prompts():
    """Make the keyring backend refuse to prompt for a password in this process."""
    if not _Current.settings.no_prompt:
        configure(dataclasses.replace(_Current.settings, no_prompt=True))


def should_use_keyring():
    """Check if keyring should be used based on CLOUDSMITH_NO_KEYRING."""
    return not _Current.settings.no_keyring


ACCESS_TOKEN_REFRESH_ATTEMPTED_AT_KEY = (
    "cloudsmith_cli-access_token_refresh_attempted_at-{api_host}"
)
REFRESH_TOKEN_KEY = "cloudsmith_cli-refresh_token-{api_host}"
REFRESH_RETRY_INTERVAL = timedelta(minutes=5)


def _get_username():
    return getpass.getuser()


def _is_scoped_profile(profile):
    return bool(profile) and profile != "default"


def _format_key(template, api_host, profile):
    key = template.format(api_host=api_host)
    if _is_scoped_profile(profile):
        return f"{key}-profile-{profile}"
    return key


def _get_value_with_fallback(template, api_host, profile):
    """Read the profile-scoped entry, with fallback to the legacy entry.

    Tokens stored before profile scoping existed live in unscoped
    entries. The fallback keeps those sessions valid. Writes go to the
    scoped entry, so the tokens migrate on the next refresh.
    """
    value = _get_value(_format_key(template, api_host, profile))
    if value is None and _is_scoped_profile(profile):
        value = _get_value(_format_key(template, api_host, None))
    return value


def _sync_keyring_backend_env():
    """Allow CLOUDSMITH_KEYRING_BACKEND to alias PYTHON_KEYRING_BACKEND."""
    alias_value = _Current.settings.backend
    if alias_value and "PYTHON_KEYRING_BACKEND" not in os.environ:
        os.environ["PYTHON_KEYRING_BACKEND"] = alias_value


def _sync_keyring_property_env():
    """Allow CLOUDSMITH_KEYRING_KEY to alias KEYRING_PROPERTY_KEYRING_KEY."""
    alias_value = _Current.settings.key
    if alias_value and "KEYRING_PROPERTY_KEYRING_KEY" not in os.environ:
        os.environ["KEYRING_PROPERTY_KEYRING_KEY"] = alias_value


def _sync_keyring_file_path_env():
    """Allow CLOUDSMITH_KEYRING_FILE_PATH to alias KEYRING_PROPERTY_FILE_PATH."""
    alias_value = _Current.settings.file_path
    if alias_value and "KEYRING_PROPERTY_FILE_PATH" not in os.environ:
        os.environ["KEYRING_PROPERTY_FILE_PATH"] = alias_value


def _apply_keyring_file_location(backend):
    """Set the storage file location before other properties apply.

    The cryptfile keyring_key setter opens the storage file at
    assignment time. Set the file location first, so the backend opens
    the correct file. A file path env var takes precedence over
    CLOUDSMITH_KEYRING_DIR. With the directory, the backend keeps its
    default filename. The function ignores backends without a storage
    file.
    """
    file_path = os.environ.get("KEYRING_PROPERTY_FILE_PATH")
    if file_path:
        backend.file_path = file_path
        return
    dir_value = _Current.settings.directory
    if not dir_value:
        return
    filename = getattr(backend, "filename", None)
    if not filename:
        return
    backend.file_path = os.path.join(dir_value, filename)


def _refuse_password_prompt():
    from keyring.errors import KeyringError

    raise KeyringError(
        "The keyring backend needs a password, but this session cannot prompt "
        "for one. Set CLOUDSMITH_KEYRING_BACKEND to a backend that does not "
        "prompt, or to an encrypted backend together with CLOUDSMITH_KEYRING_KEY."
    )


def _disable_password_prompts(backend):
    """Make encrypted backends raise KeyringError where they would prompt.

    The encrypted file backends call these methods only when they have no
    key. A chain calls a member only when the earlier members did not
    handle the call, so the error occurs only for a member that is in use.
    """
    if not _Current.settings.no_prompt and is_interactive(
        os.environ, controlling_terminal_mode()
    ):
        return
    for member in getattr(backend, "backends", None) or [backend]:
        if hasattr(member, "_unlock"):
            member._unlock = member._get_new_password = _refuse_password_prompt


@functools.cache
def _prepare_keyring_backend():
    """Resolve env var aliases and apply them to the keyring backend.

    keyrings.cryptfile and keyrings.alt override KeyringBackend.__init__
    without calling super(), so KEYRING_PROPERTY_* env vars (e.g. the
    keyring_key password for those encrypted file backends) never reach
    them through the library's own documented mechanism. Apply them here
    instead, once the backend has been resolved. For a chain backend,
    apply them to the member that stores values, not to the chain.

    Run once per process, because each key assignment unlocks the file
    again, and the unlock is slow.
    """
    import keyring
    from keyring.errors import KeyringError

    _sync_keyring_backend_env()
    _sync_keyring_property_env()
    _sync_keyring_file_path_env()
    storage_backend = _effective_backend()
    _apply_keyring_file_location(storage_backend)
    try:
        storage_backend.set_properties_from_env()
    except ValueError as exc:
        raise KeyringError(
            "CLOUDSMITH_KEYRING_KEY does not unlock the keyring file."
        ) from exc
    _disable_password_prompts(keyring.get_keyring())


_KEYRING_NAMES = (
    ("keyring.backends.Windows", "Windows Credential Manager"),
    ("keyring.backends.macOS", "The macOS Keychain"),
    ("keyring.backends.SecretService", "The Secret Service keyring"),
    ("keyring.backends.libsecret", "The Secret Service keyring"),
    ("keyring.backends.kwallet", "KWallet"),
)


def _keyring_name():
    """Return a name for the keyring that stores values, for messages."""
    module = type(_effective_backend()).__module__
    for prefix, name in _KEYRING_NAMES:
        if module.startswith(prefix):
            return name
    return "The keyring"


def _call_backend(operation, *args):
    """Call a keyring operation and raise only KeyringError on failure.

    Callers handle KeyringError, but the backends do not always raise it.
    The Windows backend raises pywintypes.error from CredWrite and CredRead
    (for example error 1312 in a session that cannot use Credential
    Manager), and the Linux backends can raise D-Bus errors. Raise those as
    KeyringError, so that each caller handles them.
    """
    from keyring.errors import KeyringError

    try:
        return operation(*args)
    except KeyringError:
        raise
    except ValueError:
        # keyrings.cryptfile raises ValueError for an entry that it cannot
        # decrypt; _get_value handles it.
        raise
    except Exception as exc:
        raise KeyringError(
            f"{_keyring_name()} isn't available. To use a different keyring, "
            "set CLOUDSMITH_KEYRING_BACKEND."
        ) from exc


def _get_value(key):
    import keyring
    from keyring.errors import KeyringError

    username = _get_username()
    try:
        _prepare_keyring_backend()
        return _call_backend(keyring.get_password, key, username)
    except KeyringError:
        return None
    except ValueError:
        # keyrings.cryptfile raises ValueError ("MAC check failed") for an
        # entry that the unlocked file cannot decrypt, for example one written
        # under another key. Treat the entry as missing, so the caller can
        # authenticate again and overwrite it.
        return None


def _import_macos_keychain():
    try:
        from . import macos_keychain
    except (OSError, AttributeError):
        return None
    return macos_keychain


def _effective_backend():
    import keyring

    backend = keyring.get_keyring()
    chained_backends = getattr(backend, "backends", None)
    if chained_backends:
        return chained_backends[0]
    return backend


def _update_keychain_item_in_place(service, username, value):
    """Update the item with SecItemUpdate to keep its access control list.

    keyring deletes and re-creates the item on write. That resets the
    access control list that the user approved in the keychain prompt.
    """
    if sys.platform != "darwin":
        return False
    backend_module = type(_effective_backend()).__module__
    if not backend_module.startswith("keyring.backends.macOS"):
        return False
    keychain = _import_macos_keychain()
    if keychain is None:
        return False
    return keychain.update_generic_password(service, username, value)


def _set_value(key, value):
    import keyring

    _prepare_keyring_backend()
    username = _get_username()
    if _update_keychain_item_in_place(key, username, value):
        return
    _call_backend(keyring.set_password, key, username, value)


def store_access_token(api_host, access_token, profile=None):
    key = _format_key(ACCESS_TOKEN_KEY, api_host, profile)
    _set_value(key, access_token)


def get_access_token(api_host, profile=None):
    if not should_use_keyring():
        return None
    return _get_value_with_fallback(ACCESS_TOKEN_KEY, api_host, profile)


def read_sso_token(getter, api_host, profile):
    """Support host-only token readers without dropping a named profile."""
    try:
        return getter(api_host, profile=profile)
    except TypeError:
        # Only adapt a signature mismatch. A TypeError inside a reader
        # that accepts profile must propagate without a second lookup.
        from inspect import signature

        reader = signature(getter, follow_wrapped=False)
        try:
            reader.bind(api_host, profile=profile)
        except TypeError:
            return None if _is_scoped_profile(profile) else getter(api_host)
        raise


def update_refresh_attempted_at(api_host, refresh_time=None, profile=None):
    from keyring.errors import KeyringError

    if refresh_time is None:
        refresh_time = datetime.now(tz=UTC)

    refresh_attempted_at_value = refresh_time.isoformat()

    key = _format_key(ACCESS_TOKEN_REFRESH_ATTEMPTED_AT_KEY, api_host, profile)
    try:
        _set_value(key, refresh_attempted_at_value)
    except KeyringError:
        # This timestamp only throttles retries; it must not block renewal.
        pass


def get_refresh_attempted_at(api_host, profile=None):
    value = _get_value_with_fallback(
        ACCESS_TOKEN_REFRESH_ATTEMPTED_AT_KEY, api_host, profile
    )

    if not value:
        return None

    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None


def should_refresh_access_token(api_host, access_token=None, profile=None):
    if not should_use_keyring():
        return False

    if access_token:
        from .sso import get_access_token_expiry

        expires_at = get_access_token_expiry(access_token)
        if expires_at is not None:
            now = datetime.now(tz=UTC)
            if expires_at > now + timedelta(minutes=30):
                return False
            if expires_at <= now:
                return True

            attempted_at = get_refresh_attempted_at(api_host, profile=profile)
            return not attempted_at or attempted_at < now - REFRESH_RETRY_INTERVAL

    # Preserve the original cadence for opaque tokens without a readable expiry.
    token_refreshed_at = get_refresh_attempted_at(api_host, profile=profile)

    if token_refreshed_at:
        return token_refreshed_at < (datetime.now(tz=UTC) - timedelta(minutes=30))

    return True


def store_refresh_token(api_host, refresh_token, profile=None):
    key = _format_key(REFRESH_TOKEN_KEY, api_host, profile)
    _set_value(key, refresh_token)


def get_refresh_token(api_host, profile=None):
    return _get_value_with_fallback(REFRESH_TOKEN_KEY, api_host, profile)


def store_sso_tokens(api_host, access_token, refresh_token, profile=None):
    """Store SAML tokens in keyring if enabled."""
    if not should_use_keyring():
        return False

    # Refresh-token rotation invalidates the old token, so persist its
    # replacement before an access-token write can fail.
    if refresh_token:
        store_refresh_token(
            api_host=api_host, refresh_token=refresh_token, profile=profile
        )

    if access_token:
        store_access_token(
            api_host=api_host, access_token=access_token, profile=profile
        )
        update_refresh_attempted_at(api_host=api_host, profile=profile)

    return True


def _delete_value(key):
    import keyring
    from keyring.errors import KeyringError

    username = _get_username()
    try:
        _prepare_keyring_backend()
        _call_backend(keyring.delete_password, key, username)
        return True
    except KeyringError:
        return False


def _sso_keys(api_host, profile=None, include_legacy=True):
    """Return the keyring service names for all SAML-related entries.

    For a scoped profile with include_legacy, the list also contains the
    legacy unscoped entries so that the caller removes pre-scoping
    sessions.
    """
    templates = [
        ACCESS_TOKEN_KEY,
        REFRESH_TOKEN_KEY,
        ACCESS_TOKEN_REFRESH_ATTEMPTED_AT_KEY,
    ]
    keys = [_format_key(template, api_host, profile) for template in templates]
    if include_legacy and _is_scoped_profile(profile):
        keys += [_format_key(template, api_host, None) for template in templates]
    return keys


def has_sso_tokens(api_host, profile=None):
    """Check if any SAML tokens exist in the keyring for the given host."""
    if not should_use_keyring():
        return False
    return any(_get_value(key) for key in _sso_keys(api_host, profile=profile))


def delete_sso_tokens(api_host, profile=None, include_legacy=True):
    """Delete all SAML tokens from the keyring for the given host.

    Set include_legacy to False to keep the legacy unscoped entries,
    which hold the default profile's session.
    """
    keys = _sso_keys(api_host, profile=profile, include_legacy=include_legacy)
    results = [_delete_value(key) for key in keys]
    return any(results)


OIDC_TOKEN_KEY = "cloudsmith_cli-oidc_token-{api_host}-{org}-{service_slug}"


def store_oidc_token(api_host, org, service_slug, token_data):
    """Store OIDC token in keyring if enabled."""
    from keyring.errors import KeyringError

    if not should_use_keyring():
        return False

    key = OIDC_TOKEN_KEY.format(api_host=api_host, org=org, service_slug=service_slug)
    try:
        _set_value(key, token_data)
        return True
    except KeyringError:
        return False


def get_oidc_token(api_host, org, service_slug):
    """Retrieve OIDC token from keyring."""
    if not should_use_keyring():
        return None

    key = OIDC_TOKEN_KEY.format(api_host=api_host, org=org, service_slug=service_slug)
    return _get_value(key)


def delete_oidc_token(api_host, org, service_slug):
    """Delete OIDC token from keyring."""
    if not should_use_keyring():
        return False

    key = OIDC_TOKEN_KEY.format(api_host=api_host, org=org, service_slug=service_slug)
    return _delete_value(key)
