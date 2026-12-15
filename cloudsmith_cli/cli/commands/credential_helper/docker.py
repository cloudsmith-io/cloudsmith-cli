# Copyright 2026 Cloudsmith Ltd
"""
Docker credential helper command.

Implements the Docker credential helper protocol for Cloudsmith registries.

See: https://github.com/docker/docker-credential-helpers
"""

import sys

import click

from ....credential_helpers.docker import execute
from ... import telemetry
from ...decorators import common_api_auth_options, resolve_credentials
from ...usage_capture import TrackedCommand


# Run by package managers on every request: report crashes, not usage.
@click.command(cls=TrackedCommand)
@telemetry.send(telemetry.ERRORS)
@click.argument("operation", required=False, default="get")
@common_api_auth_options
@resolve_credentials
def docker(opts, operation):
    """
    Docker credential helper for Cloudsmith registries.

    Reads a Docker registry server URL from stdin and returns credentials in
    JSON format.  Implements the full Docker credential helper protocol
    (get/store/erase/list).

    Provides credentials for all Cloudsmith Docker registries: ``*.cloudsmith.io``,
    ``*.cloudsmith.com``, and any custom domains configured for the Workspace
    (requires a Workspace - ``--workspace``, CLOUDSMITH_WORKSPACE, or
    ``workspace`` in ``config.ini``; deprecated aliases still work - and a
    valid API key/token).

    \b
    Input (stdin):
        Server URL as plain text (e.g. "docker.cloudsmith.io")

    \b
    Output (stdout):
        JSON: {"Username": "token", "Secret": "<cloudsmith-token>"}

    \b
    Exit codes:
        0: Success
        1: Error (no credentials available, not a Cloudsmith registry, etc.)

    \b
    Examples:

    \b
        # Manual testing
        $ echo "docker.cloudsmith.io" | cloudsmith credential-helper docker
    \b
        # Called by Docker via launcher
        $ echo "docker.cloudsmith.io" | docker-credential-cloudsmith get

    \b
    Environment variables:
        CLOUDSMITH_API_KEY: API key for authentication (optional)
        CLOUDSMITH_WORKSPACE: Workspace slug (the deprecated CLOUDSMITH_ORG still works)
    """
    exit_code, stdout, stderr = execute(
        operation,
        sys.stdin,
        credential=opts.credential,
        api_host=opts.api_host,
        org=opts.org,
        tls={
            "ssl_verify": opts.ssl_verify,
            "ssl_verify_strict": opts.ssl_verify_strict,
        },
    )

    if stdout is not None:
        click.echo(stdout)
    if stderr is not None:
        click.echo(stderr, err=True)
    sys.exit(exit_code)
