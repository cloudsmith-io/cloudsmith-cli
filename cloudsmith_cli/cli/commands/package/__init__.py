"""CLI/Commands - `cloudsmith package`: the `package` noun and its verbs.

Importing this package registers every verb, so the lazy registry only
needs `cloudsmith_cli.cli.commands.package`. The names below are the ones
other command modules use, such as the deprecated aliases in `tags.py`.
"""

from .copy import copy_package
from .delete import delete_package
from .dependency import dependency, list_dependencies
from .download import download_package
from .list_ import list_packages
from .metadata import (
    add_metadata,
    list_metadata,
    package_metadata,
    remove_metadata,
    update_metadata,
)
from .metric import list_package_metrics, metric
from .move import move_package
from .noun import owner_repo_package_argument, package
from .quarantine import quarantine_package, unquarantine_package
from .resynchronize import resynchronize_package
from .tag import add_tags, list_tags, remove_tags, tag, update_tags
from .view import view_package
from .vulnerability import list_vulnerabilities, vulnerability

__all__ = [
    "add_metadata",
    "add_tags",
    "copy_package",
    "delete_package",
    "dependency",
    "download_package",
    "list_dependencies",
    "list_metadata",
    "list_package_metrics",
    "list_packages",
    "list_tags",
    "list_vulnerabilities",
    "metric",
    "move_package",
    "owner_repo_package_argument",
    "package",
    "package_metadata",
    "quarantine_package",
    "remove_metadata",
    "remove_tags",
    "resynchronize_package",
    "tag",
    "unquarantine_package",
    "update_metadata",
    "update_tags",
    "view_package",
    "vulnerability",
]
