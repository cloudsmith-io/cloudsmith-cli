"""Tests for `cloudsmith package tag` and the deprecated `cloudsmith tags`."""

import json
from unittest.mock import patch

import pytest

from ... import feature_gate
from ...commands.main import main

ARGS = ["--api-host", "https://api.example.com", "--api-key", "fake-api-key"]
TAGS = ({"info": ["beta", "latest"]}, {"info": ["latest"]})
PACKAGE = "acme/repo/pkg"


@pytest.fixture()
def api():
    module = "cloudsmith_cli.cli.commands.package.tag"
    with (
        patch(f"{module}.api_get_package_tags", return_value=TAGS) as get_tags,
        patch(f"{module}.api_tag_package", return_value=TAGS) as tag_package,
    ):
        yield get_tags, tag_package


def invoke(runner, *args, env=None):
    return runner.invoke(main, [*args, *ARGS], env=env, catch_exceptions=False)


def tag_data(api):
    return api[1].call_args.kwargs["data"]


@pytest.mark.parametrize("noun", ["package", "pkg"])
def test_list(runner, api, noun):
    result = invoke(runner, noun, "tag", "list", PACKAGE)

    assert result.exit_code == 0, result.output
    assert "Results: 2 tags" in result.stdout
    api[0].assert_called_once_with(owner="acme", repo="repo", identifier="pkg")


def test_list_json(runner, api):  # pylint: disable=unused-argument
    result = invoke(runner, "package", "tag", "list", PACKAGE, "-F", "json")

    assert json.loads(result.stdout)["data"] == {
        "tags": TAGS[0],
        "tags_immutable": TAGS[1],
    }


@pytest.mark.parametrize(
    "args, data",
    [
        (
            ["add", PACKAGE, "a, b"],
            {"action": "add", "tags": ["a", "b"], "is_immutable": False},
        ),
        (
            ["add", PACKAGE, "a", "--immutable"],
            {"action": "add", "tags": ["a"], "is_immutable": True},
        ),
        (["remove", PACKAGE, "a,b"], {"action": "remove", "tags": ["a", "b"]}),
        (["remove", PACKAGE, "--all"], {"action": "clear"}),
        (
            ["update", PACKAGE, "a"],
            {"action": "replace", "tags": ["a"], "is_immutable": False},
        ),
    ],
    ids=["add", "add-immutable", "remove", "remove-all", "update"],
)
def test_changes_send_the_tag_action(runner, api, args, data):
    result = invoke(runner, "package", "tag", *args)

    assert result.exit_code == 0, result.output
    assert tag_data(api) == data
    assert result.stderr == ""


@pytest.mark.parametrize(
    "args, error",
    [
        ([], "Give the TAGS to remove, or --all"),
        (["a", "--all"], "Give TAGS or --all, not both."),
    ],
    ids=["neither", "both"],
)
def test_remove_needs_tags_or_all(runner, api, args, error):
    result = invoke(runner, "package", "tag", "remove", PACKAGE, *args)

    assert result.exit_code == 2
    assert error in result.output
    api[1].assert_not_called()


@pytest.mark.parametrize(
    "args, use, data",
    [
        (["tags", "list", PACKAGE], "package tag list", None),
        (["tag", "ls", PACKAGE], "package tag list", None),
        (
            ["tags", "add", PACKAGE, "a"],
            "package tag add",
            {"action": "add", "tags": ["a"], "is_immutable": False},
        ),
        (
            ["tags", "remove", PACKAGE, "a"],
            "package tag remove",
            {"action": "remove", "tags": ["a"]},
        ),
        (
            ["tags", "rm", PACKAGE, "a"],
            "package tag remove",
            {"action": "remove", "tags": ["a"]},
        ),
        (
            ["tags", "clear", PACKAGE],
            "package tag remove --all",
            {"action": "clear"},
        ),
        (
            ["tags", "replace", PACKAGE, "a", "--immutable"],
            "package tag update",
            {"action": "replace", "tags": ["a"], "is_immutable": True},
        ),
    ],
    ids=["list", "ls", "add", "remove", "rm", "clear", "replace"],
)
def test_tags_runs_package_tag_and_warns(runner, api, args, use, data):
    result = invoke(runner, *args)

    assert result.exit_code == 0, result.output
    old = " ".join(["tags", *args[1:2]])
    assert result.stderr.splitlines()[0] == (
        f"Warning: `cloudsmith {old}` is deprecated and will be removed in "
        f"version 2.0.0. Use `cloudsmith {use}` instead."
    )
    if data is not None:
        assert tag_data(api) == data


@pytest.mark.parametrize(
    "args",
    [["tags", "-F", "json", "list", PACKAGE], ["tags", "list", PACKAGE, "-F", "json"]],
    ids=["group", "command"],
)
def test_tags_does_not_warn_with_json_output(runner, api, args):  # pylint: disable=unused-argument
    result = invoke(runner, *args)

    assert result.exit_code == 0, result.output
    assert "deprecated" not in result.stderr
    assert json.loads(result.stdout)["data"]["tags"] == TAGS[0]


def test_tags_clear_takes_no_tags(runner, api):
    result = invoke(runner, "tags", "clear", PACKAGE, "a")

    assert result.exit_code == 2
    api[1].assert_not_called()


def test_root_help_shows_package_but_not_tags(runner):
    result = runner.invoke(main, ["--help"])

    assert "package|pkg" in result.stdout
    assert "tags" not in result.stdout


def test_tags_help_points_to_package_tag(runner):
    result = runner.invoke(main, ["tags", "--help"])

    assert "Deprecated: use `cloudsmith package tag` instead." in result.stdout


def test_tags_is_gone_from_the_removal_release(runner):
    result = runner.invoke(
        main,
        ["tags", "list", PACKAGE],
        env={feature_gate.FEATURE_VERSION_ENVVAR: "2.0"},
    )

    assert result.exit_code == 2
    assert "No such command 'tags'" in result.output
