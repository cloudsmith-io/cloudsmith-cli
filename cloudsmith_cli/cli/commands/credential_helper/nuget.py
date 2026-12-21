# Copyright 2026 Cloudsmith Ltd
"""
NuGet credential provider command.

Implements the NuGet cross-platform authentication plugin protocol for
Cloudsmith feeds.

See:
    https://learn.microsoft.com/en-us/nuget/reference/extensibility/nuget-cross-platform-plugins
"""

import sys

import click

from ....core import keyring
from ....core.credentials.chain import CredentialProviderChain
from ....core.credentials.oidc.cache import invalidate_cached_token
from ....credential_helpers.nuget import execute
from ... import early_access, telemetry
from ...decorators import common_api_auth_options, initialise_api
from ...usage_capture import TrackedCommand


def _utf8(stream, **kwargs):
    """Switch a text stream to UTF-8, which the NuGet plugin protocol requires."""
    try:
        stream.reconfigure(encoding="utf-8", **kwargs)
    except (AttributeError, ValueError, OSError):
        pass
    return stream


def _resolve_credential(opts, non_interactive):
    """Resolve the credential and keep it on *opts*, where telemetry redacts it."""
    if non_interactive:
        keyring.forbid_password_prompts()
    context = opts.credential_context
    if getattr(opts.credential, "source_name", None) == "oidc":
        # NuGet asks again after the feed rejected the token, so the cache is stale.
        invalidate_cached_token(
            context.api_host, context.org, context.oidc_service_slug
        )
    opts.credential = CredentialProviderChain().resolve(context)
    return opts.credential


# Run by package managers on every request: report crashes, not usage.
@early_access.mark()
@click.command(
    cls=TrackedCommand,
    machine_readable=True,
    context_settings={"ignore_unknown_options": True, "allow_interspersed_args": False},
)
@telemetry.send(telemetry.ERRORS)
@click.option(
    "--domain",
    "domains",
    multiple=True,
    help="A feed host to authenticate, as well as the Workspace's NuGet domains.",
)
@click.option(
    "--no-discover",
    is_flag=True,
    help="Do not look up the Workspace's NuGet domains.",
)
@click.argument("nuget_args", nargs=-1, type=click.UNPROCESSED)
@common_api_auth_options
# NuGet gives the handshake a deadline, so a slow credential, such as an OIDC
# exchange, resolves at the first credentials request.
# The SDK's raw HTTP trace includes Authorization and X-Api-Key headers.
# Keep CLI diagnostics on stderr without putting those headers in build logs.
@initialise_api(defer_credentials=True, allow_http_debug=False)
def nuget(opts, domains, no_discover, nuget_args):
    """
    NuGet credential provider for Cloudsmith feeds.

    Run ``cloudsmith credential-helper install nuget`` and put the launcher
    directory on PATH. NuGet (dotnet, MSBuild, Visual Studio) then runs this
    command through ``nuget-plugin-cloudsmith`` and speaks the NuGet plugin
    protocol on stdin/stdout.

    Provides credentials for all Cloudsmith NuGet feeds: ``*.cloudsmith.io``,
    ``*.cloudsmith.com``, and any NuGet custom domains configured for the
    Workspace (requires a Workspace - ``--workspace``, CLOUDSMITH_WORKSPACE,
    or ``workspace`` in ``config.ini``; legacy aliases are also accepted - and
    a valid API key/token).  Any other feed is declined so NuGet falls back to
    its other credential sources.

    \b
    Examples:

    \b
        # Called by NuGet via the launcher
        $ nuget-plugin-cloudsmith -Plugin

    \b
    Environment variables:
        CLOUDSMITH_API_KEY: API key for authentication (optional)
        CLOUDSMITH_WORKSPACE: Workspace slug (CLOUDSMITH_ORG is also accepted)
    """
    protocol_stdout = _utf8(sys.stdout, newline="\n")
    # Keep incidental output from credential providers off the protocol stream.
    sys.stdout = sys.stderr
    exit_code, stderr = execute(
        nuget_args,
        _utf8(sys.stdin, errors="replace"),
        protocol_stdout,
        api_host=opts.api_host,
        workspace=opts.org,
        refresh_credential=lambda non_interactive: _resolve_credential(
            opts, non_interactive
        ),
        domains=domains,
        discover=not no_discover,
    )

    if stderr is not None:
        click.echo(stderr, err=True)
    sys.exit(exit_code)
