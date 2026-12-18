# Copyright 2026 Cloudsmith Ltd
"""Tests for `cloudsmith package view` and the deprecated `cloudsmith status`."""

import json
import subprocess
import sys
from unittest.mock import patch

import pytest

from ....core.api.exceptions import ApiException
from ... import feature_gate, usage_capture
from ...commands.main import main

ARGS = ["--api-host", "https://api.example.com", "--api-key", "fake-api-key"]
PACKAGE = "acme/repo/pkg"
SYNCED = (True, False, 100, "Completed", "Fully Synchronised", None)
FAILED = (False, True, 0, "Failed", None, "Bad checksum")
WARNING = (
    "Warning: `cloudsmith status` is deprecated and will be removed in version "
    "2.0.0. Use `cloudsmith package view` instead."
)


@pytest.fixture()
def get_status():
    with patch(
        "cloudsmith_cli.cli.commands.package.view.api_get_package_status",
        return_value=SYNCED,
    ) as mock:
        yield mock


def invoke(runner, *args, env=None):
    return runner.invoke(main, [*args, *ARGS], env=env, catch_exceptions=False)


@pytest.mark.parametrize("noun", ["package", "pkg"])
def test_view_shows_the_status(runner, get_status, noun):
    result = invoke(runner, noun, "view", PACKAGE)

    assert result.exit_code == 0, result.output
    assert "The package status is: Completed / Fully Synchronised" in result.stdout
    assert result.stderr == ""
    get_status.assert_called_once_with("acme", "repo", "pkg")


def test_view_shows_the_reason_a_package_failed(runner, get_status):
    get_status.return_value = FAILED

    result = invoke(runner, "package", "view", PACKAGE)

    assert "The package status is: Failed" in result.stdout
    assert "Reason given: Bad checksum" in result.stdout


def test_view_json(runner, get_status):  # pylint: disable=unused-argument
    result = invoke(runner, "package", "view", PACKAGE, "-F", "json")

    assert json.loads(result.stdout)["data"] == {
        "ok": True,
        "failed": False,
        "status": "Completed",
        "stage": "Fully Synchronised",
        "reason": None,
        "slug": "pkg",
    }


@pytest.mark.parametrize("fmt", ["json", "pretty_json"])
def test_view_missing_package_returns_404(runner, get_status, fmt):
    # A script reads the JSON error and the exit status, so check both.
    get_status.side_effect = ApiException(status=404, detail="Package missing")

    result = invoke(runner, "package", "view", PACKAGE, "-F", fmt)

    assert json.loads(result.stdout)["meta"]["code"] == 404
    assert result.return_value == 404


@pytest.mark.parametrize("command", ["status", "stat"], ids=["name", "prefix"])
def test_status_runs_package_view_and_warns(runner, get_status, command):
    result = invoke(runner, command, PACKAGE)

    assert result.exit_code == 0, result.output
    assert "The package status is: Completed / Fully Synchronised" in result.stdout
    assert result.stderr.strip() == WARNING
    get_status.assert_called_once_with("acme", "repo", "pkg")


@pytest.mark.parametrize(
    "args",
    [["status", PACKAGE, "-F", "json"], ["-F", "json", "status", PACKAGE]],
    ids=["command", "root"],
)
def test_status_does_not_warn_with_json_output(runner, get_status, args):  # pylint: disable=unused-argument
    result = invoke(runner, *args)

    assert result.exit_code == 0, result.output
    assert "deprecated" not in result.stderr
    assert json.loads(result.stdout)["data"]["slug"] == "pkg"


def test_root_help_shows_package_but_not_status(runner):
    result = runner.invoke(main, ["--help"])
    names = {
        line.split()[0].split("|")[0]
        for line in result.stdout.split("Commands:")[1].splitlines()
        if line.startswith("  ") and not line.startswith("   ")
    }

    assert "package" in names
    assert "status" not in names


def test_status_records_the_status_command(get_status):  # pylint: disable=unused-argument
    captured = {}
    original = usage_capture.collect_facts

    def collect(meta, **kwargs):
        captured["facts"] = original(meta, **kwargs)
        return captured["facts"]

    with patch.object(usage_capture, "collect_facts", collect):
        main(  # pylint: disable=no-value-for-parameter
            args=["status", PACKAGE, *ARGS], standalone_mode=False
        )

    assert captured["facts"].command == "status"


def test_status_is_gone_from_the_removal_release(runner):
    result = runner.invoke(
        main, ["status", PACKAGE], env={feature_gate.FEATURE_VERSION_ENVVAR: "2.0"}
    )

    assert result.exit_code == 2
    assert "No such command 'status'" in result.output


def test_status_resolves_on_a_fresh_start():
    # A deprecated top-level command is registered when its module is imported
    # lazily, so check it in a new interpreter that has imported nothing yet.
    code = (
        "from cloudsmith_cli.cli.commands.main import main\n"
        "ctx = main.make_context('cloudsmith', [], resilient_parsing=True)\n"
        "cmd = main.get_command(ctx, 'status')\n"
        "print(type(cmd).__name__, cmd.use)\n"
    )
    result = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, check=True
    )

    assert result.stdout.strip() == "DeprecatedCommand package view"
