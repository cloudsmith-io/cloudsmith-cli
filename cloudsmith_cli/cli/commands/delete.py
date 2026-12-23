"""CLI/Commands - `cloudsmith delete`, deprecated for `cloudsmith package delete`."""

import click

from .. import decorators, nouns, utils, validators
from .main import main
from .package.delete import delete_confirmed_package, delete_package


@decorators.common_cli_config_options
@decorators.common_cli_output_options
@decorators.common_api_auth_options
@decorators.initialise_api
@click.argument(
    "owner_repo_package",
    metavar="OWNER/REPO/PACKAGE",
    callback=validators.validate_owner_repo_package,
)
@click.option(
    "-y",
    "--yes",
    default=False,
    is_flag=True,
    help="Assume yes as default answer to questions (this is dangerous!)",
)
@click.pass_context
def old_delete(ctx, opts, owner_repo_package, yes):
    """
    Delete a package from a repository.

    - OWNER/REPO/PACKAGE: Specify the OWNER namespace (i.e. user or org), the
    REPO name where the package is stored, and the PACKAGE name (slug) of the
    package itself. All separated by a slash.

      Example: 'your-org/awesome-repo/better-pkg'.
    """
    # Unlike `package delete`, -y still confirms this until 2.0.
    owner, repo, slug = owner_repo_package
    prompt = (
        f"delete the {click.style(slug, bold=True)} from "
        f"{click.style(owner, bold=True)}/{click.style(repo, bold=True)}"
    )
    use_stderr = utils.should_use_stderr(opts)
    if utils.confirm_operation(prompt, assume_yes=yes, err=use_stderr):
        delete_confirmed_package(ctx, opts, owner_repo_package)


delete = nouns.deprecated_alias(
    main,
    "delete",
    delete_package,
    use="package delete",
    since="1.33.0",
    function=old_delete,
)
