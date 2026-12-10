"""CLI/Commands - Packages."""

import json
from operator import itemgetter

import click

from ...core.api.metadata import (
    create_metadata as api_create_metadata,
)
from ...core.api.metadata import (
    delete_metadata as api_delete_metadata,
)
from ...core.api.metadata import (
    get_metadata as api_get_metadata,
)
from ...core.api.metadata import (
    list_metadata as api_list_metadata,
)
from ...core.api.metadata import (
    update_metadata as api_update_metadata,
)
from ...core.api.packages import get_package_slug_perm as api_get_package_slug_perm
from ...core.api.packages import (
    get_package_status as api_get_package_status,
)
from ...core.api.packages import (
    get_package_tags as api_get_package_tags,
)
from ...core.api.packages import (
    list_packages as api_list_packages,
)
from ...core.api.packages import (
    tag_package as api_tag_package,
)
from ...core.pagination import paginate_results
from .. import nouns, utils, validators
from ..exceptions import handle_api_exceptions
from ..metadata_common import (
    attach_metadata_options,
    require_metadata_content_type,
    resolve_metadata_content,
)
from ..utils import maybe_spinner

package = nouns.noun(
    "package", aliases=["pkg"], help="Manage the packages in a repository."
)

tag = package.noun("tag", help="Manage the tags for a package in a repository.")

package_metadata = package.noun("metadata", help="Manage package metadata.")

IMMUTABLE_HELP = (
    "If true, the tags created will be immutable (cannot be changed). In "
    "practice, this means the tags cannot be (easily) deleted. A repository "
    "admin can explicitly remove immutable tags."
)


def owner_repo_package_argument(f):
    return click.argument(
        "owner_repo_package",
        metavar="OWNER/REPO/PACKAGE",
        callback=validators.validate_owner_repo_package,
    )(f)


@package.verb("list", paginated=True)
@click.argument(
    "owner_repo", metavar="OWNER/REPO", callback=validators.validate_owner_repo
)
@click.option(
    "-q",
    "--query",
    help=("A boolean-like search term for querying package attributes."),
)
@click.option(
    "--sort",
    type=click.Choice(
        [
            "date",
            "-date",
            "downloads",
            "-downloads",
            "format",
            "-format",
            "name",
            "-name",
            "scan",
            "-scan",
            "scan_date",
            "-scan_date",
            "size",
            "-size",
            "status",
            "-status",
            "version",
            "-version",
        ]
    ),
    help=("Sort packages by field. Prefix with '-' for descending order."),
)
@click.option(
    "--include-connected",
    is_flag=True,
    default=False,
    help=(
        "Include packages from active connected repositories and show the "
        "origin repository of each package. Download URLs (e.g. cdn_url, "
        "signature_url) point at the requesting repository, not the origin."
    ),
)
@click.pass_context
def list_packages(
    ctx, opts, owner_repo, page, page_size, query, sort, include_connected, page_all
):
    """
    List packages for a repository.

    OWNER/REPO: Specify the OWNER namespace (i.e. user or org), and the
    REPO name to list packages for that namespace and repository. All separated
    by a slash.

    You can use the search query (-q|--query) to filter packages:

      - By name: 'my-package' (implicit) or 'name:my-package'

      - By filename: 'pkg.ext' (implicit) or 'filename:pkg.ext' (explicit)

      - By version: '1.0.0' (implicit) or 'version:1.0.0' (explicit)

      - By arch: 'x86_64' (implicit) or 'architecture:x86_64' (explicit)

      - By distro: 'el' (implicit) or 'distribution:el' (explicit)

    You can also modify the search terms:

      - '^foo' to anchor to start of term

      - 'foo$' to anchor to end of term

      - 'foo*bar' for fuzzy matching

      - '~foo' for negation of the term (explicit only, e.g. name:~foo)

    Multiple search terms are conjunctive (AND).

    Examples, to find packages named exactly foo, with a zip filename, that are
    NOT the x86 architecture, use something like this:

    --query 'name:^foo$ filename:.zip$ architecture:~x86'

    \b
    You can sort the results using --sort with these fields:
      - date/-date: Sort by creation date
      - downloads/-downloads: Sort by download count
      - format/-format: Sort by package format
      - name/-name: Sort by package name
      - scan/-scan: Sort by scan status
      - scan_date/-scan_date: Sort by last scan date
      - size/-size: Sort by package size
      - status/-status: Sort by package status
      - version/-version: Sort by version

    Prefix any field with '-' for descending order (e.g. -date for newest first).
    """
    owner, repo = owner_repo

    # Use stderr for messages if the output is something else (e.g.  # JSON)
    use_stderr = utils.should_use_stderr(opts)

    if not use_stderr:
        click.echo("Getting list of packages ... ", nl=False, err=use_stderr)

    context_msg = "Failed to get list of packages!"
    with (
        handle_api_exceptions(ctx, opts=opts, context_msg=context_msg),
        maybe_spinner(opts),
    ):
        packages_, page_info = paginate_results(
            api_list_packages,
            page_all=page_all,
            page=page,
            page_size=page_size,
            owner=owner,
            repo=repo,
            query=query,
            sort=sort,
            include_connected=include_connected,
        )

    if not use_stderr:
        click.secho("OK", fg="green", err=use_stderr)

    if utils.maybe_print_as_json(opts, packages_, page_info):
        return

    headers = ["Name", "Version", "Status", "Owner / Repository (Identifier)"]
    sorted_packages = sorted(packages_, key=itemgetter("namespace", "slug"))
    rows = [
        [
            click.style(_get_package_name(package_), fg="cyan"),
            click.style(_get_package_version(package_), fg="yellow"),
            click.style(_get_package_status(package_), fg="blue"),
            "{owner_slug}/{repo_slug}/{slug}".format(
                owner_slug=click.style(package_["namespace"], fg="magenta"),
                repo_slug=click.style(package_["repository"], fg="magenta"),
                slug=click.style(package_["slug"], fg="green"),
            ),
        ]
        for package_ in sorted_packages
    ]
    if include_connected:
        headers.append("Origin Repository")
        for row, package_ in zip(rows, sorted_packages):
            row.append(click.style(_get_origin_repository(package_), fg="magenta"))

    if packages_:
        click.echo()
        utils.pretty_print_table(headers, rows)

    click.echo()

    num_results = len(packages_)
    list_suffix = "package%s" % ("s" if num_results != 1 else "")
    utils.pretty_print_list_info(
        num_results=num_results,
        page_info=None if page_all else page_info,
        suffix=f"{list_suffix} retrieved" if page_all else f"{list_suffix} visible",
        page_all=page_all,
    )


@package.verb("view")
@owner_repo_package_argument
@click.pass_context
def view_package(ctx, opts, owner_repo_package):
    """
    Get the synchronisation status for a package.

    - OWNER/REPO/PACKAGE: Specify the OWNER namespace (i.e. user or org), the
    REPO name where the package is stored, and the PACKAGE name (slug) of the
    package itself. All separated by a slash.

    Example: 'your-org/awesome-repo/better-pkg'.
    """
    owner, repo, slug = owner_repo_package

    use_stderr = utils.should_use_stderr(opts)

    click.echo(
        f"Getting status of {click.style(slug, bold=True)} in {click.style(owner, bold=True)}/{click.style(repo, bold=True)} ... ",
        nl=False,
        err=use_stderr,
    )

    context_msg = "Failed to get status of package!"
    with (
        handle_api_exceptions(ctx, opts=opts, context_msg=context_msg),
        maybe_spinner(opts),
    ):
        res = api_get_package_status(owner, repo, slug)
        ok, failed, _, status_str, stage_str, reason = res

    click.secho("OK", fg="green", err=use_stderr)

    if not stage_str:
        package_status = status_str
    else:
        package_status = f"{status_str} / {stage_str}"

    if ok:
        status_colour = "green"
    elif failed:
        status_colour = "red"
    else:
        status_colour = "magenta"

    if utils.maybe_print_as_json(
        opts,
        {
            "ok": ok,
            "failed": failed,
            "status": status_str,
            "stage": stage_str,
            "reason": reason,
            "slug": slug,
        },
    ):
        return

    click.secho(
        f"The package status is: {click.style(package_status, fg=status_colour)}",
        err=use_stderr,
    )

    if reason:
        click.secho(
            f"Reason given: {click.style(reason, fg='yellow')}",
            fg=status_colour,
            err=use_stderr,
        )


def _get_package_name(package_):
    """Get the name (or filename) for a package."""
    return package_["name"] or package_["filename"]


def _get_package_status(package_):
    """Get the status for a package."""
    status = package_["status_str"] or "Unknown"
    stage = package_["stage_str"] or "Unknown"
    if stage == "Fully Synchronised":
        return status
    return f"{status} / {stage}"


def _get_package_version(package_):
    """Get the version for a package (if any)."""
    return package_["version"] or "None"


def _get_origin_repository(package_):
    """Get the repository that a package physically lives in."""
    return package_["origin_repository"] or package_["repository"]


def _parse_tags(tags):
    """Parse tags from CSV into a list."""
    return [x.strip() for x in (tags or "").split(",")]


def _print_tags(opts, all_tags, all_immutable_tags):
    """Print the tags for a package."""
    all_combined_tags = {"tags": all_tags, "tags_immutable": all_immutable_tags}

    if utils.maybe_print_as_json(opts, all_combined_tags):
        return

    headers = ["Tag", "Type", "Immutable"]

    rows = []
    for tag_type, tags in sorted(all_tags.items(), key=itemgetter(0)):
        immutable_tags = all_immutable_tags.get(tag_type) or []
        for tag_ in sorted(tags):
            immutable = "Yes" if tag_ in immutable_tags else "No"
            rows.append(
                [
                    click.style(tag_, fg="cyan"),
                    click.style(tag_type, fg="yellow"),
                    click.style(immutable, fg="magenta"),
                ]
            )

    if all_tags:
        click.echo()
        utils.pretty_print_table(headers, rows)

    click.echo()

    num_results = len(rows)
    list_suffix = "tag%s" % ("s" if num_results != 1 else "")
    utils.pretty_print_list_info(num_results=num_results, suffix=list_suffix)


@tag.verb("list")
@owner_repo_package_argument
@click.pass_context
def list_tags(ctx, opts, owner_repo_package):
    """
    List tags for a package in a repository.

    This requires appropriate (read) permissions for the package.

    - OWNER/REPO/PACKAGE: Specify the OWNER namespace (i.e. user or org), the
    REPO name where the package is stored, and the PACKAGE identifier of the
    package itself. All separated by a slash.

      Example: 'your-org/awesome-repo/better-pkg'.

    Full CLI example:

      $ cloudsmith package tag list your-org/awesome-repo/better-pkg
    """
    owner, repo, package_ = owner_repo_package

    use_stderr = utils.should_use_stderr(opts)

    click.echo(
        f"Listing tags for the '{click.style(package_, bold=True)}' package ... ",
        nl=False,
        err=use_stderr,
    )

    context_msg = "Failed to list tags for the package!"
    with (
        handle_api_exceptions(ctx, opts=opts, context_msg=context_msg),
        maybe_spinner(opts),
    ):
        package_tags, package_tags_immutable = api_get_package_tags(
            owner=owner, repo=repo, identifier=package_
        )

    click.secho("OK", fg="green", err=use_stderr)

    _print_tags(opts, package_tags, package_tags_immutable)


@tag.verb("add")
@owner_repo_package_argument
@click.argument("tags", metavar="TAGS")
@click.option("--immutable", default=False, is_flag=True, help=IMMUTABLE_HELP)
@click.pass_context
def add_tags(ctx, opts, owner_repo_package, tags, immutable):
    """
    Add tags to a package in a repository.

    This requires appropriate (write) permissions for the package.

    - OWNER/REPO/PACKAGE: Specify the OWNER namespace (i.e. user or org), the
    REPO name where the package is stored, and the PACKAGE identifier of the
    package itself. All separated by a slash.

      Example: 'your-org/awesome-repo/better-pkg'.

    - TAGS: A comma-separated value list of the tags you want to add.

      Example: foo,bar

    Full CLI example:

      $ cloudsmith package tag add your-org/awesome-repo/better-pkg foo,bar
    """
    owner, repo, package_ = owner_repo_package
    tags = _parse_tags(tags)

    use_stderr = utils.should_use_stderr(opts)

    click.echo(
        "Adding '{tags}' tag{s} to the '{package}' package ... ".format(
            package=click.style(package_, bold=True),
            tags=click.style(", ".join(tags or [])),
            s="s" if len(tags) != 1 else "",
        ),
        nl=False,
        err=use_stderr,
    )

    context_msg = "Failed to add tags to package!"
    with (
        handle_api_exceptions(ctx, opts=opts, context_msg=context_msg),
        maybe_spinner(opts),
    ):
        package_tags, package_tags_immutable = api_tag_package(
            owner=owner,
            repo=repo,
            identifier=package_,
            data={"action": "add", "tags": tags, "is_immutable": immutable},
        )

    click.secho("OK", fg="green", err=use_stderr)

    _print_tags(opts, package_tags, package_tags_immutable)


@tag.verb("remove")
@owner_repo_package_argument
@click.argument("tags", metavar="[TAGS]", required=False)
@click.option(
    "--all",
    "remove_all",
    default=False,
    is_flag=True,
    help="Remove every tag that isn't immutable, instead of the TAGS given.",
)
@click.pass_context
def remove_tags(ctx, opts, owner_repo_package, tags, remove_all):
    """
    Remove tags from a package in a repository.

    This requires appropriate (write) permissions for the package.

    - OWNER/REPO/PACKAGE: Specify the OWNER namespace (i.e. user or org), the
    REPO name where the package is stored, and the PACKAGE identifier of the
    package itself. All separated by a slash.

      Example: 'your-org/awesome-repo/better-pkg'.

    - TAGS: A comma-separated value list of the tags you want to remove. Leave
    it out with --all, which removes every tag that isn't immutable.

      Example: foo,bar

    Full CLI examples:

      $ cloudsmith package tag remove your-org/awesome-repo/better-pkg foo,bar

      $ cloudsmith package tag remove your-org/awesome-repo/better-pkg --all
    """
    if remove_all and tags:
        raise click.UsageError("Give TAGS or --all, not both.", ctx=ctx)
    if not remove_all and not tags:
        raise click.UsageError(
            "Give the TAGS to remove, or --all to remove every tag that isn't "
            "immutable.",
            ctx=ctx,
        )

    owner, repo, package_ = owner_repo_package
    use_stderr = utils.should_use_stderr(opts)

    if remove_all:
        message = (
            f"Clearing tags on the '{click.style(package_, bold=True)}' package ... "
        )
        context_msg = "Failed to clear tags on package!"
        data = {"action": "clear"}
    else:
        tags = _parse_tags(tags)
        message = "Removing '{tags}' tag{s} from the '{package}' package ... ".format(
            package=click.style(package_, bold=True),
            tags=click.style(", ".join(tags or [])),
            s="s" if len(tags) != 1 else "",
        )
        context_msg = "Failed to remove tags from package!"
        data = {"action": "remove", "tags": tags}

    click.echo(message, nl=False, err=use_stderr)

    with (
        handle_api_exceptions(ctx, opts=opts, context_msg=context_msg),
        maybe_spinner(opts),
    ):
        package_tags, package_tags_immutable = api_tag_package(
            owner=owner, repo=repo, identifier=package_, data=data
        )

    click.secho("OK", fg="green", err=use_stderr)

    _print_tags(opts, package_tags, package_tags_immutable)


@tag.verb("update")
@owner_repo_package_argument
@click.argument("tags", metavar="TAGS")
@click.option("--immutable", default=False, is_flag=True, help=IMMUTABLE_HELP)
@click.pass_context
def update_tags(ctx, opts, owner_repo_package, tags, immutable):
    """
    Replace all existing (non-immutable) tags on a package in a repository.

    This requires appropriate (write) permissions for the package.

    - OWNER/REPO/PACKAGE: Specify the OWNER namespace (i.e. user or org), the
    REPO name where the package is stored, and the PACKAGE identifier of the
    package itself. All separated by a slash.

      Example: 'your-org/awesome-repo/better-pkg'.

    - TAGS: A comma-separated value list of the tags you want to replace existing with.

      Example: foo,bar

    Full CLI example:

      $ cloudsmith package tag update your-org/awesome-repo/better-pkg foo,bar
    """
    owner, repo, package_ = owner_repo_package
    tags = _parse_tags(tags)

    use_stderr = utils.should_use_stderr(opts)

    click.echo(
        "Replacing existing with '{tags}' tag{s} on the '{package}' package ... ".format(
            package=click.style(package_, bold=True),
            tags=click.style(", ".join(tags or [])),
            s="s" if len(tags) != 1 else "",
        ),
        nl=False,
        err=use_stderr,
    )

    context_msg = "Failed to replace tags on package!"
    with (
        handle_api_exceptions(ctx, opts=opts, context_msg=context_msg),
        maybe_spinner(opts),
    ):
        package_tags, package_tags_immutable = api_tag_package(
            owner=owner,
            repo=repo,
            identifier=package_,
            data={"action": "replace", "tags": tags, "is_immutable": immutable},
        )

    click.secho("OK", fg="green", err=use_stderr)

    _print_tags(opts, package_tags, package_tags_immutable)


_METADATA_HEADERS = [
    "Slug",
    "Content type",
    "Classification",
    "Source kind",
    "Source identity",
]


def _format_metadata_row(entry):
    return [
        click.style(entry.get("slug_perm") or "", fg="cyan"),
        click.style(entry.get("content_type") or "", fg="yellow"),
        click.style(str(entry.get("classification", "")), fg="magenta"),
        click.style(str(entry.get("source_kind", "")), fg="blue"),
        click.style(entry.get("source_identity") or "", fg="green"),
    ]


def _echo_action(message, use_stderr):
    """Print an in-progress status message."""
    click.echo(message, nl=False, err=use_stderr)


def _print_metadata_table(opts, entries, page_info=None, page_all=False):
    """Print a list of metadata entries as a table or JSON."""
    if utils.maybe_print_as_json(
        opts, list(entries), page_info=None if page_all else page_info
    ):
        return

    rows = [
        _format_metadata_row(e)
        for e in sorted(entries, key=lambda e: e.get("slug_perm") or "")
    ]

    if rows:
        click.echo()
        utils.pretty_print_table(_METADATA_HEADERS, rows)

    click.echo()

    num_results = len(rows)
    list_suffix = f"metadata entr{'ies' if num_results != 1 else 'y'}"
    utils.pretty_print_list_info(
        num_results=num_results,
        page_info=None if page_all else page_info,
        suffix=f"{list_suffix} retrieved" if page_all else f"{list_suffix} visible",
        page_all=page_all,
    )


def _print_metadata_entry(opts, entry):
    """Print a single metadata entry as a table + indented JSON content."""
    if utils.maybe_print_as_json(opts, entry):
        return

    click.echo()
    utils.pretty_print_table(_METADATA_HEADERS, [_format_metadata_row(entry)])
    click.echo()

    content = entry.get("content")
    if content is not None:
        click.secho("Content:", bold=True)
        click.echo(json.dumps(content, indent=2, sort_keys=True))


@package_metadata.verb("list", paginated=True)
@click.argument(
    "owner_repo_package",
    metavar="OWNER/REPO/PACKAGE",
    callback=validators.validate_owner_repo_package,
)
@click.argument("metadata_slug_perm", required=False, default=None)
@click.option(
    "--source-kind",
    "source_kind",
    default=None,
    help=(
        "Filter by source kind name (one of: unknown, system, upstream, "
        "custom, third_party). Ignored when METADATA_SLUG_PERM is given."
    ),
)
@click.option(
    "--classification",
    "classification",
    default=None,
    help=(
        "Filter by classification name (one of: unknown, intrinsic, security, "
        "provenance, sbom, generic). Ignored when METADATA_SLUG_PERM is given."
    ),
)
@click.pass_context
def list_metadata(
    ctx,
    opts,
    owner_repo_package,
    metadata_slug_perm,
    page,
    page_size,
    page_all,
    source_kind,
    classification,
):
    """
    List package metadata.

    OWNER/REPO/PACKAGE: target package.

    METADATA_SLUG_PERM (optional): fetch one metadata entry. Pagination and
    filters are ignored.

    \b
    Examples:
            $ cloudsmith package metadata list your-org/your-repo/your-pkg
            $ cloudsmith package metadata list your-org/your-repo/your-pkg --classification provenance
            $ cloudsmith package metadata list your-org/your-repo/your-pkg meta-slug-perm
    """
    owner, repo, package_ = owner_repo_package
    use_stderr = utils.should_use_stderr(opts)

    if metadata_slug_perm:
        _echo_action(
            f"Fetching metadata {click.style(metadata_slug_perm, bold=True)} for {click.style(package_, bold=True)} ... ",
            use_stderr,
        )

        context_msg = "Could not fetch package metadata."
        with (
            handle_api_exceptions(ctx, opts=opts, context_msg=context_msg),
            maybe_spinner(opts),
        ):
            slug_perm = api_get_package_slug_perm(
                owner=owner, repo=repo, identifier=package_
            )
            entry = api_get_metadata(
                slug_perm, metadata_slug_perm, credential=opts.credential
            )

        click.secho("OK", fg="green", err=use_stderr)
        _print_metadata_entry(opts, entry)
        return

    _echo_action(
        f"Listing metadata for {click.style(package_, bold=True)} ... ",
        use_stderr,
    )

    context_msg = "Could not list package metadata."
    with (
        handle_api_exceptions(ctx, opts=opts, context_msg=context_msg),
        maybe_spinner(opts),
    ):
        slug_perm = api_get_package_slug_perm(
            owner=owner, repo=repo, identifier=package_
        )
        entries, page_info = paginate_results(
            api_list_metadata,
            page_all=page_all,
            page=page,
            page_size=page_size,
            package_slug_perm=slug_perm,
            credential=opts.credential,
            source_kind=source_kind,
            classification=classification,
        )

    click.secho("OK", fg="green", err=use_stderr)
    _print_metadata_table(opts, entries, page_info=page_info, page_all=page_all)


@package_metadata.verb("add")
@click.argument(
    "owner_repo_package",
    metavar="OWNER/REPO/PACKAGE",
    callback=validators.validate_owner_repo_package,
)
@click.option(
    "--content-type",
    "content_type",
    required=True,
    help=(
        "Content type for metadata content (for example, 'application/json'). "
        "Content type is immutable after creation."
    ),
)
@click.option(
    "--file",
    "content_file",
    type=click.Path(
        exists=True,
        dir_okay=False,
        readable=True,
        resolve_path=True,
        allow_dash=True,
    ),
    default=None,
    help="Read metadata content from a JSON file. Use '-' for stdin.",
)
@click.option(
    "--content",
    "inline_content",
    default=None,
    help="Set metadata content from inline JSON. Cannot be used with --file.",
)
@click.option(
    "--source-identity",
    "source_identity",
    default=None,
    help=(
        "Identifier for the metadata source. Defaults to 'cloudsmith-cli@<version>'."
    ),
)
@click.pass_context
def add_metadata(
    ctx,
    opts,
    owner_repo_package,
    content_type,
    content_file,
    inline_content,
    source_identity,
):
    """
    Attach metadata to a package.

    OWNER/REPO/PACKAGE: target package.

    Exactly one of --file or --content must be provided.
    Content type is set on creation and cannot be changed.

    \b
    Examples:
        $ cloudsmith package metadata add your-org/your-repo/your-pkg \\
            --content-type application/json \\
            --content '{"foo": "bar"}'
        $ cat metadata.json | cloudsmith package metadata add your-org/your-repo/your-pkg \\
            --content-type application/json \\
            --file -
        $ cloudsmith package metadata add your-org/your-repo/your-pkg \\
            --content-type application/vnd.jfrog.buildinfo+json \\
            --file buildinfo.json
    """
    owner, repo, package_ = owner_repo_package
    use_stderr = utils.should_use_stderr(opts)

    metadata = resolve_metadata_content(
        content_file=content_file,
        inline_content=inline_content,
        required=True,
        file_option_name="--file",
        content_option_name="--content",
    )
    require_metadata_content_type(
        content_type=content_type,
        content_provided=metadata.provided,
        option_name="--content-type",
    )
    metadata = attach_metadata_options(
        metadata,
        content_type=content_type,
        source_identity=source_identity,
    )

    _echo_action(
        f"Attaching metadata to {click.style(package_, bold=True)} ... ",
        use_stderr,
    )

    context_msg = "Could not attach metadata."
    with (
        handle_api_exceptions(ctx, opts=opts, context_msg=context_msg),
        maybe_spinner(opts),
    ):
        slug_perm = api_get_package_slug_perm(
            owner=owner, repo=repo, identifier=package_
        )
        entry = api_create_metadata(
            slug_perm,
            credential=opts.credential,
            content=metadata.content,
            content_type=metadata.content_type,
            source_identity=metadata.source_identity,
        )

    click.secho("OK", fg="green", err=use_stderr)
    _print_metadata_entry(opts, entry)


@package_metadata.verb("update")
@click.argument(
    "owner_repo_package",
    metavar="OWNER/REPO/PACKAGE",
    callback=validators.validate_owner_repo_package,
)
@click.argument("metadata_slug_perm")
@click.option(
    "--file",
    "content_file",
    type=click.Path(
        exists=True,
        dir_okay=False,
        readable=True,
        resolve_path=True,
        allow_dash=True,
    ),
    default=None,
    help="Read replacement metadata content from a JSON file. Use '-' for stdin.",
)
@click.option(
    "--content",
    "inline_content",
    default=None,
    help=(
        "Set replacement metadata content from inline JSON. Cannot be used with --file."
    ),
)
@click.option(
    "--source-identity",
    "source_identity",
    default=None,
    help="Update the metadata source identity.",
)
@click.pass_context
def update_metadata(
    ctx,
    opts,
    owner_repo_package,
    metadata_slug_perm,
    content_file,
    inline_content,
    source_identity,
):
    """
    Update package metadata.

    OWNER/REPO/PACKAGE: target package.
    METADATA_SLUG_PERM: permanent slug for the metadata entry.

    Content type cannot be changed after creation.

    \b
    Examples:
        $ cloudsmith package metadata update your-org/your-repo/your-pkg meta-slug \\
            --content '{"foo": "baz"}'
        $ cat metadata.json | cloudsmith package metadata update your-org/your-repo/your-pkg meta-slug \\
            --file -
    """
    owner, repo, package_ = owner_repo_package
    use_stderr = utils.should_use_stderr(opts)

    metadata = resolve_metadata_content(
        content_file=content_file,
        inline_content=inline_content,
        required=False,
        file_option_name="--file",
        content_option_name="--content",
    )

    patch_kwargs = {}
    if metadata.provided:
        patch_kwargs["content"] = metadata.content
    if source_identity is not None:
        patch_kwargs["source_identity"] = source_identity
    if not patch_kwargs:
        raise click.UsageError(
            "Nothing to update. Provide --file, --content, or --source-identity."
        )

    _echo_action(
        f"Updating metadata {click.style(metadata_slug_perm, bold=True)} for {click.style(package_, bold=True)} ... ",
        use_stderr,
    )

    context_msg = "Could not update package metadata."
    with (
        handle_api_exceptions(ctx, opts=opts, context_msg=context_msg),
        maybe_spinner(opts),
    ):
        slug_perm = api_get_package_slug_perm(
            owner=owner, repo=repo, identifier=package_
        )
        entry = api_update_metadata(
            slug_perm, metadata_slug_perm, credential=opts.credential, **patch_kwargs
        )

    click.secho("OK", fg="green", err=use_stderr)
    _print_metadata_entry(opts, entry)


@package_metadata.verb("remove")
@click.argument(
    "owner_repo_package",
    metavar="OWNER/REPO/PACKAGE",
    callback=validators.validate_owner_repo_package,
)
@click.argument("metadata_slug_perm")
@click.option(
    "-y",
    "--yes",
    default=False,
    is_flag=True,
    help="Skip confirmation prompt.",
)
@click.pass_context
def remove_metadata(ctx, opts, owner_repo_package, metadata_slug_perm, yes):
    """
    Remove package metadata.

    \b
    OWNER/REPO/PACKAGE: target package.
    METADATA_SLUG_PERM: permanent slug for the metadata entry.

    \b
    Example:
            $ cloudsmith package metadata remove your-org/your-repo/your-pkg meta-slug
    """
    owner, repo, package_ = owner_repo_package
    use_stderr = utils.should_use_stderr(opts)

    remove_args = {
        "metadata": click.style(metadata_slug_perm, bold=True),
        "package": click.style(package_, bold=True),
    }

    prompt = "remove metadata {metadata} from package {package}".format(**remove_args)
    if not utils.confirm_operation(prompt, assume_yes=yes, err=use_stderr):
        return

    _echo_action(
        "Removing metadata {metadata} from {package} ... ".format(**remove_args),
        use_stderr,
    )

    context_msg = "Could not remove package metadata."
    with (
        handle_api_exceptions(ctx, opts=opts, context_msg=context_msg),
        maybe_spinner(opts),
    ):
        slug_perm = api_get_package_slug_perm(
            owner=owner, repo=repo, identifier=package_
        )
        api_delete_metadata(slug_perm, metadata_slug_perm, credential=opts.credential)

    click.secho("OK", fg="green", err=use_stderr)

    result_payload = {"deleted": True, "slug_perm": metadata_slug_perm}
    if utils.maybe_print_as_json(opts, result_payload):
        return

    click.echo()
    click.secho(f"Metadata removed: {click.style(metadata_slug_perm, bold=True)}.")
