# Copyright 2026 Cloudsmith Ltd
"""Tests for cloudsmith_cli.core.installation.

Channel and build-target detection are pure functions of the runtime
environment (executable path, distribution metadata, platform). Every test
stubs those inputs so nothing depends on how the test host installed the CLI.
"""

from __future__ import annotations

import pytest
import semver

from cloudsmith_cli.core import installation


class TestDetectFrozenChannel:
    @pytest.mark.parametrize(
        "path, expected",
        [
            ("/home/u/.local/aquaproj-aqua/bin/cloudsmith", installation.CHANNEL_AQUA),
            (
                "/opt/homebrew/Cellar/cloudsmith-cli/1.0/bin/cloudsmith",
                installation.CHANNEL_HOMEBREW,
            ),
            (
                "/home/linuxbrew/.linuxbrew/bin/cloudsmith",
                installation.CHANNEL_HOMEBREW,
            ),
            ("/usr/local/bin/cloudsmith", installation.CHANNEL_STANDALONE),
        ],
    )
    def test_paths(self, monkeypatch, path, expected):
        monkeypatch.setattr(installation.os.path, "realpath", lambda p: p)
        assert (
            installation.detect_channel(frozen=True, executable_path=path) == expected
        )

    def test_docker(self, monkeypatch):
        monkeypatch.setattr(installation.os.path, "realpath", lambda p: p)
        monkeypatch.setattr(installation, "running_in_container", lambda: True)
        assert (
            installation.detect_channel(
                frozen=True, executable_path="/opt/cloudsmith/bin/cloudsmith"
            )
            == installation.CHANNEL_DOCKER
        )

    def test_opt_cloudsmith_without_container_is_standalone(self, monkeypatch):
        monkeypatch.setattr(installation.os.path, "realpath", lambda p: p)
        monkeypatch.setattr(installation, "running_in_container", lambda: False)
        assert (
            installation.detect_channel(
                frozen=True, executable_path="/opt/cloudsmith/bin/cloudsmith"
            )
            == installation.CHANNEL_STANDALONE
        )


class TestDetectPackageChannel:
    def _patch(
        self,
        monkeypatch,
        location,
        installer=None,
        conda_record=False,
        package_dir=None,
    ):
        if package_dir is None and location is not None:
            package_dir = f"{location}/cloudsmith_cli"
        monkeypatch.setattr(installation, "_distribution_location", lambda: location)
        monkeypatch.setattr(installation, "_distribution_installer", lambda: installer)
        monkeypatch.setattr(installation, "_imported_package_dir", lambda: package_dir)
        monkeypatch.setattr(
            installation, "_conda_package_record_exists", lambda location: conda_record
        )

    def test_pipx(self, monkeypatch):
        self._patch(monkeypatch, "/home/u/.local/pipx/venvs/cloudsmith-cli")
        assert installation.detect_channel(frozen=False) == installation.CHANNEL_PIPX

    def test_uv_tool(self, monkeypatch):
        self._patch(monkeypatch, "/home/u/.local/share/uv/tools/cloudsmith-cli")
        assert installation.detect_channel(frozen=False) == installation.CHANNEL_UV_TOOL

    def test_uv_pip(self, monkeypatch):
        self._patch(monkeypatch, "/venv/lib/python3.12/site-packages", installer="uv")
        assert installation.detect_channel(frozen=False) == installation.CHANNEL_UV_PIP

    def test_pip(self, monkeypatch):
        self._patch(monkeypatch, "/venv/lib/python3.12/site-packages", installer="pip")
        assert installation.detect_channel(frozen=False) == installation.CHANNEL_PIP

    def test_conda_installer(self, monkeypatch):
        self._patch(
            monkeypatch, "/opt/conda/lib/python3.12/site-packages", installer="conda"
        )
        assert installation.detect_channel(frozen=False) == installation.CHANNEL_CONDA

    def test_conda_package_record_without_installer(self, monkeypatch):
        self._patch(
            monkeypatch, "/opt/conda/lib/python3.12/site-packages", conda_record=True
        )
        assert installation.detect_channel(frozen=False) == installation.CHANNEL_CONDA

    def test_pip_over_conda_package_is_pip(self, monkeypatch):
        self._patch(
            monkeypatch,
            "/opt/conda/lib/python3.12/site-packages",
            installer="pip",
            conda_record=True,
        )
        assert installation.detect_channel(frozen=False) == installation.CHANNEL_PIP

    @pytest.mark.parametrize(
        "installer, conda_record", [("conda", False), (None, True)]
    )
    def test_source_checkout_shadowing_conda_package_is_unknown(
        self, monkeypatch, installer, conda_record
    ):
        # A source checkout on PYTHONPATH has no .dist-info, so the conda
        # package's metadata is still found while the checkout's code runs.
        self._patch(
            monkeypatch,
            "/opt/conda/lib/python3.12/site-packages",
            installer=installer,
            conda_record=conda_record,
            package_dir="/home/u/src/cloudsmith-cli/cloudsmith_cli",
        )
        assert installation.detect_channel(frozen=False) == installation.CHANNEL_UNKNOWN

    def test_unknown_installer(self, monkeypatch):
        self._patch(monkeypatch, "/some/site-packages", installer=None)
        assert installation.detect_channel(frozen=False) == installation.CHANNEL_UNKNOWN

    def test_no_distribution(self, monkeypatch):
        self._patch(monkeypatch, None)
        assert installation.detect_channel(frozen=False) == installation.CHANNEL_UNKNOWN


class TestCondaPackageRecord:
    def _prefix(self, tmp_path, record=None, name="env"):
        prefix = tmp_path / name
        site_packages = prefix / "lib" / "python3.12" / "site-packages"
        site_packages.mkdir(parents=True)
        if record:
            conda_meta = prefix / "conda-meta"
            conda_meta.mkdir()
            (conda_meta / record).write_text("{}")
        return str(prefix), str(site_packages)

    def test_record_present(self, tmp_path):
        prefix, location = self._prefix(tmp_path, "cloudsmith-cli-1.30.0-py_0.json")
        assert installation._conda_package_record_exists(location, prefix) is True

    def test_prefix_with_glob_characters(self, tmp_path):
        prefix, location = self._prefix(
            tmp_path, "cloudsmith-cli-1.30.0-py_0.json", name="env[ci]*?"
        )
        assert installation._conda_package_record_exists(location, prefix) is True

    def test_other_package_with_shared_prefix_ignored(self, tmp_path):
        prefix, location = self._prefix(
            tmp_path, "cloudsmith-cli-plugins-1.0.0-py_0.json"
        )
        assert installation._conda_package_record_exists(location, prefix) is False

    def test_not_a_conda_prefix(self, tmp_path):
        prefix, location = self._prefix(tmp_path)
        assert installation._conda_package_record_exists(location, prefix) is False

    def test_distribution_outside_prefix_ignored(self, tmp_path):
        prefix, _ = self._prefix(tmp_path, "cloudsmith-cli-1.30.0-py_0.json")
        user_site = tmp_path / "home" / ".local" / "lib" / "site-packages"
        user_site.mkdir(parents=True)
        assert (
            installation._conda_package_record_exists(str(user_site), prefix) is False
        )


class TestRunsFrom:
    def test_imported_package_is_this_checkout(self):
        package_dir = installation._imported_package_dir()
        assert installation.os.path.basename(package_dir) == "cloudsmith_cli"
        assert installation._runs_from(installation.os.path.dirname(package_dir))

    def test_other_location(self, tmp_path):
        assert installation._runs_from(str(tmp_path)) is False


class TestDetectTarget:
    def _patch_platform(self, monkeypatch, system, machine, libc="glibc"):
        monkeypatch.setattr(installation.platform, "system", lambda: system)
        monkeypatch.setattr(installation.platform, "machine", lambda: machine)
        monkeypatch.setattr(installation.platform, "libc_ver", lambda: (libc, "2.35"))

    @pytest.mark.parametrize(
        "system, machine, libc, expected",
        [
            ("Darwin", "arm64", "glibc", "macos-arm64"),
            ("Darwin", "x86_64", "glibc", "macos-x86_64"),
            ("Windows", "AMD64", "glibc", "windows-x86_64"),
            ("Linux", "x86_64", "glibc", "linux-x86_64-gnu"),
            ("Linux", "x86_64", "musl", "linux-x86_64-musl"),
            ("Linux", "aarch64", "glibc", "linux-aarch64-gnu"),
        ],
    )
    def test_supported(self, monkeypatch, system, machine, libc, expected):
        self._patch_platform(monkeypatch, system, machine, libc)
        assert installation.detect_target() == expected

    @pytest.mark.parametrize(
        "system, machine",
        [("Darwin", "ppc"), ("Windows", "arm64"), ("Linux", "ppc64le"), ("Plan9", "x")],
    )
    def test_unsupported(self, monkeypatch, system, machine):
        self._patch_platform(monkeypatch, system, machine)
        assert installation.detect_target() is None


class TestUpgradeInstruction:
    def test_standalone_returns_none(self):
        assert installation.upgrade_instruction(installation.CHANNEL_STANDALONE) is None

    @pytest.mark.parametrize(
        "channel, instruction",
        [
            (
                installation.CHANNEL_CONDA,
                'conda install -c conda-forge "cloudsmith-cli>=2,<3"',
            ),
            (installation.CHANNEL_PIP, 'pip install --upgrade "cloudsmith-cli<3"'),
            (
                installation.CHANNEL_PIPX,
                'pipx install --force --pip-args=--upgrade "cloudsmith-cli<3"',
            ),
            (installation.CHANNEL_UV_TOOL, 'uv tool upgrade "cloudsmith-cli<3"'),
            (
                installation.CHANNEL_UV_PIP,
                'uv pip install --upgrade "cloudsmith-cli<3"',
            ),
            (
                installation.CHANNEL_HOMEBREW,
                "brew update && brew upgrade cloudsmith-cli",
            ),
            (installation.CHANNEL_DOCKER, "docker pull cloudsmith/cloudsmith-cli:2"),
            (
                installation.CHANNEL_AQUA,
                (
                    "update the cloudsmith-io/cloudsmith-cli version in your aqua "
                    "configuration, then run `aqua install`"
                ),
            ),
            (installation.CHANNEL_UNKNOWN, 'pip install --upgrade "cloudsmith-cli<3"'),
        ],
    )
    def test_instruction_stays_in_running_major(
        self, monkeypatch, channel, instruction
    ):
        monkeypatch.setattr(
            installation,
            "get_version_info",
            lambda: semver.VersionInfo.parse("2.4.1"),
        )
        monkeypatch.setattr(installation, "_is_installed", lambda name: False)
        assert installation.upgrade_instruction(channel) == instruction

    def test_pipx_keeps_installed_extras(self, monkeypatch):
        monkeypatch.setattr(
            installation,
            "get_version_info",
            lambda: semver.VersionInfo.parse("2.4.1"),
        )
        monkeypatch.setattr(
            installation.metadata,
            "requires",
            lambda name: [
                "click>=8.2",
                'boto3[crt]>=1.26.0; extra == "aws"',
                'google-auth>=2.40.0; extra == "gcp"',
                'boto3[crt]>=1.26.0; extra == "all"',
                'google-auth>=2.40.0; extra == "all"',
            ],
        )
        monkeypatch.setattr(installation, "_is_installed", {"boto3"}.__contains__)
        assert installation.upgrade_instruction(installation.CHANNEL_PIPX) == (
            'pipx install --force --pip-args=--upgrade "cloudsmith-cli[aws]<3"'
        )


def test_docker_guidance_names_the_major_tag(monkeypatch):
    monkeypatch.setattr(
        installation, "get_version_info", lambda: semver.VersionInfo.parse("2.4.1")
    )
    assert installation.upgrade_guidance(installation.CHANNEL_DOCKER)[0] == (
        "To update, pull the `2` tag and run the image with that tag:"
    )


class TestChangelogUrl:
    @pytest.mark.parametrize("version", ["2.0.0", "v2.0.0"])
    def test_points_at_changelog_entry(self, version):
        assert (
            installation.changelog_url(version)
            == "https://cloudsmith.com/changelog/cli-v2-0-0"
        )

    def test_multi_digit_parts(self):
        assert (
            installation.changelog_url("1.12.3")
            == "https://cloudsmith.com/changelog/cli-v1-12-3"
        )

    @pytest.mark.parametrize("version", [None, ""])
    def test_without_version_falls_back_to_releases(self, version):
        assert installation.changelog_url(version) == installation.RELEASES_LATEST_URL


class TestSelfUpdateSupported:
    def test_posix_supported(self, monkeypatch):
        monkeypatch.setattr(installation.os, "name", "posix")
        assert installation.self_update_supported() is True

    def test_windows_not_supported(self, monkeypatch):
        monkeypatch.setattr(installation.os, "name", "nt")
        assert installation.self_update_supported() is False
