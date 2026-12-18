# Copyright 2026 Cloudsmith Ltd
"""CLI/Commands - The `package` noun."""

import click

from ... import nouns, validators

#: The module that registers each verb (or nested noun), imported only when
#: that verb runs. `test_lazy_commands.py` checks it against the modules.
VERBS = {
    "download": "download",
    "tag": "tag",
    "list": "list_",
    "view": "view",
    "metadata": "metadata",
    "copy": "copy",
    "delete": "delete",
    "move": "move",
    "resynchronize": "resynchronize",
    "quarantine": "quarantine",
    "unquarantine": "quarantine",
    "dependency": "dependency",
    "vulnerability": "vulnerability",
    "metric": "metric",
}

#: The aliases of each verb, so they resolve before its module is imported.
VERB_ALIASES = {
    "resynchronize": ["resync"],
    "vulnerability": ["vuln"],
}

package = nouns.noun(
    "package",
    aliases=["pkg"],
    help="Manage the packages in a repository.",
    verbs={verb: f"{__package__}.{module}" for verb, module in VERBS.items()},
    verb_aliases=VERB_ALIASES,
)


def owner_repo_package_argument(f):
    return click.argument(
        "owner_repo_package",
        metavar="OWNER/REPO/PACKAGE",
        callback=validators.validate_owner_repo_package,
    )(f)
