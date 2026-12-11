# Copyright 2026 Cloudsmith Ltd
"""Netrc credential provider."""

from __future__ import annotations

from ..models import CredentialContext, CredentialResult
from ..provider import CredentialProvider


class NetrcProvider(CredentialProvider):
    """Resolves the API key from the netrc entry that requests uses for the API host."""

    name = "netrc"

    def resolve(self, context: CredentialContext) -> CredentialResult | None:
        from requests.utils import get_netrc_auth

        netrc_auth = get_netrc_auth(context.api_host)
        api_key = netrc_auth[1] if netrc_auth else None
        if not api_key:
            return None
        return CredentialResult(
            api_key=api_key,
            source_name="netrc",
            source_detail=f"netrc file (ends with ...{api_key[-4:]})",
        )
