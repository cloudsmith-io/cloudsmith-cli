"""Tests for deprecated command paths that run their noun-verb replacement."""

import importlib
import pkgutil

import click
import pytest
from click.testing import CliRunner

from cloudsmith_cli.cli import deprecation, feature_gate, nouns, usage_capture
from cloudsmith_cli.cli.command import AliasGroup

WARNING = (
    "Warning: `cloudsmith old show` is deprecated and will be removed in "
    f"version {deprecation.REMOVAL_VERSION}. Use `cloudsmith thing view` instead."
)
CAPTURED = {}


@click.group(cls=AliasGroup)
def app():
    pass


@app.group(cls=nouns.NounGroup)
def thing():
    pass


@thing.verb("view", api=False)
@click.argument("name")
@click.pass_context
def view(ctx, opts, name):  # pylint: disable=unused-argument
    CAPTURED["facts"] = usage_capture.collect_facts(
        ctx.meta, outcome="success", exit_code=0, duration_ms=1, nested=False
    )
    click.echo(f"viewed {name}")


@app.group(cls=AliasGroup, aliases=["o"])
def old():
    """A verb-first group that keeps its other commands."""


@old.command()
def keep():
    click.echo("kept")


SHOW = nouns.deprecated_alias(old, "show", view, use="thing view", since="1.33.0")


@thing.verb("remove", api=False)
@click.argument("names", required=False)
@click.option("--all", "remove_all", is_flag=True)
@click.pass_context
def remove(ctx, opts, names, remove_all):  # pylint: disable=unused-argument
    click.echo("removed everything" if remove_all else f"removed {names}")


nouns.deprecated_alias(
    old,
    "clear",
    remove,
    use="thing remove",
    since="1.33.0",
    preset={"remove_all": True, "names": None},
)


@pytest.fixture(autouse=True)
def clean(monkeypatch, telemetry_config_dir):  # pylint: disable=unused-argument
    CAPTURED.clear()
    monkeypatch.delenv(deprecation.SUPPRESS_ENVVAR, raising=False)
    monkeypatch.delenv(feature_gate.FEATURE_VERSION_ENVVAR, raising=False)


def run(*args, env=None):
    return CliRunner().invoke(app, list(args), env=env, catch_exceptions=False)


@pytest.mark.parametrize(
    "args",
    [["old", "show", "acme"], ["o", "show", "acme"], ["old", "sh", "acme"]],
    ids=["path", "group-alias", "prefix"],
)
def test_deprecated_path_runs_the_replacement_and_warns(args):
    result = run(*args)

    assert result.exit_code == 0, result.output
    assert result.stdout == "viewed acme\n"
    assert result.stderr.strip() == WARNING


def test_replacement_runs_without_a_warning():
    result = run("thing", "view", "acme")

    assert result.stdout == "viewed acme\n" and result.stderr == ""


def test_other_commands_of_the_old_group_still_run():
    result = run("old", "keep")

    assert result.stdout == "kept\n" and result.stderr == ""


def test_deprecated_path_takes_the_replacements_options():
    assert SHOW.params == view.params
    assert SHOW.callback is view.callback


@pytest.mark.parametrize("output_format", ["json", "pretty_json"])
def test_no_warning_with_json_output(output_format):
    result = run("old", "show", "acme", "-F", output_format)

    assert result.stdout == "viewed acme\n" and result.stderr == ""


def test_warning_can_be_suppressed():
    result = run("old", "show", "acme", env={deprecation.SUPPRESS_ENVVAR: "1"})

    assert result.stdout == "viewed acme\n" and result.stderr == ""


def test_deprecated_path_is_left_out_of_help():
    result = run("old", "--help")

    assert "keep" in result.stdout and "show" not in result.stdout


def test_deprecated_path_shows_its_own_help():
    result = run("old", "show", "--help")

    assert result.exit_code == 0
    assert result.stdout.startswith("Usage: app old show [OPTIONS] NAME")


def test_deprecated_path_is_left_out_of_completion():
    root = app.make_context("app", [], resilient_parsing=True)
    ctx = click.Context(old, parent=root, info_name="old", resilient_parsing=True)
    names = [item.value for item in old.shell_complete(ctx, "")]

    assert "keep" in names and "show" not in names


def test_preset_gives_the_replacement_its_option():
    result = run("old", "clear")

    assert result.exit_code == 0, result.output
    assert result.stdout == "removed everything\n"
    assert "Use `cloudsmith thing remove --all` instead." in result.stderr


def test_replacement_path_shows_the_preset_options():
    assert SHOW.replacement_path() == "thing view"
    assert old.commands["clear"].replacement_path() == "thing remove --all"


def test_preset_option_is_not_an_option_of_the_deprecated_path():
    result = run("old", "clear", "--all")

    assert result.exit_code == 2
    assert "No such option '--all'" in result.output


def test_preset_argument_is_not_an_argument_of_the_deprecated_path():
    result = run("old", "clear", "foo")

    assert result.exit_code == 2
    assert "unexpected extra argument (foo)" in result.output


def test_preset_must_name_a_parameter_of_the_replacement():
    with pytest.raises(ValueError, match="no parameters \\['nope'\\]"):
        nouns.DeprecatedCommand(
            "x", remove, use="thing remove", since="1.33.0", preset={"nope": 1}
        )


def test_usage_records_the_path_that_was_typed():
    run("o", "show", "acme")

    assert CAPTURED["facts"].command == "old show"


@pytest.mark.parametrize("version", [nouns.REMOVAL_GATE, "2.1"])
def test_deprecated_path_is_gone_from_the_removal_release(version):
    result = CliRunner().invoke(
        app, ["old", "show", "acme"], env={feature_gate.FEATURE_VERSION_ENVVAR: version}
    )

    assert result.exit_code == 2
    assert "No such command 'show'" in result.output


def test_removal_gate_is_the_removal_release():
    assert deprecation.REMOVAL_VERSION.startswith(nouns.REMOVAL_GATE + ".")


def deprecated_commands():
    """Yield the path and command of each deprecated alias in the CLI."""
    from cloudsmith_cli.cli import commands
    from cloudsmith_cli.cli.commands.main import main

    for info in pkgutil.walk_packages(
        commands.__path__, prefix=commands.__name__ + "."
    ):
        importlib.import_module(info.name)

    def walk(group, path):
        for name, cmd in group.commands.items():
            if isinstance(cmd, nouns.DeprecatedCommand):
                yield " ".join(path + [name]), cmd
            if isinstance(cmd, click.Group):
                yield from walk(cmd, path + [name])

    return list(walk(main, []))


def test_every_deprecated_path_runs_the_command_at_its_use_path():
    from cloudsmith_cli.cli.commands.main import main

    for path, cmd in deprecated_commands():
        target, ctx = main, main.make_context("cloudsmith", [], resilient_parsing=True)
        for name in cmd.use.split():
            target = target.get_command(ctx, name)
            assert target is not None, f"{path}: `{cmd.use}` doesn't exist"
            ctx = click.Context(target, parent=ctx, info_name=name)
        assert target is cmd.replacement, path
        assert cmd.since, path
