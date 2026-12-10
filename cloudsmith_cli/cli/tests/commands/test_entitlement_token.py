"""Tests for `cloudsmith entitlement-token` and the commands it replaces."""

import json
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from ... import feature_gate
from ...commands.main import main

ARGS = ["--api-host", "https://api.example.com", "--api-key", "fake-api-key"]
REPO = "acme/repo"
TOKEN = "acme/repo/slug1"
ENTITLEMENT = {
    "name": "ci",
    "user": None,
    "token": "abc",
    "created_at": "2026-01-01T00:00:00Z",
    "updated_at": None,
    "slug_perm": "slug1",
}


def _metric(value):
    keys = ("average", "lowest", "highest", "total")
    return SimpleNamespace(**{k: SimpleNamespace(value=value) for k in keys})


METRICS = SimpleNamespace(
    active=1, inactive=2, total=3, bandwidth=_metric(10), downloads=_metric(20)
)


@pytest.fixture()
def api():
    module = "cloudsmith_cli.core.api.entitlements"
    mocks = {}
    with (
        patch(
            f"{module}.list_entitlements", return_value=([ENTITLEMENT], None)
        ) as mocks["list"],
        patch(f"{module}.create_entitlement", return_value=ENTITLEMENT) as mocks[
            "create"
        ],
        patch(f"{module}.update_entitlement", return_value=ENTITLEMENT) as mocks[
            "update"
        ],
        patch(f"{module}.delete_entitlement") as mocks["delete"],
        patch(f"{module}.refresh_entitlement", return_value=ENTITLEMENT) as mocks[
            "rotate"
        ],
        patch(
            "cloudsmith_cli.core.api.metrics.get_repository_entitlements_metrics",
            return_value=METRICS,
        ) as mocks["metric"],
        patch(
            "cloudsmith_cli.core.api.metrics.get_namespace_entitlements_metrics",
            return_value=METRICS,
        ) as mocks["namespace_metric"],
    ):
        yield mocks


def invoke(runner, *args, env=None):
    return runner.invoke(main, [*args, *ARGS], env=env, catch_exceptions=False)


def called(api):
    return sorted(name for name, mock in api.items() if mock.called)


COMMANDS = [
    (["list", REPO], "list"),
    (["create", REPO, "--name", "ci"], "create"),
    (["update", TOKEN, "--name", "new"], "update"),
    (["delete", TOKEN, "--yes"], "delete"),
    (["rotate", TOKEN, "--yes"], "rotate"),
    (["metric", "list", REPO], "metric"),
]


@pytest.mark.parametrize("args, api_call", COMMANDS, ids=[call for _, call in COMMANDS])
def test_entitlement_token_commands(runner, api, args, api_call):
    result = invoke(runner, "entitlement-token", *args)

    assert result.exit_code == 0, result.output
    assert "deprecated" not in result.stderr
    assert called(api) == [api_call]


def test_list_passes_the_page_and_token_options(runner, api):
    result = invoke(
        runner, "entitlement-token", "list", REPO, "--page", "2", "--show-tokens"
    )

    assert result.exit_code == 0, result.output
    kwargs = api["list"].call_args.kwargs
    assert kwargs["page"] == 2 and kwargs["show_tokens"] is True


def test_list_json(runner, api):  # pylint: disable=unused-argument
    result = invoke(runner, "entitlement-token", "list", REPO, "-F", "json")

    assert json.loads(result.stdout)["data"] == [ENTITLEMENT]


def test_metric_list_for_a_namespace(runner, api):
    result = invoke(runner, "entitlement-token", "metric", "list", "acme")

    assert result.exit_code == 0, result.output
    assert called(api) == ["namespace_metric"]


DEPRECATED = [
    (["entitlements", "list", REPO], "entitlements list", "list", "list"),
    (["ents", "ls", REPO], "entitlements ls", "list", "list"),
    (
        ["entitlements", "create", REPO, "--name", "ci"],
        "entitlements create",
        "create",
        "create",
    ),
    (["ents", "new", REPO, "--name", "ci"], "entitlements new", "create", "create"),
    (
        ["entitlements", "update", TOKEN, "--name", "x"],
        "entitlements update",
        "update",
        "update",
    ),
    (["ents", "set", TOKEN, "--name", "x"], "entitlements set", "update", "update"),
    (
        ["entitlements", "delete", TOKEN, "-y"],
        "entitlements delete",
        "delete",
        "delete",
    ),
    (["ents", "rm", TOKEN, "-y"], "entitlements rm", "delete", "delete"),
    (
        ["entitlements", "refresh", TOKEN, "-y"],
        "entitlements refresh",
        "rotate",
        "rotate",
    ),
    (["list", "entitlements", REPO], "list entitlements", "list", "list"),
    (["ls", "ents", REPO], "list ents", "list", "list"),
    (
        ["metrics", "entitlements", REPO],
        "metrics entitlements",
        "metric list",
        "metric",
    ),
    (["metrics", "ents", REPO], "metrics ents", "metric list", "metric"),
    (["metrics", "tokens", REPO], "metrics tokens", "metric list", "metric"),
]


@pytest.mark.parametrize(
    "args, old, verb, api_call", DEPRECATED, ids=[old for _, old, _, _ in DEPRECATED]
)
def test_old_paths_run_entitlement_token_and_warn(
    runner, api, args, old, verb, api_call
):
    result = invoke(runner, *args)

    assert result.exit_code == 0, result.output
    assert result.stderr.splitlines()[0] == (
        f"Warning: `cloudsmith {old}` is deprecated and will be removed in "
        f"version 2.0.0. Use `cloudsmith entitlement-token {verb}` instead."
    )
    assert called(api) == [api_call]


def test_old_paths_do_not_warn_with_json_output(runner, api):  # pylint: disable=unused-argument
    result = invoke(runner, "entitlements", "list", REPO, "-F", "json")

    assert result.exit_code == 0, result.output
    assert "deprecated" not in result.stderr
    assert json.loads(result.stdout)["data"] == [ENTITLEMENT]


def command_names(runner, *args):
    output = runner.invoke(main, [*args, "--help"]).stdout
    return {
        line.split()[0].split("|")[0]
        for line in output.split("Commands:")[1].splitlines()
        if line.startswith("  ") and not line.startswith("   ")
    }


def test_help_lists_only_the_commands_that_have_not_moved(runner):
    assert command_names(runner, "entitlements") == {"restrict", "sync"}
    assert "entitlements" not in command_names(runner, "list")
    assert command_names(runner, "entitlement-token") == {
        "create",
        "delete",
        "list",
        "metric",
        "rotate",
        "update",
    }


@pytest.mark.parametrize(
    "args, missing",
    [
        (["entitlements", "list", REPO], "list"),
        # The whole `metrics` group is deprecated, so the group itself is gone.
        (["metrics", "entitlements", REPO], "metrics"),
    ],
    ids=["entitlements", "metrics"],
)
def test_old_paths_are_gone_from_the_removal_release(runner, args, missing):
    result = runner.invoke(main, args, env={feature_gate.FEATURE_VERSION_ENVVAR: "2.0"})

    assert result.exit_code == 2
    assert f"No such command '{missing}'" in result.output
