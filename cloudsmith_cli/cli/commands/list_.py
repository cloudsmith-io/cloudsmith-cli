"""CLI/Commands - List objects."""

import click

from .. import command, decorators, nouns, validators
from .distribution import list_distributions
from .entitlement_token import list_entitlement_tokens
from .entitlements import old_list as old_list_entitlements
from .main import main
from .package.dependency import list_dependencies
from .package.list_ import list_packages
from .repos import get as get_repos


@main.group(cls=command.AliasGroup, name="list", aliases=["ls"])
@decorators.common_cli_config_options
@decorators.common_cli_output_options
@decorators.common_api_auth_options
@decorators.initialise_api
@click.pass_context
def list_(ctx, opts):  # pylint: disable=unused-argument
    """
    List repos.

    See the help for subcommands for more information on each.
    """


@list_.command()
@decorators.common_cli_config_options
@decorators.common_cli_output_options
@decorators.common_cli_list_options
@decorators.common_api_auth_options
@decorators.initialise_api
@click.argument(
    "owner_repo",
    metavar="OWNER/REPO",
    callback=validators.validate_optional_owner_repo,
    default="",
    required=False,
)
@click.pass_context
def repos(ctx, opts, owner_repo, page, page_size, page_all):
    """
    List repositories for a namespace (owner).

    OWNER/REPO: Specify the OWNER namespace (i.e user or org) to list the
    repositories for that namespace.

    If REPO isn't specified, all repositories will be retrieved from the
    OWNER namespace.

    If OWNER isn't specified it'll default to the currently authenticated user
    (if any). If you're unauthenticated, no results will be returned.
    """
    ctx.forward(get_repos)


nouns.deprecated_alias(
    list_,
    "distros",
    list_distributions,
    use="distribution list",
    since="1.33.0",
)
nouns.deprecated_alias(
    list_,
    "packages",
    list_packages,
    use="package list",
    since="1.33.0",
    aliases=["pkgs"],
)
nouns.deprecated_alias(
    list_,
    "entitlements",
    list_entitlement_tokens,
    use="entitlement-token list",
    since="1.33.0",
    aliases=["ents"],
    function=old_list_entitlements,
)
nouns.deprecated_alias(
    list_,
    "dependencies",
    list_dependencies,
    use="package dependency list",
    since="1.33.0",
    aliases=["deps"],
)
