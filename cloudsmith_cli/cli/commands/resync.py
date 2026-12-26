"""CLI/Commands - `cloudsmith resync`, deprecated for `cloudsmith package resynchronize`."""

import click

from .. import decorators, nouns, validators
from .main import main
from .package.resynchronize import resynchronize_package, run_resync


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
@click.pass_context
def old_resync(ctx, opts, **kwargs):
    # Unlike `package resynchronize`, this waits for the sync by default until 2.0.
    run_resync(ctx, opts, **kwargs)


resync = nouns.deprecated_alias(
    main,
    "resync",
    resynchronize_package,
    use="package resynchronize",
    since="1.33.0",
    function=old_resync,
    help=resynchronize_package.help,
)
