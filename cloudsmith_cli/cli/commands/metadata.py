"""CLI/Commands - `cloudsmith metadata`, deprecated for `cloudsmith package metadata`."""

import click

from .. import command, decorators, nouns
from ..feature_gate import gate
from .main import main
from .package import add_metadata, list_metadata, remove_metadata, update_metadata

#: The release that deprecated `cloudsmith metadata`.
SINCE = "1.33.0"


@gate(until=nouns.REMOVAL_GATE)
@main.group(name="metadata", cls=command.AliasGroup, hidden=True)
@decorators.common_cli_config_options
@decorators.common_cli_output_options
@decorators.common_api_auth_options
@decorators.initialise_api
@click.pass_context
def metadata_(ctx, opts):  # pylint: disable=unused-argument
    """
    Deprecated: use `cloudsmith package metadata` instead.
    """


LIST, ADD, UPDATE, REMOVE = (
    "package metadata list",
    "package metadata add",
    "package metadata update",
    "package metadata remove",
)
nouns.deprecated_alias(metadata_, "list", list_metadata, use=LIST, since=SINCE)
nouns.deprecated_alias(metadata_, "ls", list_metadata, use=LIST, since=SINCE)
nouns.deprecated_alias(metadata_, "add", add_metadata, use=ADD, since=SINCE)
nouns.deprecated_alias(metadata_, "update", update_metadata, use=UPDATE, since=SINCE)
nouns.deprecated_alias(metadata_, "remove", remove_metadata, use=REMOVE, since=SINCE)
nouns.deprecated_alias(metadata_, "rm", remove_metadata, use=REMOVE, since=SINCE)
