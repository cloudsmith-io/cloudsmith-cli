"""CLI/Commands - `cloudsmith vulnerabilities`, deprecated for `cloudsmith package vulnerability list`."""

import click

from .. import decorators, nouns
from .main import main
from .package.vulnerability import (
    list_vulnerabilities,
    show_vulnerabilities,
    vulnerability_options,
)


@decorators.common_cli_config_options
@decorators.common_cli_output_options
@decorators.common_api_auth_options
@decorators.initialise_api
@vulnerability_options
@click.option(
    "-A",
    "--show-assessment",
    is_flag=True,
    help="Show assessment with vulnerability details.",
)
@click.pass_context
def old_vulnerabilities(ctx, opts, **kwargs):
    """
    Retrieve vulnerability scan results for a package.

    Examples:

    \b
    # Display the vulnerability summary
    cloudsmith vulnerabilities myorg/repo/pkg_identifier

    \b
    # Display detailed vulnerability assessment
    cloudsmith vulnerabilities myorg/repo/pkg_identifier -A / --show-assessment
    """
    # Unlike `package vulnerability list`, this lists each one only with -A.
    show_vulnerabilities(ctx, opts, **kwargs)


vulnerabilities = nouns.deprecated_alias(
    main,
    "vulnerabilities",
    list_vulnerabilities,
    use="package vulnerability list",
    since="1.33.0",
    function=old_vulnerabilities,
)
