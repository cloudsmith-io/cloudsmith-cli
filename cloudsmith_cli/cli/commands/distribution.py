# Copyright 2026 Cloudsmith Ltd
"""CLI/Commands - `cloudsmith distribution`."""

from operator import itemgetter

import click

from ...core.api.distros import list_distros
from ...core.api.packages import get_package_format_names_with_distros
from .. import nouns, utils
from ..exceptions import handle_api_exceptions
from ..utils import maybe_spinner

distribution = nouns.noun(
    "distribution",
    aliases=["distro"],
    help="See the distributions that packages can be uploaded for.",
)


@distribution.verb("list")
@click.argument(
    "package-format",
    default=None,
    required=False,
    type=click.Choice(get_package_format_names_with_distros()),
)
@click.pass_context
def list_distributions(ctx, opts, package_format):
    """
    List available distributions.

    - PACKAGE_FORMAT: Only list the distributions of this package format.

    Full CLI example:

      $ cloudsmith distribution list deb
    """
    # Use stderr for messages if the output is something else (e.g.  # JSON)
    use_stderr = utils.should_use_stderr(opts)

    if not use_stderr:
        click.echo("Getting list of distributions ... ", nl=False, err=use_stderr)

    context_msg = "Failed to get list of distributions!"
    with (
        handle_api_exceptions(ctx, opts=opts, context_msg=context_msg),
        maybe_spinner(opts),
    ):
        distros_ = list_distros(package_format=package_format)

    if not use_stderr:
        click.secho("OK", fg="green", err=use_stderr)

    if utils.maybe_print_as_json(opts, distros_):
        return

    headers = ["Distro", "Release", "Format", "Distro / Release (Identifier)"]
    if package_format:
        headers.remove("Format")

    rows = []
    for distro in sorted(distros_, key=itemgetter("slug")):
        if not distro["versions"]:
            continue

        for release in sorted(distro["versions"], key=itemgetter("slug")):
            row = [
                click.style(distro["name"], fg="cyan"),
                click.style(release["name"], fg="yellow"),
                click.style(distro["format"], fg="blue"),
                "{distro}/{release}".format(
                    distro=click.style(distro["slug"], fg="magenta"),
                    release=click.style(release["slug"], fg="green"),
                ),
            ]

            if package_format:
                row.pop(2)  # Remove format column

            rows.append(row)

    if distros_:
        click.echo()
        utils.pretty_print_table(headers, rows)

    click.echo()

    num_results = sum(
        1 for distro in distros_ for release in distro["versions"] if release
    )
    list_suffix = "distribution release%s" % ("s" if num_results != 1 else "")
    utils.pretty_print_list_info(num_results=num_results, suffix=list_suffix)
