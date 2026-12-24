# Copyright 2026 Cloudsmith Ltd
"""CLI/Commands - Entitlement tokens."""

import functools
from operator import itemgetter

import click

from ...core.api import entitlements as api
from ...core.api import metrics as metrics_api
from ...core.pagination import paginate_results
from .. import decorators, nouns, utils, validators
from ..exceptions import handle_api_exceptions
from ..utils import fmt_datetime, maybe_spinner

entitlement_token = nouns.noun(
    "entitlement-token",
    help="Manage the entitlement tokens for a repository.",
)

metric = entitlement_token.noun(
    "metric", help="See the usage metrics for entitlement tokens."
)


def validate_owner_repo_identifier(ctx, param, value):
    """Ensure that owner/repo/identifier is formatted correctly."""
    # pylint: disable=unused-argument
    form = "OWNER/REPO/IDENTIFIER"
    return validators.validate_slashes(param, value, minimum=3, maximum=3, form=form)


#: What `entitlement-token list` and `update` show for an existing token.
TOKEN_MASK = "********"

#: Confirms a command that deletes entitlement tokens.
ALLOW_DELETION = "--allow-entitlement-token-deletion"


def _mask_token(entitlement):
    """Hide an existing token's value, so it can't end up in a log (Principle 9).

    The old paths keep showing it with --show-tokens until they're removed.
    """
    if entitlement.get("token"):
        return {**entitlement, "token": TOKEN_MASK}
    return entitlement


def _warn_shown_once():
    """Say that the token above is only shown now (Principle 9)."""
    click.secho(
        "Copy and store this token now. It will not be shown again.",
        fg="yellow",
        err=True,
    )


def list_options(f):
    """Add the argument that `entitlements list` also has."""

    @click.argument(
        "owner_repo", metavar="OWNER/REPO", callback=validators.validate_owner_repo
    )
    @functools.wraps(f)
    def wrapper(*args, **kwargs):
        return f(*args, **kwargs)

    return wrapper


@entitlement_token.verb("list", paginated=True)
@list_options
@click.pass_context
def list_entitlement_tokens(ctx, opts, **kwargs):
    """
    List entitlements for a repository.

    - OWNER/REPO: Specify the OWNER namespace (i.e. user or org), and the REPO
      name where you want to list entitlements for. All separated by a slash.

        Example: 'your-org/your-repo'

    Full CLI example:

      $ cloudsmith entitlement-token list your-org/your-repo
    """
    list_tokens(ctx, opts, show_tokens=None, **kwargs)


def list_tokens(ctx, opts, *, owner_repo, page, page_size, show_tokens, page_all):
    """List a repository's entitlement tokens, masked unless `show_tokens` is a bool."""
    owner, repo = owner_repo

    # Use stderr for messages if the output is something else (e.g.  # JSON)
    use_stderr = utils.should_use_stderr(opts)

    click.echo(
        f"Getting list of entitlements for the {click.style(repo, bold=True)} "
        "repository ... ",
        nl=False,
        err=use_stderr,
    )

    context_msg = "Failed to get list of entitlements!"
    with (
        handle_api_exceptions(ctx, opts=opts, context_msg=context_msg),
        maybe_spinner(opts),
    ):
        entitlements_, page_info = paginate_results(
            api.list_entitlements,
            page_all=page_all,
            page=page,
            page_size=page_size,
            owner=owner,
            repo=repo,
            # Don't even ask the API for the values the new command hides.
            show_tokens=bool(show_tokens),
        )
    if show_tokens is None:
        entitlements_ = [_mask_token(e) for e in entitlements_]

    click.secho("OK", fg="green", err=use_stderr)

    print_entitlements(
        opts=opts, data=entitlements_, page_info=page_info, page_all=page_all
    )


def print_entitlements(opts, data, page_info=None, show_list_info=True, page_all=False):
    """Print entitlements as a table or output in another format."""
    if utils.maybe_print_as_json(opts, data, page_info):
        return

    headers = ["Name", "Token", "Created / Updated", "Identifier"]

    rows = []
    for entitlement in sorted(data, key=itemgetter("name")):
        ent_updated_at = fmt_datetime(entitlement["updated_at"])
        ent_created_at = fmt_datetime(entitlement["created_at"])

        rows.append(
            [
                click.style(
                    "{name} ({type})".format(
                        name=click.style(entitlement["name"], fg="cyan"),
                        type="user" if entitlement["user"] else "token",
                    )
                ),
                click.style(entitlement["token"], fg="yellow"),
                click.style(ent_updated_at or ent_created_at, fg="blue"),
                click.style(entitlement["slug_perm"], fg="green"),
            ]
        )

    if data:
        click.echo()
        utils.pretty_print_table(headers, rows)

    if not show_list_info:
        return

    click.echo()

    num_results = len(data)
    list_suffix = "entitlement%s" % ("s" if num_results != 1 else "")
    utils.pretty_print_list_info(
        num_results=num_results,
        page_info=None if page_all else page_info,
        suffix=f"{list_suffix} retrieved" if page_all else f"{list_suffix} visible",
        page_all=page_all,
    )


def print_entitlements_with_restrictions(
    opts, data, page_info=None, show_list_info=True, page_all=False
):
    # pylint: disable=too-many-locals
    """Print entitlements (with restrictions) as a table or output in another format."""
    if utils.maybe_print_as_json(opts, data, page_info):
        return

    headers = [
        "Identifier",
        "Name",
        "Created / Updated",
        "Active",
        "Limited",
        "Valid From",
        "Valid To",
        "Reset",
        "Clients",
        "Downloads",
        "Bandwidth",
        "Package Query",
        "Path Query",
    ]

    rows = []
    for entitlement in sorted(data, key=itemgetter("name")):
        name = entitlement.get("name", "")
        user = entitlement.get("user", "")
        updated_at = fmt_datetime(entitlement.get("updated_at", ""))
        created_at = fmt_datetime(entitlement.get("created_at", ""))
        is_active = entitlement.get("is_active", "")
        is_limited = entitlement.get("is_limited", "")

        scheduled_reset_period = entitlement.get("scheduled_reset_period", "")
        limit_bandwidth = entitlement.get("limit_bandwidth", "")
        limit_bandwidth_unit = entitlement.get("limit_bandwidth_unit", "")
        limit_num_clients = entitlement.get("limit_num_clients", "")
        limit_num_downloads = entitlement.get("limit_num_downloads", "")
        limit_date_range_from = fmt_datetime(
            entitlement.get("limit_date_range_from", "")
        )
        limit_date_range_to = fmt_datetime(entitlement.get("limit_date_range_to", ""))
        limit_package_query = entitlement.get("limit_package_query", "")
        limit_path_query = entitlement.get("limit_path_query", "")

        restricted_bandwidth = "-"
        if limit_bandwidth and limit_bandwidth_unit:
            restricted_bandwidth = f"{limit_bandwidth} {limit_bandwidth_unit}"

        # format fields for rendering
        scheduled_reset_period = (
            str(scheduled_reset_period) if scheduled_reset_period else "-"
        )
        limit_bandwidth = str(limit_bandwidth) if limit_bandwidth else "-"
        limit_bandwidth_unit = (
            str(limit_bandwidth_unit) if limit_bandwidth_unit else "-"
        )
        limit_package_query = str(limit_package_query) if limit_package_query else "-"
        limit_path_query = str(limit_path_query) if limit_path_query else "-"
        limit_num_clients = str(limit_num_clients) if limit_num_clients else "-"
        limit_num_downloads = str(limit_num_downloads) if limit_num_downloads else "-"
        limit_date_range_from = limit_date_range_from if limit_date_range_from else "-"
        limit_date_range_to = limit_date_range_to if limit_date_range_to else "-"

        if limit_package_query:
            if len(limit_package_query) > 20:
                limit_package_query = limit_package_query[0:20] + "..."
        else:
            limit_package_query = "-"

        if limit_path_query:
            if len(limit_path_query) > 20:
                limit_path_query = limit_path_query[0:20] + " ..."
        else:
            limit_path_query = "-"

        rows.append(
            [
                click.style(entitlement["slug_perm"], fg="green"),
                click.style(
                    "{name} ({type})".format(
                        name=click.style(name, fg="cyan"),
                        type="user" if user else "token",
                    )
                ),
                click.style(updated_at or created_at, fg="white"),
                click.style("yes" if is_active else "no", fg="yellow"),
                click.style("yes" if is_limited else "no", fg="yellow"),
                click.style(limit_date_range_from, fg="yellow"),
                click.style(limit_date_range_to, fg="yellow"),
                click.style(scheduled_reset_period, fg="yellow"),
                click.style(limit_num_clients, fg="magenta"),
                click.style(limit_num_downloads, fg="magenta"),
                click.style(restricted_bandwidth, fg="magenta"),
                click.style(limit_package_query, fg="magenta"),
                click.style(limit_path_query, fg="magenta"),
            ]
        )

    if data:
        click.echo()
        utils.pretty_print_table(headers, rows)

    if not show_list_info:
        return

    click.echo()

    num_results = len(data)
    list_suffix = "entitlement%s" % ("s" if num_results != 1 else "")
    utils.pretty_print_list_info(
        num_results=num_results,
        page_info=None if page_all else page_info,
        suffix=f"{list_suffix} retrieved" if page_all else f"{list_suffix} visible",
        page_all=page_all,
    )


def create_options(f):
    """Add the arguments and options that `entitlements create` also has."""

    @click.argument(
        "owner_repo", metavar="OWNER/REPO", callback=validators.validate_owner_repo
    )
    @click.option(
        "--name",
        type=str,
        required=True,
        help=(
            "A name that identifies the token. This must be unique, as it both identifies "
            "the user/client of the token, and is also usable as a username for "
            "authentication in some contexts. * Note: May not apply to older repositories."
        ),
    )
    @click.option(
        "--token",
        type=str,
        required=False,
        help="The entitlement token value. Must be exactly 16 characters in "
        "length and only contain alphanumerics. If not specified then "
        "an entitlement token will be automatically generated.",
    )
    @functools.wraps(f)
    def wrapper(*args, **kwargs):
        return f(*args, **kwargs)

    return wrapper


@entitlement_token.verb("create")
@create_options
@click.pass_context
def create(ctx, opts, **kwargs):
    """
    Create a new entitlement in a repository.

    This is the only time that the CLI shows the token, so store it now.

    - OWNER/REPO: Specify the OWNER namespace (i.e. user or org), and the REPO
      name where you want to create an entitlement. All separated by a slash.

        Example: 'your-org/your-repo'

    Full CLI example:

      $ cloudsmith entitlement-token create your-org/your-repo --name 'Foobar'
    """
    create_token(ctx, opts, show_tokens=True, **kwargs)
    _warn_shown_once()


def create_token(ctx, opts, *, owner_repo, show_tokens, name, token):
    """Create an entitlement token."""
    owner, repo = owner_repo

    # Use stderr for messages if the output is something else (e.g.  # JSON)
    use_stderr = utils.should_use_stderr(opts)

    click.secho(
        f"Creating {click.style(name, bold=True)} entitlement for the {click.style(repo, bold=True)} "
        "repository ... ",
        nl=False,
        err=use_stderr,
    )

    context_msg = "Failed to create the entitlement!"
    with (
        handle_api_exceptions(ctx, opts=opts, context_msg=context_msg),
        maybe_spinner(opts),
    ):
        entitlement = api.create_entitlement(
            owner=owner, repo=repo, name=name, token=token, show_tokens=show_tokens
        )

    click.secho("OK", fg="green", err=use_stderr)

    print_entitlements(opts=opts, data=[entitlement], show_list_info=False)


@entitlement_token.verb("delete")
@click.argument(
    "owner_repo_identifier",
    metavar="OWNER/REPO/IDENTIFIER",
    callback=validate_owner_repo_identifier,
)
@decorators.severe_confirmation_options(
    ALLOW_DELETION, help="Delete the token without asking to confirm."
)
@click.pass_context
def delete(ctx, opts, owner_repo_identifier, allowed, yes):
    """
    Delete an entitlement from a repository.

    This can't be undone, so it asks you to type 'delete' to confirm. In a
    script, pass --allow-entitlement-token-deletion.

    - OWNER/REPO/IDENTIFIER: Specify the OWNER namespace (i.e. user or org),
      and the REPO name that has an entitlement identified by IDENTIFIER. All
      separated by a slash.

        Example: 'your-org/your-repo/abcdef123456'

    Full CLI example:

      $ cloudsmith entitlement-token delete your-org/your-repo/abcdef123456
    """
    _, repo, identifier = owner_repo_identifier
    warning = (
        f"This deletes the {identifier} entitlement from the {repo} repository. "
        "Anyone who uses it loses access."
    )
    utils.confirm_severe_operation(
        lambda: (warning, "delete"),
        allow_flag=ALLOW_DELETION,
        allowed=allowed,
        assume_yes=yes,
        err=utils.should_use_stderr(opts),
    )
    delete_entitlement_token(ctx, opts, owner_repo_identifier)


def delete_entitlement_token(ctx, opts, owner_repo_identifier):
    """Delete an entitlement token, without asking to confirm."""
    owner, repo, identifier = owner_repo_identifier
    use_stderr = utils.should_use_stderr(opts)

    click.secho(
        f"Deleting {click.style(identifier, bold=True)} entitlement from the "
        f"{click.style(repo, bold=True)} repository ... ",
        nl=False,
        err=use_stderr,
    )

    context_msg = "Failed to delete the entitlement!"
    with (
        handle_api_exceptions(ctx, opts=opts, context_msg=context_msg),
        maybe_spinner(opts),
    ):
        api.delete_entitlement(owner=owner, repo=repo, identifier=identifier)

    click.secho("OK", fg="green", err=use_stderr)
    utils.maybe_print_status_json(opts, {"status": "OK"})


def update_options(f):
    """Add the arguments and options that `entitlements update` also has."""

    @click.argument(
        "owner_repo_identifier",
        metavar="OWNER/REPO/IDENTIFIER",
        callback=validate_owner_repo_identifier,
    )
    @click.option(
        "--name",
        type=str,
        required=False,
        help=(
            "A name that identifies the token. This must be unique, as it both identifies "
            "the user/client of the token, and is also usable as a username for "
            "authentication in some contexts. * Note: May not apply to older repositories."
        ),
    )
    @click.option(
        "--token",
        type=str,
        required=False,
        help="The entitlement token value. Must be exactly 16 characters in "
        "length and only contain alphanumerics.",
    )
    @functools.wraps(f)
    def wrapper(*args, **kwargs):
        return f(*args, **kwargs)

    return wrapper


def limit_options(validate_date):
    """Add the `--limit-*` options that `entitlements restrict` also has.

    `validate_date` is the callback of the date options.
    """

    def decorator(f):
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
            callback=validate_date,
        )
        @click.option(
            "--limit-date-range-to",
            type=str,
            required=False,
            help="A UTC timestamp used to specify the valid 'to' date for this entitlement token.",
            callback=validate_date,
        )
        @functools.wraps(f)
        def wrapper(*args, **kwargs):
            return f(*args, **kwargs)

        return wrapper

    return decorator


@entitlement_token.verb("update")
@update_options
@limit_options(validators.validate_timestamp)
@click.option(
    "--limit-reset-period",
    "scheduled_reset_period",
    type=str,
    required=False,
    help="How often the counted clients, downloads and bandwidth reset to zero "
    "(Never reset, Daily, Weekly, Fortnightly, Monthly, Bi-Monthly, Quarterly, "
    "Every 6 months, Annual). The limits themselves don't change.",
    callback=validators.validate_scheduled_reset_period,
)
@click.pass_context
def update(ctx, opts, **kwargs):
    """
    Update an entitlement in a repository, or limit its use.

    A token that goes over one of its limits can't download packages. Only the
    options that you give change. To remove a limit on the number of clients or
    downloads, or on bandwidth, set it to 0.

    - OWNER/REPO/IDENTIFIER: Specify the OWNER namespace (i.e. user or org),
      and the REPO name that has an entitlement identified by IDENTIFIER. All
      separated by a slash.

        Example: 'your-org/your-repo/abcdef123456'

    Full CLI examples:

      $ cloudsmith entitlement-token update your-org/your-repo/abcdef123456 --name 'Newly'

    \b
      $ cloudsmith entitlement-token update your-org/your-repo/abcdef123456 \\
        --limit-num-downloads 1000 \\
        --limit-reset-period monthly \\
        --limit-date-range-to 2027-12-31T23:59:59Z
    """
    update_token(ctx, opts, show_tokens=None, **kwargs)


def update_token(
    ctx, opts, *, owner_repo_identifier, show_tokens, name, token, **limits
):
    """Update an entitlement token, masked unless `show_tokens` is a bool."""
    # `is not None`, not falsiness: 0 removes a limit.
    limits = {name_: value for name_, value in limits.items() if value is not None}
    owner, repo, identifier = owner_repo_identifier

    # Use stderr for messages if the output is something else (e.g.  # JSON)
    use_stderr = utils.should_use_stderr(opts)

    click.secho(
        f"Updating {click.style(identifier, bold=True)} entitlement for the {click.style(repo, bold=True)} "
        "repository ... ",
        nl=False,
        err=use_stderr,
    )

    context_msg = "Failed to update the entitlement!"
    with (
        handle_api_exceptions(ctx, opts=opts, context_msg=context_msg),
        maybe_spinner(opts),
    ):
        entitlement = api.update_entitlement(
            owner=owner,
            repo=repo,
            identifier=identifier,
            name=name,
            token=token,
            show_tokens=bool(show_tokens),
            limits=limits,
        )
    if show_tokens is None:
        entitlement = _mask_token(entitlement)

    click.secho("OK", fg="green", err=use_stderr)

    show = print_entitlements_with_restrictions if limits else print_entitlements
    show(opts=opts, data=[entitlement], show_list_info=False)


def rotate_options(f):
    """Add the arguments and options that `entitlements refresh` also has."""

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
    @functools.wraps(f)
    def wrapper(*args, **kwargs):
        return f(*args, **kwargs)

    return wrapper


@entitlement_token.verb("rotate")
@rotate_options
@click.pass_context
def rotate(ctx, opts, **kwargs):
    """
    Refresh an entitlement in a repository.

    Note that this changes the token associated with the entitlement. This is
    the only time that the CLI shows the new token, so store it now.

    - OWNER/REPO/IDENTIFIER: Specify the OWNER namespace (i.e. user or org),
      and the REPO name that has an entitlement identified by IDENTIFIER. All
      separated by a slash.

        Example: 'your-org/your-repo/abcdef123456'

    Full CLI example:

      $ cloudsmith entitlement-token rotate your-org/your-repo/abcdef123456
    """
    if rotate_token(ctx, opts, show_tokens=True, **kwargs):
        _warn_shown_once()


def rotate_token(ctx, opts, *, owner_repo_identifier, show_tokens, yes):
    """Rotate an entitlement token. Return True if it was rotated."""
    owner, repo, identifier = owner_repo_identifier

    refresh_args = {
        "identifier": click.style(identifier, bold=True),
        "repository": click.style(repo, bold=True),
    }

    # Use stderr for messages if the output is something else (e.g.  # JSON)
    use_stderr = utils.should_use_stderr(opts)

    prompt = (
        "refresh the {identifier} entitlement for the {repository} repository".format(
            **refresh_args
        )
    )
    if not utils.confirm_operation(prompt, assume_yes=yes, err=use_stderr):
        return False

    click.secho(
        "Refreshing {identifier} entitlement for the {repository} "
        "repository ... ".format(**refresh_args),
        nl=False,
        err=use_stderr,
    )

    context_msg = "Failed to refresh the entitlement!"
    with (
        handle_api_exceptions(ctx, opts=opts, context_msg=context_msg),
        maybe_spinner(opts),
    ):
        entitlement = api.refresh_entitlement(
            owner=owner, repo=repo, identifier=identifier, show_tokens=show_tokens
        )

    click.secho("OK", fg="green", err=use_stderr)

    print_entitlements(opts=opts, data=[entitlement], show_list_info=False)
    return True


def _source_repository(owner, repo, source):
    """Return the name of the repository that `replace --from` gives."""
    source_owner, _, name = source.rpartition("/")
    if not name or "/" in source_owner or source.startswith("/"):
        problem = "Give it as REPO or OWNER/REPO."
    elif source_owner and source_owner != owner:
        problem = f"It must be in the same namespace as the target, '{owner}'."
    elif name == repo:
        problem = "It must be a different repository from the target."
    else:
        return name
    raise click.BadParameter(problem, param_hint="'--from'")


@entitlement_token.verb("replace")
@click.argument(
    "owner_repo", metavar="OWNER/REPO", callback=validators.validate_owner_repo
)
@click.option(
    "--from",
    "source",
    metavar="REPO",
    required=True,
    help="The repository to copy the tokens from, in the same namespace.",
)
@decorators.severe_confirmation_options(
    ALLOW_DELETION,
    help="Delete the repository's existing tokens without asking to confirm.",
)
@click.pass_context
def replace(ctx, opts, owner_repo, source, allowed, yes):
    """
    Replace a repository's entitlements with those of another repository.

    This deletes ALL of the existing entitlements in OWNER/REPO, and can't be
    undone, so it asks you to type OWNER/REPO to confirm. In a script, pass
    --allow-entitlement-token-deletion.

    - OWNER/REPO: Specify the OWNER namespace (i.e. user or org), and the REPO
      name whose entitlements to replace. All separated by a slash.

        Example: 'your-org/your-repo'

    Full CLI example:

      $ cloudsmith entitlement-token replace your-org/your-repo --from source-repo
    """
    owner, repo = owner_repo
    source = _source_repository(owner, repo, source)
    use_stderr = utils.should_use_stderr(opts)

    warning = (
        f"This deletes ALL of the entitlements in {owner}/{repo} and replaces them "
        f"with those of {owner}/{source}. Anyone who uses one that {source} doesn't "
        "have loses access."
    )
    utils.confirm_severe_operation(
        lambda: (warning, f"{owner}/{repo}"),
        allow_flag=ALLOW_DELETION,
        allowed=allowed,
        assume_yes=yes,
        err=use_stderr,
    )

    click.secho(
        f"Replacing the entitlements in the {click.style(repo, bold=True)} "
        f"repository with those of {click.style(source, bold=True)} ... ",
        nl=False,
        err=use_stderr,
    )

    context_msg = "Failed to replace the entitlements!"
    with (
        handle_api_exceptions(ctx, opts=opts, context_msg=context_msg),
        maybe_spinner(opts),
    ):
        entitlements_, page_info = api.sync_entitlements(
            owner=owner, repo=repo, source=source, show_tokens=False
        )

    click.secho("OK", fg="green", err=use_stderr)

    print_entitlements(
        opts=opts, data=[_mask_token(e) for e in entitlements_], page_info=page_info
    )


def _print_activity_table(opts, data):
    """Print token activity as a table."""
    utils.pretty_print_table(
        headers=["Active", "Inactive", "Total"],
        rows=[
            [
                click.style(str(getattr(data, k, 0)), fg="green")
                for k in ("active", "inactive", "total")
            ]
        ],
        title="Activity Summary (Active = Has Downloads)",
    )

    click.echo()


def _print_metrics_table(opts, data):
    """Print metrics as a table."""
    category_keys = {"Bandwidth": "bandwidth", "Downloads": "downloads"}

    metrics_keys = {
        "Average": "average",
        "Lowest": "lowest",
        "Highest": "highest",
        "Total": "total",
    }

    headers = ["Metric"]
    headers.extend(metrics_keys.keys())
    rows = []

    for category_header, category_key in category_keys.items():
        category_data = getattr(data, category_key)
        cols = [category_header]
        for metric_key in metrics_keys.values():
            metric_data = getattr(category_data, metric_key, {})
            if hasattr(metric_data, "display"):
                value = metric_data.display
            else:
                value = metric_data.value
            value = str(value or 0)
            cols.append(click.style(value, fg="green"))
        rows.append(cols)

    utils.pretty_print_table(headers=headers, rows=rows, title="Entitlement Metrics")

    click.echo()


@metric.verb("list")
@click.argument(
    "owner_repo",
    metavar="OWNER or OWNER/REPO",
    callback=validators.validate_required_owner_optional_repo,
    default="",
    required=True,
)
@click.option(
    "--tokens",
    type=str,
    required=False,
    help=(
        "A comma separated list of entitlement token identifiers (i.e. slug_perm) or "
        "token secrets. If a list is not specified then all entitlement tokens will "
        "be included for a given namespace or repository."
    ),
)
@click.option(
    "--start",
    type=str,
    required=False,
    help=(
        "Include metrics from and including this UTC date or UTC datetime. "
        "For example '2020-12-31' or '2021-12-13T00:00:00Z'."
    ),
)
@click.option(
    "--finish",
    type=str,
    required=False,
    help=(
        "Include metrics upto and including this UTC date or UTC datetime. "
        "For example '2020-12-31' or '2021-12-13T00:00:00Z'."
    ),
)
@click.pass_context
def list_metrics(ctx, opts, owner_repo, tokens, start, finish):
    """
    Retrieve token usage metrics.

    OWNER/REPO: Specify the OWNER namespace (i.e user or org) and repository to retrieve the
    metrics for that namespace/repository combination.

    If REPO isn't specified, all repositories will be included from the
    OWNER namespace.
    """

    use_stderr = utils.should_use_stderr(opts)

    click.echo("Getting usage metrics ... ", nl=False, err=use_stderr)

    owner = None
    repo = None

    if isinstance(owner_repo, list) and len(owner_repo) == 2:
        owner, repo = owner_repo
    elif len(owner_repo) == 1:
        owner = owner_repo[0]
        repo = None

    data = None
    context_msg = "Failed to get list of metrics!"
    data = {}
    with (
        handle_api_exceptions(ctx, opts=opts, context_msg=context_msg),
        maybe_spinner(opts),
    ):
        if owner and repo:
            data = metrics_api.get_repository_entitlements_metrics(
                owner=owner, repo=repo, tokens=tokens, start=start, finish=finish
            )
        elif owner:
            data = metrics_api.get_namespace_entitlements_metrics(
                owner=owner, repo=repo, tokens=tokens, start=start, finish=finish
            )

    click.secho("OK", fg="green", err=use_stderr)

    if utils.maybe_print_as_json(opts, data):
        return

    click.echo()

    _print_activity_table(opts, data)
    _print_metrics_table(opts, data)
