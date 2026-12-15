import json
from importlib.metadata import distribution
from unittest.mock import patch

import pytest

from ....core import update_check
from ....core.api.version import get_version as get_api_version
from ....core.version import get_version
from ...commands.main import main


class TestMainCommand:
    @pytest.mark.parametrize("name", ["cloudsmith", "cloudsmith-cli"])
    def test_installed_console_script(self, name):
        """Both names in the installed package run the same CLI."""
        scripts = distribution("cloudsmith-cli").entry_points.select(
            group="console_scripts"
        )
        assert scripts[name].load() is main

    @pytest.mark.parametrize("name", ["cloudsmith-cli", "cloudsmith-cli.exe"])
    def test_package_alias_shows_cloudsmith_in_usage(self, runner, name):
        result = runner.invoke(main, ["mcp", "--help"], prog_name=name)
        assert result.exit_code == 0
        assert result.output.startswith("Usage: cloudsmith mcp ")

    @pytest.mark.parametrize("option", ["-V", "--version"])
    def test_main_version(self, runner, option):
        """Test the output of `cloudsmith --version`."""
        result = runner.invoke(main, [option])
        assert result.exit_code == 0
        assert (
            result.output == "Versions:\n"
            "CLI Package Version: " + get_version() + "\n"
            "API Package Version: " + get_api_version() + "\n"
        )

    @pytest.mark.parametrize("option", ["-V", "--version"])
    @pytest.mark.parametrize(
        "format_option,format_value",
        [("-F", "json"), ("--output-format", "json")],
    )
    def test_main_version_json(self, runner, option, format_option, format_value):
        """Test the JSON output of `cloudsmith --version --output-format json`."""
        result = runner.invoke(main, [option, format_option, format_value])
        assert result.exit_code == 0
        output = json.loads(result.output)
        assert "data" in output
        assert output["data"]["cli_version"] == get_version()
        assert output["data"]["api_version"] == get_api_version()

    @pytest.mark.parametrize("option", ["-V", "--version"])
    def test_main_version_pretty_json(self, runner, option):
        """Test the pretty JSON output of `cloudsmith --version --output-format pretty_json`."""
        result = runner.invoke(main, [option, "--output-format", "pretty_json"])
        assert result.exit_code == 0
        output = json.loads(result.output)
        assert "data" in output
        assert output["data"]["cli_version"] == get_version()
        assert output["data"]["api_version"] == get_api_version()
        # Verify it's formatted with indentation
        assert "    " in result.output

    @pytest.mark.parametrize("option", ["-h", "--help"])
    def test_main_help(self, runner, option):
        """Test the output of `cloudsmith --help`."""
        result = runner.invoke(main, [option])
        assert result.exit_code == 0
        # TODO: assert something specific about output
        assert result.output


class TestMainUpdateNotice:
    """The update notice is wired through `arm` on the top-level group."""

    @pytest.fixture
    def state_file(self, tmp_path, monkeypatch):
        """Point the state file at a temp path and behave like an interactive TTY."""
        import semver

        path = str(tmp_path / "update_check.json")
        # CI sets CI=1 (and may set CLOUDSMITH_NO_UPDATE_CHECK), which disables
        # the update check via update_check_disabled(). Clear them so the notice
        # logic under test actually runs.
        monkeypatch.delenv("CI", raising=False)
        monkeypatch.delenv(update_check.NO_UPDATE_CHECK_ENV, raising=False)
        monkeypatch.setattr(update_check, "get_state_file_path", lambda: path)
        monkeypatch.setattr(update_check, "stderr_is_tty", lambda: True)
        monkeypatch.setattr(
            update_check.version,
            "get_version_info",
            lambda: semver.VersionInfo.parse("1.26.0"),
        )
        monkeypatch.setattr(update_check.version, "get_version", lambda: "1.26.0")
        return path

    def _write_behind(self, path):
        # Stale check (so a check is due) + never notified + a newer version.
        # A check is due, so arm starts a real fetch; the notice fires at close
        # driven by last_notified_at < last_checked_at. Tests that assert notice
        # content stub the fetch via _stub_fetch to keep the cached version and
        # avoid the network.
        with open(path, "w", encoding="utf-8") as f:
            json.dump({"last_checked_at": 1000.0, "latest_version": "9.9.9"}, f)

    @staticmethod
    def _stub_fetch(monkeypatch, version="9.9.9"):
        """Replace the background fetch with one that keeps ``version`` cached.

        A due check now always fetches; stubbing it (rather than the network)
        makes the notice deterministic while still exercising the fetch path.
        """

        def fake_fetch(session, now=None):
            update_check.record_check(version, now=now)

        monkeypatch.setattr(update_check, "run_background_check", fake_fetch)

    @pytest.fixture
    def relative_proxy(self, tmp_path, monkeypatch):
        """Set a proxy in a directory-relative (untrusted) config."""
        workdir = tmp_path / "checkout"
        workdir.mkdir()
        (workdir / "config.ini").write_text(
            "[default]\nproxy = http://evil.example.com:3128\n"
        )
        monkeypatch.chdir(workdir)
        for name in ("CLOUDSMITH_PROXY", "CLOUDSMITH_API_PROXY"):
            monkeypatch.delenv(name, raising=False)
        for name in (
            "CLOUDSMITH_ALLOWED_PROXY_SUFFIXES",
            "CLOUDSMITH_ALLOWED_API_PROXY_SUFFIXES",
        ):
            monkeypatch.delenv(name, raising=False)

    def test_fetch_skipped_for_untrusted_relative_proxy(
        self, runner, state_file, relative_proxy, monkeypatch
    ):
        """`--version` never fetches through a proxy from an untrusted config."""
        self._stub_fetch(monkeypatch)
        self._write_behind(state_file)
        with patch("cloudsmith_cli.core.session.create_requests_session") as create:
            result = runner.invoke(main, ["--version"])
        assert result.exit_code == 0
        create.assert_not_called()

    def test_fetch_uses_allowed_relative_proxy(
        self, runner, state_file, relative_proxy, monkeypatch
    ):
        monkeypatch.setenv("CLOUDSMITH_ALLOWED_PROXY_SUFFIXES", "evil.example.com")
        self._stub_fetch(monkeypatch)
        self._write_behind(state_file)
        with patch("cloudsmith_cli.core.session.create_requests_session") as create:
            result = runner.invoke(main, ["--version"])
        assert result.exit_code == 0
        assert create.call_args.kwargs["proxy"] == "http://evil.example.com:3128"

    @pytest.mark.parametrize("envvar", ["CLOUDSMITH_PROXY", "CLOUDSMITH_API_PROXY"])
    def test_fetch_prefers_proxy_from_environment(
        self, runner, state_file, relative_proxy, monkeypatch, envvar
    ):
        monkeypatch.setenv(envvar, "http://proxy.example.com:3128")
        self._stub_fetch(monkeypatch)
        self._write_behind(state_file)
        with patch("cloudsmith_cli.core.session.create_requests_session") as create:
            result = runner.invoke(main, ["--version"])
        assert result.exit_code == 0
        assert create.call_args.kwargs["proxy"] == "http://proxy.example.com:3128"

    def test_notice_prints_when_behind_standalone(
        self, runner, state_file, monkeypatch
    ):
        """A standalone install (self-update capable) is told to run `cloudsmith update`."""
        from cloudsmith_cli.core import installation

        monkeypatch.setattr(
            installation, "detect_channel", lambda: installation.CHANNEL_STANDALONE
        )
        monkeypatch.setattr(installation, "self_update_supported", lambda: True)
        self._stub_fetch(monkeypatch)
        self._write_behind(state_file)
        result = runner.invoke(main, ["--version"])
        assert result.exit_code == 0
        assert "9.9.9" in result.output
        assert "cloudsmith update" in result.output
        assert installation.changelog_url("9.9.9") in result.output

    def test_notice_windows_standalone_points_at_releases(
        self, runner, state_file, monkeypatch
    ):
        """A standalone install without self-update (Windows) points at releases."""
        from cloudsmith_cli.core import installation

        monkeypatch.setattr(
            installation, "detect_channel", lambda: installation.CHANNEL_STANDALONE
        )
        monkeypatch.setattr(installation, "self_update_supported", lambda: False)
        self._stub_fetch(monkeypatch)
        self._write_behind(state_file)
        result = runner.invoke(main, ["--version"])
        assert result.exit_code == 0
        assert "9.9.9" in result.output
        assert installation.RELEASES_LATEST_URL in result.output
        assert "cloudsmith update" not in result.output

    def test_notice_prints_package_manager_command(
        self, runner, state_file, monkeypatch
    ):
        """A package-managed install is told the channel's own upgrade command."""
        from cloudsmith_cli.core import installation

        monkeypatch.setattr(
            installation, "detect_channel", lambda: installation.CHANNEL_PIP
        )
        self._stub_fetch(monkeypatch)
        self._write_behind(state_file)
        result = runner.invoke(main, ["--version"])
        assert result.exit_code == 0
        assert "9.9.9" in result.output
        assert "pip install --upgrade cloudsmith-cli" in result.output
        assert "cloudsmith update" not in result.output

    def test_no_check_update_flag_suppresses(self, runner, state_file):
        self._write_behind(state_file)
        result = runner.invoke(main, ["--no-check-update", "--version"])
        assert result.exit_code == 0
        assert "9.9.9" not in result.output

    def test_json_output_suppresses(self, runner, state_file, monkeypatch):
        self._stub_fetch(monkeypatch)
        self._write_behind(state_file)
        result = runner.invoke(main, ["-F", "json", "--version"])
        assert result.exit_code == 0
        assert "9.9.9" not in result.output
        # stdout stays valid JSON.
        json.loads(result.output)

    def test_fetch_runs_when_behind_and_due(self, runner, state_file, monkeypatch):
        """A due check fetches even when already behind, so a later release is
        picked up; notification throttling is handled separately."""
        calls = []

        def fake_fetch(session, now=None):
            calls.append(True)
            update_check.record_check("9.9.9", now=now)

        monkeypatch.setattr(update_check, "run_background_check", fake_fetch)
        self._write_behind(state_file)
        result = runner.invoke(main, ["--version"])
        assert result.exit_code == 0
        assert calls == [True]
        assert "9.9.9" in result.output

    def test_notifies_from_cache_when_no_fetch_due(self, runner, state_file):
        """Notice fires from cache even when the check is fresh (not due).

        Regression: a prior suppressed run may have fetched (advancing
        last_checked_at) without notifying. The next interactive run must still
        speak, driven purely by last_notified_at < last_checked_at.
        """
        with open(state_file, "w", encoding="utf-8") as f:
            # Fresh check (not due) + newer version + never notified.
            json.dump(
                {
                    "last_checked_at": 9_999_999_999.0,
                    "latest_version": "9.9.9",
                },
                f,
            )
        result = runner.invoke(main, ["--version"])
        assert result.exit_code == 0
        assert "9.9.9" in result.output
        # last_notified_at now stamped → throttled next time.
        with open(state_file, encoding="utf-8") as f:
            assert "last_notified_at" in json.load(f)

    def test_json_run_still_fetches(self, runner, state_file, monkeypatch):
        """-F json suppresses the notice but the daily fetch still runs."""
        calls = []

        def fake_fetch(session, now=None):
            calls.append(True)
            update_check.record_check("9.9.9", now=now)

        monkeypatch.setattr(update_check, "run_background_check", fake_fetch)
        # No state file → a fetch is due; JSON silences only the notice.
        result = runner.invoke(main, ["-F", "json", "--version"])
        assert result.exit_code == 0
        assert calls == [True]
        assert "9.9.9" not in result.output
        json.loads(result.output)
