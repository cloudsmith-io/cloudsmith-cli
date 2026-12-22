# Copyright 2026 Cloudsmith Ltd
"""Tests for `cloudsmith policy deny view` and the deprecated `policy deny get`."""

import json
from unittest.mock import patch

import pytest

from .....core.api.exceptions import ApiException
from .... import feature_gate, usage_capture
from ....commands.main import main

ARGS = ["--api-host", "https://api.example.com", "--api-key", "fake-api-key"]
POLICY = {
    "name": "no-old-lodash",
    "description": "Block old lodash",
    "package_query_string": "name:lodash AND version:<4",
    "enabled": True,
    "created_at": "2026-12-01T10:00:00Z",
    "updated_at": "2026-12-02T10:00:00Z",
    "slug_perm": "aBcDeF123456",
}
WARNING = (
    "Warning: `cloudsmith policy deny get` is deprecated and will be removed in "
    "version 2.0.0. Use `cloudsmith policy deny view` instead."
)


@pytest.fixture()
def get_policy():
    with patch(
        "cloudsmith_cli.cli.commands.policy.deny.orgs.get_deny_policy",
        return_value=POLICY,
    ) as mock:
        yield mock


def invoke(runner, *args, env=None):
    return runner.invoke(main, [*args, *ARGS], env=env, catch_exceptions=False)


def command_names(output):
    return {
        line.split()[0].split("|")[0]
        for line in output.split("Commands:")[1].splitlines()
        if line.startswith("  ") and not line.startswith("   ")
    }


def test_view_shows_the_policy(runner, get_policy):
    result = invoke(runner, "policy", "deny", "view", "acme", "aBcDeF123456")

    assert result.exit_code == 0, result.output
    assert "no-old-lodash" in result.stdout
    assert "aBcDeF123456" in result.stdout
    assert result.stderr == ""
    get_policy.assert_called_once_with(owner="acme", slug_perm="aBcDeF123456")


def test_view_json(runner, get_policy):  # pylint: disable=unused-argument
    result = invoke(runner, "policy", "deny", "view", "acme", "x", "-F", "json")

    assert json.loads(result.stdout)["data"] == [POLICY]


def test_view_missing_policy_returns_404(runner, get_policy):
    get_policy.side_effect = ApiException(status=404, detail="Not found")

    result = invoke(runner, "policy", "deny", "view", "acme", "x", "-F", "json")

    assert json.loads(result.stdout)["meta"]["code"] == 404
    assert result.return_value == 404


def test_get_runs_view_and_warns(runner, get_policy):
    result = invoke(runner, "policy", "deny", "get", "acme", "aBcDeF123456")

    assert result.exit_code == 0, result.output
    assert "no-old-lodash" in result.stdout
    assert result.stderr.strip() == WARNING
    get_policy.assert_called_once_with(owner="acme", slug_perm="aBcDeF123456")


@pytest.mark.parametrize(
    "args",
    [
        ["policy", "deny", "get", "acme", "x", "-F", "json"],
        ["policy", "deny", "-F", "json", "get", "acme", "x"],
        ["policy", "-F", "json", "deny", "get", "acme", "x"],
    ],
    ids=["command", "deny", "policy"],
)
def test_get_does_not_warn_with_json_output(runner, get_policy, args):  # pylint: disable=unused-argument
    result = invoke(runner, *args)

    assert result.exit_code == 0, result.output
    assert "deprecated" not in result.stderr
    assert json.loads(result.stdout)["data"] == [POLICY]


def test_deny_help_shows_view_but_not_get(runner):
    names = command_names(runner.invoke(main, ["policy", "deny", "--help"]).stdout)

    assert "view" in names
    assert "get" not in names


def test_get_records_the_get_command(get_policy):  # pylint: disable=unused-argument
    captured = {}
    original = usage_capture.collect_facts

    def collect(meta, **kwargs):
        captured["facts"] = original(meta, **kwargs)
        return captured["facts"]

    with patch.object(usage_capture, "collect_facts", collect):
        main(  # pylint: disable=no-value-for-parameter
            args=["policy", "deny", "get", "acme", "x", *ARGS], standalone_mode=False
        )

    assert captured["facts"].command == "policy deny get"


def test_get_is_gone_from_the_removal_release(runner):
    result = runner.invoke(
        main,
        ["policy", "deny", "get", "acme", "x"],
        env={feature_gate.FEATURE_VERSION_ENVVAR: "2.0"},
    )

    assert result.exit_code == 2
    assert "No such command 'get'" in result.output
