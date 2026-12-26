# Copyright 2026 Cloudsmith Ltd
"""Tests for `cloudsmith entitlement-token` and the commands it replaces."""

import json
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from ....core.api.exceptions import ApiException
from ... import feature_gate
from ...commands.main import main

ARGS = ["--api-host", "https://api.example.com", "--api-key", "fake-api-key"]
REPO = "acme/repo"
TOKEN = "acme/repo/slug1"
ALLOW = "--allow-entitlement-token-deletion"
ENTITLEMENT = {
    "name": "ci",
    "user": None,
    "token": "ExampleToken1234",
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
        patch(f"{module}.restrict_entitlement", return_value=ENTITLEMENT) as mocks[
            "restrict"
        ],
        patch(f"{module}.delete_entitlement") as mocks["delete"],
        patch(
            f"{module}.sync_entitlements", return_value=([ENTITLEMENT], None)
        ) as mocks["replace"],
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
    (["delete", TOKEN, ALLOW], "delete"),
    (["rotate", TOKEN, "--yes"], "rotate"),
    (["replace", REPO, "--from", "source", ALLOW], "replace"),
    (["metric", "list", REPO], "metric"),
]


@pytest.mark.parametrize("args, api_call", COMMANDS, ids=[call for _, call in COMMANDS])
def test_entitlement_token_commands(runner, api, args, api_call):
    result = invoke(runner, "entitlement-token", *args)

    assert result.exit_code == 0, result.output
    assert "deprecated" not in result.stderr
    assert called(api) == [api_call]


@pytest.mark.parametrize("fmt", ["json", "pretty_json"])
@pytest.mark.parametrize(
    "route, confirm",
    [
        ("entitlement-token delete", ALLOW),
        ("entitlements delete", "--yes"),
        ("ents rm", "--yes"),
    ],
)
def test_delete_returns_json(runner, api, route, confirm, fmt):
    # The progress text goes to stderr, so a script reads only the JSON.
    result = invoke(runner, *route.split(), TOKEN, confirm, "-F", fmt)

    assert result.exit_code == 0, result.output
    api["delete"].assert_called_once_with(owner="acme", repo="repo", identifier="slug1")
    assert json.loads(result.stdout) == {"data": {"status": "OK"}}


@pytest.fixture()
def terminal():
    """Make the command believe that a person can answer its prompts."""
    with patch("cloudsmith_cli.cli.utils.can_prompt", return_value=True):
        yield


def answer(runner, *args, text):
    return runner.invoke(main, [*args, *ARGS], input=text)


def test_delete_asks_to_type_delete_until_it_matches(runner, api, terminal):  # pylint: disable=unused-argument
    result = answer(runner, "entitlement-token", "delete", TOKEN, text="y\ndelete\n")

    assert result.exit_code == 0, result.output
    assert "Anyone who uses it loses access." in result.stdout
    assert "You typed 'y', which doesn't match." in result.stdout
    assert called(api) == ["delete"]


def test_delete_changes_nothing_when_the_answer_never_matches(runner, api, terminal):  # pylint: disable=unused-argument
    result = answer(runner, "entitlement-token", "delete", TOKEN, text="no\n")

    assert result.exit_code == 1
    assert not called(api)


@pytest.mark.parametrize("flags", [[], ["-y"], ["--yes"]], ids=["none", "-y", "--yes"])
def test_delete_without_a_terminal_needs_the_allow_flag(runner, api, flags):
    result = invoke(runner, "entitlement-token", "delete", TOKEN, *flags)

    assert result.exit_code == 2
    assert f"pass {ALLOW}" in result.stderr
    assert ("-y/--yes doesn't confirm this" in result.stderr) is bool(flags)
    assert not called(api)


def test_delete_without_a_terminal_returns_a_json_error(runner, api, monkeypatch):
    args = ["entitlement-token", "delete", TOKEN, "-y", "-F", "json"]
    # The CLI reads the format of a usage error from the command line.
    monkeypatch.setattr("sys.argv", ["cloudsmith", *args])
    result = invoke(runner, *args)

    assert result.exit_code == 2
    assert ALLOW in json.loads(result.stdout)["detail"]
    assert not called(api)


@pytest.mark.parametrize("source", ["source", "acme/source"])
def test_replace_asks_for_the_target_and_masks_the_tokens(
    runner, api, terminal, source
):  # pylint: disable=unused-argument
    result = answer(
        runner,
        "entitlement-token",
        "replace",
        REPO,
        "--from",
        source,
        text="acme/source\nacme/repo\n",
    )

    assert result.exit_code == 0, result.output
    assert "deletes ALL of the entitlements in acme/repo" in result.stdout
    assert "You typed 'acme/source', which doesn't match." in result.stdout
    assert ENTITLEMENT["token"] not in result.output
    api["replace"].assert_called_once_with(
        owner="acme", repo="repo", source="source", show_tokens=False
    )


@pytest.mark.parametrize("flags", [[], ["-y"]], ids=["none", "-y"])
def test_replace_without_a_terminal_needs_the_allow_flag(runner, api, flags):
    result = invoke(
        runner, "entitlement-token", "replace", REPO, "--from", "source", *flags
    )

    assert result.exit_code == 2
    assert f"pass {ALLOW}" in result.stderr
    assert not called(api)


@pytest.mark.parametrize(
    "source, problem",
    [
        ("other/source", "same namespace"),
        ("repo", "different repository"),
        ("acme/repo", "different repository"),
        ("acme/", "REPO or OWNER/REPO"),
        ("/source", "REPO or OWNER/REPO"),
        ("a/b/c", "REPO or OWNER/REPO"),
        ("", "REPO or OWNER/REPO"),
    ],
)
def test_replace_rejects_a_bad_source(runner, api, source, problem):
    result = invoke(
        runner, "entitlement-token", "replace", REPO, "--from", source, ALLOW
    )

    assert result.exit_code == 2
    assert problem in result.stderr
    assert not called(api)


def test_old_sync_still_takes_yes_and_shows_tokens(runner, api):
    result = invoke(
        runner,
        *["entitlements", "sync", REPO, "source", "-y", "--show-tokens", "-F", "json"],
    )

    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout)["data"] == [ENTITLEMENT]
    api["replace"].assert_called_once_with(
        owner="acme", repo="repo", source="source", show_tokens=True
    )


def test_old_sync_still_asks_yes_or_no(runner, api):
    result = answer(runner, "entitlements", "sync", REPO, "source", text="n\n")

    assert "Are you absolutely certain" in result.stdout
    assert not called(api)


LIMITS = [
    *["--limit-num-clients", "0", "--limit-num-downloads", "1000"],
    *["--limit-bandwidth", "1", "--limit-bandwidth-unit", "gigabyte"],
    *["--limit-package-query", "name:a", "--limit-path-query", ""],
    *["--limit-date-range-from", "2027-01-01T00:00:00Z"],
    *["--limit-date-range-to", "2027-12-31T23:59:59Z"],
]


def test_update_sends_only_the_limits_given(runner, api):
    result = invoke(
        runner,
        *["entitlement-token", "update", TOKEN, *LIMITS],
        *["--limit-reset-period", "monthly"],
    )

    assert result.exit_code == 0, result.output
    assert called(api) == ["update"]
    assert api["update"].call_args.kwargs["limits"] == {
        "limit_num_clients": 0,
        "limit_num_downloads": 1000,
        "limit_bandwidth": 1,
        "limit_bandwidth_unit": "Gigabyte",
        "limit_package_query": "name:a",
        "limit_path_query": "",
        "limit_date_range_from": datetime(2027, 1, 1, tzinfo=UTC),
        "limit_date_range_to": datetime(2027, 12, 31, 23, 59, 59, tzinfo=UTC),
        "scheduled_reset_period": "Monthly",
    }


@pytest.mark.parametrize(
    "args, shown",
    [(["--name", "ci"], False), (["--limit-num-downloads", "5"], True)],
    ids=["name", "limit"],
)
def test_update_shows_the_limits_when_it_changes_one(runner, api, args, shown):  # pylint: disable=unused-argument
    result = invoke(runner, "entitlement-token", "update", TOKEN, *args)

    assert result.exit_code == 0, result.output
    assert ("Valid From" in result.stdout) is shown
    assert ENTITLEMENT["token"] not in result.output


def test_update_masks_the_token_in_json_with_a_limit(runner, api):  # pylint: disable=unused-argument
    args = ["entitlement-token", "update", TOKEN, "--limit-num-downloads", "5"]
    result = invoke(runner, *args, "-F", "json")

    assert json.loads(result.stdout)["data"] == [{**ENTITLEMENT, "token": "********"}]


def test_update_rejects_an_unknown_reset_period(runner, api):
    args = ["entitlement-token", "update", TOKEN, "--limit-reset-period", "hourly"]
    result = invoke(runner, *args)

    assert result.exit_code == 2
    assert "The reset period must be one of" in result.stderr
    assert not called(api)


def test_only_the_old_path_has_refresh_token(runner, api):
    new = invoke(runner, "entitlement-token", "update", TOKEN, "--refresh-token", "x")
    assert new.exit_code == 2
    assert not called(api)

    old = invoke(
        runner, "entitlements", "restrict", TOKEN, *LIMITS, "--refresh-token", "daily"
    )
    assert old.exit_code == 0, old.output
    # As in earlier releases: no 0 or empty value, and no time.
    assert api["restrict"].call_args.kwargs["data"] == {
        "limit_num_downloads": 1000,
        "limit_bandwidth": 1,
        "limit_bandwidth_unit": "Gigabyte",
        "limit_package_query": "name:a",
        "limit_date_range_from": datetime(2027, 1, 1, tzinfo=UTC),
        "limit_date_range_to": datetime(2027, 12, 31, tzinfo=UTC),
        "scheduled_reset_period": "Daily",
    }


def test_old_delete_still_asks_yes_or_no(runner, api):
    result = answer(runner, "entitlements", "delete", TOKEN, text="n\n")
    assert "Are you absolutely certain" in result.stdout
    assert not called(api)

    answer(runner, "entitlements", "delete", TOKEN, text="y\n")
    assert called(api) == ["delete"]


def test_list_keeps_page_and_masks_tokens(runner, api):
    result = invoke(runner, "entitlement-token", "list", REPO, "--page", "2")

    assert result.exit_code == 0, result.output
    kwargs = api["list"].call_args.kwargs
    assert kwargs["page"] == 2
    assert kwargs["show_tokens"] is False
    assert "********" in result.stdout
    assert ENTITLEMENT["token"] not in result.output


@pytest.mark.parametrize("args", [["list", REPO], ["update", TOKEN, "--name", "ci"]])
@pytest.mark.parametrize("fmt", ["json", "pretty_json"])
def test_existing_token_is_masked_in_json(runner, api, args, fmt):
    result = invoke(runner, "entitlement-token", *args, "-F", fmt)

    assert result.exit_code == 0, result.output
    assert api[args[0]].call_args.kwargs["show_tokens"] is False
    assert json.loads(result.stdout)["data"] == [{**ENTITLEMENT, "token": "********"}]


NEW_TOKEN = [["create", REPO, "--name", "ci"], ["rotate", TOKEN, "-y"]]
SHOWN_ONCE = "Copy and store this token now. It will not be shown again."


@pytest.mark.parametrize("args", NEW_TOKEN, ids=["create", "rotate"])
@pytest.mark.parametrize("fmt", ["pretty", "json"])
def test_new_token_is_shown_once_with_a_warning(runner, api, args, fmt):
    result = invoke(runner, "entitlement-token", *args, "-F", fmt)

    assert result.exit_code == 0, result.output
    assert api[args[0]].call_args.kwargs["show_tokens"] is True
    assert ENTITLEMENT["token"] in result.stdout
    # On stderr, so a script that reads stdout gets only the data.
    assert SHOWN_ONCE in result.stderr
    if fmt == "json":
        assert json.loads(result.stdout)["data"] == [ENTITLEMENT]


@pytest.mark.parametrize("args", NEW_TOKEN, ids=["create", "rotate"])
def test_no_warning_when_there_is_no_new_token(runner, api, args):
    api[args[0]].side_effect = ApiException(status=403, detail="No")
    result = invoke(runner, "entitlement-token", *args)

    assert SHOWN_ONCE not in result.stderr


def test_rotate_that_is_declined_shows_no_warning(runner, api):
    result = runner.invoke(
        main, ["entitlement-token", "rotate", TOKEN, *ARGS], input="n\n"
    )

    assert not called(api)
    assert SHOWN_ONCE not in result.output


@pytest.mark.parametrize(
    "args",
    [["list", REPO], ["update", TOKEN, "--name", "x"], *NEW_TOKEN],
    ids=["list", "update", "create", "rotate"],
)
def test_new_commands_have_no_show_tokens(runner, api, args):
    result = invoke(runner, "entitlement-token", *args, "--show-tokens")

    assert result.exit_code == 2
    assert "No such option" in result.stderr
    assert not called(api)


@pytest.mark.parametrize(
    "args, api_call",
    [
        (["create", REPO, "--name", "ci"], "create"),
        (["refresh", TOKEN, "-y"], "rotate"),
    ],
    ids=["create", "refresh"],
)
@pytest.mark.parametrize("flags", [[], ["--show-tokens"]], ids=["hidden", "shown"])
def test_old_paths_show_a_new_token_only_with_the_flag(
    runner, api, args, api_call, flags
):
    result = invoke(runner, "entitlements", *args, *flags)

    assert result.exit_code == 0, result.output
    assert api[api_call].call_args.kwargs["show_tokens"] is bool(flags)
    assert SHOWN_ONCE not in result.stderr


@pytest.mark.parametrize(
    "args, api_call",
    [
        (["entitlements", "list", REPO], "list"),
        (["ents", "ls", REPO], "list"),
        (["list", "entitlements", REPO], "list"),
        (["entitlements", "update", TOKEN, "--name", "ci"], "update"),
    ],
    ids=["entitlements list", "ents ls", "list entitlements", "entitlements update"],
)
def test_old_paths_still_show_tokens(runner, api, args, api_call):
    # The old paths keep today's behavior until they're removed in 2.0.
    result = invoke(runner, *args, "--show-tokens", "-F", "json")

    assert result.exit_code == 0, result.output
    assert api[api_call].call_args.kwargs["show_tokens"] is True
    assert json.loads(result.stdout)["data"] == [ENTITLEMENT]


def test_metric_list_for_a_namespace(runner, api):
    result = invoke(runner, "entitlement-token", "metric", "list", "acme")

    assert result.exit_code == 0, result.output
    assert called(api) == ["namespace_metric"]


# `old` is the name the warning uses: an old alias (`ls`) warns with the name
# of the command it's an alias of.
DEPRECATED = [
    (["entitlements", "list", REPO], "entitlements list", "list", "list"),
    (["ents", "ls", REPO], "entitlements list", "list", "list"),
    (
        ["entitlements", "create", REPO, "--name", "ci"],
        "entitlements create",
        "create",
        "create",
    ),
    (["ents", "new", REPO, "--name", "ci"], "entitlements create", "create", "create"),
    (
        ["entitlements", "update", TOKEN, "--name", "x"],
        "entitlements update",
        "update",
        "update",
    ),
    (["ents", "set", TOKEN, "--name", "x"], "entitlements update", "update", "update"),
    (
        ["entitlements", "delete", TOKEN, "-y"],
        "entitlements delete",
        "delete",
        "delete",
    ),
    (["ents", "rm", TOKEN, "-y"], "entitlements delete", "delete", "delete"),
    (
        ["entitlements", "refresh", TOKEN, "-y"],
        "entitlements refresh",
        "rotate",
        "rotate",
    ),
    (
        ["entitlements", "sync", REPO, "source", "-y"],
        "entitlements sync",
        "replace",
        "replace",
    ),
    (
        ["entitlements", "restrict", TOKEN, "--limit-num-clients", "1"],
        "entitlements restrict",
        "update",
        "restrict",
    ),
    (["list", "entitlements", REPO], "list entitlements", "list", "list"),
    (["ls", "ents", REPO], "list entitlements", "list", "list"),
    (
        ["metrics", "entitlements", REPO],
        "metrics entitlements",
        "metric list",
        "metric",
    ),
    (["metrics", "ents", REPO], "metrics entitlements", "metric list", "metric"),
    (["metrics", "tokens", REPO], "metrics entitlements", "metric list", "metric"),
]


@pytest.mark.parametrize(
    "args, old, verb, api_call",
    DEPRECATED,
    ids=[" ".join(args[:2]) for args, _, _, _ in DEPRECATED],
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
        for line in output.split("Commands:\n")[1].split("\n\n")[0].splitlines()
        if line.startswith("  ") and not line.startswith("   ")
    }


def test_help_shows_only_the_new_commands(runner):
    assert "entitlements" not in command_names(runner)
    assert "entitlement-token" in command_names(runner)
    assert "entitlements" not in command_names(runner, "list")
    assert command_names(runner, "entitlement-token") == {
        "create",
        "delete",
        "list",
        "metric",
        "replace",
        "rotate",
        "update",
    }


@pytest.mark.parametrize(
    "args, missing",
    [
        # Both whole groups are deprecated, so the groups themselves are gone.
        (["entitlements", "list", REPO], "entitlements"),
        (["metrics", "entitlements", REPO], "metrics"),
    ],
    ids=["entitlements", "metrics"],
)
def test_old_paths_are_gone_from_the_removal_release(runner, args, missing):
    result = runner.invoke(main, args, env={feature_gate.FEATURE_VERSION_ENVVAR: "2.0"})

    assert result.exit_code == 2
    assert f"No such command '{missing}'" in result.output
