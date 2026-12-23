# Copyright 2026 Cloudsmith Ltd
"""CLI/Commands - `cloudsmith package quarantine` and `unquarantine`."""

import click

from ....core.api.packages import quarantine_package as api_quarantine_package
from ....core.api.packages import (
    quarantine_restore_package as api_quarantine_restore_package,
)
from ... import decorators, utils, validators
from ...exceptions import handle_api_exceptions
from ...utils import maybe_spinner
from .noun import package


@package.verb("quarantine")
@click.argument(
    "owner_repo_package",
    metavar="OWNER/REPO/PACKAGE",
    callback=validators.validate_owner_repo_package,
)
@decorators.confirmation_option
@click.pass_context
def quarantine_package(ctx, opts, owner_repo_package, yes):
    """
    Add a package to quarantine.

    A quarantined package is not available for download from cloudsmith.

    - OWNER/REPO/PACKAGE: Specify the OWNER namespace (i.e. user or org), the
    REPO name where the package is stored, and the PACKAGE name (slug) of the
    package itself. All separated by a slash.

        Example: 'your-org/awesome-repo/bad-pkg'

    Full CLI example:

      $ cloudsmith package quarantine your-org/awesome-repo/bad-pkg
    """
    owner, repo, slug = owner_repo_package

    use_stderr = utils.should_use_stderr(opts)

    prompt = f"add {click.style(repo, bold=True)}/{click.style(slug, bold=True)} to quarantine"
    if not utils.confirm_operation(prompt, assume_yes=yes, err=use_stderr):
        return

    click.echo(
        f"Adding {click.style(repo, bold=True)}/{click.style(slug, bold=True)} to quarantine... ",
        nl=False,
        err=use_stderr,
    )

    context_msg = "Failed quarantine!"
    with (
        handle_api_exceptions(ctx, opts=opts, context_msg=context_msg),
        maybe_spinner(opts),
    ):
        api_quarantine_package(owner=owner, repo=repo, identifier=slug)

    click.secho("OK", fg="green", err=use_stderr)

    utils.maybe_print_status_json(opts, {"slug": slug, "status": "OK"})


@package.verb("unquarantine")
@click.argument(
    "owner_repo_package",
    metavar="OWNER/REPO/PACKAGE",
    callback=validators.validate_owner_repo_package,
)
@decorators.confirmation_option
@click.pass_context
def unquarantine_package(ctx, opts, owner_repo_package, yes):
    """
    Remove a package from quarantine.

    A quarantined package is not available for download from cloudsmith.

    - OWNER/REPO/PACKAGE: Specify the OWNER namespace (i.e. user or org), the
    REPO name where the package is stored, and the PACKAGE name (slug) of the
    package itself. All separated by a slash.

        Example: 'your-org/awesome-repo/checked-pkg'

    Full CLI example:

      $ cloudsmith package unquarantine your-org/awesome-repo/checked-pkg
    """
    owner, repo, slug = owner_repo_package

    # Use stderr for messages if the output is something else (e.g.  # JSON)
    use_stderr = utils.should_use_stderr(opts)

    prompt = f"remove {click.style(repo, bold=True)}/{click.style(slug, bold=True)} from quarantine"
    if not utils.confirm_operation(prompt, assume_yes=yes, err=use_stderr):
        return

    click.echo(
        f"Removing {click.style(repo, bold=True)}/{click.style(slug, bold=True)} from quarantine... ",
        nl=False,
        err=use_stderr,
    )

    context_msg = "Failed quarantine!"
    with (
        handle_api_exceptions(ctx, opts=opts, context_msg=context_msg),
        maybe_spinner(opts),
    ):
        api_quarantine_restore_package(owner=owner, repo=repo, identifier=slug)

    click.secho("OK", fg="green", err=use_stderr)

    utils.maybe_print_status_json(opts, {"slug": slug, "status": "OK"})
