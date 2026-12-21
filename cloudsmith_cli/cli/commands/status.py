"""CLI/Commands - `cloudsmith status`, deprecated for `cloudsmith package view`."""

from .. import nouns
from .main import main
from .package.view import view_package

status = nouns.deprecated_alias(
    main, "status", view_package, use="package view", since="1.33.0"
)
