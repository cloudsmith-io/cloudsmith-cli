"""CLI/Commands - `cloudsmith resync`, deprecated for `cloudsmith package resynchronize`."""

from .. import nouns
from .main import main
from .package.resynchronize import resynchronize_package

resync = nouns.deprecated_alias(
    main, "resync", resynchronize_package, use="package resynchronize", since="1.33.0"
)
