"""Tests that a CLI import does not load heavy dependencies.

The credential helpers run the CLI on every package-manager request, so
module-level imports are the dominant startup cost. These tests import the
CLI in a subprocess and inspect ``sys.modules``.
"""

import json
import subprocess
import sys

import pytest

from cloudsmith_cli.cli.commands.package import noun as package_noun

HEAVY_PREFIXES = (
    "mcp",
    "httpx",
    "cloudsmith_api",
    "requests",
    "rich",
    "urllib3",
    "semver",
    "ssl",
    "yaml",
    # Error reporting imports it on the error path only.
    "sentry_sdk",
    # Usage telemetry loads only at the end of a run.
    "cloudsmith_cli.core.usage",
)


def modules_loaded_by_import(module_name="cloudsmith_cli.cli.commands.main"):
    code = (
        "import json, sys\n"
        f"import {module_name}\n"
        "print(json.dumps(sorted(sys.modules)))\n"
    )
    result = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


def heavy_modules_in(modules):
    return [
        name
        for name in modules
        if any(name == p or name.startswith(p + ".") for p in HEAVY_PREFIXES)
    ]


def test_cli_import_does_not_load_heavy_modules():
    assert heavy_modules_in(modules_loaded_by_import()) == []


def test_cli_import_does_not_load_command_modules():
    package = "cloudsmith_cli.cli.commands."
    allowed = {package + "main", package + "registry"}
    loaded = [
        name
        for name in modules_loaded_by_import()
        if name.startswith(package) and name not in allowed
    ]
    assert loaded == []


@pytest.mark.parametrize("verb", sorted(package_noun.VERBS))
def test_a_package_verb_loads_only_its_own_module(verb):
    code = (
        "import contextlib, io, json, sys\n"
        "from cloudsmith_cli.cli.commands.main import main\n"
        "with contextlib.redirect_stdout(io.StringIO()):\n"
        f"    main(['package', {verb!r}, '--help'], standalone_mode=False)\n"
        "print(json.dumps(sorted(sys.modules)))\n"
    )
    result = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, check=False
    )
    assert result.returncode == 0, result.stderr
    commands = "cloudsmith_cli.cli.commands"
    package = f"{commands}.package"
    # Every command module loaded, so a verb that loads `push` (or any other
    # command) fails too.
    loaded = {
        name for name in json.loads(result.stdout) if name.startswith(commands + ".")
    }

    assert loaded == {
        f"{commands}.main",
        f"{commands}.registry",
        package,
        f"{package}.noun",
        f"{package}.{package_noun.VERBS[verb]}",
    }


def test_docker_helper_import_does_not_load_heavy_modules():
    modules = modules_loaded_by_import("cloudsmith_cli.credential_helpers.docker")
    assert heavy_modules_in(modules) == []


def test_terraform_helper_import_does_not_load_heavy_modules():
    modules = modules_loaded_by_import("cloudsmith_cli.credential_helpers.terraform")
    assert heavy_modules_in(modules) == []
