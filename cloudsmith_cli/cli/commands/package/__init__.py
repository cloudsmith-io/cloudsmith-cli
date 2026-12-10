"""CLI/Commands - `cloudsmith package`: the `package` noun and its verbs.

Importing this package registers every verb, so the lazy registry only
needs `cloudsmith_cli.cli.commands.package`. The names below are the ones
other command modules use, such as the deprecated alias in `download.py`.
"""

from .download import download_package
from .noun import owner_repo_package_argument, package

__all__ = [
    "download_package",
    "owner_repo_package_argument",
    "package",
]
