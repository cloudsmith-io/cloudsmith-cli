# Copyright 2026 Cloudsmith Ltd
"""CLI/Commands - `cloudsmith package move`."""

import click

from ....core.api.packages import move_package as api_move_package
from ... import decorators, utils, validators
from ...exceptions import handle_api_exceptions
from ...package_sync import wait_for_package_sync
from ...utils import maybe_spinner
from .noun import package


@package.verb("move", options=[decorators.package_wait_options])
@click.argument(
    "owner_repo_package",
    metavar="OWNER/REPO/PACKAGE",
    callback=validators.validate_owner_repo_package,
)
@click.argument("destination", metavar="DEST")
@click.option(
    "-y",
    "--yes",
    default=False,
    is_flag=True,
    help="Assume yes as default answer to questions (this is dangerous!)",
)
@click.pass_context
def move_package(ctx, opts, **kwargs):
    """
    Move (promote) a package to another repo.

    This requires appropriate permissions for both the source
    repository/package and the destination repository.

    - OWNER/REPO/PACKAGE: Specify the OWNER namespace (i.e. user or org), the
    REPO name where the package is stored, and the PACKAGE name (slug) of the
    package itself. All separated by a slash.

      Example: 'your-org/awesome-repo/better-pkg'.

    - DEST: Specify the DEST (destination) repository to move the package to.
    This *must* be in the same namespace as the source repository.

      Example: 'other-repo'

    Full CLI example:

      $ cloudsmith package move your-org/awesome-repo/better-pkg other-repo
    """
    run_move(ctx, opts, **kwargs)


def run_move(
    ctx,
    opts,
    *,
    owner_repo_package,
    destination,
    skip_errors,
    wait_interval,
    no_wait_for_sync,
    sync_attempts,
    yes,
):
    """Move a package, and wait for the sync unless `no_wait_for_sync`."""
    owner, source, slug = owner_repo_package

    move_args = {
        "slug": click.style(slug, bold=True),
        "source": click.style(source, bold=True),
        "dest": click.style(destination, bold=True),
    }

    use_stderr = utils.should_use_stderr(opts)

    prompt = "move the {slug} from {source} to {dest}".format(**move_args)
    if not utils.confirm_operation(prompt, assume_yes=yes, err=use_stderr):
        return

    click.echo(
        "Moving {slug} package from {source} to {dest} ... ".format(**move_args),
        nl=False,
        err=use_stderr,
    )

    context_msg = "Failed to move package!"
    with (
        handle_api_exceptions(
            ctx, opts=opts, context_msg=context_msg, reraise_on_error=skip_errors
        ),
        maybe_spinner(opts),
    ):
        _, new_slug = api_move_package(
            owner=owner, repo=source, identifier=slug, destination=destination
        )

    click.secho("OK", fg="green", err=use_stderr)

    if no_wait_for_sync:
        utils.maybe_print_status_json(opts, {"slug": new_slug, "status": "OK"})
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

    utils.maybe_print_status_json(opts, {"slug": new_slug, "status": "OK"})
