"""CLI/Commands - `cloudsmith copy`, deprecated for `cloudsmith package copy`."""

from .. import nouns
from .main import main
from .package import copy_package

copy = nouns.deprecated_alias(
    main, "copy", copy_package, use="package copy", since="1.33.0"
)
