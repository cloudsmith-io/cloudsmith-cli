"""CLI/Commands - `cloudsmith tags`, deprecated for `cloudsmith package tag`."""

import click

from .. import command, decorators, nouns
from ..feature_gate import gate
from .main import main
from .package.tag import add_tags, list_tags, remove_tags, update_tags

#: The release that deprecated `cloudsmith tags`.
SINCE = "1.33.0"

#: `tags remove`, `clear` and `replace` never asked to confirm, so scripts
#: keep working.
NEVER_ASKED = {"yes": True}
ASKS = "It asks you to confirm, unless you pass -y/--yes.\n\n"
OLD_REMOVE_HELP = remove_tags.help.replace(ASKS, "")
OLD_REPLACE_HELP = update_tags.help.replace(ASKS, "")


@gate(until=nouns.REMOVAL_GATE)
@main.group(name="tags", cls=command.AliasGroup, aliases=["tag"], hidden=True)
@decorators.common_cli_config_options
@decorators.common_cli_output_options
@decorators.common_api_auth_options
@decorators.initialise_api
@click.pass_context
def tags_(ctx, opts):  # pylint: disable=unused-argument
    """
    Deprecated: use `cloudsmith package tag` instead. It will be removed in
    version 2.0.0.
    """


nouns.deprecated_alias(
    tags_, "list", list_tags, use="package tag list", since=SINCE, aliases=["ls"]
)
nouns.deprecated_alias(tags_, "add", add_tags, use="package tag add", since=SINCE)
nouns.deprecated_alias(
    tags_,
    "remove",
    remove_tags,
    use="package tag remove",
    since=SINCE,
    aliases=["rm"],
    preset=NEVER_ASKED,
    help=OLD_REMOVE_HELP,
)
nouns.deprecated_alias(
    tags_,
    "clear",
    remove_tags,
    use="package tag remove",
    since=SINCE,
    preset={"remove_all": True, "tags": None, **NEVER_ASKED},
    help="""
    Clear all existing (non-immutable) tags from a package in a repository.

    This requires appropriate (write) permissions for the package.

    - OWNER/REPO/PACKAGE: Specify the OWNER namespace (i.e. user or org), the
    REPO name where the package is stored, and the PACKAGE identifier of the
    package itself. All separated by a slash.

      Example: 'your-org/awesome-repo/better-pkg'.

    Full CLI example:

      $ cloudsmith tags clear your-org/awesome-repo/better-pkg
    """,
)
nouns.deprecated_alias(
    tags_,
    "replace",
    update_tags,
    use="package tag update",
    since=SINCE,
    preset=NEVER_ASKED,
    help=OLD_REPLACE_HELP,
)
