"""CLI - Feature gate - Tests."""

import os
import subprocess
import sys
from unittest.mock import patch

import click
import pytest

from .. import feature_gate
from ..feature_gate import FEATURE_VERSION_ENVVAR, FeatureGate


@pytest.fixture(autouse=True)
def _clean_gate_state(monkeypatch):
    monkeypatch.delenv(FEATURE_VERSION_ENVVAR, raising=False)
    feature_gate.reset_cache()
    yield
    feature_gate.reset_cache()


def _build_version(text):
    """Make the build report `text` as its version."""
    return patch.object(feature_gate.core_version, "get_version", return_value=text)


@pytest.mark.parametrize(
    "gate, version, expected",
    [
        (FeatureGate(since="1.33"), (1, 32), False),
        (FeatureGate(since="1.33"), (1, 33), True),
        (FeatureGate(since="1.33"), (1, 40), True),
        (FeatureGate(since="1.33"), (2, 0), True),
        (FeatureGate(until="2.0"), (1, 99), True),
        (FeatureGate(until="2.0"), (2, 0), False),
        (FeatureGate(until="2.0"), (3, 1), False),
        (FeatureGate(since="2.0", until="3.0"), (1, 99), False),
        (FeatureGate(since="2.0", until="3.0"), (2, 0), True),
        (FeatureGate(since="2.0", until="3.0"), (2, 9), True),
        (FeatureGate(since="2.0", until="3.0"), (3, 0), False),
        # Compared as numbers, not as text: 1.10 is later than 1.9.
        (FeatureGate(since="1.10"), (1, 9), False),
        (FeatureGate(since="1.9"), (1, 10), True),
    ],
)
def test_is_open_range(gate, version, expected):
    assert gate.is_open(version) is expected


@pytest.mark.parametrize(
    "kwargs",
    [
        {},
        {"since": "1"},
        {"since": "1.2.3"},
        {"since": "v1.2"},
        {"until": ""},
        {"since": 1.3},
        {"since": "2.0", "until": "1.0"},
        {"since": "1.5", "until": "1.5"},
    ],
)
def test_invalid_gate_is_rejected(kwargs):
    with pytest.raises(ValueError):
        FeatureGate(**kwargs)


def test_gate_is_hashable_and_comparable():
    assert FeatureGate(since="1.2") == FeatureGate(since="1.2")
    assert len({FeatureGate(since="1.2"), FeatureGate(since="1.2")}) == 1


@pytest.mark.parametrize(
    "build, expected",
    [
        ("1.32.0", (1, 32)),
        # A build after v1.32.0 and before v1.33.0 is still 1.32.
        ("1.32.1.dev3+gabc123.d20261201", (1, 32)),
        ("1.33.0rc1", (1, 33)),
        ("2.0.0", (2, 0)),
        # No tag and no install: nothing gated is visible.
        ("0.0.0", (0, 0)),
    ],
)
def test_current_version_comes_from_the_build(build, expected):
    with _build_version(build):
        assert feature_gate.current_gate_version() == expected


def test_dev_build_hides_the_next_minor_until_overridden(monkeypatch):
    gate = FeatureGate(since="1.33")
    with _build_version("1.32.1.dev3+gabc123"):
        assert gate.is_open() is False
        monkeypatch.setenv(FEATURE_VERSION_ENVVAR, "1.33")
        assert gate.is_open() is True


@pytest.mark.parametrize(
    "override, expected",
    [
        ("1.33", (1, 33)),
        (" 2.0 ", (2, 0)),
        ("1.33.0", (1, 33)),
        ("1.33.1.dev2+gabc", (1, 33)),
    ],
)
def test_override_replaces_the_build_version(monkeypatch, override, expected):
    monkeypatch.setenv(FEATURE_VERSION_ENVVAR, override)
    with _build_version("1.0.0"):
        assert feature_gate.current_gate_version() == expected


def test_blank_override_is_ignored(monkeypatch):
    monkeypatch.setenv(FEATURE_VERSION_ENVVAR, "  ")
    with _build_version("1.5.0"):
        assert feature_gate.current_gate_version() == (1, 5)


@pytest.mark.parametrize("override", ["latest", "1", "1.x", "v1.33"])
def test_invalid_override_is_a_clear_error(monkeypatch, override):
    monkeypatch.setenv(FEATURE_VERSION_ENVVAR, override)
    with (
        _build_version("1.5.0"),
        pytest.raises(click.ClickException, match=FEATURE_VERSION_ENVVAR),
    ):
        feature_gate.current_gate_version()


def test_override_is_read_on_each_call(monkeypatch):
    """CliRunner sets env per invocation, so the override must not be cached."""
    with _build_version("1.5.0"):
        assert feature_gate.current_gate_version() == (1, 5)
        monkeypatch.setenv(FEATURE_VERSION_ENVVAR, "2.0")
        assert feature_gate.current_gate_version() == (2, 0)
        monkeypatch.delenv(FEATURE_VERSION_ENVVAR)
        assert feature_gate.current_gate_version() == (1, 5)


def test_build_version_is_read_once():
    with _build_version("1.2.3") as get_version:
        feature_gate.current_gate_version()
        feature_gate.current_gate_version()
    assert get_version.call_count == 1


def test_checking_a_gate_does_not_load_semver():
    """The credential helpers run the CLI on every package-manager request."""
    code = (
        "import sys\n"
        "from cloudsmith_cli.cli import feature_gate\n"
        "feature_gate.FeatureGate(since='1.0').is_open()\n"
        "sys.exit(1 if 'semver' in sys.modules else 0)\n"
    )
    result = subprocess.run(
        [sys.executable, "-c", code],
        env={**os.environ, FEATURE_VERSION_ENVVAR: "1.1.0.dev2+gabc"},
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
