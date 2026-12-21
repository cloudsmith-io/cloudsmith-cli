"""CLI/Commands - Import all metric commands."""

import click

from ... import command, decorators, nouns
from ...feature_gate import gate
from ..main import main


@gate(until=nouns.REMOVAL_GATE)
@main.group(cls=command.AliasGroup, name="metrics", aliases=[], hidden=True)
@decorators.common_cli_config_options
@decorators.common_cli_output_options
@decorators.common_api_auth_options
@decorators.initialise_api
@click.pass_context
def metrics(ctx, opts):  # pylink: disable=unused-argument
    """
    Deprecated: use `cloudsmith package metric list` or `cloudsmith
    entitlement-token metric list` instead. It will be removed in version 2.0.0.
    """
