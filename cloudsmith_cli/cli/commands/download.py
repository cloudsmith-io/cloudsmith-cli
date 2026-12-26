"""CLI/Commands - `cloudsmith download`, deprecated for `cloudsmith package download`."""

import click

from .. import decorators, nouns
from .main import main
from .package.download import download_options, download_package, find_and_download


@decorators.common_cli_config_options
@decorators.common_cli_output_options
@decorators.common_api_auth_options
@decorators.initialise_api
@download_options
@click.option(
    "-y",
    "--yes",
    is_flag=True,
    help="Automatically select the best match when multiple packages are found.",
)
@click.pass_context
def old_download(ctx, opts, **kwargs):
    # Unlike `package download`, --yes still picks the best match until 2.0.
    find_and_download(ctx, opts, **kwargs)


download = nouns.deprecated_alias(
    main,
    "download",
    download_package,
    use="package download",
    since="1.33.0",
    function=old_download,
    help=download_package.help,
)
