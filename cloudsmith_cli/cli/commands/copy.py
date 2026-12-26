"""CLI/Commands - `cloudsmith copy`, deprecated for `cloudsmith package copy`."""

import click

from .. import decorators, nouns, validators
from .main import main
from .package.copy import copy_package, run_copy


@decorators.common_cli_config_options
@decorators.common_cli_output_options
@decorators.common_package_action_options
@decorators.common_api_auth_options
@decorators.initialise_api
@click.argument(
    "owner_repo_package",
    metavar="OWNER/REPO/PACKAGE",
    callback=validators.validate_owner_repo_package,
)
@click.argument("destination", metavar="DEST")
@click.pass_context
def old_copy(ctx, opts, **kwargs):
    # Unlike `package copy`, this waits for the sync by default until 2.0.
    run_copy(ctx, opts, **kwargs)


copy = nouns.deprecated_alias(
    main,
    "copy",
    copy_package,
    use="package copy",
    since="1.33.0",
    function=old_copy,
    help=copy_package.help,
)
