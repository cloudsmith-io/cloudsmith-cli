"""CLI/Commands - `cloudsmith tags`, deprecated for `cloudsmith package tag`."""

import click

from .. import command, decorators, nouns
from ..feature_gate import gate
from .main import main
from .package import add_tags, list_tags, remove_tags, update_tags

#: The release that deprecated `cloudsmith tags`.
SINCE = "1.33.0"


@gate(until=nouns.REMOVAL_GATE)
@main.group(name="tags", cls=command.AliasGroup, aliases=["tag"], hidden=True)
@decorators.common_cli_config_options
@decorators.common_cli_output_options
@decorators.common_api_auth_options
@decorators.initialise_api
@click.pass_context
def tags_(ctx, opts):  # pylint: disable=unused-argument
    """
    Deprecated: use `cloudsmith package tag` instead.
    """


nouns.deprecated_alias(tags_, "list", list_tags, use="package tag list", since=SINCE)
nouns.deprecated_alias(tags_, "ls", list_tags, use="package tag list", since=SINCE)
nouns.deprecated_alias(tags_, "add", add_tags, use="package tag add", since=SINCE)
nouns.deprecated_alias(
    tags_, "remove", remove_tags, use="package tag remove", since=SINCE
)
nouns.deprecated_alias(tags_, "rm", remove_tags, use="package tag remove", since=SINCE)
nouns.deprecated_alias(
    tags_,
    "clear",
    remove_tags,
    use="package tag remove",
    since=SINCE,
    preset={"remove_all": True, "tags": None},
)
nouns.deprecated_alias(
    tags_, "replace", update_tags, use="package tag update", since=SINCE
)
