"""CLI - Feature gate decorators on commands and options - Tests."""

from unittest.mock import patch

import click
import pytest
from click.shell_completion import ShellComplete
from click.testing import CliRunner

from .. import command, feature_gate
from ..feature_gate import FEATURE_VERSION_ENVVAR, gate, gate_option
from ..usage_capture import TrackedGroup

CALLED = []


def make_cli(group_cls=command.AliasGroup):
    """Build a throwaway CLI. Nothing here is registered with the real `main`."""

    @click.group(cls=group_cls)
    def cli():
        """A test CLI."""

    @gate(since="1.33")
    @cli.command(**({"aliases": ["fr"]} if group_cls is command.AliasGroup else {}))
    @gate_option("--shiny", since="1.34", is_flag=True, help="A gated flag.")
    @gate_option("--color", since="1.34", default="red", help="A gated value.")
    @click.option("--plain", is_flag=True, help="An ungated flag.")
    def frobnicate(plain, shiny, color):
        """A command that appears in 1.33."""
        CALLED.append({"plain": plain, "shiny": shiny, "color": color})
        click.echo("frobnicated")

    @gate(until="2.0")
    @cli.command()
    def legacy():
        """A command that goes away in 2.0."""
        click.echo("legacy")

    @cli.command()
    def stable():
        """An ungated command."""
        click.echo("stable")

    @gate(since="1.33")
    @cli.group(cls=group_cls)
    def tools():
        """A group that appears in 1.33."""

    @tools.command()
    def inner():
        """A command inside the gated group."""
        click.echo("inner")

    @cli.command()
    @gate_option("--needed", since="9.0", required=True)
    def needs(needed):
        """Its only gated option is required."""
        click.echo(f"needed={needed!r}")

    return cli


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    CALLED.clear()
    monkeypatch.delenv(FEATURE_VERSION_ENVVAR, raising=False)
    feature_gate.reset_cache()
    yield
    feature_gate.reset_cache()


@pytest.fixture
def at(monkeypatch):
    """Run the CLI as if the build were this version."""

    def _at(version):
        monkeypatch.setenv(FEATURE_VERSION_ENVVAR, version)

    return _at


def run(cli, *args):
    return CliRunner().invoke(cli, list(args))


def listed(output, section="Commands:"):
    """Names of the commands listed in `--help` output."""
    lines = output.split(section, 1)[1].splitlines()[1:]
    return [line.split()[0].split("|")[0] for line in lines if line.strip()]


@pytest.mark.parametrize("group_cls", [command.AliasGroup, TrackedGroup])
class TestCommandGates:
    def test_closed_command_is_not_found(self, group_cls, at):
        at("1.32")
        result = run(make_cli(group_cls), "frobnicate")
        assert result.exit_code == 2
        assert "No such command 'frobnicate'" in result.output
        assert not CALLED

    def test_closed_command_is_missing_from_help(self, group_cls, at):
        at("1.32")
        result = run(make_cli(group_cls), "--help")
        assert "frobnicate" not in result.output
        assert "tools" not in listed(result.output)
        assert {"legacy", "stable"} <= set(listed(result.output))

    def test_open_command_runs_and_is_listed(self, group_cls, at):
        at("1.33")
        cli = make_cli(group_cls)
        assert "frobnicate" in listed(run(cli, "--help").output)
        result = run(cli, "frobnicate")
        assert result.exit_code == 0
        assert "frobnicated" in result.output

    def test_command_is_removed_by_until(self, group_cls, at):
        cli = make_cli(group_cls)
        at("1.99")
        assert run(cli, "legacy").output.strip() == "legacy"
        at("2.0")
        result = run(cli, "legacy")
        assert result.exit_code == 2
        assert "No such command 'legacy'" in result.output
        assert "legacy" not in listed(run(cli, "--help").output)

    def test_ungated_command_is_unaffected(self, group_cls, at):
        at("0.0")
        assert run(make_cli(group_cls), "stable").output.strip() == "stable"

    def test_closed_group_hides_its_subcommands(self, group_cls, at):
        at("1.32")
        result = run(make_cli(group_cls), "tools", "inner")
        assert result.exit_code == 2
        assert "No such command 'tools'" in result.output

    def test_open_group_runs_its_subcommands(self, group_cls, at):
        at("1.33")
        assert run(make_cli(group_cls), "tools", "inner").output.strip() == "inner"

    def test_suggestions_skip_closed_commands(self, group_cls, at):
        at("1.32")
        result = run(make_cli(group_cls), "frobnicat")
        assert result.exit_code == 2
        assert "frobnicate" not in result.output.replace("No such command", "")

    def test_shell_completion_skips_closed_commands(self, group_cls, at):
        cli = make_cli(group_cls)
        complete = ShellComplete(cli, {}, "cli", "_CLI_COMPLETE")
        at("1.32")
        names = {item.value for item in complete.get_completions([], "")}
        assert "frobnicate" not in names
        assert {"legacy", "stable"} <= names
        at("1.33")
        names = {item.value for item in complete.get_completions([], "")}
        assert "frobnicate" in names


class TestAliasGroupGates:
    def test_alias_of_closed_command_is_not_found(self, at):
        at("1.32")
        cli = make_cli()
        result = run(cli, "fr")
        assert result.exit_code == 2
        assert "No such command" in result.output
        assert "fr" not in listed(run(cli, "--help").output)

    def test_unique_prefix_does_not_reach_a_closed_command(self, at):
        at("1.32")
        result = run(make_cli(), "frob")
        assert result.exit_code == 2
        assert not CALLED

    def test_unique_prefix_imports_only_its_own_module(self, at):
        at("1.33")
        cli = make_cli()
        cli.lazy_commands["other"] = "tests.fake.other"
        imported = []
        with patch.object(command.importlib, "import_module", imported.append):
            assert "frobnicated" in run(cli, "frob").output
        assert not imported

    def test_alias_and_prefix_work_when_open(self, at):
        at("1.33")
        cli = make_cli()
        assert "frobnicated" in run(cli, "fr").output
        assert "frobnicated" in run(cli, "frob").output

    def test_lazy_command_is_gated_after_its_module_is_imported(self, at):
        cli = make_cli()
        cli.lazy_commands["late"] = "tests.fake.module"

        @gate(since="5.0")
        @click.command("late")
        def late():
            """Registered when the lazy module is imported."""

        def fake_import(name):
            assert name == "tests.fake.module"
            cli.add_command(late)

        at("1.0")
        with patch.object(command.importlib, "import_module", fake_import):
            assert run(cli, "late").exit_code == 2
            assert "late" not in listed(run(cli, "--help").output)
        assert "late" not in cli.commands or not feature_gate.command_is_open(late)


class TestOptionGates:
    def test_closed_option_is_unknown(self, at):
        at("1.33")
        cli = make_cli()
        result = run(cli, "frobnicate", "--shiny")
        assert result.exit_code == 2
        assert "No such option '--shiny'" in result.output
        assert not CALLED

    def test_closed_option_is_missing_from_help(self, at):
        at("1.33")
        output = run(make_cli(), "frobnicate", "--help").output
        assert "--plain" in output
        assert "--shiny" not in output
        assert "--color" not in output

    def test_callback_gets_the_default_of_a_closed_option(self, at):
        at("1.33")
        result = run(make_cli(), "frobnicate", "--plain")
        assert result.exit_code == 0, result.output
        assert CALLED == [{"plain": True, "shiny": False, "color": "red"}]

    def test_open_option_works_and_is_listed(self, at):
        at("1.34")
        cli = make_cli()
        assert "--shiny" in run(cli, "frobnicate", "--help").output
        result = run(cli, "frobnicate", "--shiny", "--color", "blue")
        assert result.exit_code == 0, result.output
        assert CALLED == [{"plain": False, "shiny": True, "color": "blue"}]

    def test_closed_required_option_is_not_required(self, at):
        at("1.0")
        result = run(make_cli(), "needs")
        assert result.exit_code == 0, result.output
        assert "needed=None" in result.output

    def test_open_required_option_is_required(self, at):
        at("9.0")
        result = run(make_cli(), "needs")
        assert result.exit_code == 2
        assert "--needed" in result.output

    def test_closed_option_ignores_its_environment_variable(self, at, monkeypatch):
        @click.command(cls=command.TrackedCommand)
        @gate_option("--mode", since="9.0", envvar="GATED_MODE", default="off")
        def cmd(mode):
            click.echo(f"mode={mode}")

        monkeypatch.setenv("GATED_MODE", "on")
        at("1.0")
        assert "mode=off" in CliRunner().invoke(cmd, []).output
        at("9.0")
        assert "mode=on" in CliRunner().invoke(cmd, []).output


class TestClosedOptionDefaults:
    def make(self, **attrs):
        @click.command(cls=command.TrackedCommand)
        @gate_option("--mode", since="9.0", **attrs)
        def cmd(mode):
            click.echo(f"mode={mode!r}")

        return cmd

    def test_default_is_cast_like_an_open_option(self, at):
        cmd = self.make(type=int, default="5")
        at("1.0")
        assert "mode=5" in CliRunner().invoke(cmd, []).output
        cmd = self.make(multiple=True, default=["a"])
        assert "mode=('a',)" in CliRunner().invoke(cmd, []).output

    def test_default_map_is_ignored(self, at):
        cmd = self.make(default="off")
        at("1.0")
        result = CliRunner().invoke(cmd, [], default_map={"mode": "on"})
        assert "mode='off'" in result.output

    def test_ctx_invoke_supplies_the_default(self, at):
        cmd = self.make(default="off")

        @click.command()
        @click.pass_context
        def outer(ctx):
            ctx.invoke(cmd)

        at("1.0")
        assert "mode='off'" in CliRunner().invoke(outer, []).output

    def test_ctx_forward_supplies_the_default(self, at):
        cmd = self.make(type=int, default="5")

        @click.command()
        @click.pass_context
        def outer(ctx):
            ctx.forward(cmd)

        at("1.0")
        assert "mode=5" in CliRunner().invoke(outer, []).output

    def test_open_option_sharing_a_name_is_kept(self, at):
        @click.command(cls=command.TrackedCommand)
        @click.option("--format", "fmt", default="text")
        @gate_option("--legacy-format", "fmt", since="9.0", default="old")
        def cmd(fmt):
            click.echo(f"fmt={fmt}")

        at("1.0")
        assert "fmt=json" in CliRunner().invoke(cmd, ["--format=json"]).output


class TestBuildVersion:
    def test_a_build_without_a_tag_reports_zero(self):
        with patch.object(
            feature_gate.core_version, "get_version", return_value="0.1.dev1+gabc"
        ):
            assert feature_gate.current_gate_version() == (0, 0)

    def test_gates_follow_the_build_version_without_an_override(self):
        cli = make_cli()
        with patch.object(
            feature_gate.core_version, "get_version", return_value="1.32.1.dev3+gabc"
        ):
            assert run(cli, "frobnicate").exit_code == 2
        feature_gate.reset_cache()
        with patch.object(
            feature_gate.core_version, "get_version", return_value="1.33.0"
        ):
            assert run(cli, "frobnicate").exit_code == 0

    def test_invalid_override_is_reported(self, at):
        at("soon")
        result = run(make_cli(), "frobnicate")
        assert result.exit_code != 0
        assert FEATURE_VERSION_ENVVAR in result.output


def test_gate_must_wrap_a_command():
    with pytest.raises(TypeError, match="above the click command decorator"):

        @gate(since="1.0")
        def plain_function():
            pass


def test_closed_option_ignores_default_map_on_programmatic_invoke(at):
    """`ctx.invoke` resolves defaults itself, so the option must ignore config."""
    at("1.0")

    @click.command()
    @gate_option("--mode", since="9.0", default="off")
    def cmd(mode):
        click.echo(f"mode={mode}")

    @click.command()
    @click.pass_context
    def outer(ctx):
        ctx.invoke(cmd)

    result = CliRunner().invoke(outer, [], default_map={"cmd": {"mode": "on"}})
    assert result.exit_code == 0, result.output
    assert "mode=off" in result.output


def test_open_option_reads_default_map_on_programmatic_invoke(at):
    at("9.0")

    @click.command()
    @gate_option("--mode", since="9.0", default="off")
    def cmd(mode):
        click.echo(f"mode={mode}")

    @click.command()
    @click.pass_context
    def outer(ctx):
        ctx.invoke(cmd)

    result = CliRunner().invoke(outer, [], default_map={"cmd": {"mode": "on"}})
    assert "mode=on" in result.output


def test_listing_and_typos_do_not_import_lazy_modules(at):
    """Completion and "No such command" must not load every lazy module."""
    at("1.0")
    imported = []

    def fake_import(name):
        imported.append(name)

    @click.group(
        cls=command.AliasGroup,
        lazy_commands={"alpha": "mod.alpha", "beta": "mod.beta"},
    )
    def cli():
        """A test CLI."""

    with patch("importlib.import_module", side_effect=fake_import):
        ctx = click.Context(cli)
        assert {"alpha", "beta"} <= set(cli.list_commands(ctx))
        CliRunner().invoke(cli, ["zzzz"])
    assert imported == []
