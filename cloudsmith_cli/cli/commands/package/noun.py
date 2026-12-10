"""CLI/Commands - The `package` noun."""

import click

from ... import nouns, validators

package = nouns.noun(
    "package", aliases=["pkg"], help="Manage the packages in a repository."
)


def owner_repo_package_argument(f):
    return click.argument(
        "owner_repo_package",
        metavar="OWNER/REPO/PACKAGE",
        callback=validators.validate_owner_repo_package,
    )(f)
