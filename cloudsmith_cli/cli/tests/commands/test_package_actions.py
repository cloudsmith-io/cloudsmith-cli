"""Tests for `cloudsmith package copy|move|delete|resynchronize` and the old paths."""

import json
from unittest.mock import patch

import pytest

from ... import feature_gate
from ...commands.main import main

ARGS = ["--api-host", "https://api.example.com", "--api-key", "fake-api-key"]
PACKAGE = "acme/repo/pkg"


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
        patch(
            "cloudsmith_cli.cli.commands.package.resynchronize.api_resync_package"
        ) as mocks["resync"],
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
    (["delete", PACKAGE, "--yes"], "delete"),
    (["resynchronize", PACKAGE], "resync"),
    (["resync", PACKAGE], "resync"),
]


@pytest.mark.parametrize("args, api_call", COMMANDS, ids=[a[0] for a, _ in COMMANDS])
def test_package_actions(runner, api, args, api_call):
    result = invoke(runner, "package", *args)

    assert result.exit_code == 0, result.output
    assert "deprecated" not in result.stderr
    assert called(api) == [api_call]


def test_copy_reports_the_new_package_and_waits_for_sync(runner, api):
    result = invoke(runner, "package", "copy", PACKAGE, "dest")

    assert "Copied: acme/dest/new-slug (perm1)" in result.output
    api["copy"].assert_called_once_with(
        owner="acme", repo="repo", identifier="pkg", destination="dest"
    )
    assert waited(api)


def test_no_wait_for_sync_skips_the_wait(runner, api):
    result = invoke(runner, "package", "copy", PACKAGE, "dest", "--no-wait-for-sync")

    assert result.exit_code == 0, result.output
    assert not waited(api)


def test_delete_asks_before_deleting(runner, api):
    result = runner.invoke(
        main, ["package", "delete", PACKAGE, *ARGS], input="n\n", catch_exceptions=False
    )

    assert "delete the pkg from acme/repo" in result.output
    api["delete"].assert_not_called()


def test_delete_json(runner, api):  # pylint: disable=unused-argument
    result = invoke(runner, "package", "delete", PACKAGE, "--yes", "-F", "json")

    assert json.loads(result.stdout)["data"] == {"slug": "pkg", "status": "OK"}


def test_a_failed_sync_retries_through_the_moved_resync_helper(runner):
    # wait_for_package_sync (push.py) resynchronises a package whose sync
    # failed, using resync_package, which moved to package/resynchronize.py.
    failed = (False, True, 100, "Failed", "Sync", None)
    synced = (True, False, 100, "Completed", "Fully Synchronised", None)
    with (
        patch(
            "cloudsmith_cli.cli.commands.push.get_package_status",
            side_effect=[failed, synced],
        ),
        patch(
            "cloudsmith_cli.cli.commands.package.resynchronize.api_resync_package"
        ) as resync,
    ):
        result = invoke(runner, "package", "resynchronize", PACKAGE, "-F", "json")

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
