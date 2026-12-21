"""CLI/Commands - `cloudsmith move`, deprecated for `cloudsmith package move`."""

from .. import nouns
from .main import main
from .package.move import move_package

move = nouns.deprecated_alias(
    main, "move", move_package, use="package move", since="1.33.0"
)
