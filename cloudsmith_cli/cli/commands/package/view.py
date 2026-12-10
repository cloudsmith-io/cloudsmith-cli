# Copyright 2026 Cloudsmith Ltd
"""CLI/Commands - `cloudsmith package view`."""

import click

from ....core.api.packages import (
    get_package_status as api_get_package_status,
)
from ... import utils
from ...exceptions import handle_api_exceptions
from ...utils import maybe_spinner
from .noun import owner_repo_package_argument, package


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
