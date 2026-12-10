"""CLI/Commands - `cloudsmith vulnerabilities`, deprecated for `cloudsmith package vulnerability list`."""

from .. import nouns
from .main import main
from .package.vulnerability import list_vulnerabilities

vulnerabilities = nouns.deprecated_alias(
    main,
    "vulnerabilities",
    list_vulnerabilities,
    use="package vulnerability list",
    since="1.33.0",
)
