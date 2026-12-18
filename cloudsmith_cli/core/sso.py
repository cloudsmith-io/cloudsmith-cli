"""SAML token refresh against the Cloudsmith API."""

import base64
import binascii
import json
import logging
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import Enum
from typing import Any

import requests

from . import keyring
from .api.exceptions import ApiException, error_detail_and_fields
from .session import find_retry_after_limit_error

logger = logging.getLogger(__name__)
REFRESH_REJECTED_STATUSES = frozenset({400, 401, 403, 422})
TOKEN_EXPIRY_LEEWAY = timedelta(seconds=30)
MISSING_SAML_TOKENS = "The API did not return SAML tokens."


class SsoRenewalStatus(str, Enum):
    """Possible outcomes from renewing a SAML session."""

    RENEWED = "renewed"
    CURRENT = "current"
    MISSING = "missing"
    UNRENEWABLE = "unrenewable"
    REJECTED = "rejected"
    FAILED = "failed"


@dataclass
class SsoRenewalResult:
    """Outcome of renewing the SAML tokens stored for one CLI profile."""

    status: SsoRenewalStatus
    access_token: str | None = None
    error: Exception | None = None


@dataclass(frozen=True)
class SsoTokens:
    """Access and refresh tokens stored for a SAML session."""

    access_token: str | None
    refresh_token: str | None


def get_access_token_expiry(access_token):
    """Return the expiry encoded in a SAML access token, if available."""
    if not access_token:
        return None

    try:
        encoded_payload = access_token.split(".", maxsplit=2)[1]
        padding = "=" * (-len(encoded_payload) % 4)
        payload = json.loads(base64.urlsafe_b64decode(encoded_payload + padding))
        expires_at = payload.get("exp")
        if expires_at is not None:
            return datetime.fromtimestamp(float(expires_at), tz=UTC)
    except (
        binascii.Error,
        IndexError,
        OSError,
        OverflowError,
        TypeError,
        ValueError,
        json.JSONDecodeError,
    ):
        logger.debug("Failed to decode SAML access token expiry", exc_info=True)

    return None


def access_token_is_valid(access_token, now=None):
    """Return whether a SAML access token is present and not provably expired.

    A token without a readable JWT expiry counts as usable. The API stays
    the authority on whether it still works.
    """
    if not access_token:
        return False

    expires_at = get_access_token_expiry(access_token)
    if expires_at is None:
        return True

    return expires_at + TOKEN_EXPIRY_LEEWAY > (now or datetime.now(tz=UTC))


def _load_sso_tokens(api_host, profile):
    access_token = keyring.read_sso_token(keyring.get_access_token, api_host, profile)
    return SsoTokens(
        access_token=access_token,
        refresh_token=(
            keyring.read_sso_token(keyring.get_refresh_token, api_host, profile)
            if access_token
            else None
        ),
    )


def _failed_renewal(api_host, profile, access_token, error):
    keyring.update_refresh_attempted_at(api_host, profile=profile)
    status = (
        SsoRenewalStatus.CURRENT
        if access_token_is_valid(access_token)
        else SsoRenewalStatus.FAILED
    )
    return SsoRenewalResult(status=status, access_token=access_token, error=error)


def _recover_from_rejected_renewal(api_host, profile, previous_tokens, error):
    current_tokens = _load_sso_tokens(api_host, profile)
    if current_tokens != previous_tokens and access_token_is_valid(
        current_tokens.access_token
    ):
        return SsoRenewalResult(
            status=SsoRenewalStatus.CURRENT,
            access_token=current_tokens.access_token,
        )

    deleted = keyring.delete_sso_tokens(api_host, profile=profile, include_legacy=False)
    if not deleted:
        keyring.delete_sso_tokens(api_host)
    return SsoRenewalResult(status=SsoRenewalStatus.REJECTED, error=error)


def _store_renewed_tokens(api_host, profile, access_token, refresh_token):
    from keyring.errors import KeyringError

    try:
        keyring.store_sso_tokens(
            api_host,
            access_token,
            refresh_token,
            profile=profile,
        )
    except KeyringError as exc:
        return SsoRenewalResult(
            status=SsoRenewalStatus.CURRENT,
            access_token=access_token,
            error=exc,
        )
    return SsoRenewalResult(
        status=SsoRenewalStatus.RENEWED,
        access_token=access_token,
    )


def renew_sso_session(api_host, session, profile=None):
    """Renew a keyring SAML session and rotate its refresh token."""
    tokens = _load_sso_tokens(api_host, profile)
    if not tokens.access_token:
        return SsoRenewalResult(status=SsoRenewalStatus.MISSING)

    if not tokens.refresh_token:
        keyring.update_refresh_attempted_at(api_host, profile=profile)
        return SsoRenewalResult(
            status=SsoRenewalStatus.UNRENEWABLE,
            access_token=tokens.access_token,
        )

    try:
        new_access_token, new_refresh_token = refresh_access_token(
            api_host,
            tokens.access_token,
            tokens.refresh_token,
            session=session,
        )
    except (ApiException, requests.RequestException) as exc:
        if isinstance(exc, ApiException) and exc.status in REFRESH_REJECTED_STATUSES:
            return _recover_from_rejected_renewal(api_host, profile, tokens, error=exc)
        return _failed_renewal(api_host, profile, tokens.access_token, error=exc)

    if not new_access_token:
        error = ValueError("Cloudsmith did not return a new SAML access token.")
        return _failed_renewal(api_host, profile, tokens.access_token, error=error)

    return _store_renewed_tokens(api_host, profile, new_access_token, new_refresh_token)


@contextmanager
def retry_after_limit_as_api_error() -> Iterator[None]:
    """Raise a retry stopped by the session's limits as an :class:`ApiException`."""
    try:
        yield
    except requests.exceptions.RetryError as exc:
        limit_error = find_retry_after_limit_error(exc)
        if limit_error is None:
            raise
        raise ApiException(
            limit_error.status, detail=str(limit_error), headers=limit_error.headers
        ) from exc


@contextmanager
def request_errors_as_api_error() -> Iterator[None]:
    """Raise every failed request as an :class:`ApiException`."""
    try:
        with retry_after_limit_as_api_error():
            yield
    except requests.RequestException as exc:
        raise ApiException(0, detail=f"{type(exc).__name__}\n{exc}") from exc


def raise_for_api_error(response):
    """Raise :class:`ApiException` if *response* failed, keeping the API's detail.

    Without the detail the exception renders as bare status text, so a caller
    reporting it tells the user that something failed but never what.
    """
    try:
        response.raise_for_status()
    except requests.RequestException as exc:
        try:
            body = exc.response.json()
        except ValueError:
            body = None

        raise ApiException(
            response.status_code,
            detail=error_detail_and_fields(body)[0],
            headers=exc.response.headers,
            body=exc.response.content,
        )


def response_json_object(
    response: requests.Response, missing_detail: str
) -> dict[str, Any]:
    """Return the JSON object in *response*, or raise :class:`ApiException`."""
    # A proxy or a captive portal can send a 200 response with an HTML page.
    try:
        body = response.json()
    except ValueError:
        body = None

    if not isinstance(body, dict):
        raise ApiException(0, detail=missing_detail)
    return body


def refresh_access_token(
    api_host: str, access_token: str, refresh_token: str, session: requests.Session
) -> tuple[str | None, str | None]:
    data = {"refresh_token": refresh_token}
    url = f"{api_host}/user/refresh-token/"

    headers = {"Authorization": f"Bearer {access_token}"}

    with retry_after_limit_as_api_error():
        response = session.post(
            url,
            data=data,
            headers=headers,
            timeout=30,
        )

    raise_for_api_error(response)

    response_data = response_json_object(response, MISSING_SAML_TOKENS)
    access_token = response_data.get("access_token")
    refresh_token = response_data.get("refresh_token")

    return (access_token, refresh_token)
