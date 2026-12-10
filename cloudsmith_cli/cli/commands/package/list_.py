# Copyright 2026 Cloudsmith Ltd
"""CLI/Commands - `cloudsmith package list`."""

from operator import itemgetter

import click

from ....core.api.packages import (
    list_packages as api_list_packages,
)
from ....core.pagination import paginate_results
from ... import utils, validators
from ...exceptions import handle_api_exceptions
from ...utils import maybe_spinner
from .noun import package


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
