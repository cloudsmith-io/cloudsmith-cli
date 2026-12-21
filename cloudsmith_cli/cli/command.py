"""CLI - Group/Command classes."""

import importlib
from collections import OrderedDict

import click.exceptions
from click_didyoumean import DYMGroup

try:
    from click.utils import _PacifyFlushWrapper
except ImportError:  # click before 8.2
    from click.utils import PacifyFlushWrapper as _PacifyFlushWrapper

from ..core.certificate_errors import describe_certificate_error
from ..core.utils import JSON_OUTPUT_FORMATS, json_output_in_argv
from .early_access import EarlyAccessCommand
from .feature_gate import GatedGroupMixin
from .usage_capture import TrackedCommand, TrackingMixin, record_alias, record_prefix


def _is_json_output_requested(exception):
    """Determine if JSON output was requested, checking context and argv."""
    # Check context if available
    ctx = getattr(exception, "ctx", None)
    if ctx and ctx.params:
        fmt = ctx.params.get("output")
        if fmt in JSON_OUTPUT_FORMATS:
            return True

    # Fallback: check sys.argv for output format flags
    return json_output_in_argv()


def _is_debug_requested(args=None):
    """Determine if --debug was passed (the click context is gone by now).

    ``args`` are the arguments given to ``main``; click falls back to
    ``sys.argv`` when they are ``None``, so we do the same.
    """
    import sys

    if args is None:
        args = sys.argv[1:]
    return any(arg in ("-d", "--debug") for arg in args)


def _format_click_exception_as_json(exception):
    """Format a ClickException as a JSON error dict."""
    return {
        "detail": exception.format_message(),
        "meta": {
            "code": exception.exit_code,
            "description": "Usage Error",
        },
        "help": {
            "context": "Invalid usage",
            "hint": describe_certificate_error(exception)
            or "Check your command arguments/flags.",
        },
    }


def _echo_certificate_hint(exception):
    """Explain a TLS certificate failure behind ``exception`` on stderr."""
    hint = describe_certificate_error(exception)
    if hint:
        click.echo(f"Hint: {click.style(hint, fg='yellow')}", err=True)


class AliasGroup(TrackingMixin, GatedGroupMixin, DYMGroup, EarlyAccessCommand):
    """A command group with DYM, alias and lazy-subcommand support.

    ``lazy_commands`` maps a command name to the module that registers it.
    The module is imported on first use, which keeps startup fast because
    an invocation imports only the module of the invoked command.
    ``lazy_aliases`` supplies the alias map for those commands up front.
    """

    command_class = TrackedCommand

    def __init__(self, *args, **kwargs):
        lazy_commands = kwargs.pop("lazy_commands", None)
        lazy_aliases = kwargs.pop("lazy_aliases", None)
        super().__init__(*args, **kwargs)
        self.lazy_commands = dict(lazy_commands or {})
        self.aliases = OrderedDict()
        self.inverse = {}
        for name, aliases in (lazy_aliases or {}).items():
            self.aliases[name] = aliases
            for alias in aliases:
                self.inverse[alias] = name

    def resolve_command(self, ctx, args):
        if args and args[0] in self.inverse:
            record_alias(ctx, args[0])
        # Before DYM kicks in, check to see if the command prefix matches
        # exactly one command, then use that instead. Click lists every command
        # to build its suggestions, so this runs first to keep a unique prefix
        # from importing every lazy module.
        if args and not self._is_exact_name(args[0]):
            cmd_name = args[0]
            matched = self._prefix_matches(ctx, cmd_name)
            if (
                len(matched) == 1
                and len(cmd_name) > 1
                and self.get_command(ctx, matched[0]) is not None
            ):
                record_alias(ctx, "<prefix>")
                # The matched name starts with what was typed, so this slice
                # equals it but comes from a name defined in code.
                record_prefix(ctx, matched[0][: len(cmd_name)])
                args[0] = matched[0]
        return super().resolve_command(ctx, args)

    def _is_exact_name(self, name):
        return (
            name in self.commands or name in self.lazy_commands or name in self.inverse
        )

    def _prefix_matches(self, ctx, prefix):
        """Return the command names and aliases that start with `prefix`.

        Only the matching names are imported, to learn whether a lazy command
        is closed, so a prefix never loads every module.
        """
        names = set(self.commands) | set(self.lazy_commands) | set(self.inverse)
        matched = [name for name in sorted(names) if name.startswith(prefix)]
        if len(matched) > 1:
            matched = [c for c in matched if self.get_command(ctx, c) is not None]
        return matched

    def list_commands(self, ctx):
        # Registered commands arrive already filtered by their gates. A lazy
        # command has no gate to read until its module is imported, and listing
        # must not import them all (it runs for shell completion and typos), so
        # they are listed by name. Click skips a name whose `get_command`
        # returns None when it builds help or completions.
        commands = set(super().list_commands(ctx))
        commands.update(n for n in self.lazy_commands if n not in self.commands)
        commands = sorted(commands)

        if getattr(ctx, "showing_help", False):
            for k, v in enumerate(commands):
                try:
                    commands[k] = f"{v}|{'|'.join(self.aliases[v])}"
                except KeyError:
                    pass

            return commands

        for k, name in self.inverse.items():
            if name in commands:
                commands.append(k)

        return commands

    def get_command(self, ctx, cmd_name):
        if getattr(ctx, "showing_help", False) and "|" in cmd_name:
            cmd_name = cmd_name.split("|")[0]

        try:
            cmd_name = self.inverse[cmd_name]
        except KeyError:
            pass

        cmd = super().get_command(ctx, cmd_name)
        if cmd is None and cmd_name in self.lazy_commands:
            importlib.import_module(self.lazy_commands[cmd_name])
            cmd = super().get_command(ctx, cmd_name)
        return cmd

    def command(self, *args, **kwargs):
        def decorator(f):
            # pylint: disable=missing-docstring
            aliases = kwargs.pop("aliases", [])
            cmd = super(AliasGroup, self).command(*args, **kwargs)(f)

            if aliases:
                self.aliases[cmd.name] = aliases
                for alias in aliases:
                    self.inverse[alias] = cmd.name

            return cmd

        return decorator

    def group(self, *args, **kwargs):
        def decorator(f):
            # pylint: disable=missing-docstring
            aliases = kwargs.pop("aliases", [])
            cmd = super(AliasGroup, self).group(*args, **kwargs)(f)

            if aliases:
                self.aliases[cmd.name] = aliases
                for alias in aliases:
                    self.inverse[alias] = cmd.name

            return cmd

        return decorator

    def format_commands(self, ctx, formatter):
        ctx.showing_help = True
        return super().format_commands(ctx, formatter)

    def make_context(self, info_name, args, parent=None, **extra):
        """Show the documented name in usage without changing shell completion."""
        if parent is None and info_name in ("cloudsmith-cli", "cloudsmith-cli.exe"):
            info_name = "cloudsmith"
        return super().make_context(info_name, args, parent=parent, **extra)

    def _main_shell_completion(self, ctx_args, prog_name, complete_var=None):
        """Mark shell completion runs so usage telemetry ignores them.

        Click handles ``*_source`` before any context exists, so the
        ``resilient_parsing`` check in ``_finish_usage`` never sees it.
        """
        import os

        from . import usage_capture

        name = complete_var
        if name is None:
            # Same derivation as Click's own _main_shell_completion.
            name = prog_name.replace("-", "_").replace(".", "_")
            name = f"_{name}_COMPLETE".upper()
        if os.environ.get(name):
            usage_capture.mark_completion_run()
        return super()._main_shell_completion(ctx_args, prog_name, complete_var)

    def main(self, *args, **kwargs):
        """Override main to intercept exceptions and format as JSON if requested."""
        import sys
        import time

        from . import usage_capture

        original_standalone_mode = kwargs.get("standalone_mode", True)
        kwargs["standalone_mode"] = False
        usage = {"outcome": "unexpected_error", "exit_code": 1}
        depth = usage_capture.enter_run()
        started = time.monotonic()

        try:
            rv = super().main(*args, **kwargs)
            usage.update(
                outcome="success" if not rv else "error_exit",
                exit_code=(rv if isinstance(rv, int) else 1) if rv else 0,
            )
            return rv
        except click.exceptions.Abort:
            usage.update(outcome="aborted", exit_code=1)
            if not original_standalone_mode:
                raise
            click.echo("Aborted!", err=True)
            sys.exit(1)
        except click.exceptions.ClickException as e:
            usage.update(
                outcome=(
                    "usage_error"
                    if isinstance(e, click.exceptions.UsageError)
                    else "click_error"
                ),
                exit_code=e.exit_code,
            )
            if _is_json_output_requested(e):
                import json

                click.echo(json.dumps(_format_click_exception_as_json(e), indent=4))
                sys.exit(e.exit_code)

            if not original_standalone_mode:
                raise
            e.show()
            _echo_certificate_hint(e)
            sys.exit(e.exit_code)
        except BrokenPipeError:
            # Click does not catch a failed write in its Ctrl+C handler.
            usage.update(outcome="aborted", exit_code=1)
            if not original_standalone_mode:
                raise
            sys.stdout = _PacifyFlushWrapper(sys.stdout)
            sys.stderr = _PacifyFlushWrapper(sys.stderr)
            sys.exit(1)
        except SystemExit as e:
            code = e.code
            usage.update(
                exit_code=code if isinstance(code, int) else (0 if code is None else 1),
                outcome="success" if code in (0, None) else "error_exit",
            )
            raise
        except Exception as e:  # pylint: disable=broad-exception-caught
            # Anything reaching here is unexpected: click's own errors and
            # handled API errors (which exit via ctx.exit) are dealt with
            # above or never get this far.
            usage.update(outcome="unexpected_error", exit_code=1)
            if not original_standalone_mode:
                raise
            main_args = kwargs.get("args", args[0] if args else None)
            if _is_debug_requested(main_args):
                import traceback

                click.echo(traceback.format_exc(), err=True, nl=False)
            from ..core import telemetry

            # Reporting is silent: the user sees the same line either way.
            if _errors_allowed():
                telemetry.report_exception(e)
            click.echo(f"Error: {telemetry.format_exception_summary(e)}", err=True)
            _echo_certificate_hint(e)
            sys.exit(1)
        finally:
            _finish_usage(usage, started, nested=depth > 1)
            usage_capture.exit_run()


def _errors_allowed():
    """Whether the command's ``@telemetry.send`` policy allows error reports.

    The contexts are still recorded here (they are cleared in ``finally``).
    """
    try:
        from ..core.telemetry_common import Send
        from . import usage_capture

        return Send.ERRORS in usage_capture.current_policy()
    except Exception:  # pylint: disable=broad-exception-caught
        # A policy narrows reporting; if it cannot be read, fall back to the
        # default (the user's opt-outs are still checked by the reporter).
        return True


def _finish_usage(usage, started, *, nested):
    """Hand the run to usage telemetry; never raises, never prints."""
    try:
        import time

        from ..core.usage import run
        from . import usage_capture

        meta = usage_capture.current_root_meta() or {}
        contexts = meta.get(usage_capture.META_KEY, {}).get("contexts", [])
        # Shell completion parses with resilient_parsing (or, for the
        # *_source script, not at all); never report it.
        completing = usage_capture.is_completion_run() or any(
            getattr(c, "resilient_parsing", False) for c in contexts
        )
        facts = usage_capture.collect_facts(
            meta,
            outcome=usage["outcome"],
            exit_code=usage["exit_code"],
            duration_ms=int((time.monotonic() - started) * 1000),
            nested=nested or completing,
        )
        if facts.api_status is not None and facts.outcome == "error_exit":
            facts.outcome = "api_error"
        run.finish(facts)
    except BaseException:  # pylint: disable=broad-exception-caught
        return
