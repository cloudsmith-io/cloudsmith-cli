"""Tests for the auth command."""

import json
import webbrowser
from datetime import UTC, datetime
from unittest.mock import ANY, MagicMock, patch

import jwt
import pytest
import requests

from ....core.api.exceptions import ApiException
from ....core.sso import SsoRenewalResult, SsoRenewalStatus
from ... import deprecation
from ...commands.auth import _renew_existing_sso_session, authenticate
from ...commands.main import main
from .conftest import MockToken


@pytest.fixture(autouse=True)
def no_existing_sso_session(monkeypatch, telemetry_config_dir):
    """Keep browser-flow tests independent of locally stored SAML sessions."""
    monkeypatch.delenv("CLOUDSMITH_WORKSPACE", raising=False)
    monkeypatch.delenv("CLOUDSMITH_ORG", raising=False)
    monkeypatch.delenv("CLOUDSMITH_CONFIG_FILE", raising=False)
    with patch(
        "cloudsmith_cli.cli.commands.auth._renew_existing_sso_session",
        return_value=None,
    ):
        yield


@pytest.fixture
def mock_saml_session():
    """Mock the SAML session creation."""
    with patch("cloudsmith_cli.core.session.create_requests_session") as mock_session:
        mock_session.return_value = MagicMock()
        yield mock_session


@pytest.fixture
def mock_get_idp_url():
    """Mock the IDP URL retrieval."""
    with patch("cloudsmith_cli.cli.commands.auth.get_idp_url") as mock_url:
        mock_url.return_value = "https://idp.example.com/saml"
        yield mock_url


@pytest.fixture
def mock_webbrowser():
    """Mock the webbrowser.open call."""
    with patch("cloudsmith_cli.cli.commands.auth.webbrowser") as mock_browser:
        yield mock_browser


@pytest.fixture
def mock_auth_server():
    """Mock the AuthenticationWebServer."""
    with patch(
        "cloudsmith_cli.cli.commands.auth.AuthenticationWebServer"
    ) as mock_server_class:
        mock_server_instance = MagicMock()
        mock_server_class.return_value = mock_server_instance
        yield mock_server_class


class TestAuthenticateCommand:
    """Tests for the authenticate command."""

    @pytest.mark.parametrize(
        "option",
        [
            "--workspace",
            "-w",
            "--org",
            "--organization",
            "--oidc-org",
            "--owner",
            "-o",
        ],
    )
    def test_workspace_option_aliases(
        self,
        option,
        runner,
        mock_saml_session,
        mock_get_idp_url,
        mock_webbrowser,
        mock_auth_server,
    ):
        """Current and legacy option spellings identify the same Workspace."""
        result = runner.invoke(
            authenticate,
            [option, "test-workspace", "--no-browser"],
            catch_exceptions=False,
        )

        assert result.exit_code == 0, result.output
        assert mock_auth_server.call_args.kwargs["owner"] == "test-workspace"

    @pytest.mark.parametrize("envvar", ["CLOUDSMITH_WORKSPACE", "CLOUDSMITH_ORG"])
    def test_workspace_environment_aliases(
        self,
        envvar,
        runner,
        mock_saml_session,
        mock_get_idp_url,
        mock_webbrowser,
        mock_auth_server,
    ):
        """Authentication inherits either Workspace environment variable."""
        result = runner.invoke(
            authenticate,
            ["--no-browser"],
            env={envvar: "test-workspace"},
            catch_exceptions=False,
        )

        assert result.exit_code == 0, result.output
        assert mock_auth_server.call_args.kwargs["owner"] == "test-workspace"

    @pytest.mark.parametrize(
        "flag,replacement",
        [
            ("--token", "--request-api-key"),
            ("--force", "--request-api-key"),
            ("--json", "--output-format json"),
        ],
    )
    def test_deprecated_flags_use_the_shared_warning(
        self,
        flag,
        replacement,
        runner,
        mock_saml_session,
        mock_get_idp_url,
        mock_webbrowser,
        mock_auth_server,
    ):
        result = runner.invoke(authenticate, ["-w", "acme", "--no-browser", flag])

        assert (
            deprecation.format_warning(f"`{flag}`", f"`{replacement}`") in result.stderr
        )

    def test_auth_command_invokes_webserver(
        self,
        runner,
        mock_saml_session,
        mock_get_idp_url,
        mock_webbrowser,
        mock_auth_server,
    ):
        """Verify auth command creates AuthenticationWebServer."""
        runner.invoke(
            authenticate,
            ["--owner", "testorg"],
            catch_exceptions=False,
        )

        # Verify AuthenticationWebServer was called
        mock_auth_server.assert_called_once()

    def test_auth_command_uses_first_available_redirect_port(
        self,
        runner,
        mock_saml_session,
        mock_get_idp_url,
        mock_webbrowser,
        mock_auth_server,
    ):
        """Verify occupied callback ports are skipped without user interaction."""
        auth_server = MagicMock()
        mock_auth_server.side_effect = [
            OSError("port unavailable"),
            OSError("port unavailable"),
            auth_server,
        ]

        result = runner.invoke(
            authenticate,
            ["--owner", "testorg", "--no-browser"],
            catch_exceptions=False,
        )

        assert result.exit_code == 0
        assert [call.args[0] for call in mock_auth_server.call_args_list] == [
            ("127.0.0.1", 12400),
            ("127.0.0.1", 12401),
            ("127.0.0.1", 12402),
        ]
        mock_get_idp_url.assert_called_once_with(
            ANY,
            "testorg",
            redirect_url=f"http://localhost:12402/?state={auth_server.state}",
            session=mock_saml_session.return_value,
        )
        auth_server.wait_for_callback.assert_called_once()
        auth_server.server_close.assert_called_once()

    def test_auth_command_fails_after_all_redirect_ports_are_unavailable(
        self,
        runner,
        mock_saml_session,
        mock_get_idp_url,
        mock_webbrowser,
        mock_auth_server,
    ):
        """Verify authentication fails only after every callback port is tried."""
        mock_auth_server.side_effect = OSError("port unavailable")

        result = runner.invoke(
            authenticate,
            ["--owner", "testorg", "--no-browser"],
        )

        assert result.exit_code != 0
        assert [call.args[0] for call in mock_auth_server.call_args_list] == [
            ("127.0.0.1", 12400),
            ("127.0.0.1", 12401),
            ("127.0.0.1", 12402),
            ("127.0.0.1", 12403),
            ("127.0.0.1", 12404),
        ]
        mock_get_idp_url.assert_not_called()
        assert isinstance(result.exception, SystemExit)
        assert "12400, 12401, 12402, 12403, 12404" in result.output

    def test_auth_command_reports_callback_port_before_idp_lookup(
        self,
        runner,
        mock_saml_session,
        mock_webbrowser,
        mock_auth_server,
    ):
        """Verify the callback port is shown even if IDP URL lookup fails."""
        with patch(
            "cloudsmith_cli.cli.commands.auth.get_idp_url",
            side_effect=RuntimeError("lookup failed"),
        ):
            result = runner.invoke(
                authenticate,
                ["--owner", "testorg"],
                catch_exceptions=True,
            )

        assert result.exit_code != 0
        assert "Waiting for the authentication callback on port 12400" in result.output
        mock_webbrowser.open.assert_not_called()
        mock_auth_server.return_value.wait_for_callback.assert_not_called()
        mock_auth_server.return_value.server_close.assert_called_once()

    def test_auth_command_opens_browser(
        self,
        runner,
        mock_saml_session,
        mock_get_idp_url,
        mock_webbrowser,
        mock_auth_server,
    ):
        """Verify auth command opens browser with IDP URL."""
        mock_webbrowser.open.return_value = True

        result = runner.invoke(
            authenticate,
            ["--owner", "testorg"],
            catch_exceptions=False,
        )

        # Verify browser was opened
        assert "Couldn't open a browser automatically" not in result.output
        mock_webbrowser.open.assert_called_once_with("https://idp.example.com/saml")
        mock_auth_server.return_value.wait_for_callback.assert_called_once()

    def test_auth_command_passes_owner_to_webserver(
        self,
        runner,
        mock_saml_session,
        mock_get_idp_url,
        mock_webbrowser,
        mock_auth_server,
    ):
        """Verify owner is passed to AuthenticationWebServer."""
        runner.invoke(
            authenticate,
            ["--owner", "testorg"],
            catch_exceptions=False,
        )

        # Verify AuthenticationWebServer was called with owner
        mock_auth_server.assert_called_once()
        call_kwargs = mock_auth_server.call_args.kwargs
        assert call_kwargs.get("owner") == "testorg"

    def test_usable_session_avoids_workspace_and_browser(self, runner):
        expires_at = datetime(2030, 1, 2, 3, 4, 5, tzinfo=UTC)
        access_token = jwt.encode(
            {"exp": expires_at},
            "not-used-for-verification",
            algorithm="HS256",
        )
        renewal = SsoRenewalResult(
            status=SsoRenewalStatus.RENEWED,
            access_token=access_token,
        )
        with (
            patch(
                "cloudsmith_cli.cli.commands.auth._renew_existing_sso_session",
                return_value=renewal,
            ),
            patch("cloudsmith_cli.cli.commands.auth.webbrowser") as browser,
            patch(
                "cloudsmith_cli.cli.commands.auth.AuthenticationWebServer"
            ) as auth_server,
        ):
            result = runner.invoke(authenticate, [], catch_exceptions=False)

        assert result.exit_code == 0
        assert result.stdout == (
            "SAML session renewed.\nAccess token expires at 2030-01-02T03:04:05Z.\n"
        )
        assert "Workspace" not in result.output
        browser.open.assert_not_called()
        auth_server.assert_not_called()

    @pytest.mark.parametrize("output_format", ["json", "pretty_json"])
    def test_json_renewal_report_is_machine_readable(self, runner, output_format):
        expires_at = datetime(2030, 1, 2, 3, 4, 5, tzinfo=UTC)
        renewal = SsoRenewalResult(
            status=SsoRenewalStatus.CURRENT,
            access_token=jwt.encode(
                {"exp": expires_at},
                "not-used-for-verification",
                algorithm="HS256",
            ),
        )
        with patch(
            "cloudsmith_cli.cli.commands.auth._renew_existing_sso_session",
            return_value=renewal,
        ):
            result = runner.invoke(
                authenticate,
                ["--output-format", output_format],
                catch_exceptions=False,
            )
            legacy_result = (
                runner.invoke(authenticate, ["--json"], catch_exceptions=False)
                if output_format == "json"
                else None
            )

        assert result.exit_code == 0
        assert json.loads(result.stdout)["data"] == {
            "authenticated": True,
            "expires_at": "2030-01-02T03:04:05Z",
            "method": "sso",
            "renewal_error": None,
            "status": "current",
        }
        assert result.stderr == ""
        if legacy_result:
            assert legacy_result.stdout == ""
            assert "Access token expires at 2030-01-02T03:04:05Z." in (
                legacy_result.stderr
            )

    @pytest.mark.parametrize(
        "error, reason",
        [
            pytest.param(requests.ConnectionError("offline"), "offline", id="offline"),
            pytest.param(
                ApiException(503, detail="Service unavailable"),
                "503 - Service unavailable",
                id="unavailable",
            ),
        ],
    )
    def test_expired_session_offline_has_actionable_error(self, runner, error, reason):
        renewal = SsoRenewalResult(status=SsoRenewalStatus.FAILED, error=error)
        with (
            patch(
                "cloudsmith_cli.cli.commands.auth.renew_sso_session",
                return_value=renewal,
            ),
            patch(
                "cloudsmith_cli.cli.commands.auth._renew_existing_sso_session",
                wraps=_renew_existing_sso_session,
            ),
            patch(
                "cloudsmith_cli.cli.commands.auth.AuthenticationWebServer"
            ) as auth_server,
        ):
            result = runner.invoke(authenticate, [])

        assert result.exit_code == 1
        assert f"Cloudsmith could not be reached: {reason}" in result.output
        assert "Check your connection" in result.output
        assert "https://status.cloudsmith.com" in result.output
        auth_server.assert_not_called()

    @pytest.mark.parametrize(
        "args", [[], ["--profile", "default"], ["--profile", "work"]]
    )
    def test_host_only_keyring_lookup_falls_back_to_login(
        self, runner, mock_get_idp_url, mock_auth_server, args
    ):
        with (
            patch("cloudsmith_cli.core.keyring.get_access_token", lambda host: None),
            patch(
                "cloudsmith_cli.cli.commands.auth._renew_existing_sso_session",
                wraps=_renew_existing_sso_session,
            ),
        ):
            result = runner.invoke(
                main,
                ["auth", "-w", "acme", "--no-browser", *args],
                catch_exceptions=False,
            )

        assert result.exit_code == 0, result.output
        mock_auth_server.assert_called_once()

    def test_throttled_renewal_falls_back_to_browser_login(
        self, runner, mock_get_idp_url, mock_auth_server
    ) -> None:
        renewal = SsoRenewalResult(
            status=SsoRenewalStatus.FAILED,
            error=ApiException(429, detail="Request was throttled."),
        )
        with (
            patch(
                "cloudsmith_cli.cli.commands.auth.renew_sso_session",
                return_value=renewal,
            ),
            patch(
                "cloudsmith_cli.cli.commands.auth._renew_existing_sso_session",
                wraps=_renew_existing_sso_session,
            ),
        ):
            result = runner.invoke(authenticate, ["-w", "acme", "--no-browser"])

        assert result.exit_code == 0, result.output
        assert "Your Workspace's SAML IDP URL is" in result.output
        mock_auth_server.assert_called_once()


class TestBrowserFallback:
    """Tests for graceful handling of webbrowser.open() failures."""

    def test_webbrowser_error_does_not_crash(
        self,
        runner,
        mock_saml_session,
        mock_get_idp_url,
        mock_webbrowser,
        mock_auth_server,
    ):
        """Verify a webbrowser.Error from webbrowser.open() doesn't crash the command."""
        mock_webbrowser.open.side_effect = webbrowser.Error("no runnable browser found")

        result = runner.invoke(
            main,
            ["authenticate", "--owner", "testorg"],
            catch_exceptions=False,
        )

        assert result.exit_code == 0
        assert "Couldn't open a browser automatically" in result.output
        mock_webbrowser.open.assert_called_once_with("https://idp.example.com/saml")
        mock_auth_server.assert_called_once()
        mock_auth_server.return_value.wait_for_callback.assert_called_once()

    def test_false_return_from_open_uses_manual_fallback(
        self,
        runner,
        mock_saml_session,
        mock_get_idp_url,
        mock_webbrowser,
        mock_auth_server,
    ):
        """Verify a false return from webbrowser.open() uses the manual fallback."""
        mock_webbrowser.open.return_value = False

        result = runner.invoke(
            main,
            ["auth", "--owner", "testorg"],
            catch_exceptions=False,
        )

        assert result.exit_code == 0
        assert "Couldn't open a browser automatically" in result.output
        mock_webbrowser.open.assert_called_once_with("https://idp.example.com/saml")
        mock_auth_server.return_value.wait_for_callback.assert_called_once()

    def test_generic_exception_from_open_does_not_crash(
        self,
        runner,
        mock_saml_session,
        mock_get_idp_url,
        mock_webbrowser,
        mock_auth_server,
    ):
        """Verify any unexpected exception from webbrowser.open() also degrades gracefully."""
        mock_webbrowser.open.side_effect = RuntimeError("platform-specific failure")

        result = runner.invoke(
            main,
            ["auth", "--owner", "testorg"],
            catch_exceptions=False,
        )

        assert result.exit_code == 0
        assert "Couldn't open a browser automatically" in result.output
        mock_auth_server.assert_called_once()
        mock_auth_server.return_value.wait_for_callback.assert_called_once()


class TestNoBrowserFlag:
    """Tests for the --no-browser flag."""

    def test_no_browser_skips_webbrowser_open(
        self,
        runner,
        mock_saml_session,
        mock_get_idp_url,
        mock_webbrowser,
        mock_auth_server,
    ):
        """Verify --no-browser never calls webbrowser.open()."""
        result = runner.invoke(
            main,
            ["auth", "--owner", "testorg", "--no-browser"],
            catch_exceptions=False,
        )

        assert result.exit_code == 0
        mock_webbrowser.open.assert_not_called()
        assert "Skipping automatic browser launch" in result.output
        assert "Opening your Workspace's SAML IDP URL" not in result.output
        assert "Your Workspace's SAML IDP URL is:" in result.output
        mock_auth_server.assert_called_once()
        mock_auth_server.return_value.wait_for_callback.assert_called_once()


class TestRequestApiKeyFlag:
    """Tests for the --request-api-key flag."""

    def test_request_api_key_creates_new_token(
        self,
        runner,
        mock_saml_session,
        mock_get_idp_url,
        mock_webbrowser,
        mock_auth_server,
    ):
        """Verify --request-api-key creates a new token and outputs only the key to stdout."""
        mock_token = MockToken(
            key="ck_test123456",
            created="2026-02-06T00:00:00Z",
            slug_perm="test-token",
        )

        with patch("cloudsmith_cli.cli.commands.auth.request_api_key") as mock_request:
            mock_request.return_value = mock_token
            result = runner.invoke(
                authenticate,
                ["--owner", "testorg", "--request-api-key"],
                catch_exceptions=False,
            )

        assert result.exit_code == 0
        # The last line of output should be the raw token key
        output_lines = result.output.strip().split("\n")
        assert output_lines[-1] == "ck_test123456"
        mock_request.assert_called_once()

    def test_request_api_key_json_output(
        self,
        runner,
        mock_saml_session,
        mock_get_idp_url,
        mock_webbrowser,
        mock_auth_server,
    ):
        """Verify --request-api-key with --output-format json outputs JSON."""
        mock_token = MockToken(
            key="ck_test123456",
            created="2026-02-06T00:00:00Z",
            slug_perm="test-token",
        )

        with patch("cloudsmith_cli.cli.commands.auth.request_api_key") as mock_request:
            mock_request.return_value = mock_token
            result = runner.invoke(
                authenticate,
                ["--owner", "testorg", "--request-api-key", "--output-format", "json"],
                catch_exceptions=False,
            )

        assert result.exit_code == 0
        # Should contain JSON data structure
        assert '"data"' in result.output
        assert '"key"' in result.output
        assert "ck_test123456" in result.output

    def test_request_api_key_mutual_exclusion_with_token(
        self,
        runner,
        mock_saml_session,
        mock_get_idp_url,
        mock_webbrowser,
        mock_auth_server,
    ):
        """Verify --request-api-key cannot be used with --token."""
        result = runner.invoke(
            authenticate,
            ["--owner", "testorg", "--request-api-key", "--token"],
            catch_exceptions=False,
        )

        assert result.exit_code != 0
        assert (
            "--request-api-key cannot be used with --token or --force" in result.output
        )

    def test_request_api_key_mutual_exclusion_with_force(
        self,
        runner,
        mock_saml_session,
        mock_get_idp_url,
        mock_webbrowser,
        mock_auth_server,
    ):
        """Verify --request-api-key cannot be used with --force."""
        result = runner.invoke(
            authenticate,
            ["--owner", "testorg", "--request-api-key", "--force"],
            catch_exceptions=False,
        )

        assert result.exit_code != 0
        assert (
            "--request-api-key cannot be used with --token or --force" in result.output
        )

    def test_request_api_key_with_save_config(
        self,
        runner,
        mock_saml_session,
        mock_get_idp_url,
        mock_webbrowser,
        mock_auth_server,
    ):
        """Verify --request-api-key with --save-config passes save_config=True."""
        mock_token = MockToken(
            key="ck_test123456",
            created="2026-02-06T00:00:00Z",
            slug_perm="test-token",
        )

        with patch("cloudsmith_cli.cli.commands.auth.request_api_key") as mock_request:
            mock_request.return_value = mock_token
            result = runner.invoke(
                authenticate,
                ["--owner", "testorg", "--request-api-key", "--save-config"],
                catch_exceptions=False,
            )

        assert result.exit_code == 0
        # Verify save_config was passed
        mock_request.assert_called_once()
        call_kwargs = mock_request.call_args.kwargs
        assert call_kwargs.get("save_config") is True

    def test_request_api_key_enables_token_creation_on_webserver(
        self,
        runner,
        mock_saml_session,
        mock_get_idp_url,
        mock_webbrowser,
        mock_auth_server,
    ):
        """Verify --request-api-key sets refresh_api_on_success=True on webserver."""
        mock_token = MockToken(
            key="ck_test123456",
            created="2026-02-06T00:00:00Z",
            slug_perm="test-token",
        )

        with patch("cloudsmith_cli.cli.commands.auth.request_api_key") as mock_request:
            mock_request.return_value = mock_token
            runner.invoke(
                authenticate,
                ["--owner", "testorg", "--request-api-key"],
                catch_exceptions=False,
            )

        # Verify AuthenticationWebServer was called with refresh_api_on_success=True
        mock_auth_server.assert_called_once()
        call_kwargs = mock_auth_server.call_args.kwargs
        assert call_kwargs.get("refresh_api_on_success") is True

    def test_request_api_key_failure_returns_nonzero_exit(
        self,
        runner,
        mock_saml_session,
        mock_get_idp_url,
        mock_webbrowser,
        mock_auth_server,
    ):
        """Verify --request-api-key exits non-zero when token retrieval fails."""
        with patch("cloudsmith_cli.cli.commands.auth.request_api_key") as mock_request:
            mock_request.return_value = None
            result = runner.invoke(
                authenticate,
                ["--owner", "testorg", "--request-api-key"],
                catch_exceptions=True,
            )

        assert result.exit_code != 0
        assert "Failed to retrieve API token" in result.output


class TestAuthFailureOutputModes:
    """Tests for auth error routing in default and JSON modes."""

    def test_json_mode_writes_error_json_to_stdout(
        self,
        runner,
        mock_saml_session,
        mock_get_idp_url,
        mock_webbrowser,
        mock_auth_server,
    ):
        """Verify auth failures in -F json emit only JSON on stdout."""
        mock_auth_server.return_value.wait_for_callback.side_effect = ApiException(
            422, detail="Invalid input."
        )

        result = runner.invoke(
            main,
            ["auth", "--owner", "testorg", "-F", "json"],
            catch_exceptions=False,
        )

        payload = json.loads(result.stdout)
        assert payload["detail"] == "Invalid input."
        assert payload["meta"]["code"] == 422
        assert "Beginning authentication for the testorg Workspace" in result.stderr
        assert "Beginning authentication for the testorg org" not in result.stdout


@pytest.mark.usefixtures(
    "mock_saml_session", "mock_get_idp_url", "mock_webbrowser", "mock_auth_server"
)
class TestSavesWorkspace:
    """Tests that a SAML login saves the Workspace to the selected profile."""

    def test_creates_default_config_with_workspace(self, runner, telemetry_config_dir):
        result = runner.invoke(authenticate, ["-w", "acme"], catch_exceptions=False)

        assert result.exit_code == 0, result.output
        config_path = telemetry_config_dir / "config.ini"
        assert "\nworkspace = acme\n" in config_path.read_text()
        assert f"Saved the acme Workspace to {config_path}" in result.output

    def test_adds_profile_section_and_keeps_default(self, runner, telemetry_config_dir):
        config_path = telemetry_config_dir / "config.ini"
        config_path.write_text("# mine\n[default]\nworkspace = other\n")

        result = runner.invoke(
            authenticate, ["-w", "acme", "-P", "staging"], catch_exceptions=False
        )

        assert result.exit_code == 0, result.output
        assert config_path.read_text() == (
            "# mine\n[default]\nworkspace = other\n\n"
            "[profile:staging]\nworkspace = acme\n"
        )

    def test_replaces_workspace_in_profile_section(self, runner, telemetry_config_dir):
        config_path = telemetry_config_dir / "config.ini"
        config_path.write_text(
            "[default]\nworkspace = other\n\n"
            "[profile:staging]\napi_host = https://api.example.com\nworkspace = old\n"
        )

        result = runner.invoke(
            authenticate, ["-w", "acme", "-P", "staging"], catch_exceptions=False
        )

        assert result.exit_code == 0, result.output
        assert config_path.read_text() == (
            "[default]\nworkspace = other\n\n"
            "[profile:staging]\napi_host = https://api.example.com\nworkspace = acme\n"
        )

    def test_replaces_workspace_after_header_comment(
        self, runner, telemetry_config_dir
    ):
        config_path = telemetry_config_dir / "config.ini"
        config_path.write_text("[default] # mine\nworkspace = other\n")

        result = runner.invoke(authenticate, ["-w", "acme"], catch_exceptions=False)

        assert result.exit_code == 0, result.output
        assert config_path.read_text() == "[default] # mine\nworkspace = acme\n"

    def test_saves_to_explicit_config_directory(
        self, runner, telemetry_config_dir, tmp_path
    ):
        user_config = telemetry_config_dir / "config.ini"
        user_config.write_text("[default]\nworkspace = other\n")

        result = runner.invoke(
            authenticate, ["-w", "acme", "-C", str(tmp_path)], catch_exceptions=False
        )

        assert result.exit_code == 0, result.output
        assert "\nworkspace = acme\n" in (tmp_path / "config.ini").read_text()
        assert user_config.read_text() == "[default]\nworkspace = other\n"

    def test_same_workspace_is_not_saved_again(self, runner, telemetry_config_dir):
        config_path = telemetry_config_dir / "config.ini"
        config_path.write_text("[default]\nworkspace=acme\n")

        result = runner.invoke(authenticate, ["-w", "acme"], catch_exceptions=False)

        assert result.exit_code == 0, result.output
        assert config_path.read_text() == "[default]\nworkspace=acme\n"
        assert "Saved the acme Workspace" not in result.output

    def test_warns_when_section_cannot_change(self, runner, telemetry_config_dir):
        config_path = telemetry_config_dir / "config.ini"
        config_path.write_text("[default]\n  workspace = other\n")

        result = runner.invoke(authenticate, ["-w", "acme"], catch_exceptions=False)

        assert result.exit_code == 0, result.output
        assert config_path.read_text() == "[default]\n  workspace = other\n"
        assert "Could not save the acme Workspace" in result.output

    def test_failed_login_does_not_save_workspace(
        self, runner, telemetry_config_dir, mock_auth_server
    ):
        mock_auth_server.return_value.sso_access_token = None

        result = runner.invoke(authenticate, ["-w", "acme"], catch_exceptions=False)

        assert result.exit_code == 0, result.output
        assert not (telemetry_config_dir / "config.ini").exists()
