# Copyright 2026 Cloudsmith Ltd
"""Tests for `cloudsmith package metric list` and the old paths."""

import json
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from ... import feature_gate
from ...commands.main import main

ARGS = ["--api-host", "https://api.example.com", "--api-key", "fake-api-key"]
REPO = "acme/repo"
GET_METRICS = "cloudsmith_cli.core.api.metrics.get_repository_packages_metrics"


def _metric(value):
    keys = ("average", "lowest", "highest", "total")
    return SimpleNamespace(**{k: SimpleNamespace(value=value) for k in keys})


METRICS = SimpleNamespace(
    active=1,
    inactive=2,
    total=3,
    bandwidth=_metric(10),
    downloads=_metric(20),
    to_dict=lambda: {"active": 1, "inactive": 2, "total": 3},
)


@pytest.fixture()
def api():
    with patch(GET_METRICS, return_value=METRICS) as get_metrics:
        yield get_metrics


def invoke(runner, *args, env=None):
    return runner.invoke(main, [*args, *ARGS], env=env, catch_exceptions=False)


def command_names(output):
    return {
        line.split()[0].split("|")[0]
        for line in output.split("Commands:")[1].splitlines()
        if line.startswith("  ") and not line.startswith("   ")
    }


def assert_called_for_repo(api):
    api.assert_called_once_with(
        owner="acme", repo="repo", packages="slug1", start="2026-01-01", finish=None
    )


NEW = [["package", "metric", "list"], ["pkg", "metric", "list"]]
NEW_IDS = [" ".join(args) for args in NEW]


@pytest.mark.parametrize("args", NEW, ids=NEW_IDS)
def test_package_metric_list(runner, api, args):
    result = invoke(runner, *args, REPO, "--packages", "slug1", "--start", "2026-01-01")

    assert result.exit_code == 0, result.output
    assert "deprecated" not in result.stderr
    assert "Activity Summary" in result.output
    assert_called_for_repo(api)


@pytest.mark.parametrize("args", NEW, ids=NEW_IDS)
def test_package_metric_list_needs_a_repository(runner, api, args):
    result = invoke(runner, *args, "acme")

    assert result.exit_code == 2
    assert "OWNER/REPO" in result.output
    api.assert_not_called()


def test_package_metric_list_json(runner, api):
    result = invoke(
        runner,
        "package",
        "metric",
        "list",
        REPO,
        "--packages",
        "slug1",
        "--start",
        "2026-01-01",
        "-F",
        "json",
    )

    assert result.exit_code == 0, result.output
    assert "deprecated" not in result.stderr
    assert json.loads(result.stdout)["data"] == METRICS.to_dict()
    assert_called_for_repo(api)


# The second item is the name the warning uses: an old alias (`pkgs`) warns
# with the name of the command it's an alias of.
DEPRECATED = [
    (["metrics", "packages"], "metrics packages"),
    (["metrics", "pkgs"], "metrics packages"),
]
OLD_ARGS = [args for args, _ in DEPRECATED]
IDS = [" ".join(args) for args in OLD_ARGS]


@pytest.mark.parametrize("args, old", DEPRECATED, ids=IDS)
def test_old_paths_run_the_package_verb_and_warn(runner, api, args, old):
    result = invoke(runner, *args, REPO, "--packages", "slug1", "--start", "2026-01-01")

    assert result.exit_code == 0, result.output
    assert result.stderr.splitlines()[0] == (
        f"Warning: `cloudsmith {old}` is deprecated and will be removed in "
        "version 2.0.0. Use `cloudsmith package metric list` instead."
    )
    assert_called_for_repo(api)


@pytest.mark.parametrize("args", OLD_ARGS, ids=IDS)
def test_old_paths_need_a_repository(runner, api, args):
    result = invoke(runner, *args, "acme")

    assert result.exit_code == 2
    assert "OWNER/REPO" in result.output
    api.assert_not_called()


@pytest.mark.parametrize("args", OLD_ARGS, ids=IDS)
def test_old_paths_do_not_warn_with_json_output(runner, api, args):
    result = invoke(
        runner,
        *args,
        REPO,
        "--packages",
        "slug1",
        "--start",
        "2026-01-01",
        "-F",
        "json",
    )

    assert result.exit_code == 0, result.output
    assert "deprecated" not in result.stderr
    assert json.loads(result.stdout)["data"] == METRICS.to_dict()
    assert_called_for_repo(api)


def test_root_help_hides_metrics(runner):
    result = runner.invoke(main, ["--help"])
    names = command_names(result.stdout)

    assert "metrics" not in names
    assert "package" in names


def test_metrics_help_shows_the_deprecation(runner):
    result = runner.invoke(main, ["metrics", "--help"])

    expected = (
        "Deprecated: use `cloudsmith package metric list` or `cloudsmith "
        "entitlement-token metric list` instead."
    )

    assert result.exit_code == 0, result.output
    # Click wraps the help text, and may break a line after a hyphen.
    assert "".join(expected.split()) in "".join(result.stdout.split())


def test_package_help_shows_metric(runner):
    result = runner.invoke(main, ["package", "--help"])

    assert "metric" in command_names(result.stdout)


@pytest.mark.parametrize("args", OLD_ARGS, ids=IDS)
def test_old_paths_are_gone_from_the_removal_release(runner, args):
    result = runner.invoke(
        main, [*args, REPO], env={feature_gate.FEATURE_VERSION_ENVVAR: "2.0"}
    )

    assert result.exit_code == 2
    assert "No such command 'metrics'" in result.output
