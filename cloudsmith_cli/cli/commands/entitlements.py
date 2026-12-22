"""CLI/Commands - `cloudsmith entitlements`.

`list`, `create`, `update`, `delete`, `refresh` and `sync` moved to
`cloudsmith entitlement-token` and stay here as deprecated aliases.
`restrict` still lives here until it moves too.
"""

import click

from ...core.api import entitlements as api
from .. import command, decorators, nouns, utils, validators
from ..exceptions import handle_api_exceptions
from ..utils import maybe_spinner
from .entitlement_token import (
    create,
    create_options,
    create_token,
    delete,
    delete_entitlement_token,
    list_entitlement_tokens,
    list_options,
    list_tokens,
    print_entitlements,
    print_entitlements_with_restrictions,
    replace,
    rotate,
    rotate_options,
    rotate_token,
    update,
    update_options,
    update_token,
    validate_owner_repo_identifier,
)
from .main import main

#: The release that deprecated the commands that moved to `entitlement-token`.
SINCE = "1.33.0"


@main.group(cls=command.AliasGroup, aliases=["ents"])
@decorators.common_cli_config_options
@decorators.common_cli_output_options
@decorators.common_api_auth_options
@decorators.initialise_api
@click.pass_context
def entitlements(ctx, opts):  # pylint: disable=unused-argument
    """
    Manage the entitlements for a repository.

    See the help for subcommands for more information on each.
    """


LIST, CREATE, UPDATE, DELETE, ROTATE, REPLACE = (
    "entitlement-token list",
    "entitlement-token create",
    "entitlement-token update",
    "entitlement-token delete",
    "entitlement-token rotate",
    "entitlement-token replace",
)


def show_tokens_option(f):
    """Add `--show-tokens`, which the `entitlement-token` commands don't have.

    They always mask an existing token, and always show a new one.
    """
    return click.option(
        "--show-tokens",
        default=False,
        is_flag=True,
        help="Show entitlement token string contents in output.",
    )(f)


@decorators.common_cli_config_options
@decorators.common_cli_output_options
@decorators.common_cli_list_options
@decorators.common_api_auth_options
@decorators.initialise_api
@show_tokens_option
@list_options
@click.pass_context
def old_list(ctx, opts, **kwargs):
    """
    List entitlements for a repository.

    - OWNER/REPO: Specify the OWNER namespace (i.e. user or org), and the REPO
      name of the repository. All separated by a slash.

        Example: 'your-org/your-repo'
    """
    list_tokens(ctx, opts, **kwargs)


@decorators.common_cli_config_options
@decorators.common_cli_output_options
@decorators.common_api_auth_options
@decorators.initialise_api
@show_tokens_option
@create_options
@click.pass_context
def old_create(ctx, opts, **kwargs):
    """
    Create a new entitlement in a repository.

    - OWNER/REPO: Specify the OWNER namespace (i.e. user or org), and the REPO
      name of the repository. All separated by a slash.

        Example: 'your-org/your-repo'
    """
    create_token(ctx, opts, **kwargs)


@decorators.common_cli_config_options
@decorators.common_cli_output_options
@decorators.common_api_auth_options
@decorators.initialise_api
@show_tokens_option
@update_options
@click.pass_context
def old_update(ctx, opts, **kwargs):
    """
    Update (set) a entitlement in a repository.

    - OWNER/REPO/IDENTIFIER: Specify the OWNER namespace (i.e. user or org),
      and the REPO name that has an entitlement identified by IDENTIFIER. All
      separated by a slash.

        Example: 'your-org/your-repo/abcdef123456'
    """
    update_token(ctx, opts, **kwargs)


@decorators.common_cli_config_options
@decorators.common_cli_output_options
@decorators.common_api_auth_options
@decorators.initialise_api
@show_tokens_option
@rotate_options
@click.pass_context
def old_refresh(ctx, opts, **kwargs):
    """
    Refresh an entitlement in a repository.

    Note that this changes the token associated with the entitlement.

    - OWNER/REPO/IDENTIFIER: Specify the OWNER namespace (i.e. user or org),
      and the REPO name that has an entitlement identified by IDENTIFIER. All
      separated by a slash.

        Example: 'your-org/your-repo/abcdef123456'
    """
    rotate_token(ctx, opts, **kwargs)


nouns.deprecated_alias(
    entitlements,
    "list",
    list_entitlement_tokens,
    use=LIST,
    since=SINCE,
    aliases=["ls"],
    function=old_list,
)
nouns.deprecated_alias(
    entitlements,
    "create",
    create,
    use=CREATE,
    since=SINCE,
    aliases=["new"],
    function=old_create,
)
nouns.deprecated_alias(
    entitlements,
    "update",
    update,
    use=UPDATE,
    since=SINCE,
    aliases=["set"],
    function=old_update,
)
nouns.deprecated_alias(
    entitlements, "refresh", rotate, use=ROTATE, since=SINCE, function=old_refresh
)


@decorators.common_cli_config_options
@decorators.common_cli_output_options
@decorators.common_api_auth_options
@decorators.initialise_api
@click.argument(
    "owner_repo_identifier",
    metavar="OWNER/REPO/IDENTIFIER",
    callback=validate_owner_repo_identifier,
)
@click.option(
    "-y",
    "--yes",
    default=False,
    is_flag=True,
    help="Assume yes as default answer to questions (this is dangerous!)",
)
@click.pass_context
def old_delete(ctx, opts, owner_repo_identifier, yes):
    """
    Delete an entitlement from a repository.

    - OWNER/REPO/IDENTIFIER: Specify the OWNER namespace (i.e. user or org),
      and the REPO name that has an entitlement identified by IDENTIFIER. All
      separated by a slash.

        Example: 'your-org/your-repo/abcdef123456'
    """
    # Unlike `entitlement-token delete`, -y still confirms this until 2.0.
    _, repo, identifier = owner_repo_identifier
    prompt = (
        f"delete the {click.style(identifier, bold=True)} entitlement from the "
        f"{click.style(repo, bold=True)} repository"
    )
    use_stderr = utils.should_use_stderr(opts)
    if utils.confirm_operation(prompt, assume_yes=yes, err=use_stderr):
        delete_entitlement_token(ctx, opts, owner_repo_identifier)


nouns.deprecated_alias(
    entitlements,
    "delete",
    delete,
    use=DELETE,
    since=SINCE,
    aliases=["rm"],
    function=old_delete,
)


@show_tokens_option
@decorators.common_cli_config_options
@decorators.common_cli_output_options
@decorators.common_api_auth_options
@decorators.initialise_api
@click.argument(
    "owner_repo", metavar="OWNER/REPO", callback=validators.validate_owner_repo
)
@click.argument("source", metavar="SOURCE", default=str)
@click.option(
    "-y",
    "--yes",
    default=False,
    is_flag=True,
    help="Assume yes as default answer to questions (this is dangerous!)",
)
@click.pass_context
def sync(ctx, opts, owner_repo, show_tokens, source, yes):
    """
    Sync entitlements from another repository.

    ***WARNING*** This will DELETE ALL of the existing entitlements in the
    repository and replace them with entitlements from the source repository.

    - OWNER/REPO: Specify the OWNER namespace (i.e. user or org), and the REPO
      name where you want to sync entitlements to. All separated by a slash.

        Example: 'your-org/your-repo'

    - SOURCE: Specify the SOURCE repository to copy the entitlements from.
      This *must* be in the same namespace as the destination repository.

        Example: 'source-repo'
    """
    # Unlike `entitlement-token replace`, -y still confirms this until 2.0, and
    # --show-tokens shows the tokens.
    owner, repo = owner_repo

    sync_args = {
        "source": click.style(source, bold=True),
        "dest": click.style(repo, bold=True),
        "warning": click.style("*** WARNING ***", fg="yellow"),
    }

    # Use stderr for messages if the output is something else (e.g.  # JSON)
    use_stderr = utils.should_use_stderr(opts)

    if not yes:
        click.secho(
            "{warning} This will DELETE ALL of the existing entitlements "
            "in the {dest} repository and replace them with entitlements "
            "from the {source} repository.".format(**sync_args),
            fg="yellow",
            err=use_stderr,
        )
        click.echo()

    prompt = (
        "sync entitlements from the {source} repository to the "
        "{dest} repository".format(**sync_args)
    )
    if not utils.confirm_operation(prompt, assume_yes=yes, err=use_stderr):
        return

    click.secho(
        "Syncing entitlements from the {source} repository to the "
        "{dest} repository".format(**sync_args),
        nl=False,
        err=use_stderr,
    )

    context_msg = "Failed to sync the entitlements!"
    with (
        handle_api_exceptions(ctx, opts=opts, context_msg=context_msg),
        maybe_spinner(opts),
    ):
        entitlements_, page_info = api.sync_entitlements(
            owner=owner, repo=repo, source=source, show_tokens=show_tokens
        )

    click.secho("OK", fg="green", err=use_stderr)

    print_entitlements(opts=opts, data=entitlements_, page_info=page_info)


nouns.deprecated_alias(
    entitlements, "sync", replace, use=REPLACE, since=SINCE, function=sync
)


@entitlements.command()
@decorators.common_cli_config_options
@decorators.common_cli_output_options
@decorators.common_api_auth_options
@decorators.initialise_api
@click.argument(
    "owner_repo_identifier",
    metavar="OWNER/REPO/IDENTIFIER",
    callback=validate_owner_repo_identifier,
)
@click.option(
    "--refresh-token",
    type=str,
    required=False,
    help="The unit of bandwidth used to calculate the restrictions applied to the entitlement token (e.g. "
    "Never reset, Daily, Weekly, Fortnightly, Monthly, Bi-Monthly, Quarterly, Every 6 months, Annual).",
    callback=validators.validate_scheduled_reset_period,
)
@click.option(
    "--limit-num-clients",
    type=int,
    required=False,
    help="The maximum number of unique clients allowed for the token. Please note that since clients are "
    "calculated asynchronously (after the download happens), the limit may not be imposed immediately but "
    "at a later point.",
)
@click.option(
    "--limit-num-downloads",
    type=int,
    required=False,
    help="The maximum number of downloads allowed for the token. Please note that since downloads are calculated "
    "asynchronously (after the download happens), the limit may not be imposed immediately but at a later point.",
)
@click.option(
    "--limit-bandwidth",
    type=int,
    required=False,
    help="The maximum download bandwidth allowed for the token. Values are expressed as integers to express a "
    "number of bandwidth units. Please note that since downloads are calculated asynchronously (after"
    "the download happens), the limit may not be imposed immediately but at a later point",
)
@click.option(
    "--limit-bandwidth-unit",
    type=str,
    required=False,
    help="The unit of bandwidth used to calculate the restrictions applied to the entitlement token (e.g. "
    "Byte, Kilobyte, Megabyte, Gigabyte, Terabyte, Petabyte)",
    callback=validators.validate_bandwidth_unit,
)
@click.option(
    "--limit-package-query",
    type=str,
    required=False,
    help="The package-based search query to apply to restrict downloads to. This uses the same syntax as the "
    "standard search used for repositories (see Searching / Filtering for more details). This will still allow "
    "access to non-package files, such as metadata. For package formats that support dynamic metadata indexes, "
    "the contents of the metadata will also be filtered.",
)
@click.option(
    "--limit-path-query",
    type=str,
    required=False,
    help="The path-based search query to apply to restrict downloads to. This supports boolean logic operators "
    "such as OR/AND/NOT and parentheses for grouping. The path evaluated does not include the domain name, the "
    "namespace, the entitlement code used, the package format, etc. and it always starts with a forward slash.",
)
@click.option(
    "--limit-date-range-from",
    type=str,
    required=False,
    help="A UTC timestamp used to specify the valid 'from' date for this entitlement token.",
    callback=validators.validate_optional_timestamp,
)
@click.option(
    "--limit-date-range-to",
    type=str,
    required=False,
    help="A UTC timestamp used to specify the valid 'to' date for this entitlement token.",
    callback=validators.validate_optional_timestamp,
)
@click.pass_context
def restrict(
    ctx,
    opts,
    owner_repo_identifier,
    refresh_token,
    limit_num_clients,
    limit_num_downloads,
    limit_bandwidth,
    limit_bandwidth_unit,
    limit_package_query,
    limit_path_query,
    limit_date_range_from,
    limit_date_range_to,
):
    """
    Restrict an Entitlement Token using the provided limits.

    ***WARNING*** This will restrict a an existing entitlement token and will
    prevent entitlement token users from downloading packages if a limit has
    been exceeded.

    - OWNER/REPO/IDENTIFIER: Specify the OWNER namespace (i.e. user or org),
      and the REPO name that has an entitlement identified by IDENTIFIER. All
      separated by a slash.

        Example: 'your-org/your-repo/abcdef123456'

    CLI example:

      $ cloudsmith entitlements restrict your-org/your-repo/your-token-identifier

    Full CLI example:

    \b
      $ cloudsmith entitlements restrict cloudsmith/testing-private/9xGSdAxlIqIV \\
        --limit-bandwidth=1 \\
        --limit-bandwidth-unit=gigabyte \\
        --limit-num-clients=10 \\
        --limit-num-downloads=1000 \\
        --limit-package-query="package-darwin-amd64 OR package-windows-amd64 OR package-linux-amd64" \\
        --limit-path-query=tag:latest \\
        --limit-date-range-from=2020-01-01T00:00:00Z \\
        --limit-date-range-to=2077-01-01T00:00:00Z
    """
    owner, repo, identifier = owner_repo_identifier

    # Use stderr for messages if the output is something else (e.g.  # JSON)
    use_stderr = utils.should_use_stderr(opts)

    click.secho(
        f"Updating {click.style(identifier, bold=True)} entitlement for the {click.style(repo, bold=True)} "
        "repository ... ",
        nl=False,
        err=use_stderr,
    )

    data = {}
    if refresh_token:
        data["scheduled_reset_period"] = refresh_token
    if limit_num_clients:
        data["limit_num_clients"] = limit_num_clients
    if limit_num_downloads:
        data["limit_num_downloads"] = limit_num_downloads
    if limit_bandwidth:
        data["limit_bandwidth"] = limit_bandwidth
    if limit_bandwidth_unit:
        data["limit_bandwidth_unit"] = limit_bandwidth_unit
    if limit_package_query:
        data["limit_package_query"] = limit_package_query
    if limit_path_query:
        data["limit_path_query"] = limit_path_query
    if limit_date_range_from:
        data["limit_date_range_from"] = limit_date_range_from
    if limit_date_range_to:
        data["limit_date_range_to"] = limit_date_range_to

    context_msg = "Failed to update the entitlement!"
    with (
        handle_api_exceptions(ctx, opts=opts, context_msg=context_msg),
        maybe_spinner(opts),
    ):
        entitlement = api.restrict_entitlement(
            owner=owner, repo=repo, identifier=identifier, data=data
        )

    click.secho("OK", fg="green", err=use_stderr)

    print_entitlements_with_restrictions(
        opts=opts, data=[entitlement], show_list_info=False
    )
