"""CLI/Commands - `cloudsmith quarantine`, deprecated for `cloudsmith package quarantine`."""

import click

from .. import command, decorators, nouns
from ..feature_gate import gate
from .main import main
from .package import quarantine_package, unquarantine_package

#: The release that deprecated `cloudsmith quarantine`.
SINCE = "1.33.0"


@gate(until=nouns.REMOVAL_GATE)
@main.group(cls=command.AliasGroup, aliases=["block"], hidden=True)
@decorators.common_cli_config_options
@decorators.common_cli_output_options
@decorators.common_api_auth_options
@decorators.initialise_api
@click.pass_context
def quarantine(ctx, opts):  # pylint: disable=unused-argument
    """
    Deprecated: use `cloudsmith package quarantine` / `unquarantine` instead.
    """


nouns.deprecated_alias(
    quarantine, "add", quarantine_package, use="package quarantine", since=SINCE
)
nouns.deprecated_alias(
    quarantine, "remove", unquarantine_package, use="package unquarantine", since=SINCE
)
nouns.deprecated_alias(
    quarantine, "rm", unquarantine_package, use="package unquarantine", since=SINCE
)
nouns.deprecated_alias(
    quarantine, "restore", unquarantine_package, use="package unquarantine", since=SINCE
)
