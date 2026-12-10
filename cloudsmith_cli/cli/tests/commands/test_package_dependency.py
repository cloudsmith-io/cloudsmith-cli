# Copyright 2026 Cloudsmith Ltd
"""Tests for `cloudsmith package dependency list` and the old paths."""

import json
from unittest.mock import patch

import pytest

from ....core.pagination import PageInfo
from ... import feature_gate
from ...commands.main import main

ARGS = ["--api-host", "https://api.example.com", "--api-key", "fake-api-key"]
PACKAGE = "acme/repo/pkg"
DEPENDENCY = {
    "dep_type": "runtime",
    "name": "requests",
    "operator": ">=",
    "version": "2.0",
}


@pytest.fixture()
def api():
    with patch(
        "cloudsmith_cli.cli.commands.package.dependency.api_get_package_dependencies",
        return_value=([DEPENDENCY], PageInfo()),
    ) as get_dependencies:
        yield get_dependencies


def invoke(runner, *args, env=None):
    return runner.invoke(main, [*args, *ARGS], env=env, catch_exceptions=False)


def command_names(output):
    return {
        line.split()[0].split("|")[0]
        for line in output.split("Commands:")[1].splitlines()
        if line.startswith("  ") and not line.startswith("   ")
    }


@pytest.mark.parametrize("noun", ["package", "pkg"])
def test_package_dependency_list(runner, api, noun):
    result = invoke(runner, noun, "dependency", "list", PACKAGE)

    assert result.exit_code == 0, result.output
    assert "deprecated" not in result.stderr
    assert "Getting direct (non-transitive) dependencies of pkg in acme/repo" in (
        result.output
    )
    assert "requests" in result.output
    assert "Results: 1 direct dependency" in result.output
    api.assert_called_once_with(owner="acme", repo="repo", identifier="pkg")


def test_package_dependency_list_json(runner, api):  # pylint: disable=unused-argument
    result = invoke(runner, "package", "dependency", "list", PACKAGE, "-F", "json")

    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout)["data"] == [DEPENDENCY]


def test_package_dependency_list_help_shows_dependencies_summary(runner):
    result = runner.invoke(main, ["package", "dependency", "list", "--help"])

    assert result.exit_code == 0
    assert "dependencies" in result.stdout.split("\n\n")[1]


# The second item is the name the warning uses: an old alias (`deps`) warns
# with the name of the command it's an alias of.
DEPRECATED = [
    (["dependencies"], "dependencies"),
    (["deps"], "dependencies"),
    (["list", "dependencies"], "list dependencies"),
    (["list", "deps"], "list dependencies"),
    (["ls", "deps"], "list dependencies"),
]
OLD_ARGS = [args for args, _ in DEPRECATED]
IDS = [" ".join(args) for args in OLD_ARGS]


@pytest.mark.parametrize("args, old", DEPRECATED, ids=IDS)
def test_old_paths_run_the_package_verb_and_warn(runner, api, args, old):
    result = invoke(runner, *args, PACKAGE)

    assert result.exit_code == 0, result.output
    assert result.stderr.splitlines()[0] == (
        f"Warning: `cloudsmith {old}` is deprecated and will be removed in "
        "version 2.0.0. Use `cloudsmith package dependency list` instead."
    )
    api.assert_called_once_with(owner="acme", repo="repo", identifier="pkg")


@pytest.mark.parametrize("args", OLD_ARGS, ids=IDS)
def test_old_paths_do_not_warn_with_json_output(runner, api, args):  # pylint: disable=unused-argument
    result = invoke(runner, *args, PACKAGE, "-F", "json")

    assert result.exit_code == 0, result.output
    assert "deprecated" not in result.stderr
    assert json.loads(result.stdout)["data"] == [DEPENDENCY]


def test_root_help_hides_dependencies(runner):
    result = runner.invoke(main, ["--help"])
    names = command_names(result.stdout)

    assert "dependencies" not in names
    assert "package" in names


def test_list_help_hides_dependencies(runner):
    result = runner.invoke(main, ["list", "--help"])
    names = command_names(result.stdout)

    assert "dependencies" not in names
    assert "deps" not in names
    assert "distros" in names


@pytest.mark.parametrize("args", OLD_ARGS, ids=IDS)
def test_old_paths_are_gone_from_the_removal_release(runner, args):
    result = runner.invoke(
        main, [*args, PACKAGE], env={feature_gate.FEATURE_VERSION_ENVVAR: "2.0"}
    )

    assert result.exit_code == 2
    assert f"No such command '{args[-1]}'" in result.output
