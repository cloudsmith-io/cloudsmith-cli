"""Tests that the lazy command registry matches the command modules.

The registry duplicates the command names and aliases that the modules
declare, so the CLI can resolve a command without importing every module.
These tests import every command module and compare the result with the
registry to catch drift.
"""

import importlib
import pkgutil

import click

from cloudsmith_cli.cli import commands, early_access
from cloudsmith_cli.cli.commands.main import main
from cloudsmith_cli.cli.commands.registry import LAZY_ALIASES, LAZY_COMMANDS


def import_every_command_module():
    prefix = commands.__name__ + "."
    for module_info in pkgutil.walk_packages(commands.__path__, prefix=prefix):
        importlib.import_module(module_info.name)


def test_registry_matches_registered_commands():
    import_every_command_module()
    assert set(main.commands) == set(LAZY_COMMANDS)


def test_registry_matches_registered_aliases():
    import_every_command_module()
    assert {name: list(aliases) for name, aliases in main.aliases.items()} == (
        LAZY_ALIASES
    )


def test_every_command_and_alias_resolves():
    ctx = main.make_context("cloudsmith", [], resilient_parsing=True)
    for name in list(LAZY_COMMANDS) + [a for al in LAZY_ALIASES.values() for a in al]:
        assert main.get_command(ctx, name) is not None, name


def test_every_command_supports_an_early_access_mark(monkeypatch):
    """Include dynamically generated commands without running their actions."""
    import_every_command_module()
    entry = early_access.EarlyAccess(id="test", what="Example", since="1.33.0")
    monkeypatch.setattr(
        early_access, "EARLY_ACCESS", [*early_access.EARLY_ACCESS, entry]
    )

    def check(command):
        monkeypatch.setattr(command, "early_access", None)
        early_access.mark(entry.id)(command)
        assert command.get_short_help_str().startswith(early_access.LABEL), command
        ctx = click.Context(command, info_name=command.name)
        formatter = ctx.make_formatter()
        command.format_help_text(ctx, formatter)
        assert early_access.LABEL in formatter.getvalue(), command
        if isinstance(command, click.Group):
            for child in command.commands.values():
                check(child)

    check(main)
