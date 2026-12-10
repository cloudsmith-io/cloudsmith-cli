"""Tests for `cloudsmith package quarantine|unquarantine` and the old paths."""

import json
from unittest.mock import patch

import pytest

from ... import feature_gate
from ...commands.main import main

ARGS = ["--api-host", "https://api.example.com", "--api-key", "fake-api-key"]
PACKAGE = "acme/repo/pkg"


@pytest.fixture()
def api():
    module = "cloudsmith_cli.cli.commands.package.quarantine"
    with (
        patch(f"{module}.api_quarantine_package") as quarantine,
        patch(f"{module}.api_quarantine_restore_package") as restore,
    ):
        yield {"quarantine": quarantine, "unquarantine": restore}


def invoke(runner, *args, env=None):
    return runner.invoke(main, [*args, *ARGS], env=env, catch_exceptions=False)


def called(api):
    return sorted(n for n, m in api.items() if m.called)


@pytest.mark.parametrize("noun", ["package", "pkg"])
@pytest.mark.parametrize("verb", ["quarantine", "unquarantine"])
def test_package_verbs(runner, api, noun, verb):
    result = invoke(runner, noun, verb, PACKAGE)

    assert result.exit_code == 0, result.output
    assert "deprecated" not in result.stderr
    assert called(api) == [verb]
    api[verb].assert_called_once_with(owner="acme", repo="repo", identifier="pkg")


@pytest.mark.parametrize(
    "verb, message",
    [
        ("quarantine", "Adding repo/pkg to quarantine... OK"),
        ("unquarantine", "Removing repo/pkg from quarantine... OK"),
    ],
)
def test_package_verbs_report_progress(runner, api, verb, message):  # pylint: disable=unused-argument
    result = invoke(runner, "package", verb, PACKAGE)

    assert message in result.output


@pytest.mark.parametrize("verb", ["quarantine", "unquarantine"])
def test_package_verbs_json(runner, api, verb):  # pylint: disable=unused-argument
    result = invoke(runner, "package", verb, PACKAGE, "-F", "json")

    assert json.loads(result.stdout)["data"] == {"slug": "pkg", "status": "OK"}


@pytest.mark.parametrize("verb", ["quarantine", "unquarantine"])
def test_package_verbs_keep_the_page_options(runner, verb):
    result = runner.invoke(main, ["package", verb, "--help"])

    assert "--page-size" in result.output
    assert "--page-all" in result.output


DEPRECATED = [
    (["quarantine", "add"], "quarantine add", "quarantine"),
    (["block", "add"], "quarantine add", "quarantine"),
    (["quarantine", "remove"], "quarantine remove", "unquarantine"),
    (["quarantine", "rm"], "quarantine rm", "unquarantine"),
    (["quarantine", "restore"], "quarantine restore", "unquarantine"),
    (["block", "rm"], "quarantine rm", "unquarantine"),
]


@pytest.mark.parametrize(
    "args, old, verb", DEPRECATED, ids=[" ".join(a) for a, *_ in DEPRECATED]
)
def test_old_paths_run_the_package_verb_and_warn(runner, api, args, old, verb):
    result = invoke(runner, *args, PACKAGE)

    assert result.exit_code == 0, result.output
    assert result.stderr.splitlines()[0] == (
        f"Warning: `cloudsmith {old}` is deprecated and will be removed in "
        f"version 2.0.0. Use `cloudsmith package {verb}` instead."
    )
    assert called(api) == [verb]


def test_old_paths_do_not_warn_with_json_output(runner, api):  # pylint: disable=unused-argument
    result = invoke(runner, "quarantine", "add", PACKAGE, "-F", "json")

    assert result.exit_code == 0, result.output
    assert "deprecated" not in result.stderr
    assert json.loads(result.stdout)["data"] == {"slug": "pkg", "status": "OK"}


def test_root_help_hides_quarantine(runner):
    result = runner.invoke(main, ["--help"])
    names = {
        line.split()[0].split("|")[0]
        for line in result.stdout.split("Commands:")[1].splitlines()
        if line.startswith("  ") and not line.startswith("   ")
    }

    assert "quarantine" not in names
    assert "package" in names


@pytest.mark.parametrize("command", ["quarantine", "block"])
def test_old_paths_are_gone_from_the_removal_release(runner, command):
    result = runner.invoke(
        main,
        [command, "add", PACKAGE],
        env={feature_gate.FEATURE_VERSION_ENVVAR: "2.0"},
    )

    assert result.exit_code == 2
    assert f"No such command '{command}'" in result.output
