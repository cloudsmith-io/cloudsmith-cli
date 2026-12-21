"""CLI/Commands - `cloudsmith download`, deprecated for `cloudsmith package download`."""

from .. import nouns
from .main import main
from .package.download import download_package

download = nouns.deprecated_alias(
    main, "download", download_package, use="package download", since="1.33.0"
)
