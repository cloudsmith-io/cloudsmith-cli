# Copyright 2026 Cloudsmith Ltd
"""Run the release check with a local Click tree and simulated release history."""

import json
import runpy
import subprocess
import sys
from pathlib import Path
from unittest.mock import Mock

import click
import pytest
import yaml
from freezegun import freeze_time

from cloudsmith_cli.cli import early_access
from cloudsmith_cli.cli.command import AliasGroup
from cloudsmith_cli.cli.feature_gate import FEATURE_VERSION_ENVVAR, gate, gate_option

SCRIPT = Path(__file__).with_name("check_early_access.py")
REPORTS = "cloudsmith reports"
LIMIT = "cloudsmith reports show --limit"
STYLE = "cloudsmith reports show --style wide"


@pytest.fixture
def release(monkeypatch, tmp_path):
    @click.group(cls=AliasGroup)
    def root():
        pass

    @gate(since="1.33")
    @early_access.mark(what="Published reports")
    @root.group(cls=AliasGroup, aliases=["r"], hidden=True)
    def reports():
        pass

    @early_access.value("style", "wide")
    @reports.command(aliases=["ls"])
    @early_access.option("-n", "--limit", what="Page size")
    @gate_option("--style", since="1.34")
    def show(limit, style):
        pytest.fail("The inventory must never run the command")

    output = tmp_path / "output"
    monkeypatch.setattr("cloudsmith_cli.cli.commands.main.main", root)
    monkeypatch.setenv("GITHUB_REF_NAME", "v2.1.0")
    monkeypatch.setenv("GITHUB_OUTPUT", str(output))
    monkeypatch.setenv("RUNNER_TEMP", str(tmp_path))

    def run(*responses, version="2.1", today="2026-07-30", drafts=""):
        monkeypatch.setenv(FEATURE_VERSION_ENVVAR, version)
        with freeze_time(today):
            monkeypatch.setattr(
                subprocess, "check_output", Mock(side_effect=(drafts, *responses))
            )
            runpy.run_path(str(SCRIPT), run_name="__main__")
        inventory = (tmp_path / "early-access.json").read_text(encoding="utf-8")
        outputs = output.read_text(encoding="utf-8").splitlines()
        return json.loads(inventory), outputs[-1]

    return run


@pytest.mark.parametrize("version", ["1.32", "2.1"])
def test_other_versioned_drafts_block_even_without_active_features(release, version):
    with pytest.raises(SystemExit, match="Reconcile.*v2.0.0"):
        release(version=version, drafts="v2.0.0\nv2.1.0\n")


def test_current_and_nonrelease_drafts_do_not_block_retry(release):
    assert release(version="1.32", drafts="v2.1.0\nnotes\nv3.0.0-rc1\n") == (
        {},
        "deadline=9999-12-31",
    )
    subprocess.check_output.assert_called_once_with(
        (
            "gh",
            "api",
            "--paginate",
            "repos/{owner}/{repo}/releases?per_page=100",
            "--jq",
            ".[] | select(.draft == true) | .tag_name",
        ),
        text=True,
    )


def test_reconciled_release_preserves_first_tag(release):
    with pytest.raises(SystemExit, match="Reconcile.*v2.0.0"):
        release(drafts="v2.0.0\n")
    inventory, deadline = release(
        "v2.0.0\t2026-03-01T00:00:00Z",
        "v2.0.0 previous",
        "previous",
        str(SCRIPT),
        json.dumps({REPORTS: "v2.0.0", LIMIT: "v2.0.0"}),
    )
    assert inventory == {REPORTS: "v2.0.0", LIMIT: "v2.0.0", STYLE: "v2.1.0"}
    assert deadline == "deadline=2026-09-01"


def test_draft_lookup_failure_does_not_allow_release(release):
    with pytest.raises(subprocess.CalledProcessError):
        release(drafts=subprocess.CalledProcessError(1, "gh"))


def test_hidden_group_and_descendants_count_once_the_gate_opens(release):
    assert release(version="1.32") == ({}, "deadline=9999-12-31")
    assert release("", "", version="1.33") == (
        {REPORTS: "v2.1.0", LIMIT: "v2.1.0"},
        "deadline=9999-12-31",
    )


def test_merged_releases_keep_earliest_tag_and_drop_graduated_features(release):
    inventory, deadline = release(
        "v1.40.0\t2026-01-01T00:00:00Z\nv1.41.0\t2026-01-31T12:00:00Z\n"
        "v2.0.0\t2026-03-01T00:00:00Z\n",
        "v1.40.0 ancestor\nv1.41.0 patch\nv2.0.0 tag major\nv2.0.1 draft\n",
        "patch\nmajor\n",
        str(SCRIPT),
        json.dumps({REPORTS: "v1.41.0", "removed": "v1.40.0"}),
        str(SCRIPT),
        json.dumps({REPORTS: "v2.0.0", LIMIT: "v2.0.0"}),
    )
    assert inventory == {REPORTS: "v1.41.0", LIMIT: "v2.0.0", STYLE: "v2.1.0"}
    assert deadline == "deadline=2026-07-31"
    # Only published commits are candidates, including peeled annotated tags.
    assert isinstance(subprocess.check_output, Mock)
    subprocess.check_output.assert_any_call(
        ("git", "merge-base", "--independent", "ancestor", "patch", "major"), text=True
    )


@pytest.mark.parametrize(
    "start,due",
    [
        ("2026-01-31", "2026-07-31"),
        ("2023-08-31", "2024-02-29"),
        ("2026-08-31", "2027-02-28"),
    ],
)
def test_six_month_deadline(release, start, due):
    with pytest.raises(
        SystemExit, match=f"first shipped in v1.0.0, decision due {due}"
    ) as error:
        release(
            f"v1.0.0\t{start}T12:00:00Z",
            "v1.0.0 head",
            "head",
            str(SCRIPT),
            json.dumps({REPORTS: "v1.0.0", LIMIT: "v1.0.0"}),
            today=due,
        )
    assert LIMIT in str(error.value)


def test_missing_history_only_allowed_before_check_existed(release):
    previous = ("v1.0.0\t2026-01-01T12:00:00Z\nother\tignored", "v1.0.0 head", "head")
    inventory, _ = release(*previous, "")
    assert inventory[REPORTS] == "v2.1.0"
    with pytest.raises(SystemExit, match="Cannot verify"):
        release(*previous, str(SCRIPT), json.dumps({REPORTS: "v0.9.0"}))


@pytest.fixture
def workflow():
    path = SCRIPT.parents[1] / "workflows/release.yml"
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def test_release_queue_and_retry_order(workflow):
    queue = workflow["concurrency"]
    assert "${{" not in queue["group"]
    assert queue["queue"] == "max" and queue["cancel-in-progress"] is False
    jobs = workflow["jobs"]
    first = jobs["publish-pypi"]
    assert first["environment"] == "release"
    assert "python-distributions" in first["needs"]
    assert first["steps"][-1]["uses"].startswith("pypa/gh-action-pypi-publish@")
    assert first["steps"][-1]["with"]["skip-existing"] is True
    for name in ("publish-cloudsmith", "publish-containers", "publish-github"):
        assert "publish-pypi" in jobs[name]["needs"]
        assert not any(
            "DEADLINE" in step.get("env", {}) for step in jobs[name]["steps"]
        )


@pytest.mark.skipif(sys.platform == "win32", reason="The release runs on Ubuntu")
@pytest.mark.parametrize(
    "deadline,allowed",
    [("2026-08-01", True), ("2026-07-31", False), ("2026-07-30", False), ("", False)],
)
def test_deadline_after_approval(workflow, deadline, allowed):
    step = workflow["jobs"]["publish-pypi"]["steps"][-2]
    assert (
        step["env"]["DEADLINE"] == "${{ needs.python-distributions.outputs.deadline }}"
    )
    result = subprocess.run(
        ["bash", "-c", "date() { echo 2026-07-31; }\n" + step["run"]],
        env={"DEADLINE": deadline},
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == (0 if allowed else 1), result.stderr
    if not allowed:
        assert "expired or missing" in result.stdout
