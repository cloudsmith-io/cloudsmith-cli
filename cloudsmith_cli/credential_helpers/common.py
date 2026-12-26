# Copyright 2026 Cloudsmith Ltd
"""
Shared utilities for credential helpers.

Provides domain checking used by all credential helpers.
"""

import logging
from pathlib import Path

from .domains import DomainTLS, get_format_domains, get_workspace_domains

logger = logging.getLogger(__name__)

REFUSAL_MESSAGE = (
    "Error: Unable to retrieve credentials. "
    "Provide credentials via the CLOUDSMITH_API_KEY environment variable, "
    "credentials.ini, the netrc file, the system keyring, or an OIDC service. "
    "Verify current authentication with `cloudsmith whoami --verbose`."
)


def path_warning(
    target_dir: Path, helper_format: str, launcher: str, windows: bool
) -> str:
    # if not windows, assume POSIX
    if windows:
        hint = f'$env:Path += ";{target_dir}"'
    else:
        hint = f'export PATH="$PATH:{target_dir}"'
    return (
        f"WARNING: {target_dir} is not on PATH\n"
        f"add it to your PATH so {helper_format} can find {launcher}:\n\n"
        f"    {hint}"
    )


def extract_hostname(url):
    """
    Extract bare hostname from any URL format.

    Handles protocols, sparse+ prefix, ports, paths, and trailing slashes.

    Args:
        url: URL in any format (e.g., "sparse+https://cargo.cloudsmith.io/org/repo/")

    Returns:
        str: Lowercase hostname (e.g., "cargo.cloudsmith.io")
    """
    if not url:
        return ""

    normalized = url.lower().strip()

    # Remove sparse+ prefix (Cargo)
    normalized = normalized.removeprefix("sparse+")

    # Remove protocol
    if "://" in normalized:
        normalized = normalized.split("://", 1)[1]

    # Remove userinfo (user@host)
    if "@" in normalized.split("/")[0]:
        normalized = normalized.split("@", 1)[1]

    # Extract hostname (before first / or :)
    hostname = normalized.split("/")[0].split(":")[0]

    return hostname


def is_standard_cloudsmith_domain(url):
    """
    Check if a URL points to a standard Cloudsmith domain.

    Standard domains are the ``*.cloudsmith.io``/``*.cloudsmith.com`` registries
    (and the bare apex domains). Custom domains configured for an organisation
    are *not* standard domains.

    Args:
        url: URL or hostname to check

    Returns:
        bool: True if this is a standard Cloudsmith domain
    """
    hostname = extract_hostname(url)
    if not hostname:
        return False
    return hostname in ("cloudsmith.io", "cloudsmith.com") or hostname.endswith(
        (".cloudsmith.io", ".cloudsmith.com")
    )


def is_cloudsmith_domain(
    url,
    credential=None,
    api_host=None,
    backend_kind=None,
    org=None,
    configure_api=True,
    *,
    tls: DomainTLS | None = None,
):
    """
    Check if a URL points to a Cloudsmith service.

    Checks standard *.cloudsmith.io domains first (no auth needed).
    If not a standard domain, queries the Cloudsmith API for custom domains.

    Args:
        url: URL or hostname to check
        credential: Resolved CredentialResult for authenticating custom domain lookups
        api_host: Cloudsmith API host URL
        tls: Resolved verification settings for custom domain lookups
        backend_kind: If given, custom domains only match when their backend_kind
            equals it (standard *.cloudsmith.io domains always match regardless).
            When None (default), any enabled+validated custom domain matches.
        org: Workspace slug whose custom domains to match against, as the CLI
            resolved it from --workspace, CLOUDSMITH_WORKSPACE,
            CLOUDSMITH_ORG, workspace in config.ini, or a legacy config alias
        configure_api: Passed to the domain lookup. Pass ``False`` when the
            caller has already configured the SDK.

    Returns:
        bool: True if this is a Cloudsmith domain
    """
    hostname = extract_hostname(url)
    if not hostname:
        return False

    # Standard Cloudsmith domains — no auth needed, always match regardless of backend_kind
    if is_standard_cloudsmith_domain(hostname):
        return True

    # Custom domains require org + auth
    if not org:
        return False

    if not credential or not credential.api_key:
        return False

    if backend_kind is not None:
        hosts = {
            host.lower()
            for host in get_format_domains(
                org,
                backend_kind,
                credential=credential,
                api_host=api_host,
                configure_api=configure_api,
                tls=tls,
            )
        }
    else:
        hosts = {
            d.host.lower()
            for d in get_workspace_domains(
                org,
                credential=credential,
                api_host=api_host,
                configure_api=configure_api,
                tls=tls,
            )
        }
    return hostname in hosts
