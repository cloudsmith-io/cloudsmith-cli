"""CLI - Utilities."""

import json
import os
import platform
import sys
from contextlib import contextmanager
from datetime import date, datetime
from typing import TYPE_CHECKING

import click
from click.core import ParameterSource
from click_spinner import spinner

from ..core import utils as core_utils
from ..core.api.version import get_version as get_api_version
from ..core.pagination import PageInfo
from ..core.version import get_version as get_cli_version
from .table import make_table

if TYPE_CHECKING:
    from .config import Options


def make_user_agent(prefix=None):
    """Get a suitable user agent for identifying the CLI process."""
    prefix = (prefix or platform.platform(terse=1)).strip().lower()
    return f"cloudsmith-cli/{prefix} cli:{get_cli_version()} api:{get_api_version()}"


def pretty_print_list_info(
    num_results: int,
    page_info: PageInfo | None = None,
    suffix: str = "",
    page_all: bool = False,
) -> None:
    """Print information about list results."""
    if page_all:
        click.echo(f"Results: {num_results} {suffix}")
    elif page_info is not None and page_info.is_valid and num_results > 0:
        start, end = page_info.calculate_range(num_results)
        end = min(end, page_info.count)
        click.echo(
            f"Results: {start}-{end} ({num_results}) of {page_info.count} {suffix} "
            f"(page: {page_info.page}/{page_info.page_total}, page size: {page_info.page_size})"
        )
    else:
        click.echo(f"Results: {num_results} {suffix}")


def fmt_datetime(value):
    """Convert a datetime value to string."""
    if isinstance(value, (date, datetime)):
        return value.isoformat().replace("+00:00", "Z")
    return value


def fmt_bool(value):
    """Convert a boolean value to string."""
    if isinstance(value, bool):
        return str(value).lower()
    return value


def pretty_print_table(headers, rows, title=None):
    """Pretty print a table from headers and rows."""
    table = make_table(headers=headers, rows=rows)

    def pretty_print_row(styled, plain):
        """Pretty print a row."""
        click.secho(
            " | ".join(
                v + " " * (table.column_widths[k] - len(plain[k]))
                for k, v in enumerate(styled)
            )
        )

    if title:
        click.secho(title, fg="white", bold=True)
        click.secho("-" * 80, fg="yellow")

    pretty_print_row(table.headers, table.plain_headers)
    for k, row in enumerate(table.rows):
        pretty_print_row(row, table.plain_rows[k])


def rich_print_table(headers, rows, title=None, show_lines=False):
    """Rich table from headers and rows."""
    from rich.console import Console
    from rich.table import Table

    console = Console(width=(None if sys.stdout.isatty() else 1000))
    table = Table(title=title, show_lines=show_lines)

    for header in headers:
        if isinstance(header, dict):
            table.add_column(
                header.get("header", ""),
                justify=header.get("justify", "left"),
                style=header.get("style", "none"),
                no_wrap=header.get("no_wrap", False),
            )
        else:
            table.add_column(str(header))

    for row in rows:
        table.add_row(*row)

    console.print(table)


def print_rate_limit_info(opts, rate_info):
    """Tell the user when we're being rate limited."""
    if not rate_info:
        return

    show_info = (
        opts.always_show_rate_limit or rate_info.interval > opts.rate_limit_warning
    )

    if not show_info:
        return

    click.echo(err=True)
    click.secho(
        f"Throttling (rate limited) for: {click.style(str(rate_info.interval), reverse=True)} seconds ... ",
        err=True,
        reset=False,
    )


def json_serializer(obj):
    """JSON serializer for objects not serializable by default."""

    # convert date/datetime objects to strings
    if isinstance(obj, (datetime, date)):
        return fmt_datetime(obj)
    raise TypeError(f"Type {type(obj)} not serializable.")


def maybe_print_as_json(opts, data, page_info=None):
    """Maybe print data as JSON."""
    if opts.output not in ("json", "pretty_json"):
        return False

    # Attempt to convert the data to dicts (usually from API objects)
    try:
        data = data.to_dict()
    except AttributeError:
        pass

    if isinstance(data, list):
        for k, item in enumerate(data):
            try:
                data[k] = item.to_dict()
            except AttributeError:
                pass

    root = {"data": data}

    if page_info is not None and page_info.is_valid:
        meta = root["meta"] = {}
        meta["pagination"] = page_info.as_dict(num_results=len(data))

    try:
        if opts.output == "pretty_json":
            dump = json.dumps(root, indent=4, sort_keys=True, default=json_serializer)
        else:
            dump = json.dumps(root, sort_keys=True, default=json_serializer)
    except (TypeError, ValueError) as e:
        click.secho(f"Failed to convert to JSON: {e!s}", fg="red", err=True)
        return True

    click.echo(dump)
    return True


def maybe_truncate_string(data, max_len=50):
    """Maybe truncate a string"""
    if data is not None and len(data) > max_len:
        return data[: max_len - 3] + "..."
    return data


def maybe_truncate_list(data, max_len=5):
    """Maybe truncate list"""
    if data is not None and len(data) > max_len:
        return data[:max_len] + ["..."]
    return data


def maybe_unstyle_prompt(prompt, err=False):
    """Strip ANSI styling from a prompt when the target stream is not a TTY.

    As of click 8.4, ``click.prompt``/``click.confirm`` pass the prompt text
    straight to the (readline-backed) prompt function instead of routing it
    through ``echo()``. This means click's ``should_strip_ansi`` logic no
    longer fires for prompt text, so any ANSI codes baked into the prompt via
    ``click.style(..., bold=True)`` leak raw into non-TTY output (piped
    output, CI logs, captured streams). Restore the pre-8.4 behaviour by
    unstyling the prompt ourselves when the destination stream isn't a TTY.

    Applying ``click.unstyle`` to plain text is a harmless no-op.
    """
    stream = sys.stderr if err else sys.stdout
    if not stream.isatty():
        prompt = click.unstyle(prompt)
    return prompt


def confirm_operation(prompt, prefix=None, assume_yes=False, err=False):
    """Prompt the user for confirmation for dangerous actions."""
    if assume_yes:
        return True

    if prefix is None:
        prefix = click.style(
            "Are you {} certain you want to".format(
                click.style("absolutely", bold=True)
            )
        )

    # An explicit empty prefix asks the question on its own, without the
    # "Are you absolutely certain..." preamble.
    question = f"{prefix} {prompt}?" if prefix else f"{prompt}?"
    prompt = maybe_unstyle_prompt(question, err=err)

    answered = click.confirm(prompt, err=err)

    # click.confirm reads input via input() which relies on terminal line
    # discipline to echo typed characters. In non-TTY contexts (CI logs,
    # piped stdin, captured output) the answer is invisible next to the
    # prompt, so echo the resolved value explicitly.
    if not sys.stdin.isatty():
        click.echo("y" if answered else "N", err=err)

    if answered:
        return True

    click.echo(err=err)
    click.secho("OK, phew! Close call. :-)", fg="green", err=err)
    return False


def can_prompt():
    """Return True if a person can see a prompt and answer it.

    A prompt needs a terminal on stdin and stderr, and never appears in CI.
    """
    return not os.environ.get("CI") and sys.stdin.isatty() and sys.stderr.isatty()


def confirm_severe_operation(
    describe, *, allow_flag, allowed=False, assume_yes=False, err=False
):
    """Make the user type something before an action that can't be undone.

    The severe tier of Design Principle 7. `describe` returns a warning that
    says what the action does, and the text to type. It's only called to show
    the prompt, so it can look something up. `allowed` is the value of the
    command's `allow_flag` option, the only way to skip the question.
    `assume_yes` is the value of `-y/--yes`, which doesn't skip it. Add both
    options with `decorators.severe_confirmation_options`. Raises unless the
    user confirms, so the caller can go ahead when this returns.
    """
    if allowed:
        return

    if assume_yes:
        click.secho(
            f"Warning: -y/--yes doesn't confirm this. Use {allow_flag} instead.",
            fg="yellow",
            err=True,
        )

    if not can_prompt():
        raise click.UsageError(
            "This can't be undone, and there's no terminal to confirm it on. "
            f"Nothing was changed. To confirm it without a prompt, pass {allow_flag}."
        )

    warning, expected = describe()
    click.secho(warning, fg="yellow", err=err)
    prompt = maybe_unstyle_prompt(
        f"Type {click.style(expected, bold=True)} to confirm", err=err
    )
    while (typed := click.prompt(prompt, err=err).strip()) != expected:
        click.echo(f"You typed '{typed}', which doesn't match.", err=err)


@contextmanager
def maybe_spinner(opts):
    """Only activate the spinner if not in debug mode or using json output."""
    if (
        getattr(opts, "debug", False)
        or should_use_stderr(opts)
        or get_output_format(opts) in ("json", "pretty_json")
    ):
        # No spinner (debug logs / machine output must not be clobbered)
        yield
    else:
        with spinner() as spin:
            yield spin


def get_output_format(opts):
    """Get the output format from opts."""
    return getattr(opts, "output", None)


def _given_output_format(ctx, args):
    """Return the explicit format, using args while Click is still parsing."""
    if "output_format" not in ctx.params:
        return core_utils.output_format_in_argv(args)
    if ctx.get_parameter_source("output_format") in (ParameterSource.DEFAULT, None):
        return None
    return ctx.params["output_format"]


def json_output_requested(ctx: click.Context | None, args=None) -> bool:
    """Use the nearest explicit output format, inheriting from parent groups.

    Only the command being parsed can read its format from the pending args.
    Without a command declaring the option, fall back to the original argv.
    """
    has_option = False
    pending_args = args
    while ctx is not None:
        if any(param.name == "output_format" for param in ctx.command.params):
            has_option = True
            output = _given_output_format(ctx, pending_args)
            if output is not None:
                return output in core_utils.JSON_OUTPUT_FORMATS
        pending_args = ()
        ctx = ctx.parent
    return not has_option and core_utils.json_output_in_argv(args)


def should_use_stderr(opts):
    """Keep the existing CLI utility available using the shared output rule."""
    return core_utils.should_use_stderr(opts)


def echo_skipped_error(opts: "Options") -> None:
    """Tell the user that --skip-errors ignored the API error printed above."""
    click.secho(
        "Skipping error and moving on.", fg="yellow", err=should_use_stderr(opts)
    )


def maybe_print_status_json(opts, status_dict):
    """Maybe print a status dict as JSON."""
    return maybe_print_as_json(opts, status_dict)


def load_json_config_file(config_file, param_hint):
    """Load a JSON object from a config file argument.

    Raise ``click.BadParameter`` instead of an unhandled exception when the
    file isn't valid JSON or doesn't hold a JSON object.
    """
    try:
        config = json.load(config_file)
    except (ValueError, UnicodeDecodeError) as exc:
        raise click.BadParameter(f"Invalid JSON: {exc}", param_hint=param_hint)

    if not isinstance(config, dict):
        raise click.BadParameter(
            "The file must contain a JSON object.", param_hint=param_hint
        )

    return config
