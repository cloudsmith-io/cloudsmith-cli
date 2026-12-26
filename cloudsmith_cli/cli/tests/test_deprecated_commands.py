# Copyright 2026 Cloudsmith Ltd
"""Tests for deprecated command paths that run their noun-verb replacement."""

import functools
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
    """View the thing called NAME."""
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


def extent_option(f):
    """An option the old `look` took, checked and passed on like the page ones."""

    @click.option("--extent", type=int, default=1)
    @click.pass_context
    @functools.wraps(f)
    def wrapper(ctx, *args, **kwargs):
        if kwargs["extent"] > 9:
            raise click.UsageError("--extent is at most 9.", ctx=ctx)
        kwargs["opts"] = "set by the option"
        return ctx.invoke(f, *args, **kwargs)

    return wrapper


# `view` takes no --extent, so it would fail if the value reached it.
LOOK = nouns.deprecated_alias(
    old,
    "look",
    view,
    use="thing view",
    since="1.33.0",
    aliases=["peek"],
    options=[extent_option],
)


@thing.verb("remove", api=False)
@click.argument("names", required=False)
@click.option("--all", "remove_all", is_flag=True)
@click.pass_context
def remove(ctx, opts, names, remove_all):  # pylint: disable=unused-argument
    """Remove the NAMES, or every name with --all."""
    click.echo("removed everything" if remove_all else f"removed {names}")


nouns.deprecated_alias(
    old,
    "clear",
    remove,
    use="thing remove",
    since="1.33.0",
    preset={"remove_all": True, "names": None},
    help="""
    Remove every name.
    """,
)


@click.argument("name")
@click.option("--shout", is_flag=True)
def glance(name, shout):
    """Glance at NAME."""
    click.echo(f"glanced at {name.upper() if shout else name}")


GLANCE = nouns.deprecated_alias(
    old, "glance", view, use="thing view", since="1.33.0", function=glance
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


def words(text):
    """Return `text` with its whitespace collapsed, so help wrapping can't matter."""
    return " ".join(text.split())


def test_deprecated_path_help_says_it_is_deprecated_then_shows_the_replacements():
    result = run("old", "show", "--help")

    assert words(result.stdout).startswith(
        "Usage: app old show [OPTIONS] NAME "
        "Deprecated: use `cloudsmith thing view` instead. It will be removed in "
        f"version {deprecation.REMOVAL_VERSION}. "
        "View the thing called NAME. "
    )
    assert result.stderr == ""


def test_preset_path_help_names_the_preset_and_shows_its_own_help():
    result = run("old", "clear", "--help")

    assert words(result.stdout).startswith(
        "Usage: app old clear [OPTIONS] "
        "Deprecated: use `cloudsmith thing remove --all` instead. It will be "
        f"removed in version {deprecation.REMOVAL_VERSION}. "
        "Remove every name. "
    )
    assert "NAMES" not in result.stdout


def test_preset_needs_its_own_help():
    with pytest.raises(ValueError, match="pass `help`"):
        nouns.DeprecatedCommand(
            "x",
            remove,
            use="thing remove",
            since="1.33.0",
            preset={"remove_all": True},
        )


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


def test_old_option_is_taken_then_dropped():
    result = run("old", "look", "acme", "--extent", "3")

    assert result.exit_code == 0, result.output
    assert result.stdout == "viewed acme\n"
    assert "Use `cloudsmith thing view` instead." in result.stderr


def test_old_option_is_checked_as_before():
    result = run("old", "look", "acme", "--extent", "10")

    assert result.exit_code == 2
    assert "--extent is at most 9." in result.output


def test_old_option_is_in_the_old_paths_help_only():
    assert "--extent" in run("old", "look", "--help").stdout
    assert "--extent" not in run("thing", "view", "--help").stdout


def test_old_function_runs_with_its_own_options_and_help_and_warns():
    result = run("old", "glance", "acme", "--shout")

    assert result.stdout == "glanced at ACME\n"
    assert "Use `cloudsmith thing view` instead." in result.stderr
    assert [p.name for p in GLANCE.params] == ["name", "shout"]
    assert "Glance at NAME." in run("old", "glance", "--help").stdout


@pytest.mark.parametrize(
    "extra", [{"preset": {"name": "x"}}, {"options": [extent_option]}]
)
def test_old_function_takes_no_other_overrides(extra):
    with pytest.raises(ValueError, match="has its own function"):
        nouns.DeprecatedCommand(
            "x", view, use="thing view", since="1.33.0", function=glance, **extra
        )


def test_replacement_does_not_take_the_old_option():
    result = run("thing", "view", "acme", "--extent", "3")

    assert result.exit_code == 2
    assert "No such option '--extent'" in result.output


def test_old_option_must_not_be_a_parameter_of_the_replacement():
    def name_option(f):
        return click.option("--name")(f)

    with pytest.raises(ValueError, match="already has parameters \\['name'\\]"):
        nouns.DeprecatedCommand(
            "x", view, use="thing view", since="1.33.0", options=[name_option]
        )


def test_old_alias_runs_the_old_command_and_warns_with_its_name():
    result = run("old", "peek", "acme")

    assert result.exit_code == 0, result.output
    assert result.stdout == "viewed acme\n"
    assert "`cloudsmith old look` is deprecated" in result.stderr


def test_usage_records_an_old_alias_as_its_command():
    # As before the move: `ents ls` records `entitlements list` and the
    # aliases used, not a command called `entitlements ls`.
    run("o", "peek", "acme")

    assert CAPTURED["facts"].command == "old look"
    assert CAPTURED["facts"].aliases_used == ["o", "peek"]


def test_old_alias_is_gone_from_the_removal_release():
    result = CliRunner().invoke(
        app,
        ["old", "peek", "acme"],
        env={feature_gate.FEATURE_VERSION_ENVVAR: nouns.REMOVAL_GATE},
    )

    assert result.exit_code == 2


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


def test_every_old_command_is_registered_once_with_its_aliases():
    # A second path in the same group that runs the same command the same way
    # is an old alias (`ls` for `list`). Registered as its own command, usage
    # telemetry would record it as another command (`entitlements ls`). A path
    # with its own function is a different command (`entitlements restrict`).
    seen = {}
    for path, cmd in deprecated_commands():
        group, name = " ".join(path.split()[:-1]), path.split()[-1]
        key = (group, cmd.use, tuple(sorted(cmd.preset.items())), cmd.function)
        assert key not in seen, (
            f"`{path}` and `{group} {seen.get(key)}` both run `{cmd.use}`: "
            f"pass `aliases=[{name!r}]` instead"
        )
        seen[key] = name


def test_every_deprecated_path_and_group_says_so_in_its_help():
    from cloudsmith_cli.cli.commands.main import main

    found = deprecated_commands()
    for path, cmd in found:
        assert cmd.help.startswith(f"Deprecated: use `cloudsmith {cmd.use}"), path
    # A group whose commands all moved is hidden, with a hand-written help.
    for name, cmd in main.commands.items():
        moved = [p for p, _ in found if p.split()[0] == name]
        if isinstance(cmd, click.Group) and cmd.hidden and moved:
            text = " ".join(cmd.help.split())
            assert text.startswith("Deprecated: use `cloudsmith "), name
            assert f"version {deprecation.REMOVAL_VERSION}." in text, name
