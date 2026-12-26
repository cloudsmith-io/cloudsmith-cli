"""CLI/Commands - `cloudsmith quarantine`, deprecated for `cloudsmith package quarantine`."""

import click

from .. import command, decorators, nouns
from ..feature_gate import gate
from .main import main
from .package.quarantine import quarantine_package, unquarantine_package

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
    It will be removed in version 2.0.0.
    """


#: `quarantine add` and `remove` took the page options, which did nothing.
#: The new verbs leave them out; the old paths keep taking them until 2.0.
OLD_OPTIONS = [decorators.common_cli_list_options]

#: They never asked to confirm, so scripts keep working.
OLD_PRESET = {"yes": True}

nouns.deprecated_alias(
    quarantine,
    "add",
    quarantine_package,
    use="package quarantine",
    since=SINCE,
    options=OLD_OPTIONS,
    preset=OLD_PRESET,
    help=quarantine_package.help,
)
nouns.deprecated_alias(
    quarantine,
    "remove",
    unquarantine_package,
    use="package unquarantine",
    since=SINCE,
    options=OLD_OPTIONS,
    preset=OLD_PRESET,
    help=unquarantine_package.help,
    aliases=["rm", "restore"],
)
