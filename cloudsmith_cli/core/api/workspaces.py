# Copyright 2026 Cloudsmith Ltd
"""API - Workspace (v2) endpoints."""

from urllib.parse import urldefrag, urlparse

from ..credentials.models import CredentialResult
from ..session import create_strict_ssl_context
from . import v2
from .exceptions import ApiException


def _valid_domain(record) -> bool:
    """Require the fields used for discovery without restricting future enums."""
    if not isinstance(record, dict):
        return False
    for field in ("domain_name", "domain_type", "domain_scope"):
        value = record.get(field)
        if not isinstance(value, str) or not value.strip():
            return False
    return True


def list_domains(
    workspace: str,
    *,
    credential: CredentialResult | None,
    require_strict: bool = False,
    config=None,
) -> list[dict]:
    """List the domains that serve a Workspace, most-preferred first.

    The list holds Cloudsmith-owned and custom domains. The endpoint pages
    with a ``Link`` header, so this follows each ``next`` link to the end.
    """
    client = v2.get_client(credential, config=config)
    # These hosts may receive credentials. Never follow a redirect (including
    # a downgrade to HTTP) on the first page or any subsequent page.
    session = client.rest_client.session
    if config is not None and client.config.host != config.host:
        raise ApiException(status=0, detail="Domain discovery API host changed.")
    if (require_strict or client.config.verify_ssl) and not session.verify:
        raise ApiException(
            status=0, detail="Domain discovery requires certificate verification."
        )
    if require_strict and (
        urlparse(client.config.host).scheme != "https"
        or not getattr(client.config, "ssl_verify_strict", True)
    ):
        raise ApiException(
            status=0, detail="Domain discovery requires strict HTTPS verification."
        )
    session.max_redirects = 0
    # A later Docker invocation may trust this response on a different Python
    # version. Set the flag explicitly before the first connection is pooled.
    if require_strict:
        session.get_adapter("https://").ssl_context_factory = create_strict_ssl_context
    response = v2.request(client, "GET", "workspaces", workspace, "domains")
    domains = []
    visited = set()
    while True:
        visited.add(urldefrag(response.response.url).url)
        try:
            page = v2.response_json(response)
        except ValueError as exc:
            raise ApiException(
                status=0, detail="Invalid JSON in domain listing."
            ) from exc
        results = page.get("results") if isinstance(page, dict) else None
        # Only an explicit empty list can represent an empty page. Losing a
        # page would revoke valid registries when the listing is cached.
        if not isinstance(results, list) or not all(
            _valid_domain(item) for item in results
        ):
            raise ApiException(status=0, detail="Invalid results in domain listing.")
        domains.extend(results)
        next_link = response.response.links.get("next")
        if next_link is None:
            return domains
        # Fragments do not change the page sent over HTTP. Remember the
        # original link as well as the URL normalized by the HTTP client.
        next_url = urldefrag(next_link.get("url") or "").url
        if not next_url or next_url in visited:
            raise ApiException(
                status=0, detail="Invalid or repeated domain pagination link."
            )
        visited.add(next_url)
        response = v2.request_url(client, "GET", next_url)
