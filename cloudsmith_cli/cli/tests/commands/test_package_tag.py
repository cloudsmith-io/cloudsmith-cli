# Copyright 2026 Cloudsmith Ltd
"""Tests for `cloudsmith package tag` and the deprecated `cloudsmith tags`."""

import json
from unittest.mock import patch

import click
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
        (["remove", PACKAGE, "a,b", "-y"], {"action": "remove", "tags": ["a", "b"]}),
        (["remove", PACKAGE, "--all", "-y"], {"action": "clear"}),
        (
            ["update", PACKAGE, "a", "-y"],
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
        (["", "--all"], "Give TAGS or --all, not both."),
    ],
    ids=["neither", "both", "empty-and-all"],
)
def test_remove_needs_tags_or_all(runner, api, args, error):
    result = invoke(runner, "package", "tag", "remove", PACKAGE, *args)

    assert result.exit_code == 2
    assert error in result.output
    api[1].assert_not_called()


@pytest.mark.parametrize(
    "answer, sent", [("y\n", True), ("n\n", False)], ids=["yes", "no"]
)
@pytest.mark.parametrize(
    "args, question, data",
    [
        (
            ["remove", PACKAGE, "--all"],
            "remove every tag that isn't immutable from the pkg package in acme/repo?",
            {"action": "clear"},
        ),
        (
            ["remove", PACKAGE, "a,b"],
            "remove the 'a, b' tags from the pkg package in acme/repo?",
            {"action": "remove", "tags": ["a", "b"]},
        ),
        (
            ["update", PACKAGE, "a"],
            "replace the tags of the pkg package in acme/repo with 'a'?",
            {"action": "replace", "tags": ["a"], "is_immutable": False},
        ),
    ],
    ids=["remove-all", "remove", "update"],
)
def test_changes_ask_to_confirm(runner, api, args, question, data, answer, sent):
    result = runner.invoke(
        main,
        ["package", "tag", *args, *ARGS],
        input=answer,
        catch_exceptions=False,
    )

    assert result.exit_code == 0, result.output
    assert question in result.output
    assert api[1].called is sent
    if sent:
        assert tag_data(api) == data


@pytest.mark.parametrize(
    "args",
    [
        ["package", "tag", "remove", PACKAGE, "--all", "-y"],
        ["package", "tag", "remove", PACKAGE, "--all", "--yes"],
        ["package", "tag", "remove", PACKAGE, "a", "-y"],
        ["package", "tag", "update", PACKAGE, "a", "-y"],
        ["tags", "remove", PACKAGE, "a"],
        ["tags", "replace", PACKAGE, "a"],
        ["tags", "clear", PACKAGE],
    ],
    ids=["all -y", "all --yes", "tags", "update", "old", "old replace", "old clear"],
)
def test_yes_and_the_old_paths_do_not_ask(runner, api, args):
    result = invoke(runner, *args)

    assert result.exit_code == 0, result.output
    assert "certain" not in result.output
    api[1].assert_called_once()


def test_tags_clear_takes_no_yes_option(runner, api):
    result = invoke(runner, "tags", "clear", PACKAGE, "-y")

    assert result.exit_code == 2
    api[1].assert_not_called()


@pytest.mark.parametrize(
    "args",
    [["package", "tag", "remove", "-y"], ["tags", "remove"]],
    ids=["package tag remove", "tags remove"],
)
def test_remove_sends_empty_tags_as_master_did(runner, api, args):
    # A script can pass an empty shell variable as TAGS. `tags remove` sent
    # it before `--all` made TAGS optional, so it still does.
    result = invoke(runner, *args, PACKAGE, "", "-F", "json")

    assert result.exit_code == 0, result.output
    assert tag_data(api) == {"action": "remove", "tags": [""]}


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
            "package tag remove -y",
            {"action": "remove", "tags": ["a"]},
        ),
        (
            ["tags", "rm", PACKAGE, "a"],
            "package tag remove -y",
            {"action": "remove", "tags": ["a"]},
        ),
        (
            ["tags", "clear", PACKAGE],
            "package tag remove --all -y",
            {"action": "clear"},
        ),
        (
            ["tags", "replace", PACKAGE, "a", "--immutable"],
            "package tag update -y",
            {"action": "replace", "tags": ["a"], "is_immutable": True},
        ),
    ],
    ids=["list", "ls", "add", "remove", "rm", "clear", "replace"],
)
def test_tags_runs_package_tag_and_warns(runner, api, args, use, data):
    result = invoke(runner, *args)

    assert result.exit_code == 0, result.output
    # An old alias (`ls`) warns with the name of the command it's an alias of.
    old = "tags " + {"ls": "list", "rm": "remove"}.get(args[1], args[1])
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


def test_tags_clear_help_describes_clear(runner):
    result = runner.invoke(main, ["tags", "clear", "--help"])
    text = " ".join(result.stdout.split())

    assert "tags clear [OPTIONS] OWNER/REPO/PACKAGE\n" in result.stdout
    assert "Deprecated: use `cloudsmith package tag remove --all -y` instead." in text
    assert "Clear all existing (non-immutable) tags" in text
    assert "TAGS" not in result.stdout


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


# Tag shapes from #658: the API can return the tags as a list or null as well
# as a dict of names by type. Both the new and the old path print them.
LIST = [["package", "tag", "list"], ["tags", "list"]]
ADD = [["package", "tag", "add"], ["tags", "add"]]
PATH_IDS = ["package tag", "tags"]


@pytest.mark.parametrize("path", LIST, ids=PATH_IDS)
@pytest.mark.parametrize(
    "tags,immutable,expected_rows",
    [
        ({"info": ["foo", "bar"], "version": ["1.0"]}, {"info": ["foo"]}, 3),
        (None, None, 0),
        ([], [], 0),
        (["foo", "bar"], ["foo"], 2),
        ({"info": ["foo"]}, None, 1),
        ({"info": ["foo"]}, [], 1),
    ],
)
def test_list_handles_tag_shapes(runner, api, path, tags, immutable, expected_rows):
    api[0].return_value = (tags, immutable)

    result = invoke(runner, *path, PACKAGE)

    assert result.exit_code == 0, result.output
    suffix = "tag" if expected_rows == 1 else "tags"
    assert f"Results: {expected_rows} {suffix}" in result.output


@pytest.mark.parametrize("path", ADD, ids=PATH_IDS)
def test_add_handles_list_response(runner, api, path):
    api[1].return_value = (["foo"], [])

    result = invoke(runner, *path, PACKAGE, "foo")

    assert result.exit_code == 0, result.output
    assert "foo" in result.stdout
    assert "info" not in result.stdout
    assert result.stdout.count("Unknown") == 2
    assert "Results: 1 tag" in result.stdout


@pytest.mark.parametrize("path", LIST, ids=PATH_IDS)
@pytest.mark.parametrize(
    "tags,immutable,expected",
    [
        (["foo"], {"info": ["foo"]}, [("foo", "Unknown", "Unknown")]),
        ({"info": ["foo"]}, ["foo"], [("foo", "info", "Unknown")]),
        ({"info": ["foo"]}, None, [("foo", "info", "Unknown")]),
        (
            {"info": ["foo"], "version": ["foo"]},
            {"info": ["foo"]},
            [("foo", "info", "Yes"), ("foo", "version", "No")],
        ),
    ],
)
def test_immutable_names_only_match_within_a_known_type(
    runner, api, path, tags, immutable, expected
):
    api[0].return_value = (tags, immutable)
    with patch(
        "cloudsmith_cli.cli.commands.package.tag.utils.pretty_print_table"
    ) as table:
        result = invoke(runner, *path, PACKAGE)

    assert result.exit_code == 0, result.output
    rows = [tuple(map(click.unstyle, row)) for row in table.call_args.args[1]]
    assert rows == expected


@pytest.mark.parametrize("path", LIST, ids=PATH_IDS)
def test_list_json_output_is_the_api_response(runner, api, path):
    api[0].return_value = ([], None)

    result = invoke(runner, *path, PACKAGE, "-F", "json")

    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout)["data"] == {"tags": [], "tags_immutable": None}
