import json
from contextlib import ExitStack
from unittest.mock import patch

import pytest
from click.testing import CliRunner

from ....cli.commands.update import update
from ....core import installation

_MOD = "cloudsmith_cli.cli.commands.update"

CURRENT = "1.26.0"
NEWER = "1.27.0"
NEW_MAJOR = "2.0.0"


def _manifest(version, **extra):
    manifest = {
        "version": version,
        "url": f"https://dl.example.com/cloudsmith-{version}.tar.gz",
        "sha256": "0" * 64,
    }
    manifest.update(extra)
    return manifest


def invoke_update(
    runner,
    *,
    channel,
    latest,
    target="linux-x86_64-gnu",
    args=None,
    manifest=None,
    self_update_supported=True,
    new_major=None,
    global_checked=True,
):
    """Invoke the update command with all external effects mocked."""
    manifest = manifest or _manifest(latest)
    with ExitStack() as stack:
        stack.enter_context(patch(f"{_MOD}.get_version", return_value=CURRENT))
        stack.enter_context(
            patch("cloudsmith_cli.core.version.get_version", return_value=CURRENT)
        )
        stack.enter_context(
            patch(f"{_MOD}.installation.detect_channel", return_value=channel)
        )
        stack.enter_context(
            patch(f"{_MOD}.installation.detect_target", return_value=target)
        )
        stack.enter_context(
            patch(
                f"{_MOD}.installation.self_update_supported",
                return_value=self_update_supported,
            )
        )
        stack.enter_context(
            patch("cloudsmith_cli.core.session.create_requests_session")
        )
        stack.enter_context(
            patch(
                f"{_MOD}.update_check.fetch_update_manifests",
                return_value=(manifest, new_major, global_checked),
            )
        )
        record = stack.enter_context(
            patch(f"{_MOD}.update_check.record_checked_and_notified")
        )
        record.notified = stack.enter_context(
            patch(f"{_MOD}.update_check.record_notified")
        )
        self_update = stack.enter_context(
            patch(f"{_MOD}.self_update.perform_self_update")
        )
        result = runner.invoke(update, args or [], catch_exceptions=False)
    return result, record, self_update


class TestUpToDate:
    def test_up_to_date_exits_zero(self, runner):
        result, record, self_update = invoke_update(
            runner, channel=installation.CHANNEL_PIP, latest=CURRENT
        )
        assert result.exit_code == 0
        assert "up to date" in result.output
        record.assert_called_once_with(
            CURRENT, new_major_version=None, global_checked=True
        )
        self_update.assert_not_called()

    def test_up_to_date_json(self, runner):
        result, _record, _su = invoke_update(
            runner,
            channel=installation.CHANNEL_STANDALONE,
            latest=CURRENT,
            args=["-F", "json"],
        )
        payload = json.loads(result.output)["data"]
        assert payload["up_to_date"] is True
        assert payload["current_version"] == CURRENT
        assert payload["latest_version"] == CURRENT


class TestPackageManagerChannel:
    def test_prints_instruction(self, runner):
        result, record, self_update = invoke_update(
            runner, channel=installation.CHANNEL_PIP, latest=NEWER
        )
        assert result.exit_code == 0
        assert 'pip install --upgrade "cloudsmith-cli<2"' in result.output
        assert installation.changelog_url(NEWER) in result.output
        record.assert_called_once_with(
            NEWER, new_major_version=None, global_checked=True
        )
        self_update.assert_not_called()

    @pytest.mark.windows
    def test_prints_on_cp1252_console(self):
        result, _record, _su = invoke_update(
            CliRunner(charset="cp1252"), channel=installation.CHANNEL_PIP, latest=NEWER
        )
        assert f"{CURRENT} -> {NEWER}" in result.stdout

    def test_json_has_upgrade_command(self, runner):
        result, _record, _su = invoke_update(
            runner,
            channel=installation.CHANNEL_HOMEBREW,
            latest=NEWER,
            args=["-F", "json"],
        )
        payload = json.loads(result.output)["data"]
        assert payload["channel"] == installation.CHANNEL_HOMEBREW
        assert "brew" in payload["upgrade_command"]
        assert payload["changelog_url"] == installation.changelog_url(NEWER)


class TestNewMajor:
    def test_suggests_new_major_without_installing(self, runner):
        result, record, self_update = invoke_update(
            runner,
            channel=installation.CHANNEL_STANDALONE,
            latest=CURRENT,
            new_major=NEW_MAJOR,
        )
        status = f"The Cloudsmith CLI {CURRENT} is the latest 1.x release."
        suggestion = f"Cloudsmith CLI {NEW_MAJOR} is available"
        assert result.output.index(status) < result.output.index(suggestion)
        assert "up to date" not in result.output
        record.assert_called_once_with(
            CURRENT, new_major_version=NEW_MAJOR, global_checked=True
        )
        record.notified.assert_called_once_with(new_major_version=NEW_MAJOR)
        self_update.assert_not_called()

    def test_homebrew_explains_the_missing_upgrade_command(self, runner):
        result, _record, _su = invoke_update(
            runner,
            channel=installation.CHANNEL_HOMEBREW,
            latest="1.27.0",
            new_major=NEW_MAJOR,
        )
        assert (
            f"Homebrew only offers the newer major release ({NEW_MAJOR})"
            in result.output
        )
        assert "brew upgrade" not in result.output

    @pytest.mark.parametrize("as_json", [True, False])
    def test_homebrew_withholds_command_when_global_check_fails(self, runner, as_json):
        result, record, _ = invoke_update(
            runner,
            channel=installation.CHANNEL_HOMEBREW,
            latest=NEWER,
            global_checked=False,
            args=["-F", "json"] if as_json else [],
        )
        assert result.exit_code == 0, result.output
        record.assert_called_once_with(
            NEWER, new_major_version=None, global_checked=False
        )
        if as_json:
            data = json.loads(result.output)["data"]
            assert data["latest_version"] == NEWER
            assert "upgrade_command" not in data
        else:
            assert "Could not check the latest major version" in result.output
            assert "brew upgrade" not in result.output

    def test_homebrew_json_omits_cross_major_command(self, runner):
        result, record, self_update = invoke_update(
            runner,
            channel=installation.CHANNEL_HOMEBREW,
            latest=NEWER,
            new_major=NEW_MAJOR,
            args=["-F", "json"],
        )
        payload = json.loads(result.output)["data"]
        assert payload["latest_version"] == NEWER
        assert payload["new_major_version"] == NEW_MAJOR
        assert "upgrade_command" not in payload
        record.assert_called_once_with(
            NEWER, new_major_version=NEW_MAJOR, global_checked=True
        )
        record.notified.assert_not_called()
        self_update.assert_not_called()


class TestStandaloneSelfUpdate:
    def test_self_update_with_yes(self, runner):
        result, record, self_update = invoke_update(
            runner,
            channel=installation.CHANNEL_STANDALONE,
            latest=NEWER,
            args=["--yes"],
        )
        assert result.exit_code == 0
        assert f"now at version {NEWER}" in result.output
        record.assert_called_once_with(
            NEWER, new_major_version=None, global_checked=True
        )
        self_update.assert_called_once()

    def test_prompt_declined(self, runner):
        # No --yes and no TTY forcing: patch stderr_is_tty True so the prompt
        # is actually shown, then feed "n".
        manifest = _manifest(NEWER)
        with ExitStack() as stack:
            stack.enter_context(patch(f"{_MOD}.get_version", return_value=CURRENT))
            stack.enter_context(
                patch(
                    f"{_MOD}.installation.detect_channel",
                    return_value=installation.CHANNEL_STANDALONE,
                )
            )
            stack.enter_context(
                patch(
                    f"{_MOD}.installation.detect_target",
                    return_value="linux-x86_64-gnu",
                )
            )
            stack.enter_context(
                patch(
                    f"{_MOD}.installation.self_update_supported",
                    return_value=True,
                )
            )
            stack.enter_context(
                patch("cloudsmith_cli.core.session.create_requests_session")
            )
            stack.enter_context(
                patch(
                    f"{_MOD}.update_check.fetch_update_manifests",
                    return_value=(manifest, None, True),
                )
            )
            stack.enter_context(
                patch(f"{_MOD}.update_check.record_checked_and_notified")
            )
            stack.enter_context(
                patch(f"{_MOD}.update_check.stderr_is_tty", return_value=True)
            )
            self_update = stack.enter_context(
                patch(f"{_MOD}.self_update.perform_self_update")
            )
            result = runner.invoke(update, [], input="n\n", catch_exceptions=False)
        assert result.exit_code == 0
        assert "cancelled" in result.output.lower()
        self_update.assert_not_called()

    def test_self_update_error_reported(self, runner):
        from ....core import self_update as su_mod

        manifest = _manifest(NEWER)
        with ExitStack() as stack:
            stack.enter_context(patch(f"{_MOD}.get_version", return_value=CURRENT))
            stack.enter_context(
                patch(
                    f"{_MOD}.installation.detect_channel",
                    return_value=installation.CHANNEL_STANDALONE,
                )
            )
            stack.enter_context(
                patch(
                    f"{_MOD}.installation.detect_target",
                    return_value="linux-x86_64-gnu",
                )
            )
            stack.enter_context(
                patch(
                    f"{_MOD}.installation.self_update_supported",
                    return_value=True,
                )
            )
            stack.enter_context(
                patch("cloudsmith_cli.core.session.create_requests_session")
            )
            stack.enter_context(
                patch(
                    f"{_MOD}.update_check.fetch_update_manifests",
                    return_value=(manifest, "3.0.0", True),
                )
            )
            stack.enter_context(
                patch(f"{_MOD}.update_check.record_checked_and_notified")
            )
            notified = stack.enter_context(
                patch(f"{_MOD}.update_check.record_notified")
            )
            stack.enter_context(
                patch(
                    f"{_MOD}.self_update.perform_self_update",
                    side_effect=su_mod.SelfUpdateError("boom"),
                )
            )
            result = runner.invoke(update, ["--yes"])
        assert result.exit_code != 0
        assert "boom" in result.output
        notified.assert_not_called()


class TestStandaloneManualUpdate:
    """Windows standalone: no self-update; print the manifest URL + sha256."""

    def test_prints_url_and_sha_exits_zero(self, runner):
        manifest = _manifest(NEWER)
        result, _record, self_update = invoke_update(
            runner,
            channel=installation.CHANNEL_STANDALONE,
            latest=NEWER,
            target="windows-x86_64",
            manifest=manifest,
            self_update_supported=False,
        )
        assert result.exit_code == 0
        assert manifest["url"] in result.output
        assert manifest["sha256"] in result.output
        assert "Windows" in result.output
        assert installation.changelog_url(NEWER) in result.output
        self_update.assert_not_called()

    def test_json_outcome_manual(self, runner):
        manifest = _manifest(NEWER)
        result, _record, self_update = invoke_update(
            runner,
            channel=installation.CHANNEL_STANDALONE,
            latest=NEWER,
            target="windows-x86_64",
            manifest=manifest,
            self_update_supported=False,
            args=["-F", "json"],
        )
        assert result.exit_code == 0
        payload = json.loads(result.output)["data"]
        assert payload["outcome"] == "manual"
        assert payload["download_url"] == manifest["url"]
        assert payload["sha256"] == manifest["sha256"]
        assert payload["changelog_url"] == installation.changelog_url(NEWER)
        self_update.assert_not_called()


class TestChecksRegardlessOfState:
    def test_records_timestamps_even_when_up_to_date(self, runner):
        _result, record, _su = invoke_update(
            runner, channel=installation.CHANNEL_PIP, latest=CURRENT
        )
        record.assert_called_once_with(
            CURRENT, new_major_version=None, global_checked=True
        )

    def test_standalone_without_target_errors(self, runner):
        result, _record, self_update = invoke_update(
            runner,
            channel=installation.CHANNEL_STANDALONE,
            latest=NEWER,
            target=None,
        )
        assert result.exit_code != 0
        assert "supported platform" in result.output
        self_update.assert_not_called()

    def test_non_standalone_without_target_falls_back(self, runner):
        """A managed channel on an unrecognised platform (target=None) must not
        build a ``manifest-None`` URL; it falls back to VERSION_PROBE_TARGET."""
        from ....core import update_check

        with ExitStack() as stack:
            stack.enter_context(patch(f"{_MOD}.get_version", return_value=CURRENT))
            stack.enter_context(
                patch(
                    f"{_MOD}.installation.detect_channel",
                    return_value=installation.CHANNEL_PIP,
                )
            )
            stack.enter_context(
                patch(f"{_MOD}.installation.detect_target", return_value=None)
            )
            stack.enter_context(
                patch("cloudsmith_cli.core.session.create_requests_session")
            )
            stack.enter_context(
                patch(f"{_MOD}.update_check.record_checked_and_notified")
            )
            fetch = stack.enter_context(
                patch(
                    f"{_MOD}.update_check.fetch_update_manifests",
                    return_value=(_manifest(NEWER), None, True),
                )
            )
            result = runner.invoke(update, [], catch_exceptions=False)

        assert result.exit_code == 0
        assert fetch.call_args.kwargs["target"] == update_check.VERSION_PROBE_TARGET


def test_ssl_settings_reach_the_session(runner):
    with ExitStack() as stack:
        stack.enter_context(patch(f"{_MOD}.get_version", return_value=CURRENT))
        stack.enter_context(
            patch(
                f"{_MOD}.installation.detect_channel",
                return_value=installation.CHANNEL_PIP,
            )
        )
        create_session = stack.enter_context(
            patch("cloudsmith_cli.core.session.create_requests_session")
        )
        stack.enter_context(patch(f"{_MOD}.update_check.record_checked_and_notified"))
        stack.enter_context(
            patch(
                f"{_MOD}.update_check.fetch_update_manifests",
                return_value=(_manifest(CURRENT), None, True),
            )
        )
        result = runner.invoke(
            update,
            ["--without-ssl-verify", "--without-ssl-verify-strict"],
            catch_exceptions=False,
        )

    assert result.exit_code == 0, result.output
    assert create_session.call_args.kwargs["ssl_verify"] is False
    assert create_session.call_args.kwargs["ssl_verify_strict"] is False
