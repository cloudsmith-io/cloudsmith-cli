# Copyright 2026 Cloudsmith Ltd
"""Tests for credential-helper install/uninstall/list commands and launchers."""

from __future__ import annotations

import json
import os
import re
import shlex
import stat
import subprocess
import sys
from pathlib import Path
from typing import TYPE_CHECKING
from unittest.mock import patch

import click.testing
import pytest

from cloudsmith_cli.credential_helpers.generic import PartialInstallError
from cloudsmith_cli.credential_helpers.pnpm.installer import PNPMInstaller

from ....cli.commands.credential_helper import credential_helper
from ....core import telemetry
from ....core.credentials.models import CredentialResult
from ....credential_helpers.docker.installer import (
    DockerInstaller,
    HelperScopeConflict,
    _check_scope,
)
from ....credential_helpers.launchers import (
    UnsafeLauncherValue,
    _launcher_content,
    is_on_path,
    launcher_filename,
    parse_launcher_env,
    remove_launcher,
    resolve_bin_dir,
    write_launcher,
)

if TYPE_CHECKING:
    from _pytest.monkeypatch import MonkeyPatch

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture()
def runner():
    """Return a CliRunner."""
    return click.testing.CliRunner()


@pytest.fixture(autouse=True)
def clear_cloudsmith_env(monkeypatch, tmp_path):
    """Isolate installs from the shell and any existing default launcher."""
    for name in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(name, str(tmp_path / "home"))
    for name in [name for name in os.environ if name.startswith("CLOUDSMITH_")]:
        monkeypatch.delenv(name)
    monkeypatch.setenv(telemetry.NO_TELEMETRY_ENV, "1")
    monkeypatch.setenv(telemetry.DSN_ENV, "")


def test_cleared_install_settings_keep_the_error_report_controls():
    assert os.environ[telemetry.NO_TELEMETRY_ENV] == "1"
    assert os.environ[telemetry.DSN_ENV] == ""


# ---------------------------------------------------------------------------
# 1. launcher filename + content (pure, platform-parameterised)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "windows,format,expected_name,expected_content",
    [
        (
            False,
            "docker",
            "docker-credential-cloudsmith",
            '#!/usr/bin/env sh\nexec cloudsmith credential-helper docker "$@"\n',
        ),
        (
            True,
            "docker",
            "docker-credential-cloudsmith.cmd",
            "@echo off\r\ncloudsmith credential-helper docker %*\r\n",
        ),
        (
            False,
            "pnpm",
            "pnpm-credential-cloudsmith",
            '#!/usr/bin/env sh\nexec cloudsmith credential-helper pnpm "$@"\n',
        ),
        (
            True,
            "pnpm",
            "pnpm-credential-cloudsmith.cmd",
            "@echo off\r\ncloudsmith credential-helper pnpm %*\r\n",
        ),
    ],
)
def test_launcher_filename_and_content(
    windows, format, expected_name, expected_content
):
    """Per-platform launcher name + body — guards the exact Windows .cmd bytes.

    Parameterised on ``windows`` rather than patching ``os.name`` so no
    ``pathlib.Path`` is built under a faked platform (which raises
    ``NotImplementedError`` on Python < 3.12).
    """
    assert (
        launcher_filename(f"{format}-credential-cloudsmith", windows=windows)
        == expected_name
    )
    assert (
        _launcher_content(f"cloudsmith credential-helper {format}", windows=windows)
        == expected_content
    )


@pytest.mark.parametrize(
    "profile,value,expected",
    [
        ("C:\\Users\\jo", "C:\\Users\\jo\\a b&c!", "C:\\Users\\jo\\a b&c!"),
        (
            "C:\\Users\\José",
            "c:\\users\\josé\\cs\\config.ini",
            "%USERPROFILE%\\cs\\config.ini",
        ),
    ],
)
def test_windows_launcher_settings_are_ascii(monkeypatch, profile, value, expected):
    """cmd.exe reads a batch file in the console code page, not UTF-8.

    Only a non-ASCII path under the user profile is written as %USERPROFILE%,
    because another account that runs the package manager has a different
    profile.
    """
    monkeypatch.setenv("USERPROFILE", profile)
    content = _launcher_content("cmd", windows=True, env={"CLOUDSMITH_X": value})
    assert content == (
        "@echo off\r\nsetlocal DisableDelayedExpansion\r\n"
        f'set "CLOUDSMITH_X={expected}"\r\ncmd %*\r\n'
    )


@pytest.mark.parametrize("value", ["%PATH%", "D:\\Données"])
def test_windows_launcher_refuses_a_value_a_batch_file_cannot_hold(monkeypatch, value):
    monkeypatch.setenv("USERPROFILE", "C:\\Users\\José")
    with pytest.raises(UnsafeLauncherValue, match="CLOUDSMITH_PROFILE"):
        _launcher_content("cmd", windows=True, env={"CLOUDSMITH_PROFILE": value})


@pytest.mark.parametrize("windows", [False, True])
def test_parse_launcher_env_reads_the_settings_of_a_launcher(windows):
    env = {"CLOUDSMITH_PROFILE": "it's a b", "CLOUDSMITH_WORKSPACE": "x=y!"}
    assert parse_launcher_env(_launcher_content("cmd", windows=windows, env=env)) == env


@pytest.fixture()
def launcher_env(monkeypatch):
    """Register a `settings` helper that keeps install-time settings, and return them."""
    from ....cli.commands.credential_helper import manage

    launcher_env = {}

    class SettingsInstaller:
        KEEPS_INSTALL_TIME_SETTINGS = True

        def install(self, **kwargs):
            launcher_env.update(kwargs["launcher_env"])
            return []

    monkeypatch.setitem(manage._INSTALLERS, "settings", SettingsInstaller)
    return launcher_env


def test_install_passes_flag_and_environment_settings_to_the_launcher(
    runner, launcher_env, tmp_path
):
    """Settings from flags and CLOUDSMITH_* variables go to the launcher.

    A value read from a config file does not, because the helper reads that
    file itself.  Secrets, the proxy and the colour settings never go to the
    launcher.  A flag on the parent command also counts.
    """
    from ....cli.commands.main import main

    config = tmp_path / "config.ini"
    config.write_text("[default]\nssl_verify_strict = false\n")
    result = runner.invoke(
        main,
        args=[
            "-P",
            "work",
            "credential-helper",
            "install",
            "settings",
            "-w",
            "acme",
            "--config-file",
            str(config),
            "--api-host",
            "https://api.example.com",
            "--proxy",
            "http://proxy.example.com:3128",
            "-S",
        ],
        env={
            "CLOUDSMITH_API_KEY": "k_secret",
            "CLOUDSMITH_ALLOWED_API_HOST_SUFFIXES": "example.com",
            "CLOUDSMITH_ALLOWED_PROXY_SUFFIXES": "example.com",
            "CLOUDSMITH_API_HEADERS": "X-Secret=1",
            "CLOUDSMITH_COLOR": "never",
            "CLOUDSMITH_FORCE_COLOR": "1",
            "CLOUDSMITH_KEYRING_KEY": "keyring_secret",
            "CLOUDSMITH_KEYRING_DIR": "/var/keyring",
            "CLOUDSMITH_OIDC_AUDIENCE": "cloudsmith-test",
            "CLOUDSMITH_SERVICE_SLUG": "ci-bot",
            "CLOUDSMITH_SSL_VERIFY": "1",
        },
        catch_exceptions=False,
    )

    assert result.exit_code == 0, result.output
    assert launcher_env == {
        "CLOUDSMITH_WORKSPACE": "acme",
        "CLOUDSMITH_PROFILE": "work",
        "CLOUDSMITH_CONFIG_FILE": str(config.resolve()),
        "CLOUDSMITH_API_HOST": "https://api.example.com",
        "CLOUDSMITH_SSL_VERIFY": "false",
        "CLOUDSMITH_OIDC_AUDIENCE": "cloudsmith-test",
        "CLOUDSMITH_SERVICE_SLUG": "ci-bot",
        "CLOUDSMITH_KEYRING_DIR": "/var/keyring",
    }


@pytest.mark.parametrize(
    "args, env, expected",
    [
        (["--org", "acme"], {}, {"CLOUDSMITH_WORKSPACE": "acme"}),
        (
            [],
            {"CLOUDSMITH_WITHOUT_API_SSL_VERIFY": "1"},
            {"CLOUDSMITH_SSL_VERIFY": "false"},
        ),
    ],
)
def test_install_keeps_a_deprecated_setting_under_its_new_name(
    runner, launcher_env, args, env, expected
):
    from ....cli.commands.main import main

    result = runner.invoke(
        main,
        args=["credential-helper", "install", "settings", *args],
        env=env,
        catch_exceptions=False,
    )

    assert result.exit_code == 0, result.output
    assert launcher_env == expected


# ---------------------------------------------------------------------------
# 2. write_launcher / remove_launcher — end-to-end on the host platform
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "format",
    [
        "docker",
        "pnpm",
    ],
)
def test_write_launcher_writes_executable_script(format, tmp_path):
    """write_launcher writes the shim with content + 0o755 on the host platform."""
    dest = write_launcher(
        tmp_path,
        f"{format}-credential-cloudsmith",
        f"cloudsmith credential-helper {format}",
    )
    expected = f'#!/usr/bin/env sh\nexec cloudsmith credential-helper {format} "$@"\n'
    assert dest.read_text(encoding="utf-8") == expected
    assert stat.S_IMODE(dest.stat().st_mode) == 0o755


@pytest.mark.parametrize(
    "format",
    [
        "docker",
        "pnpm",
    ],
)
def test_remove_launcher(format, tmp_path):
    """remove_launcher returns True + file gone when present, False when absent."""
    write_launcher(
        tmp_path,
        f"{format}-credential-cloudsmith",
        f"cloudsmith credential-helper {format}",
    )
    launcher = f"{format}-credential-cloudsmith"
    assert (tmp_path / launcher).exists()
    assert remove_launcher(tmp_path, launcher) is True
    assert not (tmp_path / launcher).exists()

    # Second call: file is gone now
    assert remove_launcher(tmp_path, launcher) is False


# ---------------------------------------------------------------------------
# 3. resolve_bin_dir + user-bin (no os.name faking)
# ---------------------------------------------------------------------------


def test_resolve_bin_dir_override_absolute(tmp_path):
    """An absolute path override is returned as an absolute path."""
    absolute_path = tmp_path.resolve()
    assert resolve_bin_dir(str(absolute_path)) == absolute_path


def test_resolve_bin_dir_override_relative_simple(tmp_path, monkeypatch):
    """A relative path override is resolved to an absolute path.

    If we're in /path/from/root/to and give 'launcher/bin', it returns
    /path/from/root/to/launcher/bin.
    """
    monkeypatch.chdir(tmp_path)
    relative_override = "launcher/bin"
    result = resolve_bin_dir(relative_override)

    # Result should be absolute
    assert result.is_absolute()

    # Result should be correct: cwd / relative_override
    expected = tmp_path / relative_override
    assert result == expected


def test_resolve_bin_dir_override_relative_parent(tmp_path, monkeypatch):
    """A relative path with parent directory references is resolved correctly.

    If we're in /path/from/root/to/randomdir and give '../launcher/bin',
    it returns /path/from/root/to/launcher/bin.
    """
    # Create subdirectory structure
    random_dir = tmp_path / "randomdir"
    random_dir.mkdir()

    monkeypatch.chdir(random_dir)
    relative_override = "../launcher/bin"
    result = resolve_bin_dir(relative_override)

    # Result should be absolute
    assert result.is_absolute()

    # Result should be correct: (cwd / parent / launcher / bin)
    expected = tmp_path / "launcher" / "bin"
    assert result == expected


def test_resolve_bin_dir_override_relative_current_dir(tmp_path, monkeypatch):
    """A relative path starting with './' is resolved correctly."""
    monkeypatch.chdir(tmp_path)
    relative_override = "./locally-scoped-dir"
    result = resolve_bin_dir(relative_override)

    # Result should be absolute
    assert result.is_absolute()

    # Result should be correct
    expected = tmp_path / "locally-scoped-dir"
    assert result == expected


def test_resolve_bin_dir_defaults_to_cloudsmith_bin(tmp_path, monkeypatch):
    """Without an override the launcher goes to ``~/.cloudsmith/bin``."""
    monkeypatch.setattr(Path, "home", staticmethod(lambda: tmp_path))
    assert resolve_bin_dir() == tmp_path / ".cloudsmith" / "bin"


def test_list_finds_a_launcher_installed_to_the_default_dir(
    runner, tmp_path, monkeypatch
):
    """`list` looks for launchers where `install` puts them by default."""
    from ....cli.commands.credential_helper.manage import install_cmd, list_cmd

    monkeypatch.setattr(Path, "home", staticmethod(lambda: tmp_path))
    monkeypatch.setenv("DOCKER_CONFIG", str(tmp_path / ".docker"))
    result = runner.invoke(
        install_cmd, ["docker", "--no-discover"], catch_exceptions=False
    )
    assert result.exit_code == 0, result.output

    result = runner.invoke(list_cmd, ["-F", "json"], catch_exceptions=False)

    docker = next(
        e for e in json.loads(result.stdout)["data"] if e["helper"] == "docker"
    )
    assert docker["launcher"] == str(
        tmp_path / ".cloudsmith" / "bin" / "docker-credential-cloudsmith"
    )


def test_list_shows_each_docker_helper_by_name(runner, tmp_path, monkeypatch):
    """A launcher stays in `list` after another install takes its hosts."""
    from ....cli.commands.credential_helper.manage import list_cmd

    monkeypatch.setattr(Path, "home", staticmethod(lambda: tmp_path))
    monkeypatch.setenv("DOCKER_CONFIG", str(tmp_path / ".docker"))
    for launcher_env in (
        {},
        {"CLOUDSMITH_WORKSPACE": "acme"},
        {"CLOUDSMITH_WORKSPACE": "beta"},
    ):
        DockerInstaller().install(discover=False, launcher_env=launcher_env)

    result = runner.invoke(list_cmd, ["-F", "json"], catch_exceptions=False)

    bin_dir = tmp_path / ".cloudsmith" / "bin"
    assert [
        (entry["cred_helper"], entry["launcher"], entry["hosts"])
        for entry in json.loads(result.stdout)["data"]
        if entry["helper"] == "docker"
    ] == [
        (
            "cloudsmith-beta",
            str(bin_dir / "docker-credential-cloudsmith-beta"),
            ["docker.cloudsmith.io"],
        ),
        ("cloudsmith", str(bin_dir / "docker-credential-cloudsmith"), []),
        ("cloudsmith-acme", str(bin_dir / "docker-credential-cloudsmith-acme"), []),
    ]


# ---------------------------------------------------------------------------
# 4. is_on_path
# ---------------------------------------------------------------------------


def test_is_on_path(tmp_path, monkeypatch):
    """is_on_path returns True when dir is in PATH, False when absent."""
    monkeypatch.setenv("PATH", str(tmp_path))
    assert is_on_path(tmp_path) is True

    monkeypatch.setenv("PATH", "/usr/bin:/usr/local/bin")
    assert is_on_path(tmp_path) is False


# ---------------------------------------------------------------------------
# 5. DockerInstaller.install
# ---------------------------------------------------------------------------


def _bin_entries(directory):
    """All entries except the persistent lock shared by Docker installs."""
    return (p for p in directory.glob("*") if p.name != ".cloudsmith-docker.lock")


def test_docker_installer_install(tmp_path, monkeypatch):
    """install sets default+extra domains, preserves foreign entries, writes the launcher."""
    docker_dir = tmp_path / ".docker"
    monkeypatch.setenv("DOCKER_CONFIG", str(docker_dir))
    bin_dir = tmp_path / "bin"
    monkeypatch.setenv("PATH", str(bin_dir))

    # Seed a config with foreign data that must be preserved
    docker_dir.mkdir(parents=True)
    (docker_dir / "config.json").write_text(
        json.dumps(
            {
                "auths": {"ghcr.io": {"auth": "dG9rZW4="}},
                "credHelpers": {"ghcr.io": "gh"},
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )

    installer = DockerInstaller()
    installer.install(bin_dir=str(bin_dir), domains=("my.registry.example.com",))

    cfg = json.loads((docker_dir / "config.json").read_text())

    # Default host registered
    assert cfg["credHelpers"]["docker.cloudsmith.io"] == "cloudsmith"
    # Extra --domain host registered
    assert cfg["credHelpers"]["my.registry.example.com"] == "cloudsmith"
    # Foreign entries preserved
    assert cfg["auths"] == {"ghcr.io": {"auth": "dG9rZW4="}}
    assert cfg["credHelpers"]["ghcr.io"] == "gh"
    # Launcher written
    assert (bin_dir / "docker-credential-cloudsmith").exists()


def test_docker_install_scopes_the_helper_to_the_install_time_settings(
    tmp_path, monkeypatch
):
    """The profile and Workspace name the helper, so installs can coexist."""
    monkeypatch.setenv("DOCKER_CONFIG", str(tmp_path / ".docker"))
    monkeypatch.delattr(sys, "frozen", raising=False)
    bin_dir = tmp_path / "bin"
    monkeypatch.setenv("PATH", str(bin_dir))
    installer = DockerInstaller()
    installer.install(
        bin_dir=str(bin_dir), domains=("legacy.example.com",), discover=False
    )

    actions = installer.install(
        bin_dir=str(bin_dir),
        discover=False,
        launcher_env={
            "CLOUDSMITH_PROFILE": "Meta",
            "CLOUDSMITH_WORKSPACE": "iduffy_demo",
            "CLOUDSMITH_API_HOST": "https://api.example.com",
        },
    )

    name = "cloudsmith-meta-iduffy-demo"
    assert (bin_dir / f"docker-credential-{name}").read_text() == (
        "#!/usr/bin/env sh\n"
        "unset CLOUDSMITH_ORG\n"
        "export CLOUDSMITH_PROFILE=Meta\n"
        "export CLOUDSMITH_WORKSPACE=iduffy_demo\n"
        "export CLOUDSMITH_API_HOST=https://api.example.com\n"
        'exec cloudsmith credential-helper docker "$@"\n'
    )
    cfg = json.loads((tmp_path / ".docker" / "config.json").read_text())
    assert cfg["credHelpers"] == {
        "docker.cloudsmith.io": name,
        "legacy.example.com": "cloudsmith",
    }
    assert (
        "WARNING: credHelpers['docker.cloudsmith.io'] changes from 'cloudsmith'"
        f" to {name!r}"
    ) in actions
    with patch(
        "cloudsmith_cli.credential_helpers.docker.installer.resolve_bin_dir",
        return_value=bin_dir,
    ):
        assert installer.statuses() == [
            {
                "name": name,
                "launcher": str(bin_dir / f"docker-credential-{name}"),
                "hosts": ["docker.cloudsmith.io"],
            },
            {
                "name": "cloudsmith",
                "launcher": str(bin_dir / "docker-credential-cloudsmith"),
                "hosts": ["legacy.example.com"],
            },
        ]


def test_docker_launcher_keeps_the_resolved_tls_setting(runner, tmp_path, monkeypatch):
    """-S overrides CLOUDSMITH_SSL_VERIFY=1, so the launcher turns verification off."""
    from ....cli.commands.credential_helper.manage import install_cmd

    monkeypatch.setenv("DOCKER_CONFIG", str(tmp_path / ".docker"))
    monkeypatch.delattr(sys, "frozen", raising=False)
    bin_dir = tmp_path / "bin"

    result = runner.invoke(
        install_cmd,
        ["docker", "--bin-dir", str(bin_dir), "--no-discover", "-S"],
        env={"CLOUDSMITH_SSL_VERIFY": "1"},
    )

    assert result.exit_code == 0, result.output
    assert (bin_dir / "docker-credential-cloudsmith").read_text() == (
        "#!/usr/bin/env sh\n"
        "export CLOUDSMITH_SSL_VERIFY=false\n"
        'exec cloudsmith credential-helper docker "$@"\n'
    )


@pytest.mark.parametrize(
    "api_host",
    [
        "https://user:dummy-secret@api.example.com",
        "//user:dummy-secret@api.example.com",
        "  //user:dummy-secret@api.example.com  ",
        "user:dummy-secret@api.example.com/path://test",
        "https://api.example.com/?token=dummy-secret",
        "https://api.example.com/#dummy-secret",
    ],
)
@pytest.mark.parametrize("from_flag", [True, False])
def test_docker_refuses_an_api_host_with_credentials(
    runner, tmp_path, monkeypatch, api_host, from_flag
):
    """Other users can read the launcher, so it never holds a password."""
    from ....cli.commands.credential_helper.manage import install_cmd

    monkeypatch.setenv("DOCKER_CONFIG", str(tmp_path / ".docker"))
    bin_dir = tmp_path / "bin"

    with patch(
        "cloudsmith_cli.cli.decorators.CredentialProviderChain.resolve"
    ) as resolve:
        result = runner.invoke(
            install_cmd,
            ["docker", "--bin-dir", str(bin_dir), "--no-discover"]
            + (["--api-host", api_host] if from_flag else []),
            env={"CLOUDSMITH_API_HOST": None if from_flag else api_host},
        )
        resolve.assert_not_called()

    assert result.exit_code == 1
    if "?" in api_host or "#" in api_host:
        assert "Remove the query or fragment" in result.output
    else:
        assert "config.ini" in result.output
    assert "dummy-secret" not in result.output
    assert not bin_dir.exists()


@pytest.mark.parametrize("from_flag", [True, False])
@pytest.mark.parametrize("relative_host", [None, "untrusted.example.com"])
def test_blank_api_host_is_not_a_trusted_launcher_override(
    runner, launcher_env, tmp_path, monkeypatch, from_flag, relative_host
):
    """A blank value cannot promote a project host to a trusted override."""
    from ....cli.commands.credential_helper.manage import install_cmd

    monkeypatch.chdir(tmp_path)
    if relative_host:
        (tmp_path / "config.ini").write_text(f"[default]\napi_host = {relative_host}\n")
    blank = " \t "
    flags = ["--api-host", blank] if from_flag else []
    env = {"CLOUDSMITH_API_HOST": None if from_flag else blank}
    with patch(
        "cloudsmith_cli.cli.decorators.CredentialProviderChain.resolve",
        return_value=None,
    ) as resolve:
        result = runner.invoke(install_cmd, ["settings", *flags], env=env)

    if relative_host:
        assert result.exit_code == 2, result.output
        assert "not an allowed Cloudsmith host" in result.output
        resolve.assert_not_called()
    else:
        assert result.exit_code == 0, result.output
        resolve.assert_called_once()
    assert "CLOUDSMITH_API_HOST" not in launcher_env


def test_private_api_host_stays_in_config(runner, tmp_path, launcher_env):
    from ....cli.commands.credential_helper.manage import install_cmd

    config = tmp_path / "config.ini"
    config.write_text(
        "[default]\napi_host = https://user:dummy-secret@api.example.com\n"
    )
    config.chmod(0o600)
    with patch(
        "cloudsmith_cli.cli.decorators.CredentialProviderChain.resolve",
        return_value=None,
    ) as resolve:
        result = runner.invoke(install_cmd, ["settings", "--config-file", str(config)])

    assert result.exit_code == 0, result.output
    assert "dummy-secret" in resolve.call_args.args[0].api_host
    assert "CLOUDSMITH_API_HOST" not in launcher_env
    assert "dummy-secret" not in result.output


@pytest.mark.parametrize("flag", ["-S", "--without-ssl-verify-strict"])
def test_docker_with_relaxed_tls_requires_verified_cached_domains(
    runner, tmp_path, monkeypatch, telemetry_config_dir, flag
):
    """Neither install nor get may trust a live unverified custom domain."""
    import cloudsmith_api

    from ....cli.config import OPTIONS
    from ....core.api import workspaces
    from ....credential_helpers import domains

    monkeypatch.setenv("DOCKER_CONFIG", str(tmp_path / ".docker"))
    monkeypatch.setenv("CLOUDSMITH_API_KEY", "dummy-key")
    monkeypatch.setattr(domains, "get_default_config_path", lambda: str(tmp_path))
    cache_path = domains.get_cache_path("acme", require_verified=True)
    default = cloudsmith_api.Configuration()
    lookups = []

    def list_domains(workspace, *, credential, config, require_strict):
        assert require_strict
        lookups.append(
            (workspace, config.verify_ssl, getattr(config, "ssl_verify_strict", None))
        )
        return [
            {
                "domain_type": "NATIVE_DOCKER",
                "domain_scope": "workspace",
                "domain_name": "registry.example.com",
            }
        ]

    monkeypatch.setattr(workspaces, "list_domains", list_domains)
    bin_dir = tmp_path / "bin"
    result = runner.invoke(
        credential_helper,
        [
            "install",
            "docker",
            "--bin-dir",
            str(bin_dir),
            "-w",
            "acme",
            flag,
        ],
    )
    assert result.exit_code == 0, result.output
    config = json.loads((tmp_path / ".docker" / "config.json").read_text())
    assert config["credHelpers"] == {DockerInstaller.DEFAULT_HOST: "cloudsmith-acme"}
    assert "WARNING: Skipped Docker custom-domain discovery" in result.stderr
    assert "full certificate verification" in result.stderr
    assert "--refresh" in result.stderr
    assert "discovered 0" not in result.output
    # Docker invokes the launcher in a fresh process.
    del OPTIONS.value
    cloudsmith_api.Configuration.set_default(default)
    assert not cache_path.exists()
    launcher = next(_bin_entries(bin_dir))
    settings = parse_launcher_env(launcher.read_text(encoding="utf-8"))
    result = runner.invoke(
        credential_helper,
        ["docker", "get"],
        input="registry.example.com\n",
        env=settings,
    )
    assert result.exit_code == 1, result.output
    assert "dummy-key" not in result.output
    assert lookups == []
    assert not cache_path.exists()

    # A verified lookup allows both paths to reuse the trusted result.
    domains.get_workspace_domains("acme", require_verified=True)
    assert lookups == [("acme", True, True)]
    del OPTIONS.value
    result = runner.invoke(
        credential_helper,
        ["docker", "get"],
        input="registry.example.com\n",
        env=settings,
    )
    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout)["Secret"] == "dummy-key"
    del OPTIONS.value
    result = runner.invoke(
        credential_helper,
        ["install", "docker", "--bin-dir", str(bin_dir), "-w", "acme", flag],
    )
    assert result.exit_code == 0, result.output
    config = json.loads((tmp_path / ".docker" / "config.json").read_text())
    assert config["credHelpers"]["registry.example.com"] == "cloudsmith-acme"
    assert lookups == [("acme", True, True)]


def test_docker_dry_run_shows_the_scoped_launcher_and_its_settings(
    tmp_path, monkeypatch
):
    monkeypatch.setenv("DOCKER_CONFIG", str(tmp_path / ".docker"))
    bin_dir = tmp_path / "bin"

    actions = DockerInstaller().install(
        bin_dir=str(bin_dir),
        discover=False,
        dry_run=True,
        launcher_env={"CLOUDSMITH_WORKSPACE": "acme", "CLOUDSMITH_NO_KEYRING": "1"},
    )

    assert actions[:2] == [
        f"would write launcher {bin_dir / 'docker-credential-cloudsmith-acme'}",
        "launcher sets CLOUDSMITH_WORKSPACE, CLOUDSMITH_NO_KEYRING",
    ]
    assert not bin_dir.exists()


@pytest.mark.windows
@pytest.mark.parametrize(
    "settings,expected",
    [
        ({"CLOUDSMITH_WORKSPACE": "acme"}, [None, "acme", None]),
        ({"CLOUDSMITH_PROFILE": "work"}, ["work", None, None]),
        ({}, ["other", "other-workspace", "legacy"]),
    ],
)
def test_docker_launcher_isolates_partial_scope(
    tmp_path, monkeypatch, settings, expected
):
    """Run the actual launcher with a Docker client from another profile."""
    from ....credential_helpers.docker import installer as docker

    monkeypatch.setenv("DOCKER_CONFIG", str(tmp_path / ".docker"))
    probe = tmp_path / "scope.py"
    probe.write_text(
        "import json, os\n"
        "print(json.dumps([os.getenv(k) for k in "
        "('CLOUDSMITH_PROFILE', 'CLOUDSMITH_WORKSPACE', 'CLOUDSMITH_ORG')]))\n"
    )
    monkeypatch.setattr(
        docker, "helper_command", lambda _: f'"{sys.executable}" "{probe}"'
    )
    bin_dir = tmp_path / "bin"
    DockerInstaller().install(
        bin_dir=str(bin_dir), discover=False, launcher_env=settings
    )
    [launcher] = _bin_entries(bin_dir)
    result = subprocess.run(
        [str(launcher), "get"],
        env={
            **os.environ,
            "CLOUDSMITH_PROFILE": "other",
            "CLOUDSMITH_WORKSPACE": "other-workspace",
            "CLOUDSMITH_ORG": "legacy",
        },
        capture_output=True,
        text=True,
        check=True,
        timeout=15,
    )
    assert json.loads(result.stdout) == expected


@pytest.mark.windows
@pytest.mark.parametrize(
    "scope,collision,workspace,key",
    [
        (["-w", "acme"], ["-P", "acme"], "acme", "default-key"),
        (["-P", "work"], ["-w", "work"], "configured", "work-key"),
        (["-P", "work", "-w", "acme"], ["-P", "work-acme"], "acme", "work-key"),
        ([], None, "other", "other-key"),
    ],
)
def test_docker_launcher_lifecycle(
    tmp_path, monkeypatch, scope, collision, workspace, key
):
    """Exercise install, upgrade, lookup, revocation and uninstall in separate processes."""
    from ....credential_helpers import domains

    for name in list(os.environ):
        if name.startswith("CLOUDSMITH_"):
            monkeypatch.delenv(name)
    for name in ("HOME", "USERPROFILE", "APPDATA", "XDG_CONFIG_HOME"):
        monkeypatch.setenv(name, str(tmp_path))
    monkeypatch.setenv("CLOUDSMITH_NO_UPDATE_CHECK", "1")
    monkeypatch.setenv("CLOUDSMITH_TELEMETRY", "disable")
    monkeypatch.setenv("CLOUDSMITH_NO_KEYRING", "1")
    monkeypatch.setenv("CLOUDSMITH_OIDC_DISCOVERY_DISABLED", "1")
    monkeypatch.setenv("PATH", str(Path(sys.executable).parent), prepend=os.pathsep)
    config = tmp_path / "settings.ini"
    config.write_text("[profile:work]\nworkspace = configured\n")
    creds = tmp_path / "keys.ini"
    creds.write_text(
        "[default]\napi_key = default-key\n"
        "[profile:work]\napi_key = work-key\n"
        "[profile:other]\napi_key = other-key\n"
    )
    creds.chmod(0o600)
    docker_dir = tmp_path / ".docker"
    monkeypatch.setenv("DOCKER_CONFIG", str(docker_dir))
    bin_dir = tmp_path / "bin"
    registry = "docker.example.com"
    docker_dir.mkdir()
    config_path = docker_dir / "config.json"
    original = {"credHelpers": {"other.example.com": "other-helper"}}
    config_path.write_text(json.dumps(original))

    def manage(operation, *flags):
        return subprocess.run(
            [
                sys.executable,
                "-m",
                "cloudsmith_cli",
                "credential-helper",
                operation,
                "docker",
                *flags,
            ],
            cwd=tmp_path,
            capture_output=True,
            text=True,
            timeout=30,
        )

    install_flags = (
        *scope,
        "--config-file",
        str(config),
        "--credentials-file",
        str(creds),
        "--domain",
        registry,
        "--no-discover",
        "-S",
    )
    custom = ("--bin-dir", str(bin_dir))
    installed = manage("install", *custom, *install_flags)
    assert installed.returncode == 0, installed.stderr
    mapping = json.loads(config_path.read_text())["credHelpers"]
    launcher = bin_dir / launcher_filename(
        "docker-credential-" + mapping[registry], windows=os.name == "nt"
    )

    # Upgrade to the default directory while the old launcher is on PATH.
    default = resolve_bin_dir()
    original_path = os.environ["PATH"]
    monkeypatch.setenv(
        "PATH", os.pathsep.join((str(default), str(bin_dir), original_path))
    )
    upgraded = manage("install", *install_flags)
    assert upgraded.returncode == 0, upgraded.stderr
    old_launcher = launcher
    launcher = default / launcher.name
    assert launcher.exists() and old_launcher.exists()

    # Docker and the uninstall command run in a different shell.
    monkeypatch.setenv("CLOUDSMITH_PROFILE", "other")
    monkeypatch.setenv("CLOUDSMITH_WORKSPACE", "other")
    monkeypatch.setenv("CLOUDSMITH_ORG", "legacy")
    monkeypatch.setenv("PATH", original_path)

    def get():
        return subprocess.run(
            [str(launcher), "get"],
            cwd=tmp_path,
            input=registry + "\n",
            capture_output=True,
            text=True,
            timeout=30,
        )

    # A Docker mapping alone cannot authorize an unverified registry.
    refused = get()
    assert refused.returncode == 1, refused.stderr
    assert refused.stdout.strip() == "credentials not found in native keychain"
    # Only the intended Workspace has a verified cache entry. The returned
    # key independently tells us which credentials profile the CLI read.
    domains.write_cache(
        domains.get_cache_path(
            workspace, "https://api.cloudsmith.io", require_verified=True
        ),
        workspace,
        [
            {
                "domain_type": "NATIVE_DOCKER",
                "domain_scope": "WORKSPACE",
                "domain_name": registry,
            }
        ],
    )
    allowed = get()
    assert allowed.returncode == 0, allowed.stderr
    assert json.loads(allowed.stdout) == {"Username": "token", "Secret": key}

    if collision:
        # A different profile or Workspace can produce exactly the same filename.
        before = launcher.read_bytes(), config_path.read_bytes()
        rejected = manage("uninstall", *collision)
        assert rejected.returncode == 1, rejected.stderr
        assert "different profile or Workspace" in rejected.stderr
        assert (launcher.read_bytes(), config_path.read_bytes()) == before

    # Removing the old copy must leave the off-PATH default usable with the
    # installed scope, including the same verified registry and credentials.
    removed_old = manage("uninstall", *custom, *scope)
    assert removed_old.returncode == 0, removed_old.stderr
    assert not old_launcher.exists()
    assert json.loads(config_path.read_text())["credHelpers"] == mapping
    remaining = get()
    assert remaining.returncode == 0, remaining.stderr
    assert json.loads(remaining.stdout) == json.loads(allowed.stdout)

    domains.write_cache(
        domains.get_cache_path(workspace, "https://api.cloudsmith.io"), workspace, []
    )
    revoked = get()
    assert revoked.returncode == 1, revoked.stderr
    assert revoked.stdout.strip() == "credentials not found in native keychain"
    assert key not in revoked.stderr

    removed = manage("uninstall", *scope)
    assert removed.returncode == 0, removed.stderr
    assert not launcher.exists()
    assert json.loads(config_path.read_text()) == original


def test_docker_uninstall_takes_the_scope_from_flags_only(
    runner, tmp_path, monkeypatch
):
    """Without flags, uninstall removes the unscoped helper, as before.

    A -P flag on the root command also counts.
    """
    from ....cli.commands.credential_helper.manage import install_cmd, uninstall_cmd
    from ....cli.commands.main import main

    monkeypatch.setenv("DOCKER_CONFIG", str(tmp_path / ".docker"))
    bin_dir = tmp_path / "bin"
    DockerInstaller().install(bin_dir=str(bin_dir), domains=("legacy.example.com",))
    args = ["docker", "--bin-dir", str(bin_dir)]
    env = {"CLOUDSMITH_PROFILE": "work", "CLOUDSMITH_WORKSPACE": "acme"}
    installed = runner.invoke(
        install_cmd, [*args, "--domain", "acme.example.com", "--no-discover"], env=env
    )

    unscoped = runner.invoke(uninstall_cmd, args, env=env)
    scoped_launchers = sorted(path.name for path in _bin_entries(bin_dir))
    scoped = runner.invoke(
        main, ["-P", "work", "credential-helper", "uninstall", *args, "-o", "acme"]
    )

    assert [installed.exit_code, unscoped.exit_code, scoped.exit_code] == [0, 0, 0]
    assert scoped_launchers == ["docker-credential-cloudsmith-work-acme"]
    assert not list(_bin_entries(bin_dir))
    cfg = json.loads((tmp_path / ".docker" / "config.json").read_text())
    assert "credHelpers" not in cfg


def test_docker_refuses_the_helper_of_another_install(runner, tmp_path, monkeypatch):
    """-P acme and -w acme give the same helper name."""
    from ....cli.commands.credential_helper.manage import uninstall_cmd

    monkeypatch.setenv("DOCKER_CONFIG", str(tmp_path / ".docker"))
    bin_dir = tmp_path / "bin"
    installer = DockerInstaller()
    installer.install(
        bin_dir=str(bin_dir),
        discover=False,
        launcher_env={"CLOUDSMITH_PROFILE": "acme"},
    )
    launcher = bin_dir / "docker-credential-cloudsmith-acme"
    content = launcher.read_text()

    with pytest.raises(HelperScopeConflict, match="docker -P acme --bin-dir "):
        installer.install(
            bin_dir=str(bin_dir),
            discover=False,
            launcher_env={"CLOUDSMITH_WORKSPACE": "acme"},
        )
    result = runner.invoke(
        uninstall_cmd, ["docker", "--bin-dir", str(bin_dir), "-w", "acme"]
    )

    assert result.exit_code == 1
    assert "uninstall docker -P acme" in result.output
    assert launcher.read_text() == content


def test_docker_reinstalls_a_launcher_with_a_line_break_in_a_setting(
    tmp_path, monkeypatch
):
    """A quoted value in a Unix launcher can hold a line break."""
    monkeypatch.setenv("DOCKER_CONFIG", str(tmp_path / ".docker"))
    bin_dir = tmp_path / "bin"
    launcher_env = {
        "CLOUDSMITH_CONFIG_FILE": str(tmp_path / "a\nb"),
        "CLOUDSMITH_WORKSPACE": "acme",
    }
    installer = DockerInstaller()
    installer.install(bin_dir=str(bin_dir), discover=False, launcher_env=launcher_env)

    installer.install(bin_dir=str(bin_dir), discover=False, launcher_env=launcher_env)
    installer.uninstall(bin_dir=str(bin_dir), workspace="acme")

    assert not list(_bin_entries(bin_dir))


@pytest.mark.parametrize(
    "workspace,flag,expected",
    [(" acme ", "acme", "acme"), ("acme", " acme ", "acme"), ("   ", "  ", None)],
)
def test_docker_workspace_whitespace(
    runner, tmp_path, monkeypatch, workspace, flag, expected
):
    from ....cli.commands.credential_helper.manage import install_cmd, uninstall_cmd

    monkeypatch.setenv("DOCKER_CONFIG", str(tmp_path / ".docker"))
    bin_dir = tmp_path / "bin"
    args = ["docker", "--bin-dir", str(bin_dir)]
    installed = runner.invoke(
        install_cmd, [*args, "--no-discover"], env={"CLOUDSMITH_WORKSPACE": workspace}
    )
    assert installed.exit_code == 0, installed.output
    [launcher] = _bin_entries(bin_dir)
    assert (
        parse_launcher_env(launcher.read_text()).get("CLOUDSMITH_WORKSPACE") == expected
    )
    assert launcher.name == "docker-credential-cloudsmith" + (
        "-acme" if expected else ""
    )
    if expected:
        # A pre-fix launcher may have saved the Workspace without trimming it.
        launcher.write_text(
            _launcher_content(
                "cmd", windows=False, env={"CLOUDSMITH_WORKSPACE": "acme "}
            )
        )
    removed = runner.invoke(uninstall_cmd, [*args, "-w", flag])
    assert removed.exit_code == 0, removed.output
    assert not launcher.exists()


@pytest.mark.windows
@pytest.mark.parametrize("missing", ["launcher", "config"])
def test_docker_uninstall_only_locks_the_remaining_file(tmp_path, monkeypatch, missing):
    """Either file can outlive its counterpart in an administrator-managed directory."""
    docker = tmp_path / ".docker"
    docker.mkdir()
    config = docker / "config.json"
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    monkeypatch.setenv("DOCKER_CONFIG", str(docker))
    monkeypatch.setattr(Path, "home", staticmethod(lambda: tmp_path))
    monkeypatch.setenv("PATH", str(bin_dir))
    if missing == "launcher":
        config.write_text(
            json.dumps({"credHelpers": {"old.example.com": "cloudsmith"}})
        )
        read_only = bin_dir
    else:
        launcher = write_launcher(
            bin_dir,
            "docker-credential-cloudsmith",
            "cloudsmith credential-helper docker",
        )
        read_only = docker

    read_only.chmod(0o555)
    try:
        DockerInstaller().uninstall(bin_dir=str(bin_dir))
        assert not list(read_only.iterdir())
        if missing == "launcher":
            assert "credHelpers" not in json.loads(config.read_text())
        else:
            assert not launcher.exists()
    finally:
        read_only.chmod(0o755)


@pytest.mark.windows
def test_docker_uninstall_preserves_unrelated_read_only_config(tmp_path, monkeypatch):
    docker = tmp_path / "docker"
    docker.mkdir()
    config = docker / "config.json"
    original = b'{"credHelpers":{"other.example.com":"other-helper"}}'
    config.write_bytes(original)
    monkeypatch.setenv("DOCKER_CONFIG", str(docker))
    monkeypatch.setattr(Path, "home", staticmethod(lambda: tmp_path))
    bin_dir = tmp_path / "bin"
    monkeypatch.setenv("PATH", str(bin_dir))
    launcher = write_launcher(
        bin_dir, "docker-credential-cloudsmith", "cloudsmith credential-helper docker"
    )
    docker.chmod(0o555)
    try:
        DockerInstaller().uninstall(bin_dir=str(bin_dir))
        assert not launcher.exists()
        assert list(docker.iterdir()) == [config]
        assert config.read_bytes() == original
    finally:
        docker.chmod(0o755)


@pytest.mark.skipif(os.name == "nt", reason="POSIX advisory directory lock")
def test_shared_docker_bin_directory_uses_no_private_lock_file(tmp_path, monkeypatch):
    monkeypatch.setenv("DOCKER_CONFIG", str(tmp_path / "config"))
    shared = tmp_path / "bin"
    shared.mkdir()
    shared.chmod(0o775)
    monkeypatch.setenv("PATH", str(shared))
    installer = DockerInstaller()
    installer.install(bin_dir=str(shared), discover=False)
    assert [entry.name for entry in shared.iterdir()] == [
        "docker-credential-cloudsmith"
    ]
    installer.uninstall(bin_dir=str(shared))
    assert not list(shared.iterdir())


@pytest.mark.windows
def test_docker_remove_stale_mappings_requires_a_missing_scoped_launcher(
    runner, tmp_path, monkeypatch
):
    """Cleanup previews and removes only the named mapping after the launcher was deleted."""
    from ....cli.commands.credential_helper.manage import uninstall_cmd

    docker_dir = tmp_path / "docker"
    docker_dir.mkdir()
    config = docker_dir / "config.json"
    original = {
        "auths": {"example.org": {}},
        "credHelpers": {"other.example.com": "cloudsmith-other"},
    }
    config.write_text(json.dumps(original))
    bin_dir = tmp_path / "bin"
    monkeypatch.setenv("DOCKER_CONFIG", str(docker_dir))
    monkeypatch.setattr(Path, "home", staticmethod(lambda: tmp_path))
    monkeypatch.setenv("PATH", str(bin_dir))
    DockerInstaller().install(
        bin_dir=str(bin_dir),
        launcher_env={"CLOUDSMITH_WORKSPACE": "acme"},
        discover=False,
    )
    [launcher] = _bin_entries(bin_dir)
    installed = config.read_bytes()

    base = ["docker", "--bin-dir", str(bin_dir)]
    flag = "--remove-stale-mappings"
    scope = ["-w", "acme"]
    for args in (
        [*base, flag],
        [*base, *scope, flag],
        [*base, "-P", "acme", flag],
        [*base, "--dry-run", *scope, flag],
    ):
        refused = runner.invoke(uninstall_cmd, args)
        assert refused.exit_code == 1, refused.output
        assert launcher.exists()
        assert config.read_bytes() == installed

    launcher.unlink()
    refused = runner.invoke(uninstall_cmd, [*base, *scope])
    assert refused.exit_code == 1
    assert flag in refused.output
    preview = runner.invoke(uninstall_cmd, [*base, *scope, flag, "--dry-run"])
    assert preview.exit_code == 0, preview.output
    assert (
        "would remove credHelpers entries with value 'cloudsmith-acme'"
        in preview.output
    )
    assert config.read_bytes() == installed
    removed = runner.invoke(uninstall_cmd, [*base, *scope, flag])
    assert removed.exit_code == 0, removed.output
    assert json.loads(config.read_text()) == original
    assert not list(_bin_entries(bin_dir))


def test_remove_stale_mappings_is_docker_only(runner):
    from ....cli.commands.credential_helper.manage import uninstall_cmd

    result = runner.invoke(uninstall_cmd, ["cargo", "--remove-stale-mappings"])
    assert result.exit_code == 2
    assert "--remove-stale-mappings applies only to docker" in result.output


def test_docker_uninstall_removes_a_launcher_with_an_empty_profile(
    tmp_path, monkeypatch
):
    """An empty CLOUDSMITH_PROFILE gives the helper of an install without a profile."""
    monkeypatch.setenv("DOCKER_CONFIG", str(tmp_path / ".docker"))
    bin_dir = tmp_path / "bin"
    installer = DockerInstaller()
    installer.install(
        bin_dir=str(bin_dir), discover=False, launcher_env={"CLOUDSMITH_PROFILE": ""}
    )

    installer.uninstall(bin_dir=str(bin_dir))

    assert not list(_bin_entries(bin_dir))


@pytest.mark.parametrize("env", [{}, {"CLOUDSMITH_PROFILE": "other"}])
def test_docker_never_suggests_uninstalling_a_different_helper(tmp_path, env):
    """A copied launcher may describe a different installation."""
    launcher = tmp_path / "docker-credential-cloudsmith-acme"
    launcher.write_text(_launcher_content("cmd", windows=False, env=env))

    with pytest.raises(HelperScopeConflict) as conflict:
        _check_scope(launcher, (None, "acme"))

    assert str(launcher) in str(conflict.value)
    assert "uninstall docker" not in str(conflict.value)


def test_docker_conflict_command_removes_the_conflicting_launcher(
    runner, tmp_path, monkeypatch
):
    """The command in the conflict message names the --bin-dir of the launcher."""
    from ....cli.commands.main import main

    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("DOCKER_CONFIG", str(tmp_path / ".docker"))
    bin_dir = tmp_path / "bin"
    installer = DockerInstaller()
    installer.install(
        bin_dir=str(bin_dir),
        discover=False,
        launcher_env={"CLOUDSMITH_PROFILE": "acme"},
    )
    with pytest.raises(HelperScopeConflict) as conflict:
        installer.install(
            bin_dir=str(bin_dir),
            discover=False,
            launcher_env={"CLOUDSMITH_WORKSPACE": "acme"},
        )

    command = shlex.split(str(conflict.value).partition("run: ")[2])
    result = runner.invoke(main, command[1:])

    assert result.exit_code == 0, result.output
    assert not list(_bin_entries(bin_dir))


def test_docker_refuses_a_helper_name_that_another_directory_on_path_uses(
    tmp_path, monkeypatch
):
    """Docker finds a helper by its name on PATH, so the bin directory does not matter."""
    monkeypatch.setenv("DOCKER_CONFIG", str(tmp_path / ".docker"))
    path_dir, other_dir = tmp_path / "on-path", tmp_path / "other"
    # An earlier directory cannot claim the name of a different scope.
    monkeypatch.setenv("PATH", os.pathsep.join(map(str, (other_dir, path_dir))))
    installer = DockerInstaller()
    installer.install(
        bin_dir=str(path_dir),
        discover=False,
        launcher_env={"CLOUDSMITH_PROFILE": "acme"},
    )

    with pytest.raises(HelperScopeConflict, match="on-path"):
        installer.install(
            bin_dir=str(other_dir),
            discover=False,
            launcher_env={"CLOUDSMITH_WORKSPACE": "acme"},
        )
    with pytest.raises(HelperScopeConflict, match="on-path"):
        installer.uninstall(bin_dir=str(other_dir), workspace="acme")


def test_docker_sanitisation_keeps_nonempty_profiles_scoped(tmp_path, monkeypatch):
    """A punctuation-only profile must not take over the unscoped launcher."""
    monkeypatch.setenv("DOCKER_CONFIG", str(tmp_path / ".docker"))
    bin_dir = tmp_path / "bin"
    monkeypatch.setenv("PATH", str(bin_dir))
    installer = DockerInstaller()
    installer.install(bin_dir=str(bin_dir), discover=False)
    unscoped = bin_dir / "docker-credential-cloudsmith"
    original = unscoped.read_bytes()
    installer.install(
        bin_dir=str(bin_dir), discover=False, launcher_env={"CLOUDSMITH_PROFILE": "___"}
    )
    assert unscoped.read_bytes() == original
    installer.uninstall(bin_dir=str(bin_dir), profile="___")
    assert list(_bin_entries(bin_dir)) == [unscoped]


def test_docker_rechecks_scope_after_domain_discovery(tmp_path, monkeypatch):
    """A competing install can claim the name while this process waits for the API."""
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.setenv("DOCKER_CONFIG", str(tmp_path / ".docker"))
    bin_dir = tmp_path / "bin"
    monkeypatch.setenv("PATH", str(bin_dir))
    installer = DockerInstaller()

    def discover(*args, **kwargs):
        installer.install(
            bin_dir=str(bin_dir),
            discover=False,
            launcher_env={"CLOUDSMITH_PROFILE": "acme"},
        )
        return ["other.example.com"]

    monkeypatch.setattr(_INSTALLER_GET_FORMAT_DOMAINS, discover)
    with pytest.raises(HelperScopeConflict, match="different profile"):
        installer.install(
            bin_dir=str(bin_dir),
            org="acme",
            credential=CredentialResult(api_key="dummy", source_name="test"),
            launcher_env={"CLOUDSMITH_WORKSPACE": "acme"},
        )
    [launcher] = _bin_entries(bin_dir)
    assert parse_launcher_env(launcher.read_text()) == {"CLOUDSMITH_PROFILE": "acme"}
    config = json.loads((tmp_path / ".docker" / "config.json").read_text())
    assert config["credHelpers"] == {installer.DEFAULT_HOST: "cloudsmith-acme"}


@pytest.mark.skipif(os.name == "nt", reason="POSIX directory permissions")
def test_linux_helper_lock_survives_login_and_occupied_names(tmp_path, monkeypatch):
    """The same private directory works before and after the runtime dir exists."""
    from ....credential_helpers.docker import installer as docker

    root = tmp_path / "tmp"
    root.mkdir()
    root.chmod(0o777)
    with pytest.raises(OSError, match="Unsafe system temporary"):
        docker._private_lock_dirs(root)
    root.chmod(0o1777)
    occupied = root / f"cloudsmith-docker-{os.geteuid()}-0"
    occupied.symlink_to(tmp_path, target_is_directory=True)
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(
        docker, "Path", lambda path: root if path == "/tmp" else Path(path)
    )
    monkeypatch.delenv("XDG_RUNTIME_DIR", raising=False)
    [directory] = docker._user_lock_dirs()
    assert directory != occupied
    assert stat.S_IMODE(directory.stat().st_mode) == 0o700
    occupied.unlink()
    runtime = tmp_path / "runtime"
    runtime.mkdir(mode=0o700)
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(runtime))
    assert directory in docker._user_lock_dirs()


@pytest.mark.skipif(os.name == "nt", reason="POSIX directory permissions")
def test_linux_competing_lock_directories_still_serialize(tmp_path, monkeypatch):
    """A second process can claim a lower slot while a higher one is in use."""
    from ....credential_helpers.docker import installer as docker

    root = tmp_path / "tmp"
    root.mkdir(mode=0o700)
    occupied = root / f"cloudsmith-docker-{os.geteuid()}-0"
    occupied.touch()
    monkeypatch.setattr(
        docker, "_user_lock_dirs", lambda: docker._private_lock_dirs(root)
    )
    with docker._helper_lock("cloudsmith", timeout=0):
        occupied.unlink()
        # Slot 0 is now available while the first install still holds slot 1.
        with pytest.raises(TimeoutError), docker._helper_lock("cloudsmith", timeout=0):
            pytest.fail("the second install bypassed the first")
        assert occupied.is_dir()
    with docker._helper_lock("cloudsmith", timeout=0):
        assert len(docker._private_lock_dirs(root)) == 2


@pytest.mark.windows
def test_docker_config_updates_exclude_other_processes(tmp_path, monkeypatch):
    """Both operations hold the same process lock while committing Docker config."""
    from ....credential_helpers.docker import installer as docker

    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.setenv("DOCKER_CONFIG", str(tmp_path / ".docker"))
    other_temp = tmp_path / "other-temp"
    other_temp.mkdir()
    merge = docker.merge_config_file
    attempts = []

    def check_locked(*args, **kwargs):
        if kwargs.get("dry_run"):
            return merge(*args, **kwargs)
        process = subprocess.run(
            [
                sys.executable,
                "-c",
                """
from pathlib import Path
import sys
from cloudsmith_cli.credential_helpers.docker.installer import _docker_locks
base = Path(sys.argv[1])
for config, target, helper in [
    (base / ".docker", base / "other-bin", "cloudsmith-other"),
    (base / "other-config", base / ".cloudsmith" / "bin", "cloudsmith-other"),
    (base / "other-config", base / "other-bin", "cloudsmith"),
    (base / "other-config", base / "other-bin", "cloudsmith-other"),
]:
    try:
        with _docker_locks(config, target, helper, timeout=0):
            print("acquired")
    except TimeoutError:
        print("locked")
""",
                str(tmp_path),
            ],
            env={
                **os.environ,
                **dict.fromkeys(("TMP", "TEMP", "TMPDIR"), str(other_temp)),
            },
            capture_output=True,
            text=True,
            timeout=15,
            check=True,
        )
        attempts.append(process.stdout.splitlines())
        return merge(*args, **kwargs)

    monkeypatch.setattr(docker, "merge_config_file", check_locked)
    installer = DockerInstaller()
    installer.install(discover=False)
    installer.uninstall()
    assert attempts == [["locked", "locked", "locked", "acquired"]] * 2


def test_docker_checks_default_launcher_even_without_mappings(tmp_path, monkeypatch):
    """Docker Desktop can see the default launcher after another install took its hosts."""
    monkeypatch.setattr(Path, "home", staticmethod(lambda: tmp_path))
    monkeypatch.setenv("DOCKER_CONFIG", str(tmp_path / ".docker"))
    monkeypatch.setenv("PATH", str(tmp_path))
    installer = DockerInstaller()
    installer.install(discover=False, launcher_env={"CLOUDSMITH_PROFILE": "acme"})
    installer.install(discover=False)
    other = tmp_path / "other"
    with pytest.raises(HelperScopeConflict, match="different profile"):
        installer.install(
            bin_dir=str(other),
            discover=False,
            launcher_env={"CLOUDSMITH_WORKSPACE": "acme"},
        )
    assert not other.exists()


def test_docker_detects_a_shadowed_symlink(tmp_path, monkeypatch):
    """Replacing a symlink would leave the earlier PATH entry unchanged."""
    monkeypatch.setattr(Path, "home", staticmethod(lambda: tmp_path))
    monkeypatch.setenv("DOCKER_CONFIG", str(tmp_path / ".docker"))
    active, other = tmp_path / "active", tmp_path / "other"
    monkeypatch.setenv("PATH", os.pathsep.join(map(str, (active, other))))
    installer = DockerInstaller()
    installer.install(bin_dir=str(active), discover=False)
    other.mkdir()
    link = other / "docker-credential-cloudsmith"
    link.symlink_to(active / link.name)
    with pytest.raises(HelperScopeConflict, match="--bin-dir"):
        installer.install(bin_dir=str(other), discover=False)
    assert link.is_symlink()


def test_docker_custom_paths_need_no_writable_home(tmp_path, monkeypatch):
    """The home directory need not even exist when both paths are explicit."""
    home = tmp_path / "missing"
    monkeypatch.setattr(Path, "home", staticmethod(lambda: home))
    monkeypatch.setenv("DOCKER_CONFIG", str(tmp_path / ".docker"))
    bin_dir = tmp_path / "bin"
    monkeypatch.setenv("PATH", str(bin_dir))
    installer = DockerInstaller()
    installer.install(bin_dir=str(bin_dir), discover=False)
    installer.uninstall(bin_dir=str(bin_dir))
    assert not home.exists()


def test_docker_explicit_paths_without_a_home(tmp_path, monkeypatch):
    def no_home():
        raise RuntimeError("Could not determine home directory.")

    monkeypatch.setattr(Path, "home", staticmethod(no_home))
    monkeypatch.setenv("DOCKER_CONFIG", str(tmp_path / ".docker"))
    bin_dir = tmp_path / "bin"
    monkeypatch.setenv("PATH", str(bin_dir))
    installer = DockerInstaller()
    installer.install(
        bin_dir=str(bin_dir),
        discover=False,
        launcher_env={"CLOUDSMITH_PROFILE": "acme"},
    )
    with pytest.raises(HelperScopeConflict):
        installer.uninstall(bin_dir=str(bin_dir), workspace="acme")
    installer.uninstall(bin_dir=str(bin_dir), profile="acme")
    assert not list(_bin_entries(bin_dir))


@pytest.mark.windows
@pytest.mark.parametrize("malformed", [False, True])
@pytest.mark.parametrize("uninstall_path", ["original", "neither", "old"])
def test_docker_upgrade_to_an_earlier_path_directory(
    tmp_path, monkeypatch, malformed, uninstall_path
):
    """The future launcher wins on PATH, but cannot be uninstalled before it exists."""
    monkeypatch.setattr(Path, "home", staticmethod(lambda: tmp_path))
    monkeypatch.setenv("DOCKER_CONFIG", str(tmp_path / ".docker"))
    target, old = resolve_bin_dir(), tmp_path / "old"
    monkeypatch.setenv("PATH", os.pathsep.join(map(str, (target, old))))
    installer = DockerInstaller()
    installer.install(bin_dir=str(old), discover=False)
    with pytest.raises(HelperScopeConflict, match="--bin-dir"):
        installer.uninstall()
    installer.install(discover=False, dry_run=True)
    assert not target.exists()
    installer.install(discover=False)
    [status] = installer.statuses()
    name = launcher_filename("docker-credential-cloudsmith", windows=os.name == "nt")
    assert Path(status["launcher"]) == target / name
    old_launcher = old / name
    if uninstall_path != "original":
        monkeypatch.setenv("PATH", str(old if uninstall_path == "old" else tmp_path))
    config_path = tmp_path / ".docker" / "config.json"
    if malformed:
        config_path.write_text("{")
    original = config_path.read_bytes()
    # Only the shadowed file needs to be touched. The config belongs to the
    # active launcher and may be read-only or broken.
    from ....credential_helpers.docker import installer as docker

    lock = docker._directory_lock

    def lock_launcher_only(directory, timeout):
        assert directory == old.resolve()
        return lock(directory, timeout)

    monkeypatch.setattr(docker, "_directory_lock", lock_launcher_only)
    preview = installer.uninstall(bin_dir=str(old), dry_run=True)
    assert old_launcher.exists()
    assert any("keep" in action and "credHelpers" in action for action in preview)
    installer.uninstall(bin_dir=str(old))
    assert not old_launcher.exists()
    assert (target / name).exists()
    assert config_path.read_bytes() == original


def test_docker_uses_the_launcher_directory_on_path(tmp_path, monkeypatch):
    """A second directory would leave Docker using the first launcher's settings."""
    monkeypatch.setattr(Path, "home", staticmethod(lambda: tmp_path))
    monkeypatch.setenv("DOCKER_CONFIG", str(tmp_path / ".docker"))
    active, other = tmp_path / "active", tmp_path / "other"
    monkeypatch.setenv("PATH", str(active))
    installer = DockerInstaller()
    settings = {"CLOUDSMITH_PROFILE": "acme"}
    installer.install(bin_dir=str(active), discover=False, launcher_env=settings)

    with pytest.raises(HelperScopeConflict, match="--bin-dir"):
        installer.install(
            bin_dir=str(other),
            discover=False,
            launcher_env={
                **settings,
                "CLOUDSMITH_API_HOST": "https://other.example.com",
            },
        )
    with pytest.raises(HelperScopeConflict, match="--bin-dir"):
        installer.uninstall(bin_dir=str(other), profile="acme")
    [status] = installer.statuses()
    assert status["launcher"] == str(next(_bin_entries(active)))
    assert status["hosts"] == [installer.DEFAULT_HOST]
    assert not other.exists()
    installer.uninstall(bin_dir=str(active), profile="acme")
    assert not list(_bin_entries(active))


@pytest.mark.parametrize("operation", ["install", "reinstall", "uninstall"])
def test_failed_docker_config_write_preserves_launcher(
    tmp_path, monkeypatch, operation
):
    """A failed config update must leave the previous launcher usable for retries."""
    docker_dir = tmp_path / ".docker"
    monkeypatch.setenv("DOCKER_CONFIG", str(docker_dir))
    bin_dir = tmp_path / "bin"
    monkeypatch.setenv("PATH", str(bin_dir))
    installer = DockerInstaller()
    settings = {"CLOUDSMITH_PROFILE": "acme"}
    config = docker_dir / "config.json"
    original = None
    if operation != "install":
        installer.install(bin_dir=str(bin_dir), discover=False, launcher_env=settings)
        original = config.read_bytes()
    before = {p.name: p.read_bytes() for p in _bin_entries(bin_dir)}

    with (
        patch(
            "cloudsmith_cli.core.cache_utils._atomic_write_text",
            side_effect=OSError("disk full"),
        ),
        pytest.raises(OSError, match="disk full"),
    ):
        if operation == "uninstall":
            installer.uninstall(bin_dir=str(bin_dir), profile="acme")
        else:
            installer.install(
                bin_dir=str(bin_dir),
                discover=False,
                domains=("new.example.com",),
                launcher_env={
                    **settings,
                    "CLOUDSMITH_API_HOST": "https://new.example.com",
                },
            )

    assert {p.name: p.read_bytes() for p in _bin_entries(bin_dir)} == before
    assert (config.read_bytes() if config.exists() else None) == original
    if operation != "install":
        installer.uninstall(bin_dir=str(bin_dir), profile="acme")
        assert not list(_bin_entries(bin_dir))


def test_docker_refuses_unverified_mappings_outside_path(tmp_path, monkeypatch):
    """Docker Desktop can see a launcher that is missing from this shell's PATH."""
    docker_dir = tmp_path / ".docker"
    monkeypatch.setenv("DOCKER_CONFIG", str(docker_dir))
    monkeypatch.setenv("PATH", str(tmp_path))
    installer = DockerInstaller()
    installer.install(
        bin_dir=str(tmp_path / "first"),
        discover=False,
        launcher_env={"CLOUDSMITH_PROFILE": "acme"},
    )
    config_path = docker_dir / "config.json"
    original = config_path.read_bytes()
    other = tmp_path / "other"
    with pytest.raises(HelperScopeConflict, match="--bin-dir"):
        installer.install(
            bin_dir=str(other),
            discover=False,
            launcher_env={"CLOUDSMITH_WORKSPACE": "acme"},
        )
    with pytest.raises(HelperScopeConflict, match="--bin-dir"):
        installer.uninstall(bin_dir=str(other), workspace="acme")
    assert not other.exists()
    assert config_path.read_bytes() == original


def test_docker_ignores_a_shim_with_the_helper_name_on_path(tmp_path, monkeypatch):
    """A version manager shim has the name of the helper, but no scope."""
    monkeypatch.setenv("DOCKER_CONFIG", str(tmp_path / ".docker"))
    shim_dir = tmp_path / "shims"
    shim_dir.mkdir()
    shim = shim_dir / "docker-credential-cloudsmith-acme"
    shim.write_bytes(b"\xcf\xfa\xed\xfe")
    shim.chmod(0o755)
    monkeypatch.setenv("PATH", str(shim_dir))

    DockerInstaller().install(
        bin_dir=str(tmp_path / "bin"),
        discover=False,
        launcher_env={"CLOUDSMITH_WORKSPACE": "acme"},
    )

    assert (tmp_path / "bin" / "docker-credential-cloudsmith-acme").exists()


def test_docker_conflict_command_uses_windows_quoting(tmp_path, monkeypatch):
    """cmd.exe reads only double quotes, and splits a command at an unquoted &."""
    monkeypatch.setattr(
        "cloudsmith_cli.credential_helpers.docker.installer.is_windows", lambda: True
    )
    bin_dir = tmp_path / "my bin&tools"
    bin_dir.mkdir()
    launcher = bin_dir / "docker-credential-cloudsmith-work-team.cmd"
    launcher.write_text(
        _launcher_content("cmd", windows=True, env={"CLOUDSMITH_PROFILE": "work&team"})
    )

    with pytest.raises(HelperScopeConflict) as conflict:
        _check_scope(launcher, (None, "acme"))

    assert str(conflict.value).endswith(f' -P "work&team" --bin-dir "{bin_dir}"')


def test_docker_names_a_launcher_that_it_cannot_read(tmp_path):
    """A launcher with an unclosed quote stops the install with its path."""
    launcher = tmp_path / "docker-credential-cloudsmith-acme"
    launcher.write_text("#!/bin/sh\nexport CLOUDSMITH_WORKSPACE='acme\n")

    with pytest.raises(HelperScopeConflict) as conflict:
        _check_scope(launcher, (None, "acme"))

    assert str(launcher) in str(conflict.value)


@pytest.mark.windows
@pytest.mark.parametrize(
    "root, leaf, env",
    [
        (None, None, "env"),
        ("root", None, "env"),
        (None, "leaf", "env"),
        ("root", "leaf", "env"),
        ("root", None, "missing"),
    ],
)
def test_docker_uses_and_keeps_the_same_config_files(
    runner, tmp_path, monkeypatch, root, leaf, env
):
    """Discovery and the generated launcher must select the same account."""
    from ....cli.commands.main import main

    monkeypatch.setenv("DOCKER_CONFIG", str(tmp_path / ".docker"))
    bin_dir = tmp_path / "bin"

    def files(source):
        return tmp_path / f"{source}.ini", tmp_path / f"{source}-keys.ini"

    def flags(source):
        if source is None:
            return []
        config, creds = files(source)
        return ["--config-file", str(config), "--credentials-file", str(creds)]

    for source in ("env", "root", "leaf"):
        config, creds = files(source)
        config.write_text(f"[default]\napi_host=https://{source}.example.com\n")
        creds.write_text(f"[default]\napi_key={source}-key\n")
    env_config, env_creds = files(env)
    with patch(
        "cloudsmith_cli.cli.decorators.CredentialProviderChain.resolve",
        return_value=None,
    ) as resolve:
        result = runner.invoke(
            main,
            [
                *flags(root),
                "credential-helper",
                "install",
                "docker",
                "--bin-dir",
                str(bin_dir),
                "--no-discover",
                *flags(leaf),
            ],
            env={
                "CLOUDSMITH_CONFIG_FILE": str(env_config),
                "CLOUDSMITH_CREDENTIALS_FILE": str(env_creds),
            },
        )

    assert result.exit_code == 0, result.output
    expected = leaf or root or env
    context = resolve.call_args.args[0]
    assert context.api_key_from_file == f"{expected}-key"
    assert context.api_host == f"https://{expected}.example.com"
    [launcher] = _bin_entries(bin_dir)
    settings = parse_launcher_env(launcher.read_text())
    config, creds = files(expected)
    assert settings["CLOUDSMITH_CONFIG_FILE"] == str(config.resolve())
    assert settings["CLOUDSMITH_CREDENTIALS_FILE"] == str(creds.resolve())


def test_docker_root_profile_flag_overrides_the_environment(
    runner, tmp_path, monkeypatch
):
    """A -P flag on the root command overrides CLOUDSMITH_PROFILE."""
    from ....cli.commands.main import main

    monkeypatch.setenv("DOCKER_CONFIG", str(tmp_path / ".docker"))
    bin_dir = tmp_path / "bin"
    args = ["docker", "--bin-dir", str(bin_dir), "-w", "acme"]
    env = {"CLOUDSMITH_PROFILE": "other"}

    installed = runner.invoke(
        main,
        ["-P", "work", "credential-helper", "install", *args, "--no-discover"],
        env=env,
    )
    launchers = sorted(path.name for path in _bin_entries(bin_dir))
    uninstalled = runner.invoke(
        main, ["-P", "work", "credential-helper", "uninstall", *args], env=env
    )

    assert installed.exit_code == 0, installed.output
    assert uninstalled.exit_code == 0, uninstalled.output
    assert launchers == ["docker-credential-cloudsmith-work-acme"]
    assert not list(_bin_entries(bin_dir))


@pytest.mark.parametrize("flag", ["-w", "--oidc-org"])
@pytest.mark.parametrize("value", ["acme", ""])
def test_uninstall_of_another_helper_refuses_a_workspace(
    runner, tmp_path, monkeypatch, flag, value
):
    """Only a Docker helper has a Workspace scope, so the flag cannot select a setup."""
    from ....cli.commands.credential_helper.manage import uninstall_cmd

    monkeypatch.setattr(Path, "home", staticmethod(lambda: tmp_path))
    result = runner.invoke(uninstall_cmd, ["maven", "--dry-run", flag, value])

    assert result.exit_code == 2
    assert "--workspace applies only to docker." in result.output


def test_docker_uninstall_accepts_the_oidc_org_alias(runner, tmp_path, monkeypatch):
    """--oidc-org works, but warns that it is deprecated."""
    from ....cli.commands.credential_helper.manage import uninstall_cmd

    monkeypatch.setenv("DOCKER_CONFIG", str(tmp_path / ".docker"))
    bin_dir = tmp_path / "bin"
    DockerInstaller().install(
        bin_dir=str(bin_dir),
        discover=False,
        launcher_env={"CLOUDSMITH_WORKSPACE": "acme"},
    )

    result = runner.invoke(
        uninstall_cmd, ["docker", "--bin-dir", str(bin_dir), "--oidc-org", "acme"]
    )

    assert result.exit_code == 0, result.output
    assert not list(_bin_entries(bin_dir))
    assert "`--oidc-org` is deprecated" in result.stderr


def test_pnpm_installer_install(tmp_path: Path, monkeypatch: MonkeyPatch):
    """install sets default+extra domains, preserves foreign entries, writes the launcher."""
    npm_path = tmp_path / ".npmrc"
    monkeypatch.setenv("NPM_CONFIG_USERCONFIG", str(npm_path))
    bin_dir = tmp_path / "bin"
    monkeypatch.setenv("PATH", str(bin_dir))

    # Seed a config with foreign data that must be preserved
    npm_path.write_text("//registry.npmjs.org/:_authToken=abc123")

    installer = PNPMInstaller()
    actions = installer.install(
        bin_dir=str(bin_dir), domains=("my.registry.example.com",)
    )

    assert (
        npm_path.read_text() == "//registry.npmjs.org/:_authToken=abc123\n"
        f"//npm.cloudsmith.io/:tokenHelper={bin_dir}/pnpm-credential-cloudsmith\n"
        f"//my.registry.example.com/:tokenHelper={bin_dir}/pnpm-credential-cloudsmith\n"
    )
    assert actions[1:] == [
        (
            f"set //npm.cloudsmith.io/:tokenHelper={bin_dir}/pnpm-credential-cloudsmith"
            f" in {npm_path}"
        ),
        (
            f"set //my.registry.example.com/:tokenHelper={bin_dir}/pnpm-credential-cloudsmith"
            f" in {npm_path}"
        ),
    ]
    # Launcher written
    assert (bin_dir / "pnpm-credential-cloudsmith").exists()


# ---------------------------------------------------------------------------
# 6. install --dry-run
# ---------------------------------------------------------------------------


def test_docker_installer_dry_run(tmp_path, monkeypatch):
    """dry_run=True: no launcher written, config.json absent, returns planned strings."""
    docker_dir = tmp_path / ".docker"
    monkeypatch.setenv("DOCKER_CONFIG", str(docker_dir))
    bin_dir = tmp_path / "bin"

    installer = DockerInstaller()
    actions = installer.install(bin_dir=str(bin_dir), dry_run=True)

    assert not (bin_dir / "docker-credential-cloudsmith").exists()
    assert not (docker_dir / "config.json").exists()
    assert any("would write launcher" in a for a in actions)
    assert any("docker.cloudsmith.io" in a for a in actions)


def test_pnpm_installer_dry_run(tmp_path, monkeypatch):
    """dry_run=True: no launcher written, config.json absent, returns planned strings."""
    npm_path = tmp_path / ".npmrc"
    monkeypatch.setenv("NPM_CONFIG_USERCONFIG", str(npm_path))
    bin_dir = tmp_path / "bin"

    installer = PNPMInstaller()
    actions = installer.install(bin_dir=str(bin_dir), dry_run=True)

    assert not (bin_dir / "pnpm-credential-cloudsmith").exists()
    assert not npm_path.exists()
    assert any("would write launcher" in a for a in actions)
    assert any(a.startswith("would set //npm.cloudsmith.io/") for a in actions)


def test_pnpm_installer_dry_run_updates_existing_tokenhelper(tmp_path, monkeypatch):
    """dry_run with existing tokenHelper reports update same as adding new entry.

    When re-installing with a different bin_dir, the dry-run should report
    the update using the same "would set" format as if adding a new entry.
    """
    npm_path = tmp_path / ".npmrc"
    monkeypatch.setenv("NPM_CONFIG_USERCONFIG", str(npm_path))
    old_bin_dir = tmp_path / "old_bin"
    new_bin_dir = tmp_path / "new_bin"

    # Seed config with existing tokenHelper entry
    npm_path.write_text(
        f"//npm.cloudsmith.io/:tokenHelper={old_bin_dir}/pnpm-credential-cloudsmith\n"
    )

    # Re-install with different bin_dir in dry-run mode
    installer = PNPMInstaller()
    actions = installer.install(
        bin_dir=str(new_bin_dir), domains=("npm.cloudsmith.io",), dry_run=True
    )

    # Verify no files were created/modified
    assert not (new_bin_dir / "pnpm-credential-cloudsmith").exists()
    assert npm_path.read_text().startswith(
        f"//npm.cloudsmith.io/:tokenHelper={old_bin_dir}"
    )

    # Verify dry-run reported the update as a "would set" action
    # Same format as if it were being added for the first time
    assert any("would write launcher" in a for a in actions)
    assert any(a.startswith("would set //npm.cloudsmith.io/") for a in actions)
    assert any(str(new_bin_dir) in a for a in actions), (
        "Actions should mention the new bin_dir path"
    )


# ---------------------------------------------------------------------------
# 7. install idempotent
# ---------------------------------------------------------------------------


def test_docker_installer_idempotent(tmp_path, monkeypatch):
    """Second install run reports no change (config mtime unchanged, 'already up to date')."""
    docker_dir = tmp_path / ".docker"
    monkeypatch.setenv("DOCKER_CONFIG", str(docker_dir))
    bin_dir = tmp_path / "bin"

    installer = DockerInstaller()
    installer.install(bin_dir=str(bin_dir))

    mtime_before = (docker_dir / "config.json").stat().st_mtime
    actions = installer.install(bin_dir=str(bin_dir))
    mtime_after = (docker_dir / "config.json").stat().st_mtime

    assert mtime_before == mtime_after
    assert any("already up to date" in a for a in actions)


def test_pnpm_installer_idempotent(tmp_path, monkeypatch):
    """Second install run reports no change (config mtime unchanged, 'already up to date')."""
    npm_path = tmp_path / ".npmrc"
    monkeypatch.setenv("NPM_CONFIG_USERCONFIG", str(npm_path))
    bin_dir = tmp_path / "bin"

    installer = PNPMInstaller()
    installer.install(bin_dir=str(bin_dir))

    mtime_before = npm_path.stat().st_mtime
    actions = installer.install(bin_dir=str(bin_dir))
    mtime_after = npm_path.stat().st_mtime

    assert mtime_before == mtime_after
    assert any("already up to date" in a for a in actions)


def test_pnpm_installer_adds_missing_final_newline(tmp_path, monkeypatch):
    """A reinstall adds the final newline that an earlier version left out."""
    npm_path = tmp_path / ".npmrc"
    monkeypatch.setenv("NPM_CONFIG_USERCONFIG", str(npm_path))
    bin_dir = tmp_path / "bin"
    entry = f"//npm.cloudsmith.io/:tokenHelper={bin_dir}/pnpm-credential-cloudsmith"
    npm_path.write_text(entry)

    PNPMInstaller().install(bin_dir=str(bin_dir), discover=False)

    assert npm_path.read_text() == f"{entry}\n"


def test_pnpm_installer_updates_tokenhelper_with_different_bin_dir(
    tmp_path: Path, monkeypatch: MonkeyPatch
):
    """Re-installing with a different bin_dir updates the tokenHelper path.

    When an entry with tokenHelper already exists for a domain, calling install
    again with a different bin_dir should overwrite the old launcher path with
    the new one. Verifies that only the matching domain entries are updated.
    """
    npm_path = tmp_path / ".npmrc"
    monkeypatch.setenv("NPM_CONFIG_USERCONFIG", str(npm_path))
    old_bin_dir = tmp_path / "old_bin"
    new_bin_dir = tmp_path / "new_bin"

    # Seed config with existing tokenHelper entries for domains that will be
    # re-installed, plus one unrelated entry
    npm_path.write_text(
        f"//npm.cloudsmith.io/:tokenHelper={old_bin_dir}/pnpm-credential-cloudsmith\n"
        f"//my.custom.domain/:tokenHelper={old_bin_dir}/pnpm-credential-cloudsmith\n"
        "//registry.npmjs.org/:_authToken=abc123"
    )

    # Re-install with new bin_dir for the same domains that already exist
    installer = PNPMInstaller()
    installer.install(bin_dir=str(new_bin_dir), domains=("my.custom.domain",))

    content = npm_path.read_text()

    # Verify old paths are replaced with new ones for managed domains
    assert (
        f"//npm.cloudsmith.io/:tokenHelper={new_bin_dir}/pnpm-credential-cloudsmith"
        in content
    ), "npm.cloudsmith.io should be updated to new_bin_dir"

    assert (
        f"//my.custom.domain/:tokenHelper={new_bin_dir}/pnpm-credential-cloudsmith"
        in content
    ), "my.custom.domain should be updated to new_bin_dir"

    # Verify old bin_dir paths are gone
    assert f"{old_bin_dir}" not in content, (
        "All old bin_dir paths should be replaced with new_bin_dir"
    )

    # Verify non-cloudsmith entries are preserved
    assert "//registry.npmjs.org/:_authToken=abc123" in content, (
        "Non-cloudsmith entries should be preserved"
    )

    # Verify launcher exists in new location
    assert (new_bin_dir / "pnpm-credential-cloudsmith").exists()


# ---------------------------------------------------------------------------
# 8. uninstall
# ---------------------------------------------------------------------------


def test_docker_installer_uninstall(tmp_path, monkeypatch):
    """uninstall removes only cloudsmith entries (foreign kept) + removes launcher.

    Also verifies --bin-dir: install to custom dir, uninstall with same --bin-dir removes it.
    """
    docker_dir = tmp_path / ".docker"
    monkeypatch.setenv("DOCKER_CONFIG", str(docker_dir))
    custom_bin_dir = tmp_path / "custom_bin"

    # Install to a custom bin dir
    installer = DockerInstaller()
    docker_dir.mkdir(parents=True)
    cfg_path = docker_dir / "config.json"
    cfg_path.write_text(
        json.dumps(
            {
                "credHelpers": {
                    "docker.cloudsmith.io": "cloudsmith",
                    "ghcr.io": "gh",
                }
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    # Install launcher to custom_bin_dir
    installer.install(bin_dir=str(custom_bin_dir))
    launcher = custom_bin_dir / "docker-credential-cloudsmith"
    assert launcher.exists(), "Precondition: launcher must exist after install"

    # Uninstall — removes cloudsmith keys and launcher
    installer.uninstall(bin_dir=str(custom_bin_dir))

    cfg = json.loads(cfg_path.read_text())
    assert "docker.cloudsmith.io" not in cfg.get("credHelpers", {})
    assert cfg["credHelpers"]["ghcr.io"] == "gh"
    assert not launcher.exists()


@pytest.mark.parametrize("dry_run", [False, True])
def test_docker_uninstall_without_config_creates_nothing(
    dry_run, tmp_path, monkeypatch
):
    """uninstall with no config.json creates no file and claims no removal."""
    docker_dir = tmp_path / ".docker"
    monkeypatch.setenv("DOCKER_CONFIG", str(docker_dir))

    actions = DockerInstaller().uninstall(
        bin_dir=str(tmp_path / "bin"), dry_run=dry_run
    )

    assert not docker_dir.exists()
    assert any("no credHelpers entries to remove" in a for a in actions)


def test_pnpm_installer_uninstall(tmp_path: Path, monkeypatch):
    """uninstall removes only cloudsmith entries (foreign kept) + removes launcher.

    Also verifies --bin-dir: install to custom dir, uninstall with same --bin-dir removes it.
    """
    npm_path = tmp_path / ".npmrc"
    monkeypatch.setenv("NPM_CONFIG_USERCONFIG", str(npm_path))
    custom_bin_dir = tmp_path / "custom_bin"

    # Install to a custom bin dir
    installer = PNPMInstaller()
    npm_path.write_text(
        "//registry.npmjs.org/:_authToken=abc123\n"
        f"//npm.cloudsmith.io/:tokenHelper={custom_bin_dir}/pnpm-credential-cloudsmith\n"
        f"//my.custom.domain/:tokenHelper={custom_bin_dir}/pnpm-credential-cloudsmith"
    )
    # Install launcher to custom_bin_dir
    installer.install(bin_dir=str(custom_bin_dir))
    launcher = custom_bin_dir / "pnpm-credential-cloudsmith"
    assert launcher.exists(), "Precondition: launcher must exist after install"

    # Uninstall — removes cloudsmith keys and launcher
    installer.uninstall(bin_dir=str(custom_bin_dir))

    assert npm_path.read_text() == "//registry.npmjs.org/:_authToken=abc123\n"
    assert not launcher.exists()


@pytest.mark.parametrize(
    ("dry_run", "expected_verb"),
    [(False, "removed"), (True, "would remove")],
)
def test_pnpm_uninstall_removes_launcher_without_npmrc(
    dry_run: bool, expected_verb: str, tmp_path: Path, monkeypatch: MonkeyPatch
):
    """uninstall removes the launcher and does not create .npmrc when .npmrc is missing."""
    npm_path = tmp_path / ".npmrc"
    monkeypatch.setenv("NPM_CONFIG_USERCONFIG", str(npm_path))
    bin_dir = tmp_path / "bin"
    installer = PNPMInstaller()
    installer.install(bin_dir=str(bin_dir), discover=False)
    npm_path.unlink()
    launcher = bin_dir / "pnpm-credential-cloudsmith"

    actions = installer.uninstall(bin_dir=str(bin_dir), dry_run=dry_run)

    assert not npm_path.exists()
    assert launcher.exists() == dry_run
    assert f"{expected_verb} launcher {launcher}" in actions


# ---------------------------------------------------------------------------
# 9. DockerInstaller.status — str-not-Path guard
# ---------------------------------------------------------------------------


def test_docker_installer_status_type_contract(tmp_path, monkeypatch):
    """statuses()[0]['launcher'] is a str when installed, else None, never a Path.

    Retained guard: the -F json Path-serialization regression.
    """
    docker_dir = tmp_path / ".docker"
    monkeypatch.setenv("DOCKER_CONFIG", str(docker_dir))
    bin_dir = tmp_path / "bin"

    installer = DockerInstaller()

    # Before install: launcher is None
    with patch(
        "cloudsmith_cli.credential_helpers.docker.installer.resolve_bin_dir",
        return_value=bin_dir,
    ):
        [result_before] = installer.statuses()

    assert result_before["launcher"] is None
    assert not isinstance(result_before["launcher"], Path)

    # After install: launcher is a non-None str
    installer.install(bin_dir=str(bin_dir))
    with patch(
        "cloudsmith_cli.credential_helpers.docker.installer.resolve_bin_dir",
        return_value=bin_dir,
    ):
        [result_after] = installer.statuses()

    launcher = result_after["launcher"]
    assert launcher is not None
    assert isinstance(launcher, str), (
        f"status()['launcher'] must be str, got {type(launcher).__name__!r}"
    )
    assert launcher.endswith("docker-credential-cloudsmith")
    assert not isinstance(launcher, Path)


def test_pnpm_installer_status_type_contract(tmp_path: Path, monkeypatch: MonkeyPatch):
    """status()['launcher'] is str when installed and None when not — never a Path.

    Retained guard: the -F json Path-serialization regression.
    """
    npm_path = tmp_path / ".npm"
    monkeypatch.setenv("NPM_CONFIG_USERCONFIG", str(npm_path))
    bin_dir = tmp_path / "bin"

    installer = PNPMInstaller()

    # Before install: launcher is None
    with patch(
        "cloudsmith_cli.credential_helpers.pnpm.installer.resolve_bin_dir",
        return_value=bin_dir,
    ):
        result_before = installer.status()

    assert result_before["launcher"] is None
    assert not isinstance(result_before["launcher"], Path)

    # After install: launcher is a non-None str
    installer.install(bin_dir=str(bin_dir))
    with patch(
        "cloudsmith_cli.credential_helpers.pnpm.installer.resolve_bin_dir",
        return_value=bin_dir,
    ):
        result_after = installer.status()

    launcher = result_after["launcher"]
    assert launcher is not None
    assert isinstance(launcher, str), (
        f"status()['launcher'] must be str, got {type(launcher).__name__!r}"
    )
    assert launcher.endswith("pnpm-credential-cloudsmith")
    assert not isinstance(launcher, Path)


def test_pnpm_installer_status_lists_hosts_of_a_bin_dir_install(
    tmp_path: Path, monkeypatch: MonkeyPatch
):
    """status() reports .npmrc hosts whose launcher is not in the default bin dir."""
    monkeypatch.setenv("NPM_CONFIG_USERCONFIG", str(tmp_path / ".npmrc"))
    bin_dir = tmp_path / "bin"
    installer = PNPMInstaller()
    installer.install(bin_dir=str(tmp_path / "custom-bin"))

    with patch(
        "cloudsmith_cli.credential_helpers.pnpm.installer.resolve_bin_dir",
        return_value=bin_dir,
    ):
        result = installer.status()

    assert result == {"launcher": None, "hosts": [PNPMInstaller.DEFAULT_HOST]}


# ---------------------------------------------------------------------------
# 10. autodiscovery
# ---------------------------------------------------------------------------

_INSTALLER_GET_FORMAT_DOMAINS = (
    "cloudsmith_cli.credential_helpers.docker.installer.get_format_domains"
)


def test_docker_install_uses_the_cloudsmith_owned_host_the_api_lists(
    tmp_path, monkeypatch
):
    """Another API host lists its own Docker host, so the default is not added."""
    docker_dir = tmp_path / ".docker"
    monkeypatch.setenv("DOCKER_CONFIG", str(docker_dir))
    bin_dir = tmp_path / "bin"
    monkeypatch.setenv("PATH", str(bin_dir))
    monkeypatch.setattr(
        _INSTALLER_GET_FORMAT_DOMAINS,
        lambda *_a, **_kw: ["docker.acme.com", "docker.example.com"],
    )

    DockerInstaller().install(
        bin_dir=str(bin_dir),
        org="acme",
        credential=CredentialResult(api_key="k_test", source_name="test"),
    )

    cfg = json.loads((docker_dir / "config.json").read_text())
    assert sorted(cfg["credHelpers"]) == ["docker.acme.com", "docker.example.com"]


def test_pnpm_install_uses_the_cloudsmith_owned_host_the_api_lists(
    tmp_path, monkeypatch
):
    """Another API host lists its own npm host, so the default is not added."""
    npm_path = tmp_path / ".npmrc"
    monkeypatch.setenv("NPM_CONFIG_USERCONFIG", str(npm_path))
    bin_dir = tmp_path / "bin"
    monkeypatch.setenv("PATH", str(bin_dir))
    monkeypatch.setattr(
        "cloudsmith_cli.credential_helpers.pnpm.installer.get_format_domains",
        lambda *_a, **_kw: ["npm.acme.com", "npm.example.com"],
    )

    PNPMInstaller().install(
        bin_dir=str(bin_dir),
        org="acme",
        credential=CredentialResult(api_key="k_test", source_name="test"),
    )

    assert npm_path.read_text() == (
        f"//npm.acme.com/:tokenHelper={bin_dir}/pnpm-credential-cloudsmith\n"
        f"//npm.example.com/:tokenHelper={bin_dir}/pnpm-credential-cloudsmith\n"
    )


@pytest.mark.parametrize(
    "scenario",
    [
        "discovery_on",
        "no_discover",
        "missing_org",
        "missing_credential",
        "blank_credential",
        "dry_run",
        "discovery_raises",
    ],
)
def test_autodiscovery(tmp_path, monkeypatch, scenario):
    """Autodiscovery matrix: registered, skipped, defaults-only, or graceful failure.

    Retained guard: graceful-discovery-failure (exception → WARNING, no crash).
    """
    docker_dir = tmp_path / ".docker"
    monkeypatch.setenv("DOCKER_CONFIG", str(docker_dir))
    bin_dir = tmp_path / "bin"
    monkeypatch.setenv("PATH", str(bin_dir))

    credential = CredentialResult(api_key="k_test", source_name="test")

    if scenario == "discovery_on":
        captured = {}

        def _fake_get_format_domains(*_a, **kwargs):
            captured.update(kwargs)
            return ["docker.acme.com", "docker.cloudsmith.io"]

        monkeypatch.setattr(_INSTALLER_GET_FORMAT_DOMAINS, _fake_get_format_domains)
        installer = DockerInstaller()
        actions = installer.install(
            bin_dir=str(bin_dir), discover=True, org="acme", credential=credential
        )
        cfg = json.loads((docker_dir / "config.json").read_text())
        assert cfg["credHelpers"]["docker.cloudsmith.io"] == "cloudsmith"
        assert cfg["credHelpers"]["docker.acme.com"] == "cloudsmith"
        assert any("discovered" in a and "1" in a for a in actions)
        assert captured["credential"] is credential

    elif scenario == "no_discover":
        called = []

        def _should_not_be_called(*_a, **_kw):
            called.append(True)
            return []

        monkeypatch.setattr(_INSTALLER_GET_FORMAT_DOMAINS, _should_not_be_called)
        installer = DockerInstaller()
        installer.install(
            bin_dir=str(bin_dir), discover=False, org="acme", credential=credential
        )
        assert not called, "get_format_domains must not be called when discover=False"
        cfg = json.loads((docker_dir / "config.json").read_text())
        assert "docker.cloudsmith.io" in cfg["credHelpers"]
        assert "docker.acme.com" not in cfg["credHelpers"]

    elif scenario in ("missing_org", "missing_credential", "blank_credential"):
        called = []

        def _should_not_be_called(*_a, **_kw):
            called.append(True)
            return []

        monkeypatch.setattr(_INSTALLER_GET_FORMAT_DOMAINS, _should_not_be_called)
        installer = DockerInstaller()
        org = None if scenario == "missing_org" else "acme"
        creds = {
            "missing_org": credential,
            "missing_credential": None,
            "blank_credential": CredentialResult(api_key="", source_name="test"),
        }
        installer.install(
            bin_dir=str(bin_dir), discover=True, org=org, credential=creds[scenario]
        )
        assert not called, (
            "get_format_domains must not be called when org/credential absent"
        )
        cfg = json.loads((docker_dir / "config.json").read_text())
        assert cfg["credHelpers"]["docker.cloudsmith.io"] == "cloudsmith"

    elif scenario == "dry_run":
        called = []

        def _should_not_be_called(*_a, **_kw):
            called.append(True)
            return []

        monkeypatch.setattr(_INSTALLER_GET_FORMAT_DOMAINS, _should_not_be_called)
        installer = DockerInstaller()
        actions = installer.install(
            bin_dir=str(bin_dir),
            discover=True,
            org="acme",
            credential=credential,
            dry_run=True,
        )
        assert not called, "a dry run must not query the custom-domain API"
        assert not (docker_dir / "config.json").exists()
        assert any("skipped custom-domain auto-discovery" in a for a in actions)

    else:  # discovery_raises — graceful failure guard

        def _raise(*_a, **_kw):
            raise RuntimeError("network down")

        monkeypatch.setattr(_INSTALLER_GET_FORMAT_DOMAINS, _raise)
        installer = DockerInstaller()
        # Must NOT raise
        actions = installer.install(
            bin_dir=str(bin_dir), discover=True, org="acme", credential=credential
        )
        cfg = json.loads((docker_dir / "config.json").read_text())
        assert cfg["credHelpers"]["docker.cloudsmith.io"] == "cloudsmith"
        assert (bin_dir / "docker-credential-cloudsmith").exists()
        warning_actions = [a for a in actions if a.startswith("WARNING")]
        assert warning_actions, f"Expected a WARNING action, got: {actions}"
        assert all("network down" not in a for a in warning_actions)
        assert any("--refresh" in a for a in warning_actions)


# ---------------------------------------------------------------------------
# 11. --refresh
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("refresh", [False, True])
def test_refresh_flag(tmp_path, monkeypatch, refresh):
    """refresh=False uses the on-disk cache; refresh=True bypasses it and hits the API."""
    import time

    from ....credential_helpers.domains import (
        domain_from_payload,
        get_cache_path,
        get_workspace_domains,
        write_cache,
    )

    monkeypatch.setattr(
        "cloudsmith_cli.credential_helpers.domains.get_default_config_path",
        lambda: str(tmp_path),
    )

    def _payload(name):
        return {
            "domain_name": name,
            "domain_type": "NATIVE_DOCKER",
            "domain_scope": "WORKSPACE",
            "repository": None,
        }

    cache_path = get_cache_path("acme")
    write_cache(cache_path, "acme", [_payload("docker.acme.com")])
    os.utime(cache_path, (time.time(), time.time()))

    api_calls = []

    def _fake_list(*_a, **_kw):
        api_calls.append(True)
        return [_payload("new.acme.com")]

    with patch(
        "cloudsmith_cli.core.api.workspaces.list_domains",
        _fake_list,
    ):
        result = get_workspace_domains(
            "acme",
            credential=CredentialResult(api_key="k", source_name="test"),
            refresh=refresh,
        )

    if refresh:
        # API must have been called
        assert api_calls, "API must be called when refresh=True"
        assert result == [domain_from_payload(_payload("new.acme.com"), "acme")]
    else:
        # API must NOT have been called
        assert not api_calls, (
            "API must not be called when refresh=False with valid cache"
        )
        assert result == [domain_from_payload(_payload("docker.acme.com"), "acme")]


# ---------------------------------------------------------------------------
# 12. manage CLI — unknown helper
# ---------------------------------------------------------------------------


def test_manage_cli_unknown_helper_exits_nonzero(runner):
    """install/uninstall with an unknown helper name exits non-zero with a clear error."""
    from ....cli.commands.credential_helper.manage import install_cmd, uninstall_cmd

    for cmd in (install_cmd, uninstall_cmd):
        result = runner.invoke(cmd, ["badhelper"])
        assert result.exit_code != 0


@pytest.mark.parametrize(
    "args,listing",
    [
        ([], "Helpers:"),
        (["install"], "HELPER is the name"),
        (["uninstall"], "HELPER is the name"),
    ],
)
def test_help_lists_every_helper(runner, args, listing):
    """The helper list in the help of the group, install and uninstall names every helper."""
    from ....cli.commands.credential_helper.manage import _INSTALLERS

    result = runner.invoke(
        credential_helper, [*args, "--help"], terminal_width=200, catch_exceptions=False
    )

    assert result.exit_code == 0
    paragraphs = [p for p in result.output.split("\n\n") if listing in p]
    assert len(paragraphs) == 1, f"--help has no single {listing!r} paragraph"
    listed = set(re.findall(r"[a-z]+", paragraphs[0]))
    missing = sorted(set(_INSTALLERS) - listed)
    assert not missing, f"the {listing!r} list in --help does not name: {missing}"


# ---------------------------------------------------------------------------
# 13. manage CLI dry-run
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "helper",
    [
        "docker",
        "pnpm",
    ],
)
def test_manage_cli_dry_run_exits_0(helper, runner, tmp_path, monkeypatch):
    """install docker --no-discover --dry-run exits 0."""
    monkeypatch.setenv("DOCKER_CONFIG", str(tmp_path / ".docker"))
    monkeypatch.setenv("NPM_CONFIG_USERCONFIG", str(tmp_path / ".npmrc"))

    from ....cli.commands.credential_helper.manage import install_cmd

    result = runner.invoke(
        install_cmd,
        [helper, "--no-discover", "--dry-run", "--bin-dir", str(tmp_path / "bin")],
    )

    assert result.exit_code == 0, result.output
    assert "would" in result.output.lower() or "dry run" in result.output.lower()


@pytest.mark.parametrize(
    "format,installer",
    [
        ("docker", DockerInstaller),
        ("pnpm", PNPMInstaller),
    ],
)
def test_manage_cli_passes_resolved_credential_to_installer(
    format, installer, runner, tmp_path, monkeypatch
):
    """install hands the resolved CredentialResult to the installer intact."""
    monkeypatch.setenv("DOCKER_CONFIG", str(tmp_path / ".docker"))
    monkeypatch.setenv("NPM_CONFIG_USERCONFIG", str(tmp_path / ".npmrc"))

    from ....cli.commands.credential_helper.manage import install_cmd

    with patch.object(installer, "install", return_value=[]) as mock_install:
        result = runner.invoke(
            install_cmd,
            [
                format,
                "--no-discover",
                "--bin-dir",
                str(tmp_path / "bin"),
                "--api-key",
                "k_flag",
            ],
        )

    assert result.exit_code == 0, result.output
    credential = mock_install.call_args.kwargs["credential"]
    assert isinstance(credential, CredentialResult)
    assert credential.api_key == "k_flag"


# ---------------------------------------------------------------------------
# 14. PATH warning
# ---------------------------------------------------------------------------


def test_docker_path_warning_when_bin_dir_not_on_path(tmp_path, monkeypatch):
    """install returns a WARNING action when target bin_dir is not on PATH."""
    monkeypatch.setenv("DOCKER_CONFIG", str(tmp_path / ".docker"))
    bin_dir = tmp_path / "bin"
    monkeypatch.setenv("PATH", "/usr/bin:/usr/local/bin")

    installer = DockerInstaller()
    actions = installer.install(bin_dir=str(bin_dir))

    warning_actions = [a for a in actions if a.startswith("WARNING")]
    assert warning_actions, f"Expected a WARNING action, got: {actions}"
    assert any("PATH" in a for a in warning_actions)


def test_pnpm_no_path_warning_when_bin_dir_not_on_path(tmp_path, monkeypatch):
    """install returns a WARNING action when target bin_dir is not on PATH."""
    monkeypatch.setenv("NPM_CONFIG_USERCONFIG", str(tmp_path / ".npmrc"))
    bin_dir = tmp_path / "bin"
    monkeypatch.setenv("PATH", "/usr/bin:/usr/local/bin")

    installer = PNPMInstaller()
    actions = installer.install(bin_dir=str(bin_dir))

    warning_actions = [a for a in actions if a.startswith("WARNING")]
    assert not warning_actions, f"Expected no WARNING action, got: {actions}"


# ---------------------------------------------------------------------------
# 15. Unwritable dir → clean ClickException (no raw traceback)
# ---------------------------------------------------------------------------


@pytest.mark.skipif(
    os.name != "posix" or (hasattr(os, "geteuid") and os.geteuid() == 0),
    reason="permission test only meaningful on POSIX as non-root",
)
@pytest.mark.parametrize(
    "format",
    [
        "docker",
        "pnpm",
    ],
)
def test_unwritable_bin_dir_gives_click_exception(
    format, runner, tmp_path, monkeypatch
):
    """install with an unwritable --bin-dir exits non-zero as ClickException/SystemExit, not raw OSError."""
    monkeypatch.setenv("DOCKER_CONFIG", str(tmp_path / ".docker"))
    monkeypatch.setenv("NPM_CONFIG_USERCONFIG", str(tmp_path / ".npmrc"))

    from ....cli.commands.credential_helper.manage import install_cmd

    ro_dir = tmp_path / "readonly"
    ro_dir.mkdir()
    ro_dir.chmod(0o500)

    try:
        result = runner.invoke(install_cmd, [format, "--bin-dir", str(ro_dir)])
    finally:
        ro_dir.chmod(0o700)

    assert result.exit_code != 0
    assert not isinstance(result.exception, OSError), (
        f"Raw OSError escaped: {result.exception}"
    )


# ---------------------------------------------------------------------------
# 16. -F output format
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "cmd_name,cli_args,expected_helper,expect_dry_run_key",
    [
        # install dry-run with -F json
        (
            "install_cmd",
            [
                "docker",
                "--dry-run",
                "--no-discover",
                "--bin-dir",
                "{bin_dir}",
                "-F",
                "json",
            ],
            "docker",
            True,
        ),
        (
            "install_cmd",
            [
                "pnpm",
                "--dry-run",
                "--no-discover",
                "--bin-dir",
                "{bin_dir}",
                "-F",
                "json",
            ],
            "pnpm",
            True,
        ),
        # uninstall dry-run with -F json
        (
            "uninstall_cmd",
            ["docker", "--dry-run", "-F", "json"],
            "docker",
            True,
        ),
        (
            "uninstall_cmd",
            ["pnpm", "--dry-run", "-F", "json"],
            "pnpm",
            True,
        ),
        # list with -F json
        (
            "list_cmd",
            ["-F", "json"],
            "docker",
            False,
        ),
        (
            "list_cmd",
            ["-F", "json"],
            "pnpm",
            False,
        ),
    ],
)
def test_output_format_json(
    runner,
    tmp_path,
    monkeypatch,
    cmd_name,
    cli_args,
    expected_helper,
    expect_dry_run_key,
):
    """-F json produces valid parseable JSON with expected top-level data shape.

    Retained guard: list -F json serialises a launcher path (str), not a Path object.
    """

    def _docker_stub_statuses_fn(_self):
        return [
            {
                "launcher": "/some/bin/docker-credential-cloudsmith",
                "hosts": ["docker.cloudsmith.io"],
            }
        ]

    def _pnpm_stub_status_fn(_self):
        return {
            "launcher": "/some/bin/pnpm-credential-cloudsmith",
            "hosts": ["npm.cloudsmith.io"],
        }

    monkeypatch.setenv("DOCKER_CONFIG", str(tmp_path / ".docker"))
    monkeypatch.setenv("NPM_CONFIG_USERCONFIG", str(tmp_path / ".npmrc"))
    monkeypatch.setattr(DockerInstaller, "statuses", _docker_stub_statuses_fn)
    monkeypatch.setattr(PNPMInstaller, "status", _pnpm_stub_status_fn)

    from ....cli.commands.credential_helper import manage as manage_mod

    cmd = getattr(manage_mod, cmd_name)

    # Replace {bin_dir} placeholder in args
    resolved_args = [a.replace("{bin_dir}", str(tmp_path / "bin")) for a in cli_args]

    result = runner.invoke(cmd, resolved_args, catch_exceptions=False)

    assert result.exit_code == 0, result.output
    # Pure JSON on stdout (no human text leaking before the JSON)
    assert result.output.strip().startswith("{"), (
        f"Output does not start with {{: {result.output[:100]!r}"
    )
    parsed = json.loads(result.output)
    data = parsed["data"]

    if cmd_name == "list_cmd":
        assert isinstance(data, list)
        entry = next(e for e in data if e["helper"] == expected_helper)
        assert "launcher" in entry
        assert entry["launcher"] == f"/some/bin/{expected_helper}-credential-cloudsmith"
        assert "hosts" in entry
    else:
        assert data["helper"] == expected_helper
        assert isinstance(data["actions"], list)
        assert isinstance(data["warnings"], list)
        if expect_dry_run_key:
            assert data["dry_run"] is True


@pytest.mark.parametrize("helper", ["docker", "pnpm"])
def test_output_format_default_shows_human_text(helper, runner, tmp_path, monkeypatch):
    """Default (no -F) install dry-run shows human-readable text, not raw JSON."""
    monkeypatch.setenv("DOCKER_CONFIG", str(tmp_path / ".docker"))
    monkeypatch.setenv("NPM_CONFIG_USERCONFIG", str(tmp_path / ".npmrc"))

    from ....cli.commands.credential_helper.manage import install_cmd

    result = runner.invoke(
        install_cmd,
        [helper, "--dry-run", "--no-discover", "--bin-dir", str(tmp_path / "bin")],
        catch_exceptions=False,
    )

    assert result.exit_code == 0, result.output
    assert "dry run" in result.output.lower() or "would" in result.output.lower()


# ---------------------------------------------------------------------------
# 17. Malformed credHelpers robustness
# ---------------------------------------------------------------------------


def test_docker_install_coerces_malformed_cred_helpers(tmp_path, monkeypatch):
    """install coerces a non-dict credHelpers (list) rather than raising TypeError."""
    docker_dir = tmp_path / ".docker"
    docker_dir.mkdir(parents=True)
    monkeypatch.setenv("DOCKER_CONFIG", str(docker_dir))
    bin_dir = tmp_path / "bin"

    # Seed config with a malformed credHelpers value (list instead of dict)
    (docker_dir / "config.json").write_text(
        json.dumps({"credHelpers": ["not", "a", "dict"]}),
        encoding="utf-8",
    )

    installer = DockerInstaller()
    # Must not raise
    installer.install(bin_dir=str(bin_dir), discover=False)

    cfg = json.loads((docker_dir / "config.json").read_text(encoding="utf-8"))
    assert isinstance(cfg["credHelpers"], dict)
    assert cfg["credHelpers"]["docker.cloudsmith.io"] == "cloudsmith"


@pytest.mark.parametrize(
    "cmd_name,cli_args",
    [
        ("install_cmd", ["docker", "--no-discover"]),
        ("uninstall_cmd", ["docker"]),
    ],
)
def test_docker_unparsable_config_fails_without_write(
    cmd_name, cli_args, runner, tmp_path, monkeypatch
):
    """install/uninstall exit non-zero, name the file, and do not write to it."""
    docker_dir = tmp_path / ".docker"
    docker_dir.mkdir()
    monkeypatch.setenv("DOCKER_CONFIG", str(docker_dir))
    config_path = docker_dir / "config.json"
    original_text = '{"credsStore": "desktop",}'
    config_path.write_text(original_text, encoding="utf-8")

    from ....cli.commands.credential_helper import manage as manage_mod

    result = runner.invoke(
        getattr(manage_mod, cmd_name),
        [*cli_args, "--bin-dir", str(tmp_path / "bin")],
    )

    assert result.exit_code == 1, result.output
    assert str(config_path) in result.output
    assert config_path.read_text(encoding="utf-8") == original_text
    assert not (docker_dir / "config.json.bak").exists()
    assert not list(_bin_entries(tmp_path / "bin"))


def test_pnpm_install_coerces_malformed_cred_helpers(tmp_path: Path, monkeypatch):
    """install coerces a non-dict credHelpers (list) rather than raising TypeError."""
    npm_path = tmp_path / ".npmrc"
    monkeypatch.setenv("NPM_CONFIG_USERCONFIG", str(npm_path))
    bin_dir = tmp_path / "bin"

    # Seed config with a malformed credHelpers value (list instead of dict)
    npm_path.write_text(
        "badtext\n//registry.npmjs.org/:_authToken=abc123\nmorebadtext\n"
    )

    installer = PNPMInstaller()
    # Must not raise
    installer.install(bin_dir=str(bin_dir), discover=False)

    assert (
        npm_path.read_text() == "badtext\n"
        "//registry.npmjs.org/:_authToken=abc123\n"
        "morebadtext\n"
        f"//npm.cloudsmith.io/:tokenHelper={bin_dir}/pnpm-credential-cloudsmith\n"
    )


def test_docker_uninstall_tolerates_malformed_cred_helpers(tmp_path, monkeypatch):
    """uninstall treats a non-dict credHelpers (string) as a no-op rather than raising."""
    docker_dir = tmp_path / ".docker"
    docker_dir.mkdir(parents=True)
    monkeypatch.setenv("DOCKER_CONFIG", str(docker_dir))
    bin_dir = tmp_path / "bin"

    # Seed config with a malformed credHelpers value (string instead of dict)
    (docker_dir / "config.json").write_text(
        json.dumps({"credHelpers": "garbage"}),
        encoding="utf-8",
    )

    installer = DockerInstaller()
    # Must not raise
    installer.uninstall(bin_dir=str(bin_dir))


def test_pnpm_uninstall_tolerates_malformed_cred_helpers(tmp_path: Path, monkeypatch):
    """uninstall treats a non-dict credHelpers (string) as a no-op rather than raising."""
    npm_path = tmp_path / ".npmrc"
    monkeypatch.setenv("NPM_CONFIG_USERCONFIG", str(npm_path))
    bin_dir = tmp_path / "bin"

    # Seed config with a malformed credHelpers value (string instead of dict)
    npm_path.write_text(
        "badtext\n"
        "//registry.npmjs.org/:_authToken=abc123\n"
        "morebadtext\n"
        f"//npm.cloudsmith.io/:tokenHelper={bin_dir}/pnpm-credential-cloudsmith"
    )

    installer = PNPMInstaller()
    # Must not raise
    installer.uninstall(bin_dir=str(bin_dir))

    assert (
        npm_path.read_text()
        == "badtext\n//registry.npmjs.org/:_authToken=abc123\nmorebadtext\n"
    )


@pytest.mark.parametrize(
    "helper,config_name,content",
    [
        ("docker", ".docker/config.json", b'{"credHelpers": ["x"]}'),
        ("docker", ".docker/config.json", b"\xff\xfe"),
        ("pnpm", ".npmrc", b"\xff\xfe"),
        ("pnpm", ".npmrc", None),
        ("terraform", ".terraformrc", b"\xff\xfe"),
    ],
)
def test_list_shows_a_helper_with_a_bad_config_as_not_configured(
    runner, tmp_path: Path, monkeypatch, helper: str, config_name: str, content
):
    """`list` reports no hosts for a bad config file and still lists every helper."""
    from ....cli.commands.credential_helper.manage import _INSTALLERS, list_cmd

    monkeypatch.setattr(Path, "home", staticmethod(lambda: tmp_path))
    monkeypatch.setenv("DOCKER_CONFIG", str(tmp_path / ".docker"))
    monkeypatch.setenv("NPM_CONFIG_USERCONFIG", str(tmp_path / ".npmrc"))
    monkeypatch.setenv("TF_CLI_CONFIG_FILE", str(tmp_path / ".terraformrc"))
    monkeypatch.setenv("CARGO_HOME", str(tmp_path / ".cargo"))
    config_path = tmp_path / config_name
    config_path.parent.mkdir(parents=True, exist_ok=True)
    if content is None:
        config_path.mkdir()
    else:
        config_path.write_bytes(content)

    result = runner.invoke(list_cmd, ["-F", "json"], catch_exceptions=False)

    assert result.exit_code == 0, result.output
    data = json.loads(result.stdout)["data"]
    assert sorted(e["helper"] for e in data) == sorted(_INSTALLERS)
    assert next(e for e in data if e["helper"] == helper)["hosts"] == []


@pytest.mark.parametrize("char", [";", "#"])
def test_pnpm_uninstall_tolerates_comments(char, tmp_path: Path, monkeypatch):
    """uninstall treats a non-dict credHelpers (string) as a no-op rather than raising."""
    npm_path = tmp_path / ".npmrc"
    monkeypatch.setenv("NPM_CONFIG_USERCONFIG", str(npm_path))
    bin_dir = tmp_path / "bin"

    # Seed config with a malformed credHelpers value (string instead of dict)
    npm_path.write_text(
        "//registry.npmjs.org/:_authToken=abc123\n"
        f"//npm.cloudsmith.io/:tokenHelper={bin_dir}/pnpm-credential-cloudsmith{char}wowcommented"
    )

    installer = PNPMInstaller()
    # Must not raise
    installer.uninstall(bin_dir=str(bin_dir))

    assert npm_path.read_text() == "//registry.npmjs.org/:_authToken=abc123\n"


def test_pnpm_uninstall_tolerates_leading_whitespace(tmp_path: Path, monkeypatch):
    npm_path = tmp_path / ".npmrc"
    monkeypatch.setenv("NPM_CONFIG_USERCONFIG", str(npm_path))
    bin_dir = tmp_path / "bin"

    # Seed config with a malformed credHelpers value (string instead of dict)
    npm_path.write_text(
        "//registry.npmjs.org/:_authToken=abc123\n"
        f"   //npm.cloudsmith.io/:tokenHelper={bin_dir}/pnpm-credential-cloudsmith\n"
        "//unrelated.registry/:_authToken=abc123"
    )

    installer = PNPMInstaller()
    # Must not raise
    installer.uninstall(bin_dir=str(bin_dir))

    assert (
        npm_path.read_text()
        == "//registry.npmjs.org/:_authToken=abc123\n//unrelated.registry/:_authToken=abc123\n"
    )


def test_pnpm_uninstall_preserves_leading_whitespace(tmp_path: Path, monkeypatch):
    npm_path = tmp_path / ".npmrc"
    monkeypatch.setenv("NPM_CONFIG_USERCONFIG", str(npm_path))
    bin_dir = tmp_path / "bin"

    # Seed config with a malformed credHelpers value (string instead of dict)
    npm_path.write_text(
        "    //registry.npmjs.org/:_authToken=abc123\n"
        f"//npm.cloudsmith.io/:tokenHelper={bin_dir}/pnpm-credential-cloudsmith\n"
        "//unrelated.registry/:_authToken=abc123"
    )

    installer = PNPMInstaller()
    # Must not raise
    installer.uninstall(bin_dir=str(bin_dir))

    assert (
        npm_path.read_text()
        == "    //registry.npmjs.org/:_authToken=abc123\n//unrelated.registry/:_authToken=abc123\n"
    )


@pytest.mark.parametrize("kind", ["_auth", "_authToken", "_password"])
def test_pnpm_install_warn_on_auth_configured(kind, tmp_path: Path, monkeypatch):
    npm_path = tmp_path / ".npmrc"
    monkeypatch.setenv("NPM_CONFIG_USERCONFIG", str(npm_path))
    bin_dir = tmp_path / "bin"

    npm_path.write_text(f"//npm.cloudsmith.io/:{kind}=token")

    installer = PNPMInstaller()
    with pytest.raises(PartialInstallError) as e:
        installer.install(bin_dir=str(bin_dir), discover=False)
    assert e.value.exit_code == 1
    actions = e.value.actions

    # file only got its final newline
    assert npm_path.read_text() == f"//npm.cloudsmith.io/:{kind}=token\n"

    warning_actions = [a for a in actions if a.startswith("WARNING")]
    assert warning_actions, f"Expected a WARNING action, got: {actions}"


@pytest.mark.parametrize("kind", ["_auth", "_authToken", "_password"])
def test_pnpm_install_warn_on_auth_configured_partial_write(
    kind, tmp_path: Path, monkeypatch
):
    npm_path = tmp_path / ".npmrc"
    monkeypatch.setenv("NPM_CONFIG_USERCONFIG", str(npm_path))
    bin_dir = tmp_path / "bin"

    npm_path.write_text(f"//npm.cloudsmith.io/:{kind}=token")

    installer = PNPMInstaller()
    with pytest.raises(PartialInstallError) as e:
        installer.install(
            bin_dir=str(bin_dir), discover=False, domains=("my.registry.example.com",)
        )

    assert e.value.exit_code == 1
    actions = e.value.actions

    # file was partially written to
    assert (
        npm_path.read_text() == f"//npm.cloudsmith.io/:{kind}=token\n"
        f"//my.registry.example.com/:tokenHelper={bin_dir}/pnpm-credential-cloudsmith\n"
    )

    warning_actions = [a for a in actions if a.startswith("WARNING")]
    assert warning_actions, f"Expected a WARNING action, got: {actions}"


# ---------------------------------------------------------------------------
# 18. frozen-binary launcher target (PyInstaller standalone)
# ---------------------------------------------------------------------------


def test_default_install_launcher_uses_bare_command(tmp_path, monkeypatch):
    """A pip/source install writes a launcher that forwards to the bare
    ``cloudsmith`` command resolved via PATH."""
    docker_dir = tmp_path / ".docker"
    monkeypatch.setenv("DOCKER_CONFIG", str(docker_dir))
    bin_dir = tmp_path / "bin"
    monkeypatch.setenv("PATH", str(bin_dir))

    DockerInstaller().install(bin_dir=str(bin_dir), discover=False)

    body = (bin_dir / "docker-credential-cloudsmith").read_text(encoding="utf-8")
    assert "exec cloudsmith credential-helper docker" in body


def test_frozen_install_launcher_targets_executable(tmp_path, monkeypatch):
    """A frozen install writes a launcher that execs the absolute executable.

    A standalone binary is not guaranteed to be on PATH as ``cloudsmith``, so a
    bare-command launcher would leave Docker unable to find the helper.
    """
    docker_dir = tmp_path / ".docker"
    monkeypatch.setenv("DOCKER_CONFIG", str(docker_dir))
    bin_dir = tmp_path / "bin"
    monkeypatch.setenv("PATH", str(bin_dir))
    exe = tmp_path / "price$USD dir" / "cloudsmith"

    with (
        patch.object(sys, "frozen", True, create=True),
        patch.object(sys, "executable", str(exe)),
    ):
        DockerInstaller().install(bin_dir=str(bin_dir), discover=False)

    body = (bin_dir / "docker-credential-cloudsmith").read_text(encoding="utf-8")
    assert f"exec '{exe}' credential-helper docker \"$@\"" in body


@pytest.mark.parametrize(
    "helper, summary",
    [
        ("cargo", "Cargo credential provider for Cloudsmith registries."),
        ("docker", "Docker credential helper for Cloudsmith registries."),
        ("generic", "Emit a Cloudsmith credential as JSON."),
        ("pnpm", "pnpm credential helper for Cloudsmith registries."),
        ("terraform", "Terraform credentials helper for Cloudsmith registries."),
    ],
)
def test_group_help_shows_helper_summary(runner, helper: str, summary: str) -> None:
    result = runner.invoke(credential_helper, ["--help"])

    assert result.exit_code == 0
    command_rows = [line.split(None, 1) for line in result.stdout.splitlines()]
    assert [helper, summary] in command_rows


@pytest.mark.skipif(os.name == "nt", reason="Unix shell quoting")
@pytest.mark.parametrize("setting", ["CLOUDSMITH_PROFILE", "CLOUDSMITH_WORKSPACE"])
@pytest.mark.parametrize("separator", ["\r", "\r\n"])
def test_docker_preserves_carriage_returns_in_scope(
    tmp_path, monkeypatch, setting, separator
):
    monkeypatch.setenv("DOCKER_CONFIG", str(tmp_path / ".docker"))
    bin_dir = str(tmp_path / "bin")
    installer = DockerInstaller()
    scope = f"team{separator}one"
    for _ in range(2):
        installer.install(
            bin_dir=bin_dir, discover=False, launcher_env={setting: scope}
        )

    def uninstall(value):
        if setting == "CLOUDSMITH_PROFILE":
            installer.uninstall(bin_dir=bin_dir, profile=value)
        else:
            installer.uninstall(bin_dir=bin_dir, workspace=value)

    with pytest.raises(HelperScopeConflict):
        uninstall("team\none")
    uninstall(scope)
    assert not list(_bin_entries(Path(bin_dir)))


@pytest.mark.windows
def test_windows_docker_inherits_bin_acl_and_rolls_back_original(tmp_path, monkeypatch):
    if sys.platform != "win32":
        pytest.skip("Windows permissions")
    import win32security

    def acl(path):
        descriptor = win32security.GetFileSecurity(
            str(path), win32security.DACL_SECURITY_INFORMATION
        )
        entries = descriptor.GetSecurityDescriptorDacl()
        return [entries.GetAce(i) for i in range(entries.GetAceCount())]

    monkeypatch.setenv("DOCKER_CONFIG", str(tmp_path / ".docker"))
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    subprocess.run(
        ["icacls", str(bin_dir), "/grant", "*S-1-1-0:(OI)(CI)(RX)"], check=True
    )
    installer = DockerInstaller()
    installer.install(bin_dir=str(bin_dir), discover=False)
    [launcher] = _bin_entries(bin_dir)
    inherited = acl(launcher)
    everyone = win32security.ConvertStringSidToSid("S-1-1-0")
    assert any(entry[2] == everyone for entry in inherited)
    subprocess.run(["icacls", str(launcher), "/inheritance:d"], check=True)
    original = acl(launcher)
    assert original != inherited
    with (
        patch(
            "cloudsmith_cli.core.cache_utils._atomic_write_text",
            side_effect=OSError("disk full"),
        ),
        pytest.raises(OSError, match="disk full"),
    ):
        installer.install(
            bin_dir=str(bin_dir), discover=False, domains=("new.example.com",)
        )
    assert acl(launcher) == original
    installer.install(bin_dir=str(bin_dir), discover=False)
    assert acl(launcher) == inherited


@pytest.mark.windows
@pytest.mark.parametrize("config_state", ["existing", "new", "unchanged"])
def test_failed_launcher_replacement_preserves_concurrent_docker_edits(
    tmp_path, monkeypatch, config_state
):
    """Docker can update its config after our write without taking our locks."""
    config = tmp_path / "docker" / "config.json"
    monkeypatch.setenv("DOCKER_CONFIG", str(config.parent))
    target = tmp_path / "bin"
    monkeypatch.setenv("PATH", str(target))
    installer = DockerInstaller()
    installer.install(bin_dir=str(target), discover=False)
    [launcher] = _bin_entries(target)
    inode = launcher.stat()
    original = launcher.read_bytes()
    if config_state == "new":
        config.unlink()
    elif config_state == "existing":
        config.write_bytes(b'{"auths":{"other.example":{}}}')
    concurrent = b'{\r\n  "auths": {"concurrent.example": {}}\r\n}\r\n'
    backup = config.with_name("config.json.bak")
    backup.write_bytes(b"old unrelated backup")
    host = installer.DEFAULT_HOST if config_state == "unchanged" else "new.example"
    replace = Path.replace

    def fail_publish(path, destination):
        if destination == launcher:
            assert json.loads(config.read_text())["credHelpers"][host] == "cloudsmith"
            config.write_bytes(concurrent)
            raise PermissionError("publish denied")
        return replace(path, destination)

    monkeypatch.setattr(Path, "replace", fail_publish)
    with pytest.raises(OSError) as exc:
        installer.install(bin_dir=str(target), domains=(host,), discover=False)
    assert config.read_bytes() == concurrent
    if config_state == "unchanged":
        assert "publish denied" in str(exc.value)
    else:
        assert "retry the install" in str(exc.value)
        assert "credHelpers" in str(exc.value)
    if config_state != "existing":
        assert backup.read_bytes() == b"old unrelated backup"
    assert os.path.samestat(launcher.stat(), inode)
    assert launcher.read_bytes() == original
    assert list(_bin_entries(target)) == [launcher]


@pytest.mark.windows
def test_docker_reinstall_keeps_old_launcher_until_config_is_saved(
    tmp_path, monkeypatch
):
    from ....credential_helpers.docker import installer as docker

    config = tmp_path / "docker" / "config.json"
    monkeypatch.setenv("DOCKER_CONFIG", str(config.parent))
    target = tmp_path / "bin"
    monkeypatch.setenv("PATH", str(target))
    installer = DockerInstaller()
    installer.install(bin_dir=str(target), discover=False)
    [launcher] = _bin_entries(target)
    inode = launcher.stat()
    merge = docker.merge_config_file

    def check_launcher(*args, **kwargs):
        assert os.path.samestat(launcher.stat(), inode)
        return merge(*args, **kwargs)

    monkeypatch.setattr(docker, "merge_config_file", check_launcher)
    with patch.object(os, "link", side_effect=OSError("hard links unsupported")):
        installer.install(
            bin_dir=str(target),
            discover=False,
            domains=("new.example",),
            launcher_env={"CLOUDSMITH_API_HOST": "https://new.example"},
        )
    assert "new.example" in launcher.read_text()
    assert "new.example" in json.loads(config.read_text())["credHelpers"]


def test_docker_discovery_transport_error_is_actionable_and_redacted(
    tmp_path, monkeypatch
):
    from ....core.api.exceptions import ApiException

    monkeypatch.setenv("DOCKER_CONFIG", str(tmp_path / ".docker"))
    with patch(
        _INSTALLER_GET_FORMAT_DOMAINS,
        side_effect=ApiException(status=0, detail="https://secret.example.com/key"),
    ):
        actions = DockerInstaller().install(
            bin_dir=str(tmp_path / "bin"),
            org="acme",
            credential=CredentialResult(api_key="dummy", source_name="test"),
        )
    message = " ".join(actions)
    assert "API connection" in message and "certificate" in message
    assert "status 0" not in message and "secret.example" not in message


@pytest.mark.parametrize("failure", ["reservation", "superseded", "publish"])
def test_failed_explicit_refresh_leaves_docker_unchanged(
    tmp_path, monkeypatch, runner, failure
):
    from ....credential_helpers import domains

    monkeypatch.setattr(domains, "get_default_config_path", lambda: str(tmp_path))
    monkeypatch.setenv("DOCKER_CONFIG", str(tmp_path / ".docker"))
    monkeypatch.setenv("CLOUDSMITH_API_KEY", "dummy")
    monkeypatch.setenv("CLOUDSMITH_API_HOST", "https://api.cloudsmith.io")
    docker = domains.get_cache_path(
        "acme", "https://api.cloudsmith.io", require_verified=True
    )
    domains.write_cache(
        docker,
        "acme",
        [
            {
                "domain_name": "stale.example",
                "domain_scope": "WORKSPACE",
                "domain_type": "NATIVE_DOCKER",
            }
        ],
    )
    config = tmp_path / ".docker" / "config.json"
    config.parent.mkdir()
    original = b'{"credHelpers":{"unrelated.example":"other"}}'
    config.write_bytes(original)
    if failure == "reservation":
        monkeypatch.setattr(domains, "_begin_lookup", lambda path: None)
    elif failure == "superseded":
        monkeypatch.setattr(domains, "_still_current", lambda *args: False)
    else:
        monkeypatch.setattr(
            domains, "_replace_or_invalidate", lambda *args, **kwargs: False
        )
    monkeypatch.setattr(
        "cloudsmith_cli.core.api.workspaces.list_domains", lambda *args, **kwargs: []
    )
    result = runner.invoke(
        credential_helper,
        [
            "install",
            "docker",
            "-w",
            "acme",
            "--refresh",
            "--bin-dir",
            str(tmp_path / "bin"),
        ],
    )
    assert result.exit_code == 1, result.output
    assert "retry" in result.stderr.lower()
    assert config.read_bytes() == original
    assert not list(_bin_entries(tmp_path / "bin"))


@pytest.mark.skipif(os.name == "nt", reason="POSIX directory locking")
def test_docker_directory_lock_on_nfs(tmp_path, monkeypatch):
    """Simulate Linux NFS denying a write lock on a directory descriptor."""
    import errno
    import filelock
    from ....credential_helpers.docker.installer import _directory_lock

    def reject_directory(fd, *, blocking):
        assert stat.S_ISDIR(os.fstat(fd).st_mode)
        raise OSError(errno.EBADF, "read-only directory descriptor")

    monkeypatch.setattr(filelock, "lock_descriptor", reject_directory)
    config, target = tmp_path / "docker", tmp_path / "bin"
    monkeypatch.setenv("DOCKER_CONFIG", str(config))
    monkeypatch.setenv("PATH", str(target))
    target.mkdir()
    target.chmod(0o775)
    installer = DockerInstaller()
    installer.install(bin_dir=str(target), discover=False)
    for directory, mode in [(config, 0o600), (target, 0o660)]:
        path = directory / ".cloudsmith-docker.lock"
        assert stat.S_IMODE(path.stat().st_mode) == mode
        with filelock.FileLock(path, preserve_lock_file=True):
            with pytest.raises(TimeoutError), _directory_lock(directory, timeout=0):
                pytest.fail("contended lock was bypassed")
    installer.uninstall(bin_dir=str(target))
    assert not list(_bin_entries(target))


@pytest.mark.skipif(os.name == "nt", reason="POSIX directory locking")
def test_docker_busy_directory_does_not_fall_back_to_a_file(tmp_path):
    from ....credential_helpers.docker.installer import _directory_lock

    with _directory_lock(tmp_path, timeout=0):
        with pytest.raises(TimeoutError), _directory_lock(tmp_path, timeout=0):
            pytest.fail("contended directory was bypassed")
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize(
    "failure",
    ["tls", "transport", "api", "unexpected", "workspace", "credential", "no-discover"],
)
def test_failed_docker_discovery_aborts_explicit_reinstall(
    tmp_path, monkeypatch, failure
):
    from ....core.api.exceptions import ApiException
    from ....credential_helpers.domains import DomainRefreshError

    config = tmp_path / "docker" / "config.json"
    target = tmp_path / "bin"
    monkeypatch.setenv("DOCKER_CONFIG", str(config.parent))
    monkeypatch.setenv("PATH", str(target))
    installer = DockerInstaller()
    installer.install(bin_dir=str(target), discover=False)
    [launcher] = _bin_entries(target)
    original = launcher.read_bytes(), config.read_bytes()

    def fail_lookup(*args, **kwargs):
        if failure == "unexpected":
            raise ValueError("private.example")
        assert failure in ("api", "transport")
        raise ApiException(
            status=403 if failure == "api" else 0, detail="private.example"
        )

    monkeypatch.setattr("cloudsmith_cli.core.api.workspaces.list_domains", fail_lookup)
    monkeypatch.setattr(
        "cloudsmith_cli.credential_helpers.domains.get_default_config_path",
        lambda: str(tmp_path),
    )
    with pytest.raises(DomainRefreshError) as error:
        installer.install(
            bin_dir=str(target),
            discover=failure != "no-discover",
            refresh=True,
            org=None if failure == "workspace" else "acme",
            credential=None
            if failure == "credential"
            else CredentialResult(api_key="dummy", source_name="test"),
            api_host="https://api.example",
            tls={"ssl_verify": failure != "tls", "ssl_verify_strict": True},
            launcher_env={"CLOUDSMITH_API_HOST": "https://api.example"},
            domains=("new.example",),
        )
    assert "private.example" not in str(error.value)
    assert (launcher.read_bytes(), config.read_bytes()) == original
    assert not config.with_name("config.json.bak").exists()


@pytest.mark.parametrize(
    "missing", ["workspace", "credential", "verification", "discovery", None]
)
def test_docker_refresh_preview_validates_without_discovery(
    tmp_path, monkeypatch, missing
):
    from ....credential_helpers.domains import DomainRefreshError

    monkeypatch.setenv("DOCKER_CONFIG", str(tmp_path / "docker"))
    monkeypatch.setenv("PATH", str(tmp_path / "bin"))
    monkeypatch.setattr(
        _INSTALLER_GET_FORMAT_DOMAINS,
        lambda *args, **kwargs: pytest.fail("live discovery"),
    )

    def preview():
        return DockerInstaller().install(
            bin_dir=str(tmp_path / "bin"),
            dry_run=True,
            refresh=True,
            discover=missing != "discovery",
            org=None if missing == "workspace" else "acme",
            credential=None
            if missing == "credential"
            else CredentialResult(api_key="dummy", source_name="test"),
            tls={"ssl_verify": missing != "verification", "ssl_verify_strict": True},
        )

    if missing:
        with pytest.raises(DomainRefreshError):
            preview()
    else:
        assert any("dry run" in action for action in preview())
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("failure", ["order", "cache"])
def test_uncommitted_discovery_cannot_supply_docker_credentials_or_mappings(
    tmp_path, monkeypatch, failure
):
    from ....credential_helpers import domains
    from ....credential_helpers.backends import BackendKind

    config = tmp_path / "docker" / "config.json"
    monkeypatch.setenv("DOCKER_CONFIG", str(config.parent))
    monkeypatch.setattr(domains, "get_default_config_path", lambda: str(tmp_path))
    host = "https://api.example"
    entry = {
        "domain_name": "uncommitted.example",
        "domain_scope": "WORKSPACE",
        "domain_type": "NATIVE_DOCKER",
    }
    monkeypatch.setattr(
        "cloudsmith_cli.core.api.workspaces.list_domains",
        lambda *args, **kwargs: [entry],
    )
    write = domains.atomic_write_json

    def fail_commit(path, data, **kwargs):
        if failure == "order" and path.suffix == ".request" and data[2]:
            raise OSError("order write failed")
        if failure == "cache" and path.suffix == ".json":
            raise OSError("cache write failed")
        write(path, data, **kwargs)

    monkeypatch.setattr(domains, "atomic_write_json", fail_commit)
    assert domains.get_format_domains("acme", BackendKind.DOCKER, api_host=host) == []
    installer = DockerInstaller()
    actions = installer.install(
        bin_dir=str(tmp_path / "bin"),
        org="acme",
        api_host=host,
        credential=CredentialResult(api_key="dummy", source_name="test"),
    )
    assert any("WARNING" in action and "Could not save" in action for action in actions)
    assert json.loads(config.read_text())["credHelpers"] == {
        installer.DEFAULT_HOST: "cloudsmith"
    }


@pytest.mark.windows
def test_off_path_scoped_default_retains_mappings_until_last_uninstall(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(Path, "home", staticmethod(lambda: tmp_path))
    config = tmp_path / ".docker" / "config.json"
    monkeypatch.setenv("DOCKER_CONFIG", str(config.parent))
    old, default = tmp_path / "old", resolve_bin_dir()
    monkeypatch.setenv("PATH", str(tmp_path))
    installer = DockerInstaller()
    settings = {"CLOUDSMITH_PROFILE": "acme"}
    installer.install(bin_dir=str(default), discover=False, launcher_env=settings)
    [launcher] = _bin_entries(default)
    old.mkdir()
    (old / launcher.name).write_bytes(launcher.read_bytes())
    original = config.read_bytes()
    with pytest.raises(HelperScopeConflict):
        installer.uninstall(bin_dir=str(old), workspace="acme")
    for dry_run in (True, False):
        actions = installer.uninstall(bin_dir=str(old), profile="acme", dry_run=dry_run)
        assert any(str(launcher) in a and "credHelpers" in a for a in actions)
        assert (old / launcher.name).exists() is dry_run
        assert launcher.exists()
        assert config.read_bytes() == original
    installer.uninstall(profile="acme")
    assert not launcher.exists()
    assert not json.loads(config.read_text()).get("credHelpers")


@pytest.mark.skipif(os.name == "nt", reason="POSIX symlink")
def test_off_path_default_link_still_needs_its_target(tmp_path, monkeypatch):
    monkeypatch.setattr(Path, "home", staticmethod(lambda: tmp_path))
    config = tmp_path / ".docker" / "config.json"
    monkeypatch.setenv("DOCKER_CONFIG", str(config.parent))
    monkeypatch.setenv("PATH", str(tmp_path))
    old, default = tmp_path / "old", resolve_bin_dir()
    installer = DockerInstaller()
    installer.install(bin_dir=str(old), discover=False)
    [launcher] = _bin_entries(old)
    default.mkdir(parents=True)
    (default / launcher.name).symlink_to(launcher)
    original = config.read_bytes()
    with pytest.raises(HelperScopeConflict, match="links to"):
        installer.uninstall(bin_dir=str(old))
    assert launcher.exists()
    assert config.read_bytes() == original
