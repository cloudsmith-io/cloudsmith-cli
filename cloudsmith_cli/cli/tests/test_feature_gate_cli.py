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


class TestBuildVersion:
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
