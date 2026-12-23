# Copyright 2026 Cloudsmith Ltd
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
    result = invoke(runner, noun, verb, PACKAGE, "-y")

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
    result = invoke(runner, "package", verb, PACKAGE, "--yes")

    assert message in result.output


@pytest.mark.parametrize("verb", ["quarantine", "unquarantine"])
def test_package_verbs_json(runner, api, verb):  # pylint: disable=unused-argument
    result = invoke(runner, "package", verb, PACKAGE, "-y", "-F", "json")

    assert json.loads(result.stdout)["data"] == {"slug": "pkg", "status": "OK"}


@pytest.mark.parametrize("answer, sent", [("y\n", True), ("n\n", False)])
@pytest.mark.parametrize(
    "verb, question",
    [
        ("quarantine", "add repo/pkg to quarantine?"),
        ("unquarantine", "remove repo/pkg from quarantine?"),
    ],
)
def test_package_verbs_ask_to_confirm(runner, api, verb, question, answer, sent):
    result = runner.invoke(main, ["package", verb, PACKAGE, *ARGS], input=answer)

    assert result.exit_code == 0, result.output
    assert question in result.output
    assert api[verb].called is sent


# Quarantine acts on one package, so the page options did nothing. The new
# verbs leave them out; the old paths keep them until 2.0, so scripts work.
PAGE_OPTIONS = [
    ["--page", "5", "--page-size", "3"],
    ["--page-all"],
    ["-l", "*"],
]


@pytest.mark.parametrize("verb", ["quarantine", "unquarantine"])
def test_package_verbs_have_no_page_options(runner, api, verb):
    help_ = runner.invoke(main, ["package", verb, "--help"])
    result = invoke(runner, "package", verb, PACKAGE, "--page", "1")

    assert "--page" not in help_.output
    assert result.exit_code == 2
    assert "No such option '--page'" in result.output
    assert not any(mock.called for mock in api.values())


@pytest.mark.parametrize("options", PAGE_OPTIONS, ids=" ".join)
@pytest.mark.parametrize(
    "args, verb",
    [
        (["quarantine", "add"], "quarantine"),
        (["quarantine", "remove"], "unquarantine"),
        (["quarantine", "rm"], "unquarantine"),
        (["quarantine", "restore"], "unquarantine"),
        (["block", "add"], "quarantine"),
    ],
    ids=["add", "remove", "rm", "restore", "block add"],
)
def test_old_paths_take_and_ignore_the_page_options(runner, api, args, verb, options):
    result = invoke(runner, *args, PACKAGE, *options, "-F", "json")

    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout)["data"] == {"slug": "pkg", "status": "OK"}
    api[verb].assert_called_once()


def test_old_paths_check_the_page_options_as_before(runner, api):
    result = invoke(runner, "quarantine", "add", PACKAGE, "--page-all", "-p", "2")

    assert result.exit_code == 2
    assert "--page-all" in result.output
    assert not any(mock.called for mock in api.values())


# `old` is the name the warning uses: an old alias (`rm`) warns with the name
# of the command it's an alias of.
DEPRECATED = [
    (["quarantine", "add"], "quarantine add", "quarantine"),
    (["block", "add"], "quarantine add", "quarantine"),
    (["quarantine", "remove"], "quarantine remove", "unquarantine"),
    (["quarantine", "rm"], "quarantine remove", "unquarantine"),
    (["quarantine", "restore"], "quarantine remove", "unquarantine"),
    (["block", "rm"], "quarantine remove", "unquarantine"),
]


@pytest.mark.parametrize(
    "args, old, verb", DEPRECATED, ids=[" ".join(a) for a, *_ in DEPRECATED]
)
def test_old_paths_run_the_package_verb_and_warn(runner, api, args, old, verb):
    result = invoke(runner, *args, PACKAGE)

    assert result.exit_code == 0, result.output
    assert result.stderr.splitlines()[0] == (
        f"Warning: `cloudsmith {old}` is deprecated and will be removed in "
        f"version 2.0.0. Use `cloudsmith package {verb} -y` instead."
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
