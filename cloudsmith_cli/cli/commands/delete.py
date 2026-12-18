"""CLI/Commands - `cloudsmith delete`, deprecated for `cloudsmith package delete`."""

from .. import nouns
from .main import main
from .package.delete import delete_package

delete = nouns.deprecated_alias(
    main, "delete", delete_package, use="package delete", since="1.33.0"
)
