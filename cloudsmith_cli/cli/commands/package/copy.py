# Copyright 2026 Cloudsmith Ltd
"""CLI/Commands - `cloudsmith package copy`."""

import click

from ....core.api.packages import copy_package as api_copy_package
from ... import decorators, utils, validators
from ...exceptions import handle_api_exceptions
from ...package_sync import wait_for_package_sync
from ...utils import maybe_spinner
from .noun import package


@package.verb("copy", options=[decorators.package_wait_options])
@click.argument(
    "owner_repo_package",
    metavar="OWNER/REPO/PACKAGE",
    callback=validators.validate_owner_repo_package,
)
@click.argument("destination", metavar="DEST")
@click.pass_context
def copy_package(ctx, opts, **kwargs):
    """
    Copy a package to another repository.

    This requires appropriate permissions for both the source
    repository/package and the destination repository.

    - OWNER/REPO/PACKAGE: Specify the OWNER namespace (i.e. user or org), the
    REPO name where the package is stored, and the PACKAGE name (slug) of the
    package itself. All separated by a slash.

      Example: 'your-org/awesome-repo/better-pkg'.

    - DEST: Specify the DEST (destination) repository to copy the package to.
    This *must* be in the same namespace as the source repository.

      Example: 'other-repo'

    Full CLI example:

      $ cloudsmith package copy your-org/awesome-repo/better-pkg other-repo
    """
    run_copy(ctx, opts, **kwargs)


def run_copy(
    ctx,
    opts,
    *,
    owner_repo_package,
    destination,
    skip_errors,
    wait_interval,
    no_wait_for_sync,
    sync_attempts,
):
    """Copy a package, and wait for the sync unless `no_wait_for_sync`."""
    owner, source, slug = owner_repo_package

    use_stderr = utils.should_use_stderr(opts)

    click.echo(
        f"Copying {click.style(slug, bold=True)} package from {click.style(source, bold=True)} to {click.style(destination, bold=True)} ... ",
        nl=False,
        err=use_stderr,
    )

    context_msg = "Failed to copy package!"
    with (
        handle_api_exceptions(
            ctx, opts=opts, context_msg=context_msg, reraise_on_error=skip_errors
        ),
        maybe_spinner(opts),
    ):
        slug_perm, new_slug = api_copy_package(
            owner=owner, repo=source, identifier=slug, destination=destination
        )

    click.secho("OK", fg="green", err=use_stderr)

    click.echo(
        "Copied: {owner}/{repo}/{slug} ({slug_perm})".format(
            owner=click.style(owner, fg="magenta"),
            repo=click.style(destination, fg="magenta"),
            slug=click.style(new_slug, fg="green"),
            slug_perm=click.style(slug_perm, bold=True),
        ),
        err=use_stderr,
    )

    if no_wait_for_sync:
        utils.maybe_print_status_json(
            opts, {"slug": new_slug, "slug_perm": slug_perm, "status": "OK"}
        )
        return

    wait_for_package_sync(
        ctx=ctx,
        opts=opts,
        owner=owner,
        repo=destination,
        slug=new_slug,
        wait_interval=wait_interval,
        skip_errors=skip_errors,
        attempts=sync_attempts,
    )

    utils.maybe_print_status_json(
        opts, {"slug": new_slug, "slug_perm": slug_perm, "status": "OK"}
    )
