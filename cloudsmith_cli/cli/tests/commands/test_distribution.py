# Copyright 2026 Cloudsmith Ltd
"""Tests for `cloudsmith distribution list` and the deprecated `list distros`."""

import json
from unittest.mock import patch

import pytest

from ... import feature_gate, usage_capture
from ...commands.main import main

ARGS = ["--api-host", "https://api.example.com", "--api-key", "fake-api-key"]
DISTROS = [
    {
        "name": "Ubuntu",
        "slug": "ubuntu",
        "format": "deb",
        "versions": [
            {"name": "24.04 Noble Numbat", "slug": "noble"},
            {"name": "22.04 Jammy Jellyfish", "slug": "jammy"},
        ],
    },
    {"name": "Empty", "slug": "empty", "format": "rpm", "versions": []},
]
WARNING = (
    "Warning: `cloudsmith list distros` is deprecated and will be removed in "
    "version 2.0.0. Use `cloudsmith distribution list` instead."
)


@pytest.fixture()
def list_distros():
    with patch(
        "cloudsmith_cli.cli.commands.distribution.list_distros",
        return_value=DISTROS,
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


@pytest.mark.parametrize("noun", ["distribution", "distro"])
def test_list_shows_each_release(runner, list_distros, noun):
    result = invoke(runner, noun, "list")

    assert result.exit_code == 0, result.output
    assert "ubuntu/jammy" in result.stdout
    assert "ubuntu/noble" in result.stdout
    assert "Results: 2 distribution releases" in result.stdout
    assert result.stderr == ""
    list_distros.assert_called_once_with(package_format=None)


def test_list_filters_by_format(runner, list_distros):
    result = invoke(runner, "distribution", "list", "deb")

    assert result.exit_code == 0, result.output
    assert "Format" not in result.stdout
    list_distros.assert_called_once_with(package_format="deb")


def test_list_rejects_a_format_without_distributions(runner, list_distros):
    result = runner.invoke(main, ["distribution", "list", "npm", *ARGS])

    assert result.exit_code == 2
    list_distros.assert_not_called()


def test_list_json(runner, list_distros):  # pylint: disable=unused-argument
    result = invoke(runner, "distribution", "list", "-F", "json")

    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout)["data"] == DISTROS


@pytest.mark.parametrize("command", ["distros", "dis"], ids=["name", "prefix"])
def test_list_distros_runs_distribution_list_and_warns(runner, list_distros, command):
    result = invoke(runner, "list", command, "deb")

    assert result.exit_code == 0, result.output
    assert "ubuntu/noble" in result.stdout
    assert result.stderr.strip() == WARNING
    list_distros.assert_called_once_with(package_format="deb")


def test_list_distros_does_not_warn_with_json_output(runner, list_distros):  # pylint: disable=unused-argument
    result = invoke(runner, "list", "distros", "-F", "json")

    assert result.exit_code == 0, result.output
    assert result.stderr == ""
    assert json.loads(result.stdout)["data"] == DISTROS


def test_root_help_shows_distribution(runner):
    result = runner.invoke(main, ["--help"])

    assert "distribution" in command_names(result.stdout)


def test_list_help_hides_distros(runner):
    result = runner.invoke(main, ["list", "--help"])

    assert "distros" not in command_names(result.stdout)


def test_list_distros_records_the_list_distros_command(list_distros):  # pylint: disable=unused-argument
    captured = {}
    original = usage_capture.collect_facts

    def collect(meta, **kwargs):
        captured["facts"] = original(meta, **kwargs)
        return captured["facts"]

    with patch.object(usage_capture, "collect_facts", collect):
        main(  # pylint: disable=no-value-for-parameter
            args=["list", "distros", *ARGS], standalone_mode=False
        )

    assert captured["facts"].command == "list distros"


def test_list_distros_is_gone_from_the_removal_release(runner):
    result = runner.invoke(
        main, ["list", "distros"], env={feature_gate.FEATURE_VERSION_ENVVAR: "2.0"}
    )

    assert result.exit_code == 2
    assert "No such command 'distros'" in result.output
