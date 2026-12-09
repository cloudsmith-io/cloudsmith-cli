# Copyright 2026 Cloudsmith Ltd

"""CLI - Version gates for commands and options.

A gate keeps a feature hidden until a release, and optionally removes it again
in a later one, so work can merge to master long before it ships. The range is
half-open and uses only the major and minor numbers: ``since="1.33"`` opens at
1.33.0, and ``until="2.0"`` closes at 2.0.0.

The version a gate is checked against is the version of the build. A build
between two tags reports a development version of the *previous* release, such
as 1.32.1.dev3, so a feature gated ``since="1.33"`` stays hidden there. Set
`FEATURE_VERSION_ENVVAR` to try such a feature before it is released.
"""

import functools
import os
import re
from dataclasses import dataclass

import click

# Not `core.version.parse_version`: that loads semver, which the credential
# helpers must not pay for on every package-manager request.
from ..core import version as core_version

#: Pretend the build is this version when checking gates. Takes ``MAJOR.MINOR``
#: or a full version.
FEATURE_VERSION_ENVVAR = "CLOUDSMITH_FEATURE_VERSION"

MajorMinor = tuple[int, int]

_MAJOR_MINOR_RE = re.compile(r"^(\d+)\.(\d+)$")
#: ``MAJOR.MINOR`` or a full version after it, such as 1.33.1.dev2+gabc123.
_VERSION_RE = re.compile(r"^(\d+)\.(\d+)(?:\.\d+\S*)?$")


def parse_major_minor(text: str) -> MajorMinor:
    """Parse a gate bound such as ``"1.33"``. Raises ValueError otherwise."""
    match = _MAJOR_MINOR_RE.match(text.strip()) if isinstance(text, str) else None
    if not match:
        raise ValueError(f"{text!r} is not a MAJOR.MINOR version such as '1.33'")
    return int(match[1]), int(match[2])


def _version_to_major_minor(text: str) -> MajorMinor:
    """Reduce ``MAJOR.MINOR`` or a full SemVer / PEP 440 version to its parts."""
    match = _VERSION_RE.match(text.strip())
    if not match:
        raise ValueError(f"{text!r} is not a version such as '1.33' or '1.33.0'")
    return int(match[1]), int(match[2])


@functools.lru_cache(maxsize=1)
def _build_major_minor() -> MajorMinor:
    """Return the major and minor of this build. 0.0 when the build has none."""
    try:
        return _version_to_major_minor(core_version.get_version())
    except ValueError:
        # A checkout with no tag reports 0.1.devN+g<sha>, which has no patch.
        return 0, 0


def reset_cache() -> None:
    """Forget the build version. For tests that change what the build reports."""
    _build_major_minor.cache_clear()


def current_gate_version() -> MajorMinor:
    """Return the version that gates are checked against."""
    override = os.environ.get(FEATURE_VERSION_ENVVAR, "").strip()
    if not override:
        return _build_major_minor()
    try:
        return _version_to_major_minor(override)
    except ValueError as exc:
        raise click.ClickException(
            f"Invalid {FEATURE_VERSION_ENVVAR}={override!r}: expected a version "
            f"such as '1.33' or '1.33.0'."
        ) from exc


@dataclass(frozen=True)
class FeatureGate:
    """The releases a command or option exists in: ``since <= version < until``.

    Either bound can be left out. `since` and `until` are ``"MAJOR.MINOR"``.
    """

    since: str | None = None
    until: str | None = None

    def __post_init__(self):
        if self.since is None and self.until is None:
            raise ValueError("A feature gate needs `since`, `until` or both")
        lower = parse_major_minor(self.since) if self.since is not None else None
        upper = parse_major_minor(self.until) if self.until is not None else None
        if lower is not None and upper is not None and lower >= upper:
            raise ValueError(
                f"`since` ({self.since}) must be earlier than `until` ({self.until})"
            )

    def is_open(self, version: MajorMinor | None = None) -> bool:
        """Tell whether the feature exists in `version` (default: this build)."""
        if version is None:
            version = current_gate_version()
        if self.since is not None and version < parse_major_minor(self.since):
            return False
        return self.until is None or version < parse_major_minor(self.until)


def gate(since: str | None = None, until: str | None = None):
    """Hide a command or group outside ``since <= version < until``.

    Apply it above the command decorator, so it receives the command::

        @gate(since="1.33")
        @main.command()
        def frobnicate(): ...

    A closed command is missing from help and shell completion, and invoking it
    fails with click's "No such command".
    """
    feature_gate = FeatureGate(since=since, until=until)

    def decorator(cmd):
        if not isinstance(cmd, click.Command):
            raise TypeError(
                "@gate must be applied above the click command decorator, "
                f"not to {cmd!r}"
            )
        cmd.feature_gate = feature_gate
        return cmd

    return decorator


class GatedOption(click.Option):
    """An option that exists only while its `feature_gate` is open."""

    def __init__(self, *args, feature_gate: FeatureGate, **kwargs):
        super().__init__(*args, **kwargs)
        self.feature_gate = feature_gate

    def get_default(self, ctx, call=True):
        # `ctx.invoke` and `ctx.forward` fill a missing value from here, not
        # from parsing, so a closed option must ignore configuration here too.
        if self.feature_gate.is_open():
            return super().get_default(ctx, call=call)
        saved, ctx.default_map = ctx.default_map, None
        try:
            return super().get_default(ctx, call=call)
        finally:
            ctx.default_map = saved


def gate_option(
    *param_decls, since: str | None = None, until: str | None = None, **attrs
):
    """Like `click.option`, but the option exists only in ``since <= v < until``.

    A closed option is missing from help and shell completion, and using it
    fails with click's "No such option". The command callback still receives
    it, with the option's default, so its signature does not change.
    """
    attrs["cls"] = GatedOption
    attrs["feature_gate"] = FeatureGate(since=since, until=until)
    return click.option(*param_decls, **attrs)


def command_is_open(cmd: click.Command) -> bool:
    """Tell whether `cmd` has no gate, or its gate is open."""
    feature_gate = getattr(cmd, "feature_gate", None)
    return feature_gate is None or feature_gate.is_open()


def _param_is_open(param: click.Parameter) -> bool:
    return not isinstance(param, GatedOption) or param.feature_gate.is_open()


def _default_value(param: click.Option, ctx: click.Context):
    """Return what the callback gets for `param` when it was not given.

    The declared default is cast the way click casts an open option.
    `GatedOption.get_default` ignores ``ctx.default_map`` while closed.
    """
    value = param.get_default(ctx)
    # Click 8.3+ marks "no default" with a sentinel instead of None.
    if value is getattr(click.core, "UNSET", object()):
        value = None
    return param.type_cast_value(ctx, value)


class GatedMixin:
    """Command mixin that drops the options whose gate is closed.

    Dropping them in `get_params` keeps parsing, help and completion in
    agreement, and click reports a closed option as unknown.
    """

    def get_params(self, ctx):
        return [p for p in super().get_params(ctx) if _param_is_open(p)]

    def parse_args(self, ctx, args):
        result = super().parse_args(ctx, args)
        # The callback expects every option, so give it the default of each
        # option that was dropped.
        for param in self.params:
            if (
                isinstance(param, GatedOption)
                and param.expose_value
                and param.name
                and param.name not in ctx.params
                and not param.feature_gate.is_open()
            ):
                ctx.params[param.name] = _default_value(param, ctx)
        return result


class GatedGroupMixin(GatedMixin):
    """Group mixin that treats a command whose gate is closed as missing."""

    def get_command(self, ctx, cmd_name):
        cmd = super().get_command(ctx, cmd_name)
        if cmd is not None and not command_is_open(cmd):
            return None
        return cmd

    def list_commands(self, ctx):
        return [
            name
            for name in super().list_commands(ctx)
            # A lazy command is not registered until imported; AliasGroup
            # lists it and `get_command` hides it if it turns out closed.
            if name not in self.commands or command_is_open(self.commands[name])
        ]

    def resolve_command(self, ctx, args):
        try:
            return super().resolve_command(ctx, args)
        except click.exceptions.UsageError as exc:
            # Click 8.5 suggests from every registered command, closed or not.
            possibilities = getattr(exc, "possibilities", None)
            if possibilities:
                # Check only the suggestions, so a lazy command is imported
                # only when it was suggested.
                exc.possibilities = [
                    p for p in possibilities if self.get_command(ctx, p) is not None
                ]
            raise
