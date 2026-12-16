# Copyright 2026 Cloudsmith Ltd
"""API - Workspace (v2) endpoints."""

from ..credentials.models import CredentialResult
from ..session import create_strict_ssl_context
from . import v2


def list_domains(
    workspace: str, *, credential: CredentialResult | None, require_strict: bool = False
) -> list[dict]:
    """List the domains that serve a Workspace, most-preferred first.

    The list holds Cloudsmith-owned and custom domains. The endpoint pages
    with a ``Link`` header, so this follows each ``next`` link to the end.
    """
    client = v2.get_client(credential)
    # These hosts may receive credentials. Never follow a redirect (including
    # a downgrade to HTTP) on the first page or any subsequent page.
    session = client.rest_client.session
    session.max_redirects = 0
    # A later Docker invocation may trust this response on a different Python
    # version. Set the flag explicitly before the first connection is pooled.
    if require_strict:
        session.get_adapter("https://").ssl_context_factory = create_strict_ssl_context
    response = v2.request(client, "GET", "workspaces", workspace, "domains")
    domains = v2.response_json(response).get("results", [])

    while next_url := response.response.links.get("next", {}).get("url"):
        response = v2.request_url(client, "GET", next_url)
        domains.extend(v2.response_json(response).get("results", []))

    return domains
