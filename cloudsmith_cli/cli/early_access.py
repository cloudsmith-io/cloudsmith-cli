# Copyright 2026 Cloudsmith Ltd
"""Early access commands and options, as defined in VERSIONING.md."""

from dataclasses import dataclass

import click
from click.core import ParameterSource

from . import deprecation

LABEL = "[EARLY ACCESS]"
_DEFER_WARNING = "_cloudsmith_defer_early_access_warning"
_PENDING_WARNINGS = "_cloudsmith_pending_early_access_warnings"


@dataclass(frozen=True)
class _Mark:
    """An explicit command mark, optionally overriding the inferred name."""

    what: str | None


def mark(*, what: str | None = None):
    """Mark a Click command or group, above its command decorator."""

    def decorator(command):
        if not isinstance(command, EarlyAccessCommand):
            raise TypeError("Apply @mark above a Cloudsmith command or group decorator")
        command.early_access = _Mark(what)
        return command

    return decorator


class EarlyAccessOption(click.Option):
    """Label an option in help and use its long spelling in the warning."""

    def __init__(self, *args, what=None, help=None, **kwargs):
        super().__init__(*args, help=f"{LABEL} {help or ''}".rstrip(), **kwargs)
        self.spelling = _spelling(self)
        self.what = what or f"`{self.spelling}`"


def option(*param_decls, what: str | None = None, **attrs):
    """Like click.option, with an early access label and a warning on use."""
    return click.option(*param_decls, cls=EarlyAccessOption, what=what, **attrs)


def _spelling(param: click.Parameter) -> str:
    if isinstance(param, click.Option):
        return next((opt for opt in param.opts if opt.startswith("--")), param.opts[0])
    return param.human_readable_name


@dataclass(frozen=True)
class _Value:
    param: click.Parameter
    expected: str
    what: str

    @property
    def spelling(self):
        return f"{_spelling(self.param)} {self.expected}"

    def matches(self, ctx: click.Context) -> bool:
        """Compare like types without opening files or running user callbacks."""
        parsed = ctx.params.get(self.param.name)
        if parsed is None:
            return False
        if self.param.multiple:
            return any(self._matches_one(item, ctx) for item in parsed)
        return self._matches_one(parsed, ctx)

    def _matches_one(self, parsed, ctx: click.Context) -> bool:
        kind = self.param.type
        if isinstance(kind, click.Tuple):
            # A string may only be valid for one position of a mixed tuple.
            for part, item in zip(kind.types, parsed, strict=True):
                try:
                    if self._matches_scalar(part, item, ctx):
                        return True
                except click.BadParameter:
                    continue
            return False
        if isinstance(parsed, tuple):
            return any(self._matches_scalar(kind, item, ctx) for item in parsed)
        return self._matches_scalar(kind, parsed, ctx)

    def _matches_scalar(self, kind, parsed, ctx: click.Context) -> bool:
        expected: object = self.expected
        if isinstance(
            kind,
            (
                click.Choice,
                click.types.IntParamType,
                click.types.FloatParamType,
                click.types.BoolParamType,
                click.types.UUIDParameterType,
                click.DateTime,
            ),
        ):
            expected = kind.convert(self.expected, self.param, ctx)
        return parsed == expected


def value(parameter: str, expected: str, *, what: str | None = None):
    """Mark one choice of an option or argument by its Click parameter name."""

    def decorator(command):
        if not isinstance(command, EarlyAccessCommand):
            raise TypeError("Apply @value above the command or group decorator")
        param = next((p for p in command.params if p.name == parameter), None)
        if param is None:
            raise ValueError(f"No parameter {parameter!r} on {command.name}")
        choice = _Value(param, expected, what or f"`{_spelling(param)} {expected}`")
        command.early_access_values += (choice,)
        return command

    return decorator


def warn(what: str, ctx: click.Context | None = None) -> None:
    """Warn once for a feature, for example a particular argument value."""
    ctx = ctx or click.get_current_context(silent=True)
    if ctx is not None and ctx.invoked_subcommand is not None:
        # A group callback may select a feature by value. Its child can
        # still request help or override the group's output format.
        ctx.meta.setdefault(_PENDING_WARNINGS, []).append(what)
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
    deprecation.warn_once(f"Warning: {what} is in early access.", ctx=ctx)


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


def _command_mark(ctx: click.Context | None) -> tuple[click.Context, _Mark] | None:
    """The nearest mark wins, including one on an enclosing group."""
    while ctx is not None:
        entry = getattr(ctx.command, "early_access", None)
        if entry is not None:
            return ctx, entry
        ctx = ctx.parent
    return None


def _command_path(ctx: click.Context) -> str:
    """Use declared names, never aliases, abbreviated spellings or argument values."""
    if ctx.parent is None:
        return "cloudsmith"
    return f"{_command_path(ctx.parent)} {ctx.command.name}"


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
    for what in ctx.meta.pop(_PENDING_WARNINGS, ()):
        warn(what, ctx=ctx)
    if marked := _command_mark(ctx):
        owner, entry = marked
        warn(entry.what or f"`{_command_path(owner)}`", ctx=ctx)

    current = ctx
    while current is not None:
        for choice in getattr(current.command, "early_access_values", ()):
            if choice.param in current.command.get_params(current) and choice.matches(
                current
            ):
                warn(choice.what, ctx=ctx)
        for param in current.command.params:
            if not isinstance(param, EarlyAccessOption):
                continue
            source = current.get_parameter_source(param.name)
            if source not in (None, ParameterSource.DEFAULT):
                warn(param.what, ctx=ctx)
        current = current.parent


class EarlyAccessCommand(click.Command):
    """Label help and warn when the final command runs."""

    early_access: _Mark | None = None
    early_access_values: tuple[_Value, ...] = ()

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
        if self.early_access is None and _command_mark(parent) is None:
            return super().get_short_help_str(limit)
        text = super().get_short_help_str(limit - len(LABEL) - 1)
        return f"{LABEL} {text}".rstrip()

    def format_help_text(self, ctx, formatter):
        if _command_mark(ctx) is not None:
            formatter.write_paragraph()
            with formatter.indentation():
                formatter.write_text(LABEL)
        super().format_help_text(ctx, formatter)
        for choice in self.early_access_values:
            if choice.param not in self.get_params(ctx):
                continue
            formatter.write_paragraph()
            with formatter.indentation():
                formatter.write_text(f"{LABEL} {choice.spelling}")
