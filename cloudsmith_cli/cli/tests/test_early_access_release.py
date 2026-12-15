# Copyright 2026 Cloudsmith Ltd
"""Release validation uses publication dates and visible Click declarations."""

import importlib.util
import subprocess
import sys
from datetime import date
from pathlib import Path
from unittest.mock import Mock

import click
import pytest
import yaml

from .. import early_access
from ..command import AliasGroup
from ..feature_gate import FEATURE_VERSION_ENVVAR, gate


@pytest.fixture
def check():
    script = Path(__file__).parents[3] / ".github/scripts/check_early_access.py"
    spec = importlib.util.spec_from_file_location("check_early_access", script)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_inventory_uses_canonical_paths_and_respects_gates(check, monkeypatch):
    @click.group(cls=AliasGroup)
    def root():
        pass

    @gate(since="1.33")
    @early_access.mark(what="Published reports")
    @root.group(cls=AliasGroup, aliases=["r"])
    def reports():
        pass

    @early_access.value("style", "wide")
    @reports.command(aliases=["ls"])
    @early_access.option("-n", "--limit", what="Page size")
    @click.argument("style")
    def show(limit, style):
        pytest.fail("The inventory must never run the command")

    monkeypatch.setenv(FEATURE_VERSION_ENVVAR, "1.32")
    assert list(check.features(root)) == []
    monkeypatch.setenv(FEATURE_VERSION_ENVVAR, "1.33")
    assert sorted(check.features(root)) == [
        "cloudsmith reports",
        "cloudsmith reports show --limit",
        "cloudsmith reports show STYLE wide",
    ]


def test_release_carries_first_tag_until_graduation(check):
    first = check.manifest({"old"}, {}, {}, "v1.0.0", date(2026, 1, 1))
    assert first == {"old": "v1.0.0"}
    # A tag can be created long before the release is published.
    dates = {"v1.0.0": date(2026, 2, 1)}
    next_release = check.manifest(
        {"old", "new"}, first, dates, "v1.1.0", date(2026, 7, 31)
    )
    assert next_release == {"old": "v1.0.0", "new": "v1.1.0"}
    dates["v1.1.0"] = date(2026, 7, 31)
    assert check.manifest({"new"}, next_release, dates, "v1.2.0", date(2026, 8, 1)) == {
        "new": "v1.1.0"
    }


@pytest.mark.parametrize(
    "start, due",
    [
        (date(2026, 2, 1), date(2026, 8, 1)),
        (date(2023, 8, 31), date(2024, 2, 29)),
        (date(2026, 8, 31), date(2027, 2, 28)),
    ],
)
def test_block_on_six_month_anniversary_and_after(check, start, due):
    for today in (due, date(2027, 7, 1)):
        with pytest.raises(SystemExit) as exc:
            check.manifest(
                {"old", "other"},
                {"old": "v1.0.0", "other": "v1.0.0"},
                {"v1.0.0": start},
                "v2.0.0",
                today,
            )
        assert "old" in str(exc.value) and "other" in str(exc.value)
        assert f"first shipped in v1.0.0, decision due {due}" in str(exc.value)


def test_missing_publication_date_blocks_release(check):
    with pytest.raises(SystemExit, match="Cannot verify"):
        check.manifest({"old"}, {"old": "v1.0.0"}, {}, "v2.0.0", date(2026, 7, 1))


def test_history_uses_previous_published_ancestor(check, monkeypatch):
    output = Mock(
        side_effect=[
            "v2.0.0\t2026-03-01T10:00:00Z\nv1.0.0\t2026-01-31T12:00:00Z\n",
            "v1.1.0 head\nv1.0.1 draft\nv1.0.0 tag commit\n",
            "commit\n",
            ".github/scripts/check_early_access.py\n",
            '{"cloudsmith reports": "v1.0.0"}',
        ]
    )
    monkeypatch.setattr(check, "output", output)
    previous, dates = check.history("v1.1.0")
    assert previous == {"cloudsmith reports": "v1.0.0"}
    assert dates["v1.0.0"] == date(2026, 1, 31)
    assert "v1.0.0" in output.call_args.args


def test_merged_lines_keep_the_earliest_publication_and_drop_graduated_features(
    check, monkeypatch
):
    script = ".github/scripts/check_early_access.py\n"
    output = Mock(
        side_effect=[
            "v2.0.0\t2026-03-01T10:00:00Z\nv1.41.0\t2026-01-31T12:00:00Z\nv1.40.0\t2026-01-01T12:00:00Z\n",
            "v1.40.0 ancestor\nv1.41.0 patch\nv2.0.0 tag major\n",
            "patch\nmajor\n",
            script,
            '{"only-on-patch": "v1.41.0", "shared": "v1.41.0"}',
            script,
            '{"shared": "v2.0.0"}',
        ]
    )
    monkeypatch.setattr(check, "output", output)
    previous, dates = check.history("v2.1.0")
    assert previous == {"only-on-patch": "v1.41.0", "shared": "v1.41.0"}
    with pytest.raises(SystemExit, match="only-on-patch"):
        check.manifest({"only-on-patch"}, previous, dates, "v2.1.0", date(2026, 8, 1))
    assert output.call_args_list[2].args == (
        "git",
        "merge-base",
        "--independent",
        "ancestor",
        "patch",
        "major",
    )


def test_approval_expires_at_earliest_deadline(check):
    published = {"v1.0.0": date(2026, 1, 31), "v1.1.0": date(2026, 2, 1)}
    report = {"recent": "v1.1.0", "older": "v1.0.0", "new": "v1.2.0"}
    assert check.next_deadline(report, published, "v1.2.0") == date(2026, 7, 31)
    assert check.next_deadline({"new": "v1.2.0"}, {}, "v1.2.0") == date.max
    assert check.next_deadline({}, {}, "v1.2.0") == date.max


@pytest.fixture
def workflow():
    path = Path(__file__).parents[3] / ".github/workflows/release.yml"
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def test_tagged_releases_queue_and_retry_after_one_approval(workflow):
    queue = workflow["concurrency"]
    assert "${{" not in queue["group"]
    assert queue["queue"] == "max"
    assert queue["cancel-in-progress"] is False

    jobs = workflow["jobs"]
    first = jobs["publish-pypi"]
    assert first["environment"] == "release"
    assert "python-distributions" in first["needs"]
    assert first["steps"][-1]["uses"].startswith("pypa/gh-action-pypi-publish@")
    assert first["steps"][-1]["with"]["skip-existing"] is True
    # Failed downstream jobs can retry the same release after midnight.
    for name in ("publish-cloudsmith", "publish-containers", "publish-github"):
        assert "publish-pypi" in jobs[name]["needs"]
        assert not any(
            "DEADLINE" in step.get("env", {}) for step in jobs[name]["steps"]
        )


@pytest.mark.skipif(sys.platform == "win32", reason="The release runs on Ubuntu")
@pytest.mark.parametrize(
    "today, deadline, allowed",
    [
        ("2026-07-30", "2026-07-31", True),
        ("2026-07-31", "2026-07-31", False),
        ("2026-08-01", "2026-07-31", False),
        ("2026-08-01", "", False),
        ("2026-08-01", "9999-12-31", True),
    ],
)
def test_deadline_after_approval(workflow, today, deadline, allowed, tmp_path):
    step = workflow["jobs"]["publish-pypi"]["steps"][-2]
    assert (
        step["env"]["DEADLINE"] == "${{ needs.python-distributions.outputs.deadline }}"
    )
    # Run the actual pre-upload check with the runner's UTC date fixed.
    result = subprocess.run(
        ["bash", "-euo", "pipefail", "-c", 'date() { echo "$TODAY"; }\n' + step["run"]],
        env={"TODAY": today, "DEADLINE": deadline},
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == (0 if allowed else 1), result.stderr
    if not allowed:
        assert "expired or missing" in result.stdout
