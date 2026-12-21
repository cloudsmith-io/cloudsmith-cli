# Copyright 2026 Cloudsmith Ltd
"""CLI/Commands - `cloudsmith package`: the `package` noun and its verbs.

Importing this package declares only the noun. Each verb's module is
imported when that verb runs (see `noun.VERBS`), so other command modules
import a verb from its own module, such as `package.download`.
"""

from .noun import package

__all__ = ["package"]
