"""CLI/Commands - `cloudsmith move`, deprecated for `cloudsmith package move`."""

import click

from .. import decorators, nouns, validators
from .main import main
from .package.move import move_package, run_move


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
@decorators.confirmation_option
@click.pass_context
def old_move(ctx, opts, **kwargs):
    # Unlike `package move`, this waits for the sync by default until 2.0.
    run_move(ctx, opts, **kwargs)


move = nouns.deprecated_alias(
    main,
    "move",
    move_package,
    use="package move",
    since="1.33.0",
    function=old_move,
    help=move_package.help,
)
