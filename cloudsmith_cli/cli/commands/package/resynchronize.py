# Copyright 2026 Cloudsmith Ltd
"""CLI/Commands - `cloudsmith package resynchronize`."""

import click

from ... import decorators, utils, validators
from ...package_sync import resync_package, wait_for_package_sync
from .noun import package


@package.verb(
    "resynchronize",
    aliases=["resync"],
    options=[decorators.package_wait_options],
)
@click.argument(
    "owner_repo_package",
    metavar="OWNER/REPO/PACKAGE",
    callback=validators.validate_owner_repo_package,
)
@click.pass_context
def resynchronize_package(ctx, opts, **kwargs):
    """
    Resynchronise a package in a repository.

    This requires appropriate permissions for package.

    - OWNER/REPO/PACKAGE: Specify the OWNER namespace (i.e. user or org), the
    REPO name where the package is stored, and the PACKAGE name (slug) of the
    package itself. All separated by a slash.

      Example: 'your-org/awesome-repo/better-pkg'.

    Full CLI example:

      $ cloudsmith package resynchronize your-org/awesome-repo/better-pkg
    """
    run_resync(ctx, opts, **kwargs)


def run_resync(
    ctx,
    opts,
    *,
    owner_repo_package,
    skip_errors,
    wait_interval,
    no_wait_for_sync,
    sync_attempts,
):
    """Resynchronise a package, and wait unless `no_wait_for_sync`."""
    owner, source, slug = owner_repo_package

    resync_package(
        ctx=ctx, opts=opts, owner=owner, repo=source, slug=slug, skip_errors=skip_errors
    )

    if no_wait_for_sync:
        utils.maybe_print_status_json(opts, {"slug": slug, "status": "OK"})
        return

    wait_for_package_sync(
        ctx=ctx,
        opts=opts,
        owner=owner,
        repo=source,
        slug=slug,
        wait_interval=wait_interval,
        skip_errors=skip_errors,
        attempts=sync_attempts,
    )

    utils.maybe_print_status_json(opts, {"slug": slug, "status": "OK"})
