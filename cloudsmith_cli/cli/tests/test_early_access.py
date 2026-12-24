# Copyright 2026 Cloudsmith Ltd
"""Early access help and warnings across Click groups, commands and options."""

import click
import pytest
from click.testing import CliRunner

from .. import deprecation, early_access
from ..command import AliasGroup
from ..decorators import common_cli_output_options
from ..feature_gate import FEATURE_VERSION_ENVVAR, gate, gate_option
from ..usage_capture import TrackedGroup


@pytest.fixture
def cli(telemetry_config_dir):
    @click.group(cls=AliasGroup)
    @common_cli_output_options
    def root(opts):
        pass

    @early_access.mark()
    @early_access.value("layout", "wide")
    @root.group(cls=AliasGroup, aliases=["ex"], short_help="Try it.")
    @early_access.option("--preview", is_flag=True)
    @click.option("--layout")
    def example(preview, layout):
        pass

    @example.group(cls=TrackedGroup, invoke_without_command=True)
    def nested():
        pass

    @nested.command()
    @common_cli_output_options
    def run(opts):
        """Run this example."""
        click.echo(opts.output)

    @early_access.mark()
    @example.command(name="list", aliases=["ls"], help="List examples.")
    @click.option("--json", is_flag=True)
    def list_items(json):
        click.echo("{}" if json else "done")

    @root.command()
    @early_access.option("-n", "--limit", type=int, default=10, help="Page size.")
    @common_cli_output_options
    def stable(opts, limit):
        click.echo(opts.output)

    return root


def invoke(cli, args, **kwargs):
    result = CliRunner().invoke(cli, args, catch_exceptions=False, **kwargs)
    assert result.exit_code == 0, result.output
    return result


@pytest.mark.parametrize(
    "args, subjects",
    [
        ("stable", []),
        ("stable -n 10", ["--limit"]),
        ("stable --limit 10 -F json", []),
        ("example nested", ["cloudsmith example"]),
        ("example nested run", ["cloudsmith example"]),
        ("ex ls", ["cloudsmith example list"]),
        ("example list --json", []),
        ("example --preview nested run", ["cloudsmith example", "--preview"]),
        ("example --preview nested run --help", []),
        ("example --preview nested run -F pretty_json", []),
        ("example --layout wide nested run -F json", []),
        ("-F json example nested run", []),
        (
            "-F pretty_json ex --layout wide nested run -F pretty",
            ["cloudsmith example", "--layout wide"],
        ),
    ],
)
def test_final_command_decides_warnings(cli, args, subjects):
    result = invoke(cli, args, env={deprecation.SUPPRESS_ENVVAR: "1"})
    assert result.stderr == "".join(
        f"Warning: `{name}` is in early access.\n" for name in subjects
    )
    assert "Warning:" not in result.stdout


@pytest.mark.parametrize(
    "args, label",
    [
        ("--help", "Try it."),
        ("example --help", "List examples."),
        ("example nested --help", "Run this example."),
        ("example nested run --help", ""),
        ("stable --help", "Page size."),
    ],
)
def test_help_labels(cli, args, label):
    result = invoke(cli, args)
    assert f"[EARLY ACCESS] {label}".rstrip() in result.stdout
    assert result.stderr == ""


@pytest.mark.parametrize("root,leaf", [("always", "never"), ("never", "always")])
def test_leaf_color_controls_warnings(cli, root, leaf):
    args = f"--color {root} example --preview nested run --color {leaf}"
    result = invoke(cli, args, color=True)
    assert result.stdout == "pretty\n"
    assert result.stderr.count("is in early access") == 2
    assert ("\x1b[" in result.stderr) == (leaf == "always")


def test_completion_is_silent(cli):
    env = {
        "_ROOT_COMPLETE": "bash_complete",
        "COMP_WORDS": "root ex --",
        "COMP_CWORD": "2",
    }
    result = invoke(cli, "", env=env)
    assert "--preview" in result.stdout
    assert "Warning:" not in result.output


def test_shared_name_warns_once_per_run_and_never_on_forward(cli):
    @early_access.mark(what="Report export")
    @cli.command()
    @early_access.option("--pdf", what="Report export", is_flag=True)
    @common_cli_output_options
    def export(opts, pdf):
        pass

    @cli.command()
    @click.pass_context
    def source(ctx):
        ctx.forward(export)

    assert invoke(cli, "source").stderr == ""
    expected = "Warning: Report export is in early access.\n"
    assert invoke(cli, "export").stderr == expected
    assert invoke(cli, "export --pdf").stderr == expected


@pytest.mark.parametrize(
    "group,name",
    [("domains", "list"), ("mcp", "start")]
    + [
        ("credential-helper", n) for n in sorted(deprecation.CREDENTIAL_HELPER_RUNTIMES)
    ],
)
def test_machine_readable_commands_are_quiet(group, name, monkeypatch):
    from ..commands.main import main

    parent = main.get_command(click.Context(main), group)
    command = parent.commands[name]
    monkeypatch.setattr(parent, "early_access", None)
    early_access.mark()(parent)
    monkeypatch.setattr(parent, "callback", None)
    monkeypatch.setattr(command, "params", [])
    monkeypatch.setattr(command, "callback", lambda: click.echo("{}"))
    result = invoke(parent, name)
    assert result.stdout == "{}\n"
    assert result.stderr == ""


@pytest.mark.parametrize("args", ["", "help", "--help"])
def test_marked_root_help_is_quiet(args, monkeypatch, telemetry_config_dir):
    from ..commands.main import main

    monkeypatch.setattr(main, "early_access", None)
    early_access.mark()(main)
    result = invoke(main, args, env={"CI": "1"})
    assert "[EARLY ACCESS]" in result.stdout
    assert "is in early access" not in result.stderr


def test_invalid_declarations(cli):
    for decorator in (early_access.mark(), early_access.value("limit", "10")):
        with pytest.raises(TypeError, match="above"):
            decorator(lambda: None)
    with pytest.raises(ValueError, match="unknown"):
        early_access.value("unknown", "raw")(cli)


def test_gates_control_labels_and_warnings(cli, monkeypatch):
    @gate(since="1.33")
    @early_access.mark()
    @cli.command()
    def upcoming():
        """Upcoming command."""

    @early_access.value("layout", "wide")
    @cli.command()
    @gate_option("--layout", since="1.33", default="wide")
    def render(layout):
        pass

    for version, visible in [("1.32", False), ("1.33", True)]:
        monkeypatch.setenv(FEATURE_VERSION_ENVVAR, version)
        root_help = invoke(cli, "--help").stdout
        render_help = invoke(cli, "render --help").stdout
        assert ("[EARLY ACCESS] Upcoming command." in root_help) == visible
        assert ("[EARLY ACCESS] --layout wide" in render_help) == visible
        assert ("`--layout wide`" in invoke(cli, "render").stderr) == visible


def test_repeated_values_and_variadic_arguments(cli):
    @early_access.value("layout", "wide")
    @early_access.value("kinds", "raw", what="Raw reports")
    @cli.command()
    @click.option("--layout", multiple=True)
    @click.argument("kinds", nargs=-1)
    def render(layout, kinds):
        pass

    help_text = invoke(cli, "render --help").stdout
    assert "[EARLY ACCESS] --layout wide" in help_text
    assert "[EARLY ACCESS] KINDS raw" in help_text
    assert invoke(cli, "render --layout wider straw").stderr == ""
    args = "render --layout standard --layout wide --layout wide summary raw raw"
    assert invoke(cli, args).stderr == (
        "Warning: Raw reports is in early access.\n"
        "Warning: `--layout wide` is in early access.\n"
    )
    assert invoke(cli, f"-F json {args}").stderr == ""


SIZE = click.Choice(["Small", "Wide"], case_sensitive=False)


@pytest.mark.parametrize(
    "attrs, expected, other, matching",
    [
        ({"type": int}, "42", "4", "042"),
        ({"type": float}, "1.5", "2.5", "1.50"),
        ({"type": bool}, "true", "no", "yes"),
        ({"type": SIZE}, "wide", "small", "WIDE"),
        ({"type": click.Choice([1, 2])}, "2", "1", "2"),
        ({"nargs": 2, "multiple": True}, "wide", "a small", "b wide"),
        ({"type": (SIZE, int)}, "42", "Small 1", "Small 042"),
        ({"type": (SIZE, int), "multiple": True}, "wide", "Small 1", "WIDE 1"),
    ],
)
def test_selected_value_uses_click_types(cli, attrs, expected, other, matching):
    @early_access.value("size", expected)
    @cli.command()
    @click.option("--size", **attrs)
    def report(size):
        pass

    baseline = f"report --size {other}"
    assert invoke(cli, baseline).stderr == ""
    prefix = baseline if attrs.get("multiple") else "report"
    result = invoke(cli, f"{prefix} --size {matching}")
    assert result.stderr == f"Warning: `--size {expected}` is in early access.\n"
