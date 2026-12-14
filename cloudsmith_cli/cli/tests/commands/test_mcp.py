import asyncio
import json
import os
import stat
import subprocess
import sys
from pathlib import Path
from unittest.mock import patch

import cloudsmith_api
import httpx2
import pytest
from click.testing import CliRunner

from ....cli.commands.mcp import (
    _atomic_write_json,
    _configure_claude_code,
    _get_server_config,
    _safe_update_json,
    configure,
    configure_client,
    detect_available_clients,
    list_groups,
    list_tools,
    start,
)
from ....core.api.exceptions import ApiException
from ....core.mcp.data import OpenAPITool
from ....core.mcp.server import CustomFastMCP, DynamicMCPServer
from ....core.version import get_version as get_cli_version


class TestMCPListToolsCommand:
    def test_list_tools_command_basic(self, runner):
        """Test that list_tools command returns available tools."""
        # Mock tools data
        mock_tools = {
            "repos_list": OpenAPITool(
                name="repos_list",
                description="List repositories",
                method="GET",
                path="/repos/",
                parameters={"type": "object", "properties": {}, "required": []},
                base_url="https://api.cloudsmith.io",
                query_filter=None,
            ),
            "packages_list": OpenAPITool(
                name="packages_list",
                description="List packages",
                method="GET",
                path="/packages/",
                parameters={"type": "object", "properties": {}, "required": []},
                base_url="https://api.cloudsmith.io",
                query_filter=None,
            ),
        }

        with patch(
            "cloudsmith_cli.core.mcp.server.DynamicMCPServer.list_tools"
        ) as list_tools_mock:
            list_tools_mock.return_value = mock_tools
            result = runner.invoke(list_tools, catch_exceptions=False)

        assert result.exit_code == 0
        assert "repos_list" in result.output
        assert "packages_list" in result.output
        assert "List repositories" in result.output
        assert "List packages" in result.output
        assert "Warning" not in result.stderr
        list_tools_mock.assert_called_once()

    def test_list_tools_command_with_filtering(self, runner):
        """Test that list_tools command respects filtering configuration."""
        # Mock tools data - simulating filtered results
        mock_tools = {
            "repos_list": OpenAPITool(
                name="repos_list",
                description="List repositories",
                method="GET",
                path="/repos/",
                parameters={"type": "object", "properties": {}, "required": []},
                base_url="https://api.cloudsmith.io",
                query_filter=None,
            ),
        }

        with patch(
            "cloudsmith_cli.core.mcp.server.DynamicMCPServer.list_tools"
        ) as list_tools_mock:
            list_tools_mock.return_value = mock_tools
            result = runner.invoke(list_tools, catch_exceptions=False)

        assert result.exit_code == 0
        assert "repos_list" in result.output
        # Verify that filtered tools are not in the output
        assert "packages_list" not in result.output
        list_tools_mock.assert_called_once()

    def test_list_tools_command_json_output(self, runner):
        """Test that list_tools command can output JSON format."""
        mock_tools = {
            "repos_list": OpenAPITool(
                name="repos_list",
                description="List repositories",
                method="GET",
                path="/repos/",
                parameters={"type": "object", "properties": {}, "required": []},
                base_url="https://api.cloudsmith.io",
                query_filter=None,
            ),
        }

        with patch(
            "cloudsmith_cli.core.mcp.server.DynamicMCPServer.list_tools"
        ) as list_tools_mock:
            list_tools_mock.return_value = mock_tools
            result = runner.invoke(
                list_tools, ["--output-format", "json"], catch_exceptions=False
            )

        assert result.exit_code == 0
        # JSON output should contain structured data
        assert '"name":' in result.output or '"name": "repos_list"' in result.output
        list_tools_mock.assert_called_once()

    def test_list_tools_command_empty(self, runner):
        """Test that list_tools command handles empty tool list."""
        mock_tools = {}

        with patch(
            "cloudsmith_cli.core.mcp.server.DynamicMCPServer.list_tools"
        ) as list_tools_mock:
            list_tools_mock.return_value = mock_tools
            result = runner.invoke(list_tools, catch_exceptions=False)

        assert result.exit_code == 0
        assert "0 tools visible" in result.output
        list_tools_mock.assert_called_once()


class TestMCPListGroupsCommand:
    def test_list_groups_command_basic(self, runner):
        """Test that list_groups command returns available tool groups."""
        # Mock groups data
        mock_groups = {
            "repos": ["repos_list", "repos_create", "repos_delete"],
            "packages": ["packages_list", "packages_read", "packages_delete"],
            "orgs": ["orgs_list", "orgs_read"],
        }

        with patch(
            "cloudsmith_cli.core.mcp.server.DynamicMCPServer.list_groups"
        ) as list_groups_mock:
            list_groups_mock.return_value = mock_groups
            result = runner.invoke(list_groups, catch_exceptions=False)

        assert result.exit_code == 0
        assert "repos" in result.output
        assert "packages" in result.output
        assert "orgs" in result.output
        # Check tool counts are displayed
        assert "3" in result.output  # repos has 3 tools
        assert "2" in result.output  # orgs has 2 tools
        list_groups_mock.assert_called_once()

    def test_list_groups_command_with_filtering(self, runner):
        """Test that list_groups command respects filtering configuration."""
        # Mock groups data - simulating filtered results with only repos group
        mock_groups = {
            "repos": ["repos_list", "repos_create"],
        }

        with patch(
            "cloudsmith_cli.core.mcp.server.DynamicMCPServer.list_groups"
        ) as list_groups_mock:
            list_groups_mock.return_value = mock_groups
            result = runner.invoke(list_groups, catch_exceptions=False)

        assert result.exit_code == 0
        assert "repos" in result.output
        # Verify that filtered groups are not in the output
        assert "packages" not in result.output
        assert "orgs" not in result.output
        list_groups_mock.assert_called_once()

    def test_list_groups_command_json_output(self, runner):
        """Test that list_groups command can output JSON format."""
        mock_groups = {
            "repos": ["repos_list", "repos_create"],
            "packages": ["packages_list"],
        }

        with patch(
            "cloudsmith_cli.core.mcp.server.DynamicMCPServer.list_groups"
        ) as list_groups_mock:
            list_groups_mock.return_value = mock_groups
            result = runner.invoke(
                list_groups, ["--output-format", "json"], catch_exceptions=False
            )

        assert result.exit_code == 0
        # JSON output should contain structured data
        assert '"name":' in result.output or '"name": "repos"' in result.output
        assert '"tools":' in result.output
        list_groups_mock.assert_called_once()

    def test_list_groups_command_empty(self, runner):
        """Test that list_groups command handles empty group list."""
        mock_groups = {}

        with patch(
            "cloudsmith_cli.core.mcp.server.DynamicMCPServer.list_groups"
        ) as list_groups_mock:
            list_groups_mock.return_value = mock_groups
            result = runner.invoke(list_groups, catch_exceptions=False)

        assert result.exit_code == 0
        assert "0 groups visible" in result.output
        list_groups_mock.assert_called_once()

    def test_list_groups_command_with_many_tools(self, runner):
        """Test that list_groups command shows sample tools for groups with many tools."""
        # Mock a group with more than 3 tools to test the "... (+N more)" feature
        mock_groups = {
            "repos": [
                "repos_list",
                "repos_create",
                "repos_read",
                "repos_update",
                "repos_delete",
            ],
        }

        with patch(
            "cloudsmith_cli.core.mcp.server.DynamicMCPServer.list_groups"
        ) as list_groups_mock:
            list_groups_mock.return_value = mock_groups
            result = runner.invoke(list_groups, catch_exceptions=False)

        assert result.exit_code == 0
        assert "repos" in result.output
        assert "5" in result.output  # Total count of tools
        # Should show "... (+2 more)" since it only displays first 3
        assert "+2 more" in result.output
        list_groups_mock.assert_called_once()


class TestMCPSpecLoadErrors:
    @pytest.fixture(autouse=True)
    def isolated_cli(self, monkeypatch, tmp_path, telemetry_config_dir):
        monkeypatch.setenv("HOME", str(tmp_path))
        monkeypatch.chdir(tmp_path)
        monkeypatch.setenv("CLOUDSMITH_NO_KEYRING", "1")
        for name in ("CLOUDSMITH_CONFIG_FILE", "CLOUDSMITH_CREDENTIALS_FILE"):
            monkeypatch.delenv(name, raising=False)

    @staticmethod
    def _api_replies(handler):
        return patch(
            "cloudsmith_cli.core.mcp.server.create_http_client",
            return_value=httpx2.AsyncClient(transport=httpx2.MockTransport(handler)),
        )

    @staticmethod
    def _unauthorized(_request):
        return httpx2.Response(401, json={"detail": "Invalid token."})

    def test_list_tools_shows_auth_error(self, runner):
        with self._api_replies(self._unauthorized):
            result = runner.invoke(list_tools, ["-k", "badkey"])

        assert result.exit_code == 401
        assert "Failed to load the Cloudsmith API schema!" in result.stdout
        assert "Detail: Invalid token." in result.stdout
        assert "Hint: This usually means your API key is invalid" in result.stdout

    def test_list_tools_prints_json_auth_error(self, runner):
        with self._api_replies(self._unauthorized):
            result = runner.invoke(list_tools, ["-k", "badkey", "-F", "json"])

        assert result.exit_code == 401
        error = json.loads(result.stdout)
        assert error["detail"] == "Invalid token."
        assert error["meta"]["code"] == 401

    def test_start_writes_auth_error_to_stderr_only(self, runner):
        with self._api_replies(self._unauthorized):
            result = runner.invoke(start)

        assert result.exit_code == 401
        assert result.stdout == ""
        assert "Detail: Invalid token." in result.stderr

    def test_connection_error_becomes_api_exception(self):
        def refuse(request):
            raise httpx2.ConnectError("Connection refused", request=request)

        api_config = cloudsmith_api.Configuration()
        api_config.host = "https://api.cloudsmith.io"
        api_config.headers = {}
        server = DynamicMCPServer(api_config=api_config)

        with self._api_replies(refuse), pytest.raises(ApiException) as exc_info:
            server.list_tools()

        assert exc_info.value.status == 0
        assert exc_info.value.detail == "ConnectError: Connection refused"


class TestMCPHiddenToolsWarning:
    @pytest.mark.parametrize(
        ("command", "fix"),
        [
            (
                start,
                "Fix: add `--allow-destructive-tools` to the `cloudsmith mcp start` "
                "arguments in your MCP client configuration, "
                "then restart the MCP client",
            ),
            (
                list_tools,
                "Fix: repeat the same command with `--allow-destructive-tools`, keeping your other options",
            ),
            (
                list_groups,
                "Fix: repeat the same command with `--allow-destructive-tools`, keeping your other options",
            ),
        ],
    )
    def test_warns_on_stderr_about_hidden_allowlisted_tools(self, runner, command, fix):
        def hide_tools(server):
            server.hidden_allowlisted_tools.extend(["repos_create", "user_tokens_list"])

        with (
            patch.object(
                DynamicMCPServer,
                "load_openapi_spec",
                autospec=True,
                side_effect=hide_tools,
            ),
            patch.object(CustomFastMCP, "run"),
        ):
            result = runner.invoke(command, catch_exceptions=False)

        warning = (
            "Warning: 2 tools in your MCP allowlist are hidden without "
            "--allow-destructive-tools: repos_create, user_tokens_list"
        )
        assert f"{warning}\n{fix}\n" in result.stderr
        assert "allowlist" not in result.stdout


MUTATING_SPEC = {
    "paths": {
        "/repos/": {
            "get": {"operationId": "repos_list"},
            "post": {"operationId": "repos_create"},
        },
        "/user/self/": {"get": {"operationId": "user_self"}},
        "/repos/{owner}/{identifier}/privileges": {
            "put": {"operationId": "repos_privileges_update"},
            "patch": {"operationId": "repos_privileges_partial_update"},
        },
        "/packages/{owner}/{repo}/{identifier}/": {
            "delete": {"operationId": "packages_delete"},
        },
        "/orgs/{org}/members/{member}/remove/": {
            "get": {"operationId": "orgs_members_remove"},
        },
        "/webhooks/{owner}/{repo}/": {
            "get": {"operationId": "webhooks_list"},
            "post": {"operationId": "webhooks_create"},
        },
        "/user/tokens/": {"get": {"operationId": "user_tokens_list"}},
    }
}
READ_ONLY_TOOLS = {"repos_list", "user_self"}
DISABLED_GROUP_TOOLS = {"webhooks_list", "webhooks_create", "user_tokens_list"}
WRITE_TOOLS = {
    "repos_create",
    "repos_privileges_update",
    "repos_privileges_partial_update",
    "packages_delete",
    "orgs_members_remove",
}


def _server_from_spec(spec: dict, *, v2_spec=None, **server_kwargs) -> DynamicMCPServer:
    api_config = cloudsmith_api.Configuration()
    api_config.host = "https://api.cloudsmith.io"
    api_config.headers = {}
    server = DynamicMCPServer(api_config=api_config, **server_kwargs)

    def handler(request: httpx2.Request) -> httpx2.Response:
        is_v2 = "/v2/" in str(request.url)
        return httpx2.Response(200, json=(v2_spec or {"paths": {}}) if is_v2 else spec)

    with (
        patch("cloudsmith_cli.core.mcp.server.create_ssl_context", return_value=True),
        patch(
            "cloudsmith_cli.core.mcp.server.create_http_client",
            return_value=httpx2.AsyncClient(transport=httpx2.MockTransport(handler)),
        ),
    ):
        asyncio.run(server.load_openapi_spec())
    return server


class TestMCPServerDynamicToolGeneration:
    def test_server_generates_tools_from_openapi_spec(self):
        """Test that MCP server dynamically creates tools from OpenAPI spec."""
        # Create a minimal OpenAPI spec
        mock_openapi_spec = {
            "paths": {
                "/repos/": {
                    "get": {
                        "operationId": "repos_list",
                        "summary": "List all repositories",
                        "parameters": [
                            {
                                "name": "page",
                                "in": "query",
                                "type": "integer",
                                "description": "Page number",
                            }
                        ],
                    }
                },
                "/repos/{owner}/{identifier}/": {
                    "parameters": [
                        {
                            "name": "owner",
                            "in": "path",
                            "required": True,
                            "type": "string",
                        },
                        {
                            "name": "identifier",
                            "in": "path",
                            "required": True,
                            "type": "string",
                        },
                    ],
                    "get": {
                        "operationId": "repos_read",
                        "summary": "Get a specific repository",
                    },
                },
            }
        }

        server = _server_from_spec(mock_openapi_spec, force_all_tools=True)

        # Verify tools were created
        assert len(server.tools) == 2
        assert "repos_list" in server.tools
        assert "repos_read" in server.tools

        # Verify tool details
        repos_list_tool = server.tools["repos_list"]
        assert repos_list_tool.name == "repos_list"
        assert repos_list_tool.description == "List all repositories"
        assert repos_list_tool.method == "GET"
        assert repos_list_tool.path == "/repos/"

    def test_server_respects_tool_filtering(self):
        """Test that MCP server filters tools based on configuration."""
        # Create a simple OpenAPI spec
        mock_openapi_spec = {
            "paths": {
                "/repos/": {
                    "get": {
                        "operationId": "repos_list",
                        "summary": "List repositories",
                    }
                },
                "/packages/": {
                    "get": {
                        "operationId": "packages_list",
                        "summary": "List packages",
                    }
                },
            }
        }

        # Create server with filtering - only allow repos group
        server = _server_from_spec(mock_openapi_spec, allowed_tool_groups=["repos"])

        # Verify only repos tools were created
        assert len(server.tools) == 1
        assert "repos_list" in server.tools
        assert "packages_list" not in server.tools

    @pytest.mark.parametrize(
        ("server_kwargs", "expected_tools", "expected_hidden"),
        [
            ({}, READ_ONLY_TOOLS, set()),
            (
                {"allowed_tool_groups": ["repos"]},
                {"repos_list"},
                {
                    "repos_create",
                    "repos_privileges_update",
                    "repos_privileges_partial_update",
                },
            ),
            ({"allowed_tools": ["user_tokens_list"]}, set(), {"user_tokens_list"}),
            ({"force_all_tools": True}, READ_ONLY_TOOLS | {"webhooks_list"}, set()),
            (
                {"force_all_tools": True, "allow_destructive_tools": True},
                READ_ONLY_TOOLS | WRITE_TOOLS | DISABLED_GROUP_TOOLS,
                set(),
            ),
        ],
    )
    def test_tool_flags_select_listed_and_hidden_tools(
        self, server_kwargs, expected_tools, expected_hidden
    ):
        server = _server_from_spec(MUTATING_SPEC, **server_kwargs)

        assert set(server.tools) == expected_tools
        assert set(server.hidden_allowlisted_tools) == expected_hidden

    def test_reads_returning_credentials_require_opt_in_across_both_specs(self):
        # GET responses in the published v1 and v2 specs. A webhook's
        # secret_header is a header name, and the decision list is a summary.
        v1 = {
            "entitlements_read",  # RepositoryToken.token
            "orgs_services_list",  # Service.key
            "repos_upstream_maven_read",  # MavenUpstream.auth_secret
            "user_tokens_list",  # UserAuthenticationToken.key
        }
        # The full PolicyDecisionLog can contain a nested
        # PolicyHuggingfaceEvalResult.verify_token.
        v2 = {
            "workspaces_policies_simulate_list",
            "workspaces_policies_decision_logs_v1_retrieve",
        }
        safe = {"webhooks_list", "workspaces_policies_decision_logs_v1_list"}

        def spec(names):
            return {
                "paths": {
                    f"/{name}/": {"get": {"operationId": name}}
                    for name in sorted(names)
                }
            }

        def discover(**options):
            return _server_from_spec(
                spec(v1 | {"webhooks_list"}),
                v2_spec=spec(v2 | {"workspaces_policies_decision_logs_v1_list"}),
                **options,
            )

        assert set(discover(force_all_tools=True).tools) == safe
        allowed = v1 | v2 | safe
        restricted = discover(allowed_tools=allowed)
        assert set(restricted.tools) == safe
        assert set(restricted.hidden_allowlisted_tools) == v1 | v2
        opted_in = discover(allowed_tools=allowed, allow_destructive_tools=True)
        assert set(opted_in.tools) == allowed

    def test_destructive_opt_in_marks_write_tools_destructive(self):
        server = _server_from_spec(MUTATING_SPEC, allow_destructive_tools=True)

        tools = asyncio.run(server.mcp.list_tools())
        destructive = {tool.name for tool in tools if tool.annotations.destructive_hint}
        read_only = {tool.name for tool in tools if tool.annotations.read_only_hint}
        assert destructive == WRITE_TOOLS
        assert read_only == READ_ONLY_TOOLS

    def test_server_reports_cli_version(self):
        import cloudsmith_api

        api_config = cloudsmith_api.Configuration()
        api_config.host = "https://api.cloudsmith.io"

        server = DynamicMCPServer(api_config=api_config)

        assert server.mcp.version
        assert server.mcp.version == get_cli_version()


class TestMCPServerLoadOpenAPISpec:
    def test_tool_urls_include_api_version(self):
        api_config = cloudsmith_api.Configuration()
        api_config.host = "https://api.cloudsmith.io"
        api_config.headers = {}
        server = DynamicMCPServer(api_config=api_config, force_all_tools=True)

        def handler(request):
            version = "v2" if "/v2/" in str(request.url) else "v1"
            spec = {"paths": {"/repos/": {"get": {"operationId": f"{version}_list"}}}}
            return httpx2.Response(200, json=spec)

        with patch(
            "cloudsmith_cli.core.mcp.server.create_http_client",
            return_value=httpx2.AsyncClient(transport=httpx2.MockTransport(handler)),
        ):
            asyncio.run(server.load_openapi_spec())

        assert server.tools["v1_list"].base_url == "https://api.cloudsmith.io/v1"
        assert server.tools["v2_list"].base_url == "https://api.cloudsmith.io/v2"


class TestMCPServerPathParameters:
    @staticmethod
    def _request_url(key: str, value: str) -> str:
        api_config = cloudsmith_api.Configuration()
        api_config.host = "https://api.cloudsmith.io"
        tool = OpenAPITool(
            name="packages_read",
            description="Get a package",
            method="GET",
            path="/packages/{" + key + "}/",
            parameters={"properties": {key: {"type": "string"}}},
            base_url="https://api.cloudsmith.io/v1",
            query_filter=None,
        )
        url, _, _ = DynamicMCPServer(api_config=api_config)._get_request_params(
            tool.base_url + tool.path, tool, {key: value}
        )
        return url

    def test_path_parameter_is_percent_encoded(self):
        assert self._request_url("identifier", "name?a=1#%2e") == (
            "https://api.cloudsmith.io/v1/packages/name%3Fa%3D1%23%252e/"
        )

    def test_package_name_can_contain_a_slash(self):
        assert self._request_url("package_name", "@scope/name") == (
            "https://api.cloudsmith.io/v1/packages/%40scope%2Fname/"
        )

    @pytest.mark.parametrize(
        "key, value, expected_form",
        [
            (
                "identifier",
                "repo/gpg",
                "one path segment with no '/' that is not empty, '.' or '..'",
            ),
            (
                "package_name",
                "a/../b",
                "a package name with no empty, '.' or '..' part between '/'",
            ),
        ],
    )
    def test_path_parameter_that_changes_the_endpoint_is_rejected(
        self, key, value, expected_form
    ):
        with pytest.raises(ValueError) as exc_info:
            self._request_url(key, value)

        assert str(exc_info.value) == (
            f"Invalid value '{value}' for parameter '{key}'. Expected: {expected_form}"
        )


SERVER_CONFIG = {"command": "cloudsmith", "args": ["mcp", "start"]}


class TestMCPServerConfig:
    def test_frozen_executable_runs_mcp_directly(self):
        with (
            patch.object(sys, "frozen", True, create=True),
            patch.object(sys, "executable", "/opt/cloudsmith/cloudsmith"),
        ):
            assert _get_server_config("staging") == {
                "command": "/opt/cloudsmith/cloudsmith",
                "args": ["-P", "staging", "mcp", "start"],
            }

    def test_configure_keeps_tool_flags_in_start_args(self, runner, tmp_path):
        config_path = tmp_path / "mcp.json"
        with patch(
            "cloudsmith_cli.cli.commands.mcp.get_config_path",
            return_value=config_path,
        ):
            result = runner.invoke(
                configure, ["--client", "cursor", "-k", "x", "-a", "-D"]
            )

        assert result.exit_code == 0, result.output
        server_args = json.loads(config_path.read_text())["mcpServers"]["cloudsmith"][
            "args"
        ]
        assert server_args[-4:] == [
            "mcp",
            "start",
            "--all-tools",
            "--allow-destructive-tools",
        ]


class TestMCPConfigureClaudeCode:
    def test_user_scope_merges_into_existing_claude_json(self, tmp_path):
        claude_json = tmp_path / ".claude.json"
        existing = {
            "numStartups": 42,
            "mcpServers": {"other": {"command": "other-mcp"}},
            "projects": {"/some/path": {"lastSessionId": "abc"}},
        }
        claude_json.write_text(json.dumps(existing, indent=2))

        with patch("cloudsmith_cli.cli.commands.mcp.Path.home", return_value=tmp_path):
            assert _configure_claude_code("cloudsmith", SERVER_CONFIG, is_global=True)

        result = json.loads(claude_json.read_text())
        assert result["mcpServers"]["other"] == {"command": "other-mcp"}
        assert result["mcpServers"]["cloudsmith"] == SERVER_CONFIG
        assert result["numStartups"] == 42
        assert result["projects"] == existing["projects"]

    def test_user_scope_errors_when_claude_json_missing(self, tmp_path):
        with (
            patch("cloudsmith_cli.cli.commands.mcp.Path.home", return_value=tmp_path),
            pytest.raises(ValueError, match="Launch Claude Code at least once"),
        ):
            _configure_claude_code("cloudsmith", SERVER_CONFIG, is_global=True)

    def test_project_scope_writes_local_mcp_json(self, tmp_path, monkeypatch):
        monkeypatch.chdir(tmp_path)
        assert _configure_claude_code("cloudsmith", SERVER_CONFIG, is_global=False)

        local = tmp_path / ".mcp.json"
        assert local.exists()
        assert json.loads(local.read_text()) == {
            "mcpServers": {"cloudsmith": SERVER_CONFIG}
        }

    def test_project_scope_merges_into_existing_mcp_json(self, tmp_path, monkeypatch):
        monkeypatch.chdir(tmp_path)
        existing = {"mcpServers": {"other": {"command": "other-mcp"}}}
        (tmp_path / ".mcp.json").write_text(json.dumps(existing))

        _configure_claude_code("cloudsmith", SERVER_CONFIG, is_global=False)

        result = json.loads((tmp_path / ".mcp.json").read_text())
        assert result["mcpServers"]["other"] == {"command": "other-mcp"}
        assert result["mcpServers"]["cloudsmith"] == SERVER_CONFIG

    def test_configure_client_routes_claude_code_with_profile(self, tmp_path):
        (tmp_path / ".claude.json").write_text("{}")
        with patch("cloudsmith_cli.cli.commands.mcp.Path.home", return_value=tmp_path):
            configure_client(
                "claude-code", SERVER_CONFIG, is_global=True, profile="staging"
            )

        result = json.loads((tmp_path / ".claude.json").read_text())
        assert "cloudsmith-staging" in result["mcpServers"]

    def test_detect_available_clients_respects_claude_json_presence(self, tmp_path):
        # Real get_config_path for claude-code (resolves under the patched
        # home); None for everything else so this host's real configs don't
        # leak into the result.
        import cloudsmith_cli.cli.commands.mcp as mcp_module

        real_get_config_path = mcp_module.get_config_path

        def selective(client, is_global=True):
            if client == "claude-code":
                return real_get_config_path(client, is_global=is_global)
            return None

        with (
            patch("cloudsmith_cli.cli.commands.mcp.Path.home", return_value=tmp_path),
            patch(
                "cloudsmith_cli.cli.commands.mcp.get_config_path", side_effect=selective
            ),
        ):
            assert "claude-code" not in detect_available_clients()

            (tmp_path / ".claude.json").write_text("{}")
            assert "claude-code" in detect_available_clients()


class TestSafeWriteHelpers:
    def test_atomic_write_preserves_existing_file_mode(self, tmp_path):
        target = tmp_path / "config.json"
        target.write_text("{}")
        os.chmod(target, 0o600)

        _atomic_write_json(target, {"k": "v"})

        assert json.loads(target.read_text()) == {"k": "v"}
        assert stat.S_IMODE(target.stat().st_mode) == 0o600

    def test_atomic_write_creates_parent_directory(self, tmp_path):
        target = tmp_path / "nested" / "deeper" / "config.json"
        _atomic_write_json(target, {"k": "v"})
        assert json.loads(target.read_text()) == {"k": "v"}

    def test_atomic_write_cleans_up_tempfile_on_failure(self, tmp_path):
        target = tmp_path / "config.json"
        with (
            patch(
                "cloudsmith_cli.cli.commands.mcp.os.replace",
                side_effect=OSError("boom"),
            ),
            pytest.raises(OSError, match="boom"),
        ):
            _atomic_write_json(target, {"k": "v"})

        leftovers = [
            p for p in tmp_path.iterdir() if p.name.startswith(".config.json.")
        ]
        assert leftovers == []

    def test_safe_update_creates_file_when_missing(self, tmp_path):
        target = tmp_path / "config.json"
        _safe_update_json(target, lambda c: c.setdefault("a", []).append(1))
        assert json.loads(target.read_text()) == {"a": [1]}

    def test_atomic_write_follows_symlinks(self, tmp_path):
        real = tmp_path / "real" / "config.json"
        real.parent.mkdir()
        real.write_text(json.dumps({"existing": True}))
        link = tmp_path / "config.json"
        link.symlink_to(real)

        _atomic_write_json(link, {"k": "v"})

        assert link.is_symlink()
        assert link.readlink() == real
        assert json.loads(real.read_text()) == {"k": "v"}

    def test_safe_update_retries_on_concurrent_write(self, tmp_path):
        target = tmp_path / "config.json"
        target.write_text(json.dumps({"counter": 0}))

        calls = {"n": 0}

        def mutate(config):
            config["counter"] = config.get("counter", 0) + 1
            if calls["n"] == 0:
                # Simulate a concurrent writer landing between our read and
                # our pre-write mtime check. Bumping mtime explicitly so the
                # change is visible even on filesystems with coarse mtime.
                target.write_text(json.dumps({"counter": 99}))
                before = target.stat()
                os.utime(
                    target, ns=(before.st_atime_ns, before.st_mtime_ns + 1_000_000)
                )
            calls["n"] += 1

        _safe_update_json(target, mutate)

        # First attempt reads 0, racing writer lands 99, retry reads 99 and
        # increments to 100.
        assert json.loads(target.read_text())["counter"] == 100

    def test_safe_update_raises_after_max_retries(self, tmp_path):
        target = tmp_path / "config.json"
        target.write_text("{}")

        original_stat = Path.stat

        def always_racing(self, *args, **kwargs):
            result = original_stat(self, *args, **kwargs)
            if str(self) == str(target):
                # Bump the file on disk every time we observe it, so the
                # mtime check always fails.
                os.utime(target, ns=(result.st_atime_ns, result.st_mtime_ns + 1000))
            return result

        with (
            patch.object(Path, "stat", always_racing),
            pytest.raises(ValueError, match="another process keeps modifying"),
        ):
            _safe_update_json(target, lambda c: c, max_retries=2)

    def test_safe_update_raises_on_malformed_json(self, tmp_path):
        target = tmp_path / "config.json"
        target.write_text("{not valid json}")

        with pytest.raises(ValueError, match="Cannot parse config file"):
            _safe_update_json(target, lambda c: c)

    @pytest.mark.windows
    def test_safe_update_keeps_non_ascii_text(self, tmp_path):
        target = tmp_path / "config.json"
        target.write_text('{"note": "✓"}', encoding="utf-8")

        _safe_update_json(target, lambda c: c)

        assert json.loads(target.read_text(encoding="utf-8")) == {"note": "✓"}


class TestConfigureClientSafeWrite:
    """Other clients should now use the atomic safe-update path."""

    def test_writes_atomically_for_claude_desktop(self, tmp_path):
        config_path = tmp_path / "claude_desktop_config.json"
        with patch(
            "cloudsmith_cli.cli.commands.mcp.get_config_path",
            return_value=config_path,
        ):
            configure_client("claude", SERVER_CONFIG, is_global=True)

        assert json.loads(config_path.read_text()) == {
            "mcpServers": {"cloudsmith": SERVER_CONFIG}
        }

    def test_writes_vscode_key_for_vscode_client(self, tmp_path):
        config_path = tmp_path / "settings.json"
        config_path.write_text(json.dumps({"editor.fontSize": 14}))

        with patch(
            "cloudsmith_cli.cli.commands.mcp.get_config_path",
            return_value=config_path,
        ):
            configure_client("vscode", SERVER_CONFIG, is_global=True)

        result = json.loads(config_path.read_text())
        assert result["editor.fontSize"] == 14
        assert result["chat.mcp.servers"]["cloudsmith"] == SERVER_CONFIG


class TestMCPConfigureOutput:
    @pytest.mark.windows
    def test_configure_prints_on_cp1252_console(self, tmp_path):
        config_path = tmp_path / "mcp.json"
        with patch(
            "cloudsmith_cli.cli.commands.mcp.get_config_path",
            return_value=config_path,
        ):
            result = CliRunner(charset="cp1252").invoke(
                configure, ["--client", "cursor", "-k", "x"]
            )

        assert result.exit_code == 0, result.output
        assert "Configured Cursor" in result.stdout
        assert config_path.exists()


def test_server_stops_quietly_when_the_client_closes_stdout():
    """The stdio transport raises the closed pipe inside an ExceptionGroup."""
    code = """
import os
from unittest.mock import patch

import cloudsmith_api

from cloudsmith_cli.core.mcp.server import DynamicMCPServer

read_end, write_end = os.pipe()
os.close(read_end)
os.dup2(write_end, 1)
with patch.object(DynamicMCPServer, "load_openapi_spec"):
    DynamicMCPServer(api_config=cloudsmith_api.Configuration()).run()
"""
    initialize = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "initialize",
        "params": {
            "protocolVersion": "2025-06-18",
            "capabilities": {},
            "clientInfo": {"name": "test", "version": "1"},
        },
    }
    result = subprocess.run(
        [sys.executable, "-c", code],
        input=json.dumps(initialize) + "\n",
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 0, result.stderr
