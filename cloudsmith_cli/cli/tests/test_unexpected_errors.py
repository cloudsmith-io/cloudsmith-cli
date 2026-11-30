"""Tests for the top-level handler of unexpected exceptions in AliasGroup.main.

Click's own errors and handled API errors keep their existing rendering and
are never reported. Any other exception is reported (unless opted out),
summarised on stderr, and exits 1 instead of surfacing a raw traceback.
"""

import errno
import json
import locale
import os
import runpy
import subprocess
import sys
from unittest.mock import patch

import click
import pytest

from cloudsmith_cli.cli import config as cli_config
from cloudsmith_cli.cli.command import _format_click_exception_as_json
from cloudsmith_cli.cli.commands.main import main
from cloudsmith_cli.core import telemetry
from cloudsmith_cli.core.api.exceptions import (
    ApiException,
    TwoFactorRequiredException,
)
from cloudsmith_cli.core.tests.test_certificate_errors import certificate_error

API_KEY = "fake-api-key-0123456789"


def whoami_args(config_dir, *extra):
    """Return args for a whoami isolated from real config."""
    return [
        "whoami",
        "--config-file",
        str(config_dir),
        "--credentials-file",
        str(config_dir),
        "--api-host",
        "https://api.example.invalid",
        "--api-key",
        API_KEY,
        *extra,
    ]


def whoami_raises(exc):
    """Patch the whoami API call to raise ``exc``."""
    return patch("cloudsmith_cli.cli.commands.whoami.get_user_brief", side_effect=exc)


def test_unexpected_exception_is_reported_and_exits_1(runner, tmp_path, sentry_events):
    with whoami_raises(RuntimeError("boom")):
        result = runner.invoke(main, whoami_args(tmp_path))

    assert result.exit_code == 1
    assert result.stderr.strip().endswith("Error: RuntimeError: boom")
    assert "Traceback" not in result.output

    (event,) = sentry_events
    assert event["tags"]["command"] == "whoami"
    assert event["exception"]["values"][-1]["type"] == "RuntimeError"
    assert event["exception"]["values"][-1]["mechanism"]["handled"] is False


def test_event_carries_no_arguments_or_credentials(runner, tmp_path, sentry_events):
    with whoami_raises(RuntimeError("boom")):
        runner.invoke(main, whoami_args(tmp_path))

    serialised = json.dumps(sentry_events)
    for leaked in (API_KEY, "api.example.invalid", str(tmp_path), "--api-key"):
        assert leaked not in serialised


def test_command_path_is_canonical_and_argument_free(runner, tmp_path, sentry_events):
    """Aliases resolve to command names; the OWNER/REPO argument is not sent."""
    with patch(
        "cloudsmith_cli.core.api.repos.list_repo_gpg_key",
        side_effect=RuntimeError("boom"),
    ):
        result = runner.invoke(
            main,
            [
                "repos",
                "gpg",
                "ls",
                "acme-org/acme-repo",
                "--config-file",
                str(tmp_path),
                "--credentials-file",
                str(tmp_path),
                "--api-key",
                API_KEY,
            ],
        )

    assert result.exit_code == 1
    (event,) = sentry_events
    assert event["tags"]["command"] == "repositories gpg get"
    assert "acme-org" not in json.dumps(event)
    assert "acme-repo" not in json.dumps(event)


ENTITLEMENT_TOKEN = "Ent1tlementTok01"
OTHER_ENTITLEMENT_TOKEN = "Ent1tlementTok02"


@pytest.mark.parametrize(
    "api_call,command_args,tokens",
    [
        (
            "cloudsmith_cli.core.api.entitlements.create_entitlement",
            ["entitlements", "create", "acme-org/acme-repo", "--name", "ci"],
            ["--token", ENTITLEMENT_TOKEN],
        ),
        (
            "cloudsmith_cli.core.api.metrics.get_repository_entitlements_metrics",
            ["metrics", "entitlements", "acme-org/acme-repo"],
            ["--tokens", f"{ENTITLEMENT_TOKEN},{OTHER_ENTITLEMENT_TOKEN}"],
        ),
    ],
)
def test_entitlement_tokens_given_as_options_are_redacted(
    runner, tmp_path, sentry_events, api_call, command_args, tokens
):
    token_values = tokens[1].split(",")
    message = "rejected " + " and ".join(token_values)

    with patch(api_call, side_effect=ValueError(message)):
        result = runner.invoke(
            main,
            [
                *command_args,
                *tokens,
                "--config-file",
                str(tmp_path),
                "--credentials-file",
                str(tmp_path),
                "--api-key",
                API_KEY,
            ],
        )

    assert result.exit_code == 1
    (event,) = sentry_events
    serialised = json.dumps(event)
    for token in token_values:
        assert token not in serialised


@pytest.mark.parametrize("password", ["hunter2", "hunter2,x"])
def test_password_option_is_redacted(runner, tmp_path, sentry_events, password):
    """Short, or containing a comma: still redacted as a whole."""
    with patch(
        "cloudsmith_cli.cli.commands.login.get_user_token",
        side_effect=ValueError(f"cannot log in with {password}"),
    ):
        result = runner.invoke(
            main,
            [
                "login",
                "--login",
                "user@example.com",
                "--password",
                password,
                "--config-file",
                str(tmp_path),
            ],
        )

    assert result.exit_code == 1
    (event,) = sentry_events
    assert "hunter2" not in json.dumps(event)
    assert event["exception"]["values"][-1]["value"] == "cannot log in with [redacted]"


@pytest.mark.parametrize("name", telemetry.OPT_OUT_ENVS)
def test_opted_out_sends_nothing_and_prints_the_same_line(
    runner, tmp_path, monkeypatch, sentry_events, name
):
    monkeypatch.setenv(name, "1")

    with whoami_raises(RuntimeError("boom")):
        result = runner.invoke(main, whoami_args(tmp_path))

    assert result.exit_code == 1
    assert result.stderr.strip().endswith("Error: RuntimeError: boom")
    assert sentry_events == []


@pytest.mark.parametrize(
    "profile,content",
    [
        (None, "[default]\ntelemetry = false\n"),
        ("work", "[default]\n[profile:work]\ntelemetry = false\n"),
        ("work", "[default]\ntelemetry = false\n[profile:work]\nworkspace = acme\n"),
    ],
)
def test_config_key_off_sends_nothing_and_prints_the_same_line(
    runner, tmp_path, sentry_events, profile, content
):
    """telemetry = false in the file passed with --config-file (and --profile)."""
    config = tmp_path / "config.ini"
    config.write_text(content)
    args = ["whoami", "--config-file", str(config), "--api-key", API_KEY]
    if profile:
        args += ["--profile", profile]

    with whoami_raises(RuntimeError("boom")):
        result = runner.invoke(main, args)

    assert result.exit_code == 1
    assert result.stderr.strip().endswith("Error: RuntimeError: boom")
    assert sentry_events == []


def test_config_key_on_still_reports(runner, tmp_path, sentry_events):
    config = tmp_path / "config.ini"
    config.write_text("[default]\ntelemetry = true\n")

    with whoami_raises(RuntimeError("boom")):
        runner.invoke(
            main, ["whoami", "--config-file", str(config), "--api-key", API_KEY]
        )

    assert len(sentry_events) == 1


def test_ci_still_reports(runner, tmp_path, monkeypatch, sentry_events):
    monkeypatch.setenv("CI", "true")

    with whoami_raises(RuntimeError("boom")):
        runner.invoke(main, whoami_args(tmp_path))

    assert len(sentry_events) == 1


def test_reporting_failure_does_not_change_the_outcome(
    runner, tmp_path, monkeypatch, sentry_events
):
    # pylint: disable=protected-access
    def explode(envelope):
        raise OSError("sentry is down")

    monkeypatch.setattr(telemetry._transport, "capture_envelope", explode)

    with whoami_raises(RuntimeError("boom")):
        result = runner.invoke(main, whoami_args(tmp_path))

    assert result.exit_code == 1
    assert result.stderr.strip().endswith("Error: RuntimeError: boom")
    assert "sentry is down" not in result.output


@pytest.mark.parametrize("flag", ["--debug", "-d"])
def test_debug_also_prints_traceback(runner, tmp_path, flag):
    with whoami_raises(RuntimeError("boom")):
        result = runner.invoke(main, whoami_args(tmp_path, flag))

    assert result.exit_code == 1
    assert "Traceback (most recent call last)" in result.stderr
    assert "Error: RuntimeError: boom" in result.stderr


@pytest.mark.parametrize("fmt", ["json", "pretty_json"])
def test_json_output_keeps_stdout_clean(runner, tmp_path, fmt):
    with whoami_raises(RuntimeError("boom")):
        result = runner.invoke(main, whoami_args(tmp_path, "-F", fmt))

    assert result.exit_code == 1
    assert result.stdout == ""
    assert "Error: RuntimeError: boom" in result.stderr


def test_handled_api_exception_is_not_reported(runner, tmp_path, sentry_events):
    with whoami_raises(ApiException(status=401, detail="Invalid API key")):
        result = runner.invoke(main, whoami_args(tmp_path))

    # AliasGroup.main runs click with standalone_mode=False, so ctx.exit()'s
    # code is returned (and propagated by the entrypoints' sys.exit()).
    assert result.return_value == 401
    assert "RuntimeError" not in result.output
    assert sentry_events == []


def test_skipped_api_error_is_printed_once_and_exits_0(runner, tmp_path, sentry_events):
    args = ["cp", "o/r/p", "dest", "--skip-errors", *whoami_args(tmp_path)[1:]]
    with patch(
        "cloudsmith_cli.cli.commands.copy.copy_package",
        side_effect=ApiException(status=400, detail="Destination does not exist"),
    ):
        result = runner.invoke(main, args)

    assert result.exit_code == 0
    assert result.return_value is None
    assert result.stdout.count("Destination does not exist") == 1
    assert "Skipping error and moving on." in result.stdout
    assert sentry_events == []


@pytest.mark.parametrize(
    "exc",
    [
        click.ClickException("nope"),
        click.UsageError("bad usage"),
        click.exceptions.Abort(),
    ],
    ids=["ClickException", "UsageError", "Abort"],
)
def test_click_errors_are_not_reported(runner, tmp_path, sentry_events, exc):
    with whoami_raises(exc):
        result = runner.invoke(main, whoami_args(tmp_path))

    assert result.exit_code != 0
    assert sentry_events == []


def test_interrupt_with_a_closed_stderr_is_not_reported(
    runner, tmp_path, sentry_events
):
    """Click writes a newline on Ctrl+C, which fails when the pipe is gone."""
    with (
        whoami_raises(KeyboardInterrupt()),
        patch("click.core.echo", side_effect=BrokenPipeError),
    ):
        result = runner.invoke(main, whoami_args(tmp_path))

    assert result.exit_code == 1
    assert result.stderr == ""
    assert sentry_events == []


def test_interrupt_with_a_closed_stderr_exits_1(tmp_path):
    """Python flushes stderr again at exit, which must not change the status."""
    code = f"""
import os
from cloudsmith_cli.cli.commands.main import main
from cloudsmith_cli.cli.tests.test_unexpected_errors import whoami_args, whoami_raises

read_end, write_end = os.pipe()
os.close(read_end)
os.dup2(write_end, 2)
with whoami_raises(KeyboardInterrupt()):
    main(whoami_args({str(tmp_path)!r}))
"""
    # Unbuffered stderr keeps no bytes for the exit flush, which hides the failure.
    env = {**os.environ, "PYTHONUNBUFFERED": ""}
    result = subprocess.run([sys.executable, "-c", code], env=env, check=False)

    assert result.returncode == 1


def test_command_module_imports_on_click_before_8_2():
    """Click before 8.2 names the flush wrapper without the underscore."""
    code = """
import click.utils
click.utils.PacifyFlushWrapper = click.utils.__dict__.pop("_PacifyFlushWrapper")
import cloudsmith_cli.cli.command
"""
    result = subprocess.run([sys.executable, "-c", code], check=False)

    assert result.returncode == 0


STRICT_HINT = "Hint: The TLS certificate failed a strict X.509 check"


def test_certificate_error_is_explained_and_not_reported(
    runner, tmp_path, sentry_events
):
    failure = certificate_error(85, "Missing Authority Key Identifier")
    with whoami_raises(failure):
        result = runner.invoke(main, whoami_args(tmp_path))

    assert result.exit_code == 1
    assert "Error: SSLError:" in result.stderr
    assert STRICT_HINT in result.stderr
    assert sentry_events == []


def test_click_error_caused_by_a_certificate_error_is_explained(runner, tmp_path):
    error = click.ClickException("Failed to fetch domains")
    error.__cause__ = certificate_error(85, "Missing Authority Key Identifier")
    with whoami_raises(error):
        result = runner.invoke(main, whoami_args(tmp_path))

    assert result.exit_code == 1
    assert STRICT_HINT in result.stderr


def test_json_click_error_caused_by_a_certificate_error_is_explained():
    error = click.ClickException("Failed to fetch domains")
    error.__cause__ = certificate_error(85, "Missing Authority Key Identifier")

    hint = _format_click_exception_as_json(error)["help"]["hint"]

    assert hint.startswith("The TLS certificate failed a strict X.509 check")


def test_user_error_is_not_reported(runner, tmp_path, sentry_events):
    with whoami_raises(TwoFactorRequiredException("2fa-token")):
        result = runner.invoke(main, whoami_args(tmp_path))

    assert result.exit_code == 1
    assert "Two-factor authentication is required" in result.stderr
    assert sentry_events == []


MALFORMED_INI = {
    "no-section-header": (b"api_key = x\n[default]\n", "MissingSectionHeaderError"),
    "duplicate-option": (
        b"[default]\napi_key = a\napi_key = b\n",
        "DuplicateOptionError",
    ),
    "duplicate-section": (b"[default]\n[default]\n", "DuplicateSectionError"),
    "unparsable-line": (b"[default]\n=ap\n", "ParsingError"),
}


@pytest.fixture()
def isolated_config_readers(monkeypatch, tmp_path):
    """Keep --config-file paths from leaking into later tests.

    ``load_config`` inserts the given file into the reader's class-level
    ``config_files`` list, so a malformed file would otherwise be re-read by
    every test that runs after this one.
    """
    for reader in (cli_config.ConfigReader, cli_config.CredentialsReader):
        monkeypatch.setattr(reader, "config_files", list(reader.config_files))
        monkeypatch.setattr(reader, "config_searchpath", [str(tmp_path)])


@pytest.mark.usefixtures("isolated_config_readers")
@pytest.mark.parametrize("which", ["config", "credentials"])
@pytest.mark.parametrize("case", list(MALFORMED_INI))
def test_malformed_ini_is_shown_but_not_reported(
    runner, tmp_path, sentry_events, which, case
):
    content, exc_type = MALFORMED_INI[case]
    bad = tmp_path / f"bad-{which}.ini"
    bad.write_bytes(content)
    good = tmp_path / "good.ini"
    good.write_text("[default]\n")
    config, creds = (bad, good) if which == "config" else (good, bad)

    with whoami_raises(AssertionError("must fail before calling the API")):
        result = runner.invoke(
            main,
            ["whoami", "--config-file", str(config), "--credentials-file", str(creds)],
        )

    # Shown exactly as any other unexpected error: the parser's own message.
    assert result.exit_code == 1
    assert f"Error: {exc_type}: " in result.stderr
    assert "Traceback" not in result.output
    assert sentry_events == []


@pytest.mark.usefixtures("isolated_config_readers")
def test_parsing_error_message_is_unchanged(runner, tmp_path, sentry_events):
    bad = tmp_path / "config.ini"
    bad.write_text("[default]\n=ap\n")

    result = runner.invoke(main, ["whoami", "--config-file", str(bad)])

    assert (
        f"Error: ParsingError: Source contains parsing errors: '{bad}'\n"
        "\t[line  2]: '=ap\\n'"
    ) in result.stderr
    assert sentry_events == []


@pytest.mark.usefixtures("isolated_config_readers")
def test_undecodable_ini_names_the_file(runner, tmp_path, sentry_events, monkeypatch):
    # Byte 0x81 is valid in some locale encodings, such as cp1251.
    monkeypatch.setattr(locale, "getpreferredencoding", lambda *_: "utf-8")
    bad = tmp_path / "config.ini"
    bad.write_bytes(b"[default]\napi_host = \x81\n")

    result = runner.invoke(main, ["whoami", "--config-file", str(bad)])

    assert result.exit_code == 1
    assert f"Error: Cannot read {bad} as " in result.stderr
    assert "Save the file as UTF-8." in result.stderr
    assert sentry_events == []


@pytest.mark.usefixtures("isolated_config_readers")
def test_valid_ini_still_loads(runner, tmp_path, sentry_events):
    config = tmp_path / "config.ini"
    config.write_text("[default]\napi_host = https://api.example.invalid\n")

    with whoami_raises(RuntimeError("boom")):
        result = runner.invoke(
            main,
            ["whoami", "--config-file", str(config), "--api-key", API_KEY],
        )

    # Reached the API call, so the file was read without complaint.
    assert "Error: RuntimeError: boom" in result.stderr
    assert len(sentry_events) == 1


def test_unknown_command_is_not_reported(runner, sentry_events):
    result = runner.invoke(main, ["definitely-not-a-command"])

    assert result.exit_code == 2
    assert sentry_events == []


def test_non_standalone_mode_reraises_without_reporting(tmp_path, sentry_events):
    with whoami_raises(RuntimeError("boom")), pytest.raises(RuntimeError, match="boom"):
        main(whoami_args(tmp_path), standalone_mode=False)

    assert sentry_events == []


def test_python_m_exits_1_on_unexpected_exception(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ["cloudsmith", *whoami_args(tmp_path)])

    with whoami_raises(RuntimeError("boom")), pytest.raises(SystemExit) as exc_info:
        runpy.run_module("cloudsmith_cli", run_name="__main__")

    assert exc_info.value.code == 1
    assert "Error: RuntimeError: boom" in capsys.readouterr().err


# --- Per-command policy (@telemetry.send) and log mode ----------------------


def _crashing_app():
    from cloudsmith_cli.cli import telemetry as policy
    from cloudsmith_cli.cli.command import AliasGroup

    @click.group(cls=AliasGroup)
    def app():
        pass

    def crash():
        raise RuntimeError("boom")

    for name, level in [
        ("default", None),
        ("errors", policy.ERRORS),
        ("usage", policy.USAGE),
        ("none", policy.NONE),
    ]:
        callback = crash if level is None else policy.send(level)(lambda: crash())
        app.command(name=name)(callback)
    return app


@pytest.mark.parametrize(
    "command, reported", [("default", 1), ("errors", 1), ("usage", 0), ("none", 0)]
)
def test_only_commands_whose_policy_has_errors_report(
    runner, sentry_events, command, reported
):
    result = runner.invoke(_crashing_app(), [command])
    # The user sees the same thing either way.
    assert result.exit_code == 1
    assert result.stderr.strip().endswith("Error: RuntimeError: boom")
    assert len(sentry_events) == reported


def test_log_mode_prints_the_scrubbed_report_and_sends_nothing(
    runner, tmp_path, sentry_events, monkeypatch
):
    monkeypatch.setenv("CLOUDSMITH_TELEMETRY", "log")
    with whoami_raises(RuntimeError("boom")):
        result = runner.invoke(main, whoami_args(tmp_path))

    assert result.exit_code == 1
    assert sentry_events == []
    assert "would send error report (log mode, nothing sent)" in result.stderr
    printed = result.stderr.split("nothing sent):\n", 1)[1]
    logged, _ = json.JSONDecoder().raw_decode(printed)
    assert logged["tags"]["command"] == "whoami"
    assert logged["exception"]["values"][-1]["type"] == "RuntimeError"
    # Scrubbed exactly as a sent report would be.
    assert API_KEY not in result.stderr


def test_log_mode_prints_without_a_dsn(runner, tmp_path, sentry_events, monkeypatch):
    monkeypatch.setenv("CLOUDSMITH_TELEMETRY", "log")
    monkeypatch.setenv(telemetry.DSN_ENV, "")
    with whoami_raises(RuntimeError("boom")):
        result = runner.invoke(main, whoami_args(tmp_path))
    assert "would send error report" in result.stderr


@pytest.mark.parametrize("name", telemetry.OPT_OUT_ENVS)
def test_log_mode_wins_over_the_opt_outs(
    runner, tmp_path, sentry_events, monkeypatch, name
):
    monkeypatch.setenv("CLOUDSMITH_TELEMETRY", "log")
    monkeypatch.setenv(name, "1")
    with whoami_raises(RuntimeError("boom")):
        result = runner.invoke(main, whoami_args(tmp_path))
    assert "would send error report" in result.stderr
    assert sentry_events == []


def test_disable_sends_nothing(runner, tmp_path, sentry_events, monkeypatch):
    monkeypatch.setenv("CLOUDSMITH_TELEMETRY", "disable")
    with whoami_raises(RuntimeError("boom")):
        result = runner.invoke(main, whoami_args(tmp_path))
    assert result.exit_code == 1
    assert sentry_events == []


class _GoneStream:
    """A stream whose writes fail as on Windows when the reader has gone."""

    def __init__(self, errno_):
        self.errno = errno_

    def write(self, _text):
        raise OSError(self.errno, os.strerror(self.errno))

    def flush(self):
        pass


@pytest.mark.parametrize("errno_", [errno.EINVAL, errno.EPIPE], ids=["EINVAL", "EPIPE"])
def test_write_to_gone_stdout_is_not_reported(runner, tmp_path, sentry_events, errno_):
    """Windows raises OSError(EINVAL) instead of BrokenPipeError (CLOUDSMITH-CLI-2Z)."""
    with patch("click.utils._default_text_stdout", return_value=_GoneStream(errno_)):
        result = runner.invoke(main, whoami_args(tmp_path))

    assert result.exit_code == 1
    assert "Error:" not in result.stderr
    assert sentry_events == []


def test_einval_outside_echo_is_still_reported(runner, tmp_path, sentry_events):
    with whoami_raises(OSError(errno.EINVAL, "Invalid argument")):
        result = runner.invoke(main, whoami_args(tmp_path))

    assert result.exit_code == 1
    assert "Error: OSError" in result.stderr
    (event,) = sentry_events
    assert event["exception"]["values"][-1]["type"] == "OSError"


def test_gone_stdout_with_einval_at_exit_flush_exits_1(tmp_path):
    """Python flushes stdout again at exit; EINVAL there must not make it 120."""
    code = f"""
import errno
import io
import sys
from cloudsmith_cli.cli.commands.main import main
from cloudsmith_cli.cli.tests.test_unexpected_errors import whoami_args


class GoneRaw(io.RawIOBase):
    def writable(self):
        return True

    def write(self, _data):
        raise OSError(errno.EINVAL, "Invalid argument")


sys.stdout = io.TextIOWrapper(io.BufferedWriter(GoneRaw()))
main(whoami_args({str(tmp_path)!r}))
"""
    result = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, check=False
    )

    assert result.returncode == 1, result.stderr
    assert "Exception ignored" not in result.stderr
    assert "Error:" not in result.stderr
