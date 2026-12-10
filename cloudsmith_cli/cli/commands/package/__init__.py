"""CLI/Commands - `cloudsmith package`: the `package` noun and its verbs.

Importing this package registers every verb, so the lazy registry only
needs `cloudsmith_cli.cli.commands.package`. The names below are the ones
other command modules use, such as the deprecated aliases in `tags.py`.
"""

from .download import download_package
from .list_ import list_packages
from .metadata import (
    add_metadata,
    list_metadata,
    package_metadata,
    remove_metadata,
    update_metadata,
)
from .noun import owner_repo_package_argument, package
from .tag import add_tags, list_tags, remove_tags, tag, update_tags
from .view import view_package

__all__ = [
    "add_metadata",
    "add_tags",
    "download_package",
    "list_metadata",
    "list_packages",
    "list_tags",
    "owner_repo_package_argument",
    "package",
    "package_metadata",
    "remove_metadata",
    "remove_tags",
    "tag",
    "update_metadata",
    "update_tags",
    "view_package",
]
