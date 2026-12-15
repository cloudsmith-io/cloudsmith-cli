# Copyright 2026 Cloudsmith Ltd
"""Early access commands and options, as defined in VERSIONING.md."""

from dataclasses import dataclass

import click
from click.core import ParameterSource

from . import deprecation

LABEL = "[EARLY ACCESS]"
_DEFER_WARNING = "_cloudsmith_defer_early_access_warning"
_PENDING_WARNINGS = "_cloudsmith_pending_early_access_warnings"


@dataclass(frozen=True, kw_only=True)
class EarlyAccess:
    """A feature, how to name it in a warning and its first release."""

    id: str
    what: str
    since: str


EARLY_ACCESS: list[EarlyAccess] = []


def get(feature_id: str) -> EarlyAccess:
    """Look up a feature, failing on a misspelled id even in help text."""
    for entry in EARLY_ACCESS:
        if entry.id == feature_id:
            return entry
    raise KeyError(f"No early access feature with id {feature_id!r}")


def mark(feature_id: str):
    """Mark a Click command or group, above its command decorator."""
    entry = get(feature_id)

    def decorator(command):
        if not isinstance(command, EarlyAccessCommand):
            raise TypeError("Apply @mark above a Cloudsmith command or group decorator")
        command.early_access = entry
        return command

    return decorator


class EarlyAccessOption(click.Option):
    """An option whose help and warning refer to the same entry."""

    def __init__(self, *args, entry: EarlyAccess, help=None, **kwargs):
        super().__init__(*args, help=f"{LABEL} {help or ''}".rstrip(), **kwargs)
        self.entry = entry


def option(*param_decls, feature: str, **attrs):
    """Like click.option, with an early access label and a warning on use."""
    return click.option(
        *param_decls, cls=EarlyAccessOption, entry=get(feature), **attrs
    )


def warn(feature_id: str, ctx: click.Context | None = None) -> None:
    """Warn once when a command or option uses this feature."""
    entry = get(feature_id)
    ctx = ctx or click.get_current_context(silent=True)
    if ctx is not None and ctx.invoked_subcommand is not None:
        # A group callback may select a feature by value. Its child can
        # still request help or override the group's output format.
        ctx.meta.setdefault(_PENDING_WARNINGS, []).append(feature_id)
        return
    # Some commands always emit a protocol document. Authenticate also
    # accepts the legacy --json flag independently of -F.
    if ctx is not None and (
        _is_help(ctx)
        or getattr(ctx.command, "machine_readable", False)
        or ctx.params.get("json") is True
    ):
        return
    if deprecation.json_output_requested(ctx):
        return
    deprecation.warn_once(f"Warning: {entry.what} is in early access.", ctx=ctx)


def _is_help(ctx: click.Context) -> bool:
    """Bare cloudsmith and cloudsmith help render help from their callbacks."""
    from .commands.main import main

    if ctx.command is main:
        return not ctx.params.get("version")
    return (
        ctx.parent is not None
        and ctx.parent.command is main
        and ctx.command.name == "help"
    )


def _command_entry(ctx: click.Context | None) -> EarlyAccess | None:
    """The nearest mark wins, including one on an enclosing group."""
    while ctx is not None:
        entry = getattr(ctx.command, "early_access", None)
        if entry is not None:
            return entry
        ctx = ctx.parent
    return None


def defer_warning(callback):
    """Mark a wrapper that calls warn_for_command after it sets output options."""
    setattr(callback, _DEFER_WARNING, True)
    return callback


def warn_for_command(ctx: click.Context) -> None:
    """Warn for the leaf and supplied options once output settings are final."""
    if ctx.invoked_subcommand is not None:
        return
    # ctx.forward and ctx.invoke can enter another command's output
    # wrapper. Only warn for the command the user selected.
    if ctx.parent is not None and ctx.parent.invoked_subcommand is None:
        return
    for feature_id in ctx.meta.pop(_PENDING_WARNINGS, ()):
        warn(feature_id, ctx=ctx)
    entry = _command_entry(ctx)
    if entry is not None:
        warn(entry.id, ctx=ctx)

    current = ctx
    while current is not None:
        for param in current.command.params:
            if not isinstance(param, EarlyAccessOption):
                continue
            source = current.get_parameter_source(param.name)
            if source not in (None, ParameterSource.DEFAULT):
                warn(param.entry.id, ctx=ctx)
        current = current.parent


class EarlyAccessCommand(click.Command):
    """Label help and warn when the final command runs."""

    early_access: EarlyAccess | None = None

    def __init__(self, *args, machine_readable=False, **kwargs):
        super().__init__(*args, **kwargs)
        self.machine_readable = machine_readable

    def invoke(self, ctx):
        # This base follows click.Group, so invoked_subcommand is resolved.
        # Commands with common_cli_output_options warn after it sets ctx.color.
        if not getattr(self.callback, _DEFER_WARNING, False):
            warn_for_command(ctx)
        return super().invoke(ctx)

    def get_short_help_str(self, limit=45):
        # Click asks for short help in the group's context. The separate
        # "cloudsmith help" command renders its parent's help from a leaf.
        parent = click.get_current_context(silent=True)
        if parent is not None and not isinstance(parent.command, click.Group):
            parent = parent.parent
        if self.early_access is None and _command_entry(parent) is None:
            return super().get_short_help_str(limit)
        text = super().get_short_help_str(limit - len(LABEL) - 1)
        return f"{LABEL} {text}".rstrip()

    def format_help_text(self, ctx, formatter):
        if _command_entry(ctx) is not None:
            formatter.write_paragraph()
            with formatter.indentation():
                formatter.write_text(LABEL)
        super().format_help_text(ctx, formatter)
