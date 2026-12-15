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

WARNING = "Warning: `cloudsmith example` is in early access.\n"


@pytest.fixture
def cli(telemetry_config_dir):
    @click.group(cls=AliasGroup)
    @common_cli_output_options
    def root(opts):
        pass

    @early_access.mark()
    @root.group(cls=AliasGroup, help="Try a feature.", short_help="Try it.")
    def example():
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
    @root.command(aliases=["demo"], help="Explicit command help.")
    def direct():
        early_access.warn("`cloudsmith direct`")
        click.echo("done")

    @root.command()
    @early_access.option("--preview", is_flag=True, help="Try it.")
    @common_cli_output_options
    def stable(opts, preview):
        click.echo(opts.output)

    return root


def invoke(cli, *args, **kwargs):
    result = CliRunner().invoke(cli, args, catch_exceptions=False, **kwargs)
    assert result.exit_code == 0, result.output
    return result


def test_marked_commands_in_parent_help(cli):
    result = invoke(cli, "--help")
    assert "[EARLY ACCESS] Try it." in result.stdout
    assert "[EARLY ACCESS] Explicit command help." in result.stdout
    assert result.stdout.count("[EARLY ACCESS]") == 2
    assert result.stderr == ""


@pytest.mark.parametrize(
    "path", [("direct",), ("example",), ("example", "nested", "run")]
)
def test_help_is_labelled_without_warning(cli, path):
    result = invoke(cli, *path, "--help")
    assert result.stdout.split("Commands:")[0].count("[EARLY ACCESS]") == 1
    assert result.stderr == ""


def test_mark_warns_once_per_run_even_via_alias(cli):
    for name in ("direct", "demo"):
        result = invoke(cli, name, env={deprecation.SUPPRESS_ENVVAR: "1"})
        assert result.stdout == "done\n"
        assert result.stderr == "Warning: `cloudsmith direct` is in early access.\n"


def test_group_mark_covers_descendants_only(cli):
    assert invoke(cli, "example", "nested").stderr == WARNING
    result = invoke(cli, "example", "nested", "run")
    assert result.stdout == "pretty\n"
    assert result.stderr == WARNING
    assert invoke(cli, "stable").stderr == ""


def test_child_mark_takes_precedence_over_the_group(cli):
    @early_access.mark()
    @cli.commands["example"].command(name="child")
    def child_command():
        pass

    result = invoke(cli, "example", "child")
    assert result.stderr == "Warning: `cloudsmith example child` is in early access.\n"


@pytest.mark.parametrize("output", ["json", "pretty_json"])
def test_final_output_format_decides_whether_to_warn(cli, output):
    path = ["example", "nested", "run"]
    assert invoke(cli, *path, "-F", output).stderr == ""
    assert invoke(cli, "-F", output, *path).stderr == ""
    assert invoke(cli, "-F", output, *path, "-F", "pretty").stderr == WARNING
    assert invoke(cli, "stable", "--preview", "-F", output).stderr == ""


@pytest.mark.parametrize(
    "path", [("example", "nested", "run"), ("stable", "--preview")]
)
@pytest.mark.parametrize("root,leaf", [("always", "never"), ("never", "always")])
def test_leaf_color_controls_warnings(cli, path, root, leaf):
    result = invoke(cli, "--color", root, *path, "--color", leaf, color=True)
    assert "is in early access" in result.stderr
    assert ("\x1b[" in result.stderr) == (leaf == "always")


def test_option_help_and_warning(cli):
    assert "[EARLY ACCESS] Try it." in invoke(cli, "stable", "--help").stdout
    result = invoke(cli, "stable", "--preview")
    assert result.stdout == "pretty\n"
    assert result.stderr == WARNING.replace("`cloudsmith example`", "`--preview`")


def test_group_option_waits_for_the_leaf_output_format(cli):
    @cli.group(cls=AliasGroup)
    @early_access.option("--preview", is_flag=True)
    def group(preview):
        pass

    @group.command()
    @common_cli_output_options
    def run(opts):
        pass

    assert (
        "`--preview` is in early access"
        in invoke(cli, "group", "--preview", "run").stderr
    )
    assert invoke(cli, "group", "--preview", "run", "-F", "json").stderr == ""
    assert invoke(cli, "group", "--preview", "run", "--help").stderr == ""


def test_gate_keeps_marked_command_hidden_until_release(cli, monkeypatch):
    @gate(since="1.33")
    @early_access.mark()
    @cli.command()
    def upcoming():
        """Upcoming command."""

    monkeypatch.setenv(FEATURE_VERSION_ENVVAR, "1.32")
    assert "upcoming" not in invoke(cli, "--help").stdout
    monkeypatch.setenv(FEATURE_VERSION_ENVVAR, "1.33")
    assert "[EARLY ACCESS] Upcoming command." in invoke(cli, "--help").stdout
    assert invoke(cli, "upcoming").stderr == WARNING.replace("example", "upcoming")


def test_mark_requires_a_command(cli):
    with pytest.raises(TypeError, match="above"):
        early_access.mark()(lambda: None)


def test_completion_is_silent(cli):
    result = invoke(
        cli,
        env={
            "_ROOT_COMPLETE": "bash_complete",
            "COMP_WORDS": "root example nested run --",
            "COMP_CWORD": "4",
        },
    )
    assert "--output-format" in result.stdout
    assert "Warning:" not in result.stdout
    assert result.stderr == ""


@pytest.mark.parametrize("name", sorted(deprecation.CREDENTIAL_HELPER_RUNTIMES))
def test_package_manager_commands_are_silent(cli, name):
    @early_access.mark()
    @cli.group(name="credential-helper", cls=TrackedGroup)
    def helper():
        pass

    @helper.command(name=name)
    def runtime():
        early_access.warn("Protocol")
        click.echo("protocol")

    result = invoke(cli, "credential-helper", name)
    assert result.stdout == "protocol\n"
    assert result.stderr == ""


def test_group_mark_labels_inherited_command_rows(cli):
    result = invoke(cli, "example", "nested", "--help")
    assert "[EARLY ACCESS] Run this example." in result.stdout


def test_forwarded_command_does_not_warn_under_another_name(cli):
    @early_access.mark()
    @cli.command()
    @common_cli_output_options
    def target(opts):
        click.echo("done")

    @cli.command()
    @click.pass_context
    def source(ctx):
        ctx.forward(target)

    assert invoke(cli, "source").stderr == ""
    assert invoke(cli, "target").stderr == WARNING.replace("example", "target")


@pytest.mark.parametrize("path", [("domains", "list"), ("mcp", "start")])
def test_machine_readable_commands_are_quiet(path, monkeypatch):
    from ..commands.main import main

    group = main.get_command(click.Context(main), path[0])
    command = group.commands[path[1]]
    monkeypatch.setattr(group, "early_access", None)
    early_access.mark()(group)
    monkeypatch.setattr(group, "callback", None)
    monkeypatch.setattr(command, "callback", lambda **kwargs: click.echo("{}"))
    result = invoke(group, path[1])
    assert result.stdout == "{}\n"
    assert result.stderr == ""


def test_legacy_json_flag_is_quiet(cli):
    @early_access.mark()
    @cli.command()
    @click.option("--json", is_flag=True)
    def report(json):
        click.echo("{}" if json else "done")

    assert invoke(cli, "report").stderr == WARNING.replace("example", "report")
    assert invoke(cli, "report", "--json").stderr == ""


def test_group_value_warning_waits_for_selected_command(cli):
    @cli.group(cls=AliasGroup)
    @click.option("--layout")
    def group(layout):
        if layout == "wide":
            early_access.warn("`--layout wide`")

    @group.command()
    @common_cli_output_options
    def run(opts):
        click.echo(opts.output)

    expected = "Warning: `--layout wide` is in early access.\n"
    path = ("group", "--layout", "wide", "run")
    assert invoke(cli, *path).stderr == expected
    assert invoke(cli, *path, "--help").stderr == ""
    assert invoke(cli, *path, "-F", "json").stderr == ""
    assert invoke(cli, "-F", "json", *path, "-F", "pretty").stderr == expected
    assert invoke(cli, "group", "run").stderr == ""


@pytest.mark.parametrize("args", [(), ("help",), ("--help",)])
def test_marked_root_help_is_quiet(args, monkeypatch, telemetry_config_dir):
    from ..commands.main import main

    monkeypatch.setattr(main, "early_access", None)
    early_access.mark()(main)
    result = invoke(main, *args, env={"CI": "1"})
    assert "[EARLY ACCESS]" in result.stdout
    assert "is in early access" not in result.stderr


def test_canonical_paths_distinguish_repeated_names_and_ignore_aliases(cli):
    for name in ("tags", "domains"):

        @cli.group(name=name, cls=AliasGroup, aliases=[name[:2]])
        def parent():
            pass

        @early_access.mark()
        @parent.command(name="list", aliases=["ls"])
        def list_items():
            pass

        result = invoke(cli, name[:2], "ls")
        assert (
            result.stderr == f"Warning: `cloudsmith {name} list` is in early access.\n"
        )


def test_option_prefers_long_spelling_even_when_default_is_supplied(cli):
    @cli.command()
    @early_access.option("-n", "--limit", type=int, default=10)
    def report(limit):
        click.echo(limit)

    assert invoke(cli, "report").stderr == ""
    for spelling in ("-n", "--limit"):
        assert invoke(cli, "report", spelling, "10").stderr == (
            "Warning: `--limit` is in early access.\n"
        )


def test_shared_warning_name_is_optional_and_deduplicated(cli):
    @early_access.mark(what="Report export")
    @cli.command()
    @early_access.option("--pdf", what="Report export", is_flag=True)
    def export(pdf):
        pass

    assert invoke(cli, "export", "--pdf").stderr == (
        "Warning: Report export is in early access.\n"
    )


def test_mark_one_option_value_and_one_argument_value(cli):
    @early_access.value("layout", "wide")
    @early_access.value("kind", "raw", what="Raw reports")
    @cli.command()
    @click.option("--layout", type=click.Choice(["wide", "standard"]))
    @click.argument("kind", type=click.Choice(["raw", "summary"]))
    def render(layout, kind):
        click.echo(kind)

    help_text = invoke(cli, "render", "--help").stdout
    assert "[EARLY ACCESS] --layout wide" in help_text
    assert "[EARLY ACCESS] KIND raw" in help_text
    assert invoke(cli, "render", "--layout", "standard", "summary").stderr == ""
    assert invoke(cli, "render", "--layout", "wide", "summary").stderr == (
        "Warning: `--layout wide` is in early access.\n"
    )
    assert invoke(cli, "render", "raw").stderr == (
        "Warning: Raw reports is in early access.\n"
    )
    with pytest.raises(ValueError, match="unknown"):
        early_access.value("unknown", "raw")(render)


def test_marked_value_of_closed_option_is_silent(cli, monkeypatch):
    @early_access.value("layout", "wide")
    @cli.command()
    @gate_option("--layout", since="1.33", default="wide")
    def render(layout):
        click.echo(layout)

    monkeypatch.setenv(FEATURE_VERSION_ENVVAR, "1.32")
    assert "[EARLY ACCESS]" not in invoke(cli, "render", "--help").stdout
    assert invoke(cli, "render").stderr == ""
    monkeypatch.setenv(FEATURE_VERSION_ENVVAR, "1.33")
    assert "[EARLY ACCESS] --layout wide" in invoke(cli, "render", "--help").stdout
    assert "`--layout wide` is in early access" in invoke(cli, "render").stderr


def test_marked_value_matches_repeated_options_and_variadic_arguments(cli):
    @early_access.value("layout", "wide")
    @early_access.value("kinds", "raw")
    @cli.command()
    @click.option("--layout", multiple=True)
    @click.argument("kinds", nargs=-1)
    def render(layout, kinds):
        pass

    options = ("--layout", "standard", "--layout", "wide", "--layout", "wide")
    assert invoke(cli, "render", "--layout", "wider", "straw").stderr == ""
    assert invoke(cli, "render", *options, "summary", "raw", "raw").stderr == (
        "Warning: `KINDS raw` is in early access.\n"
        "Warning: `--layout wide` is in early access.\n"
    )
    assert invoke(cli, "-F", "json", "render", *options, "raw").stderr == ""


def test_marked_value_matches_a_repeated_pair(cli):
    @early_access.value("pair", "wide")
    @cli.command()
    @click.option("--pair", multiple=True, nargs=2)
    def render(pair):
        pass

    result = invoke(cli, "render", "--pair", "a", "standard", "--pair", "b", "wide")
    assert result.stderr == "Warning: `--pair wide` is in early access.\n"


@pytest.mark.parametrize(
    "kind, expected, other, matching",
    [
        (int, "42", "4", "042"),
        (float, "1.5", "2.5", "1.50"),
        (bool, "true", "no", "yes"),
        (
            click.Choice(["Small", "Wide"], case_sensitive=False),
            "wide",
            "small",
            "WIDE",
        ),
        (click.Choice([1, 2]), "2", "1", "2"),
    ],
)
def test_selected_value_uses_click_conversion(cli, kind, expected, other, matching):
    @early_access.value("size", expected)
    @cli.command()
    @click.option("--size", type=kind, multiple=True)
    def report(size):
        pass

    assert invoke(cli, "report", "--size", other).stderr == ""
    result = invoke(cli, "report", "--size", other, "--size", matching)
    assert result.stderr == f"Warning: `--size {expected}` is in early access.\n"


@pytest.mark.parametrize("repeat", [False, True])
def test_mixed_tuple_converts_the_mark_for_each_position(cli, repeat):
    @early_access.value("pair", "42")
    @early_access.value("pair", "wide")
    @cli.command()
    @click.option(
        "--pair",
        type=(click.Choice(["Small", "Wide"], case_sensitive=False), int),
        multiple=repeat,
    )
    def render(pair):
        pass

    prefix = ("--pair", "Small", "1") if repeat else ()
    assert invoke(cli, "render", "--pair", "Small", "1").stderr == ""
    assert invoke(cli, "render", *prefix, "--pair", "Small", "042").stderr == (
        "Warning: `--pair 42` is in early access.\n"
    )
    assert invoke(cli, "render", *prefix, "--pair", "WIDE", "1").stderr == (
        "Warning: `--pair wide` is in early access.\n"
    )
