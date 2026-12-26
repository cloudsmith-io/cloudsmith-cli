# Copyright 2026 Cloudsmith Ltd
"""CLI/Commands - `cloudsmith package delete`."""

import re

import click

from ....core.api.packages import delete_package as api_delete_package
from ....core.api.packages import get_package as api_get_package
from ... import decorators, utils, validators
from ...exceptions import handle_api_exceptions
from ...utils import maybe_spinner
from .noun import package

ALLOW_DELETION = "--allow-package-deletion"


def package_reference(data):
    """Return the text that names a package, for the user to type.

    A Python package is one file of a release and a Docker version is a long
    digest, so they have their own form. The rest are `name@version`.
    """
    name, version = data.get("name"), data.get("version")
    if data.get("format") == "python" and data.get("filename"):
        return data["filename"]
    if data.get("format") == "docker" and version:
        digest = version.removeprefix("sha256:")
        if re.fullmatch(r"[0-9a-f]{12,}", digest):
            version = digest[:12]
    if name and version:
        return f"{name}@{version}"
    return name or data.get("filename") or data["slug_perm"]


@package.verb("delete")
@click.argument(
    "owner_repo_package",
    metavar="OWNER/REPO/PACKAGE",
    callback=validators.validate_owner_repo_package,
)
@decorators.severe_confirmation_options(
    ALLOW_DELETION, help="Delete the package without asking to confirm."
)
@click.pass_context
def delete_package(ctx, opts, owner_repo_package, allowed, yes):
    """
    Delete a package from a repository.

    This can't be undone, so it asks you to type the package's name and
    version to confirm, such as 'lodash@4.18.1'. In a script, pass
    --allow-package-deletion.

    - OWNER/REPO/PACKAGE: Specify the OWNER namespace (i.e. user or org), the
    REPO name where the package is stored, and the PACKAGE name (slug) of the
    package itself. All separated by a slash.

      Example: 'your-org/awesome-repo/better-pkg'.
    """
    owner, repo, slug = owner_repo_package

    def describe():
        context_msg = "Failed to get the package!"
        with handle_api_exceptions(ctx, opts=opts, context_msg=context_msg):
            data = api_get_package(owner=owner, repo=repo, identifier=slug)
        reference = package_reference(data)
        warning = (
            f"This deletes the {data['format']} package {reference} from "
            f"{owner}/{repo}. It can't be undone."
        )
        return warning, reference

    utils.confirm_severe_operation(
        describe,
        allow_flag=ALLOW_DELETION,
        allowed=allowed,
        assume_yes=yes,
        err=utils.should_use_stderr(opts),
    )
    delete_confirmed_package(ctx, opts, owner_repo_package)


def delete_confirmed_package(ctx, opts, owner_repo_package):
    """Delete a package, without asking to confirm."""
    owner, repo, slug = owner_repo_package

    delete_args = {
        "owner": click.style(owner, bold=True),
        "repo": click.style(repo, bold=True),
        "package": click.style(slug, bold=True),
    }

    use_stderr = utils.should_use_stderr(opts)

    click.echo(
        "Deleting {package} from {owner}/{repo} ... ".format(**delete_args),
        nl=False,
        err=use_stderr,
    )

    context_msg = "Failed to delete the package!"
    with (
        handle_api_exceptions(ctx, opts=opts, context_msg=context_msg),
        maybe_spinner(opts),
    ):
        api_delete_package(owner=owner, repo=repo, identifier=slug)

    click.secho("OK", fg="green", err=use_stderr)

    utils.maybe_print_status_json(opts, {"slug": slug, "status": "OK"})
