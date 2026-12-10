"""CLI/Commands - `metrics packages`, deprecated for `package metric list`."""

from ... import nouns
from ..package import list_package_metrics
from .command import metrics

USE = "package metric list"

usage = nouns.deprecated_alias(
    metrics, "packages", list_package_metrics, use=USE, since="1.33.0"
)
nouns.deprecated_alias(metrics, "pkgs", list_package_metrics, use=USE, since="1.33.0")
