# Copyright 2026 Cloudsmith Ltd
"""Tests for `cloudsmith package copy|move|delete|resynchronize` and the old paths."""

import json
from unittest.mock import patch

import pytest

from ....core.api.exceptions import ApiException
from ... import feature_gate
from ...commands.main import main
from ...commands.package.delete import package_reference

ARGS = ["--api-host", "https://api.example.com", "--api-key", "fake-api-key"]
PACKAGE = "acme/repo/pkg"
ALLOW = "--allow-package-deletion"
DATA = {
    "format": "npm",
    "name": "lodash",
    "version": "4.18.1",
    "filename": "lodash-4.18.1.tgz",
    "slug_perm": "perm1",
}


@pytest.fixture()
def api():
    mocks = {}
    with (
        patch(
            "cloudsmith_cli.cli.commands.package.copy.api_copy_package",
            return_value=("perm1", "new-slug"),
        ) as mocks["copy"],
        patch(
            "cloudsmith_cli.cli.commands.package.move.api_move_package",
            return_value=("perm1", "new-slug"),
        ) as mocks["move"],
        patch("cloudsmith_cli.cli.commands.package.delete.api_delete_package") as mocks[
            "delete"
        ],
        patch("cloudsmith_cli.cli.package_sync.api_resync_package") as mocks["resync"],
        patch("cloudsmith_cli.cli.commands.package.copy.wait_for_package_sync") as w1,
        patch("cloudsmith_cli.cli.commands.package.move.wait_for_package_sync") as w2,
        patch(
            "cloudsmith_cli.cli.commands.package.resynchronize.wait_for_package_sync"
        ) as w3,
    ):
        mocks["wait"] = (w1, w2, w3)
        yield mocks


def invoke(runner, *args, env=None):
    return runner.invoke(main, [*args, *ARGS], env=env, catch_exceptions=False)


def called(api):
    return sorted(n for n, m in api.items() if n != "wait" and m.called)


def waited(api):
    return any(m.called for m in api["wait"])


COMMANDS = [
    (["copy", PACKAGE, "dest"], "copy"),
    (["move", PACKAGE, "dest", "--yes"], "move"),
    (["delete", PACKAGE, ALLOW], "delete"),
    (["resynchronize", PACKAGE], "resync"),
    (["resync", PACKAGE], "resync"),
]


@pytest.mark.parametrize("args, api_call", COMMANDS, ids=[a[0] for a, _ in COMMANDS])
def test_package_actions(runner, api, args, api_call):
    result = invoke(runner, "package", *args)

    assert result.exit_code == 0, result.output
    assert "deprecated" not in result.stderr
    assert called(api) == [api_call]


def test_copy_reports_the_new_package(runner, api):
    result = invoke(runner, "package", "copy", PACKAGE, "dest")

    assert "Copied: acme/dest/new-slug (perm1)" in result.output
    api["copy"].assert_called_once_with(
        owner="acme", repo="repo", identifier="pkg", destination="dest"
    )


NEW = [
    ["package", "copy", PACKAGE, "dest"],
    ["package", "move", PACKAGE, "dest", "-y"],
    ["package", "resynchronize", PACKAGE],
]
OLD = [
    ["copy", PACKAGE, "dest"],
    ["move", PACKAGE, "dest", "-y"],
    ["resync", PACKAGE],
]


@pytest.mark.parametrize(
    "args, expected",
    [(args, False) for args in NEW]
    + [([*args, "--wait"], True) for args in NEW]
    + [(args, True) for args in OLD]
    + [([*args, "--no-wait-for-sync"], False) for args in OLD]
    + [([*args, "-W"], False) for args in OLD],
    ids=lambda value: " ".join(value) if isinstance(value, list) else None,
)
def test_new_paths_wait_with_a_flag_and_old_paths_by_default(
    runner, api, args, expected
):
    result = invoke(runner, *args)

    assert result.exit_code == 0, result.output
    assert waited(api) is expected


@pytest.mark.parametrize("args", NEW, ids=lambda args: args[1])
def test_new_paths_have_no_option_to_skip_the_wait(runner, api, args):
    result = invoke(runner, *args, "--no-wait-for-sync")

    assert result.exit_code == 2
    assert called(api) == []


@pytest.fixture()
def lookup():
    with patch(
        "cloudsmith_cli.cli.commands.package.delete.api_get_package", return_value=DATA
    ) as mock:
        yield mock


def test_delete_asks_to_type_the_package_reference(runner, api, lookup):
    with patch("cloudsmith_cli.cli.utils.can_prompt", return_value=True):
        result = runner.invoke(
            main, ["package", "delete", PACKAGE, *ARGS], input="y\nlodash@4.18.1\n"
        )

    assert result.exit_code == 0, result.output
    assert "deletes the npm package lodash@4.18.1 from acme/repo" in result.output
    assert "You typed 'y', which doesn't match." in result.output
    lookup.assert_called_once_with(owner="acme", repo="repo", identifier="pkg")
    api["delete"].assert_called_once_with(owner="acme", repo="repo", identifier="pkg")


def test_delete_changes_nothing_when_the_package_is_missing(runner, api, lookup):
    lookup.side_effect = ApiException(status=404, detail="Not found")
    with patch("cloudsmith_cli.cli.utils.can_prompt", return_value=True):
        result = runner.invoke(main, ["package", "delete", PACKAGE, *ARGS])

    assert "status: 404" in result.output
    api["delete"].assert_not_called()


@pytest.mark.parametrize("flags", [[], ["-y"]], ids=["none", "-y"])
def test_delete_without_a_terminal_needs_the_allow_flag(runner, api, lookup, flags):
    result = invoke(runner, "package", "delete", PACKAGE, *flags)

    assert result.exit_code == 2
    assert f"pass {ALLOW}" in result.stderr
    lookup.assert_not_called()
    api["delete"].assert_not_called()


@pytest.mark.parametrize(
    "changes, reference",
    [
        ({}, "lodash@4.18.1"),
        ({"format": "python", "filename": "a-1-py3.whl"}, "a-1-py3.whl"),
        (
            {"format": "docker", "version": "0123456789abcdef" * 4},
            "lodash@0123456789ab",
        ),
        ({"format": "docker", "version": "latest"}, "lodash@latest"),
        ({"format": "raw", "version": None}, "lodash"),
        ({"name": None, "version": None}, "lodash-4.18.1.tgz"),
        ({"name": None, "version": None, "filename": None}, "perm1"),
    ],
)
def test_package_reference(changes, reference):
    assert package_reference({**DATA, **changes}) == reference


def test_old_delete_still_asks_yes_or_no(runner, api):
    result = runner.invoke(main, ["delete", PACKAGE, *ARGS], input="n\n")

    assert "delete the pkg from acme/repo" in result.output
    api["delete"].assert_not_called()


def test_delete_json(runner, api):  # pylint: disable=unused-argument
    result = invoke(runner, "package", "delete", PACKAGE, ALLOW, "-F", "json")

    assert json.loads(result.stdout)["data"] == {"slug": "pkg", "status": "OK"}


def test_a_failed_sync_retries_through_the_resync_helper(runner):
    # wait_for_package_sync resynchronises a package whose sync failed, using
    # resync_package. Both live in package_sync.py.
    failed = (False, True, 100, "Failed", "Sync", None)
    synced = (True, False, 100, "Completed", "Fully Synchronised", None)
    with (
        patch(
            "cloudsmith_cli.cli.package_sync.get_package_status",
            side_effect=[failed, synced],
        ),
        patch("cloudsmith_cli.cli.package_sync.api_resync_package") as resync,
    ):
        result = invoke(
            runner, "package", "resynchronize", PACKAGE, "--wait", "-F", "json"
        )

    assert result.exit_code == 0, result.output
    # Once for the command, once for the retry after the failed sync.
    assert resync.call_count == 2


DEPRECATED = [
    (["copy", PACKAGE, "dest"], "copy", "copy", "copy"),
    (["cp", PACKAGE, "dest"], "copy", "copy", "copy"),
    (["move", PACKAGE, "dest", "-y"], "move", "move", "move"),
    (["mv", PACKAGE, "dest", "-y"], "move", "move", "move"),
    (["promote", PACKAGE, "dest", "-y"], "move", "move", "move"),
    (["delete", PACKAGE, "-y"], "delete", "delete", "delete"),
    (["rm", PACKAGE, "-y"], "delete", "delete", "delete"),
    (["resync", PACKAGE], "resync", "resynchronize", "resync"),
]


@pytest.mark.parametrize(
    "args, old, verb, api_call", DEPRECATED, ids=[a[0] for a, *_ in DEPRECATED]
)
def test_old_paths_run_the_package_verb_and_warn(
    runner, api, args, old, verb, api_call
):
    result = invoke(runner, *args)

    assert result.exit_code == 0, result.output
    assert result.stderr.splitlines()[0] == (
        f"Warning: `cloudsmith {old}` is deprecated and will be removed in "
        f"version 2.0.0. Use `cloudsmith package {verb}` instead."
    )
    assert called(api) == [api_call]


def test_old_paths_do_not_warn_with_json_output(runner, api):  # pylint: disable=unused-argument
    result = invoke(runner, "delete", PACKAGE, "--yes", "-F", "json")

    assert result.exit_code == 0, result.output
    assert "deprecated" not in result.stderr


def test_root_help_shows_none_of_the_old_paths(runner):
    result = runner.invoke(main, ["--help"])
    names = {
        line.split()[0].split("|")[0]
        for line in result.stdout.split("Commands:")[1].splitlines()
        if line.startswith("  ") and not line.startswith("   ")
    }

    assert not names & {"copy", "move", "delete", "resync"}
    assert "package" in names


@pytest.mark.parametrize("command", ["copy", "move", "delete", "resync"])
def test_old_paths_are_gone_from_the_removal_release(runner, command):
    result = runner.invoke(
        main, [command, PACKAGE], env={feature_gate.FEATURE_VERSION_ENVVAR: "2.0"}
    )

    assert result.exit_code == 2
    assert f"No such command '{command}'" in result.output
