"""CLI/Commands - Get an API token."""

import click
import cloudsmith_api
import semver

from ...core.api.rates import get_rate_limits
from ...core.api.status import get_status
from ...core.api.version import get_version as get_api_version_info
from .. import command, decorators, utils
from ..exceptions import handle_api_exceptions
from ..utils import maybe_spinner
from .main import main


@main.group(cls=command.AliasGroup)
@decorators.common_cli_config_options
@decorators.common_cli_output_options
@decorators.common_api_auth_options
@click.pass_context
def check(ctx, opts):  # pylint: disable=unused-argument
    """Check rate limits and service status."""


@check.command(aliases=["limits"])
@decorators.common_cli_config_options
@decorators.common_cli_output_options
@decorators.initialise_api
@click.pass_context
def rates(ctx, opts):
    """Check current API rate limits."""
    use_stderr = utils.should_use_stderr(opts)
    click.echo("Retrieving rate limits ... ", nl=False, err=use_stderr)

    context_msg = "Failed to retrieve status!"
    with (
        handle_api_exceptions(ctx, opts=opts, context_msg=context_msg),
        maybe_spinner(opts),
    ):
        resources_limits = get_rate_limits()

    click.secho("OK", fg="green", err=use_stderr)

    if utils.maybe_print_as_json(opts, resources_limits):
        return

    headers = ["Resource", "Throttled", "Remaining", "Interval (Seconds)", "Reset"]

    rows = []
    for resource, limits in resources_limits.items():
        rows.append(
            [
                click.style(resource, fg="cyan"),
                click.style(
                    "Yes" if limits.throttled else "No",
                    fg="red" if limits.throttled else "green",
                ),
                "{remaining}/{limit}".format(
                    remaining=click.style(str(limits.remaining), fg="yellow"),
                    limit=click.style(str(limits.limit), fg="yellow"),
                ),
                click.style(str(limits.interval), fg="blue"),
                click.style(str(limits.reset), fg="magenta"),
            ]
        )

    if resources_limits:
        click.echo()
        utils.pretty_print_table(headers, rows)

    click.echo()

    num_results = len(resources_limits)
    list_suffix = "resource%s" % ("s" if num_results != 1 else "")
    utils.pretty_print_list_info(num_results=num_results, suffix=list_suffix)


@check.command()
@decorators.common_cli_config_options
@decorators.common_cli_output_options
@decorators.initialise_api
@click.pass_context
def service(ctx, opts):
    """Check the status of the Cloudsmith service."""
    use_stderr = utils.should_use_stderr(opts)
    click.echo("Retrieving service status ... ", nl=False, err=use_stderr)

    context_msg = "Failed to retrieve status!"
    with (
        handle_api_exceptions(ctx, opts=opts, context_msg=context_msg),
        maybe_spinner(opts),
    ):
        status, version = get_status(with_version=True)

    click.secho("OK", fg="green", err=use_stderr)

    config = cloudsmith_api.Configuration()

    data = {
        "endpoint": config.host,
        "status": status,
        "version": version,
    }

    if utils.maybe_print_as_json(opts, data):
        return

    click.echo()
    click.echo(f"The service endpoint is: {click.style(config.host, bold=True)}")
    click.echo(f"The service status is:   {click.style(status, bold=True)}")
    click.echo(
        f"The service version is:  {click.style(version, bold=True)} ",
        nl=False,
    )

    api_version = get_api_version_info()

    try:
        service_version = semver.Version.parse(version)
    except (TypeError, ValueError):
        # A proxy or another API host can send a version such as "1.0", or none.
        click.secho("(unknown)", fg="yellow")

        click.echo()
        click.secho(
            "Cannot compare the service version with the API library used by this "
            f"CLI tool: {click.style(str(api_version), bold=True)}",
            fg="yellow",
        )
        return

    if service_version.compare(api_version) > 0:
        click.secho("(maybe out-of-date)", fg="yellow")

        click.echo()
        click.secho(
            f"The API library used by this CLI tool is built against service version: {click.style(api_version, bold=True)}",
            fg="yellow",
        )
    else:
        click.secho("(up-to-date)", fg="green")

        click.echo()
        click.secho("The API library used by this CLI tool is up-to-date.", fg="green")
