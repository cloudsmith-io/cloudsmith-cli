"""CLI/Commands - `cloudsmith dependencies`, deprecated for `cloudsmith package dependency list`."""

from .. import nouns
from .main import main
from .package.dependency import list_dependencies

dependencies = nouns.deprecated_alias(
    main,
    "dependencies",
    list_dependencies,
    use="package dependency list",
    since="1.33.0",
)
