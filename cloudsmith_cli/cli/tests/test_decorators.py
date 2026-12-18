from unittest.mock import patch

import click
import click.testing
import cloudsmith_api
import pytest
import truststore

from ...core import keyring as core_keyring
from ...core.api.exceptions import ApiException
from ...core.mcp.server import create_ssl_context
from ...core.session import create_requests_session
from ...core.telemetry_common import Mode, parse_mode
from ...core.tests.test_certificate_errors import certificate_error
from ...credential_helpers.domains import get_workspace_domains
from ...core.utils import get_data_path, read_file
from ..commands.main import main
from ..config import ConfigParam, ConfigSchema, Options
from ..decorators import (
    common_api_auth_options,
    common_cli_output_options,
    common_package_action_options,
    initialise_api,
    initialise_session,
    keyring_options,
    report_retry,
    resolve_credentials,
)


def test_report_retry_writes_to_stderr():
    @click.command()
    def command():
        click.echo('{"data": []}')
        report_retry(30, context="retry-after")

    result = click.testing.CliRunner().invoke(command, catch_exceptions=False)

    assert result.stdout == '{"data": []}\n'
    assert "Request was throttled (429)" in result.stderr


def test_report_retry_names_the_status_of_a_retry_after_wait():
    @click.command()
    def command():
        report_retry(30, context="retry-after", status=503)

    result = click.testing.CliRunner().invoke(command, catch_exceptions=False)

    assert "Request failed (503): Retrying after 30 second(s)" in result.stderr


def test_report_retry_announces_backoff_on_stderr():
    @click.command()
    def command():
        report_retry(4.0, context="backoff")

    result = click.testing.CliRunner().invoke(command, catch_exceptions=False)

    assert result.stdout == ""
    assert result.stderr == "\nRequest failed: retrying in 4 second(s) ...\n"


def _credential_command(name="example"):
    @click.command(name=name)
    @resolve_credentials
    def command(opts):
        click.echo("command ran")

    return command


def test_rejected_sso_session_continues_without_early_exception():
    def reject(context):
        context.keyring_refresh_failed = True
        context.keyring_refresh_rejected = True

    with patch(
        "cloudsmith_cli.cli.decorators.CredentialProviderChain.resolve",
        side_effect=reject,
    ):
        result = click.testing.CliRunner().invoke(_credential_command())

    assert result.exit_code == 0
    assert "Your SAML session has expired" in result.stderr
    assert "continuing without SAML authentication" in result.stderr
    assert result.stdout == "command ran\n"


def test_failed_saml_renewal_explains_the_certificate_error():
    def fail(context):
        context.keyring_refresh_failed = True
        context.keyring_refresh_error = certificate_error(
            85, "Missing Authority Key Identifier"
        )

    with patch(
        "cloudsmith_cli.cli.decorators.CredentialProviderChain.resolve",
        side_effect=fail,
    ):
        result = click.testing.CliRunner().invoke(_credential_command())

    assert "has expired: " in result.stderr
    assert "Missing Authority Key Identifier" in result.stderr
    assert "Hint: The TLS certificate failed a strict X.509 check" in result.stderr
    assert result.stdout == "command ran\n"


def test_package_action_without_skip_errors_raises_api_errors():
    @click.command()
    @common_package_action_options
    def command(**_kwargs):
        raise ApiException(status=400)

    with pytest.raises(ApiException):
        click.testing.CliRunner().invoke(command, catch_exceptions=False)


def test_skip_errors_help_does_not_name_copying():
    result = click.testing.CliRunner().invoke(main, ["mv", "--help"])

    assert "--skip-errors" in result.stdout
    assert "copying" not in result.stdout


@pytest.mark.parametrize("command_name", ["authenticate", "login"])
def test_auth_commands_skip_automatic_keyring_refresh(command_name):
    def resolve(context):
        assert context.skip_keyring_refresh is True

    with patch(
        "cloudsmith_cli.cli.decorators.CredentialProviderChain.resolve",
        side_effect=resolve,
    ):
        result = click.testing.CliRunner().invoke(
            _credential_command(name=command_name)
        )

    assert result.exit_code == 0
    assert result.stdout == "command ran\n"
    assert result.stderr == ""


@pytest.mark.parametrize(
    "args,env,config_value,expected",
    [
        ([], {}, None, True),
        (["--without-ssl-verify-strict"], {}, None, False),
        ([], {"CLOUDSMITH_SSL_VERIFY_STRICT": "0"}, None, False),
        ([], {}, "false", False),
        (["--ssl-verify-strict"], {}, "false", True),
    ],
)
def test_without_ssl_verify_strict(
    args, env, config_value, expected, telemetry_config_dir
):
    @click.command()
    @initialise_session
    def command(opts):
        pass

    opts = Options()
    if config_value is not None:
        config_file = telemetry_config_dir / "config.ini"
        config_file.write_text(f"[default]\nssl_verify_strict={config_value}\n")
        opts.load_config_file(str(config_file))

    with patch("cloudsmith_cli.core.session.create_requests_session") as create_session:
        result = click.testing.CliRunner().invoke(command, args, env=env, obj=opts)

    assert result.exit_code == 0, result.output
    assert create_session.call_args.kwargs["ssl_verify_strict"] is expected


@pytest.mark.parametrize(
    "args,env,config_value,expected",
    [
        ([], {}, None, False),
        (["--ssl-system-trust-store"], {}, None, True),
        ([], {"CLOUDSMITH_SSL_SYSTEM_TRUST_STORE": "1"}, None, True),
        ([], {}, "true", True),
        (["--without-ssl-system-trust-store"], {}, "true", False),
    ],
)
def test_ssl_system_trust_store(
    args, env, config_value, expected, telemetry_config_dir
):
    @click.command()
    @initialise_session
    def command(opts):
        pass

    opts = Options()
    if config_value is not None:
        config_file = telemetry_config_dir / "config.ini"
        config_file.write_text(f"[default]\nssl_system_trust_store={config_value}\n")
        opts.load_config_file(str(config_file))

    with patch("cloudsmith_cli.core.session.create_requests_session") as create_session:
        result = click.testing.CliRunner().invoke(command, args, env=env, obj=opts)

    assert result.exit_code == 0, result.output
    assert create_session.call_args.kwargs["ssl_system_trust_store"] is expected


@pytest.mark.parametrize(
    "args,env,configured,expected",
    [
        ([], {}, False, False),
        (["--without-ssl-verify"], {}, True, False),
        (["-S"], {}, True, False),
        (
            [],
            {"CLOUDSMITH_SSL_VERIFY": "1", "CLOUDSMITH_WITHOUT_API_SSL_VERIFY": "1"},
            False,
            True,
        ),
        (["-S"], {"CLOUDSMITH_SSL_VERIFY": "1"}, True, False),
        (["--ssl-verify", "-S"], {}, False, True),
    ],
)
def test_ssl_verify_and_legacy_cli_alias(args, env, configured, expected):
    @click.command()
    @initialise_session
    def command(opts):
        pass

    opts = Options()
    opts.ssl_verify = configured
    with patch("cloudsmith_cli.core.session.create_requests_session") as create_session:
        result = click.testing.CliRunner().invoke(command, args, env=env, obj=opts)

    assert result.exit_code == 0, result.output
    assert create_session.call_args.kwargs["ssl_verify"] is expected


@pytest.mark.parametrize(
    "body,expected",
    [
        ("api_ssl_verify=false", False),
        ("api_ssl_verify=false\nssl_verify=true", True),
    ],
)
def test_ssl_verify_config_alias(body, expected, telemetry_config_dir):
    path = telemetry_config_dir / "config.ini"
    path.write_text(f"[default]\n{body}\n")
    opts = Options()
    opts.load_config_file(str(path))
    assert opts.ssl_verify is expected


PROFILE_BOOLEAN_KEYS = [
    ("ssl_verify", "ssl_verify"),
    ("api_ssl_verify", "ssl_verify"),
    ("ssl_verify_strict", "ssl_verify_strict"),
    ("check_for_update", "check_for_update"),
]


@pytest.mark.parametrize("key,option", PROFILE_BOOLEAN_KEYS)
@pytest.mark.parametrize("profile_body", ["", "api_user_agent=test\n"])
def test_profile_keeps_default_setting_it_leaves_out(
    key, option, profile_body, telemetry_config_dir
):
    (telemetry_config_dir / "config.ini").write_text(
        f"[default]\n{key}=false\n[profile:test]\n{profile_body}"
    )
    opts = Options()
    opts.load_config_file(None, profile="test")
    assert getattr(opts, option) is False


@pytest.mark.parametrize("key,option", PROFILE_BOOLEAN_KEYS)
def test_profile_overrides_default_setting(key, option, telemetry_config_dir):
    (telemetry_config_dir / "config.ini").write_text(
        f"[default]\n{key}=false\n[profile:test]\n{key}=true\n"
    )
    opts = Options()
    opts.load_config_file(None, profile="test")
    assert getattr(opts, option) is True


@pytest.mark.parametrize("key,option", PROFILE_BOOLEAN_KEYS)
@pytest.mark.parametrize("default_body", ["", "[default]\n", "[default]\n{key}=\n"])
def test_profile_setting_unset_everywhere_is_true(
    key, option, default_body, telemetry_config_dir
):
    (telemetry_config_dir / "config.ini").write_text(
        default_body.format(key=key) + "[profile:test]\napi_user_agent=test\n"
    )
    opts = Options()
    opts.load_config_file(None, profile="test")
    assert getattr(opts, option) is True


#: Telemetry keys hold a mode as written (they also take `log`), not a bool.
PROFILE_TELEMETRY_KEYS = [
    "telemetry",
    "telemetry_usage_reporting",
    "telemetry_error_reporting",
]


@pytest.mark.parametrize("key", PROFILE_TELEMETRY_KEYS)
@pytest.mark.parametrize("profile_body", ["", "api_user_agent=test\n"])
def test_profile_keeps_default_telemetry_mode_it_leaves_out(
    key, profile_body, telemetry_config_dir
):
    (telemetry_config_dir / "config.ini").write_text(
        f"[default]\n{key}=false\n[profile:test]\n{profile_body}"
    )
    opts = Options()
    opts.load_config_file(None, profile="test")
    assert parse_mode(getattr(opts, key)) is Mode.DISABLED


@pytest.mark.parametrize("key", PROFILE_TELEMETRY_KEYS)
def test_profile_overrides_default_telemetry_mode(key, telemetry_config_dir):
    (telemetry_config_dir / "config.ini").write_text(
        f"[default]\n{key}=false\n[profile:test]\n{key}=log\n"
    )
    opts = Options()
    opts.load_config_file(None, profile="test")
    assert parse_mode(getattr(opts, key)) is Mode.LOG


@pytest.mark.parametrize("key", PROFILE_TELEMETRY_KEYS)
@pytest.mark.parametrize("default_body", ["", "[default]\n", "[default]\n{key}=\n"])
def test_profile_telemetry_mode_unset_everywhere_is_unset(
    key, default_body, telemetry_config_dir
):
    # Unset means config.ini does not decide, so telemetry is enabled.
    (telemetry_config_dir / "config.ini").write_text(
        default_body.format(key=key) + "[profile:test]\napi_user_agent=test\n"
    )
    opts = Options()
    opts.load_config_file(None, profile="test")
    assert getattr(opts, key) is None


def test_profile_schema_has_no_defaults():
    """A schema default would replace the [default] value in every profile."""
    params = [getattr(ConfigSchema.Profile, name) for name in dir(ConfigSchema.Profile)]
    defaulted = [
        param.name
        for param in params
        if isinstance(param, ConfigParam) and param.default is not None
    ]

    assert defaulted == []


def test_default_config_keeps_api_ssl_verify_alias(telemetry_config_dir):
    (telemetry_config_dir / "config.ini").write_text(
        read_file(get_data_path(), "config.ini")
    )
    legacy_config = telemetry_config_dir / "legacy.ini"
    legacy_config.write_text("[default]\napi_ssl_verify=false\n")
    opts = Options()
    opts.load_config_file(str(legacy_config))
    assert opts.ssl_verify is False


def test_ssl_verify_reaches_all_transports():
    @click.command()
    @initialise_api
    def command(opts):
        assert opts.api_config.verify_ssl is False
        with create_requests_session() as session:
            assert session.verify is False
        assert create_ssl_context(opts.api_config) is False

    with patch(
        "cloudsmith_cli.cli.decorators.CredentialProviderChain.resolve",
        return_value=None,
    ):
        result = click.testing.CliRunner().invoke(command, ["--without-ssl-verify"])
    assert result.exit_code == 0, result.output


def test_ssl_system_trust_store_env_var_reaches_all_transports():
    @click.command()
    @initialise_api
    def command(opts):
        assert opts.api_config.ssl_system_trust_store is True
        with create_requests_session() as session:
            adapter = session.get_adapter("https://api.example.com/")
            assert isinstance(adapter.ssl_context_factory(), truststore.SSLContext)
        assert isinstance(create_ssl_context(opts.api_config), truststore.SSLContext)

    with patch(
        "cloudsmith_cli.cli.decorators.CredentialProviderChain.resolve",
        return_value=None,
    ):
        result = click.testing.CliRunner().invoke(
            command, env={"CLOUDSMITH_SSL_SYSTEM_TRUST_STORE": "1"}
        )
    assert result.exit_code == 0, result.output


@pytest.mark.parametrize(
    "env,attribute,expected",
    [
        ({"CLOUDSMITH_SSL_SYSTEM_TRUST_STORE": "1"}, "ssl_system_trust_store", True),
        ({"CLOUDSMITH_SSL_VERIFY_STRICT": "0"}, "ssl_verify_strict", False),
        ({"CLOUDSMITH_SSL_VERIFY": "0"}, "verify_ssl", False),
    ],
)
def test_tls_settings_reach_an_uncached_credential_helper_domain_lookup(
    env, attribute, expected, tmp_path, monkeypatch
):
    seen = {}

    def list_domains(workspace, credential=None):
        seen[attribute] = getattr(cloudsmith_api.Configuration(), attribute)
        return []

    monkeypatch.setattr("cloudsmith_cli.core.api.workspaces.list_domains", list_domains)
    monkeypatch.setattr(
        "cloudsmith_cli.credential_helpers.domains.get_default_config_path",
        lambda: str(tmp_path),
    )

    @click.command()
    @common_api_auth_options
    @resolve_credentials
    def command(opts):
        get_workspace_domains("acme", credential=opts.credential, refresh=True)

    with patch(
        "cloudsmith_cli.cli.decorators.CredentialProviderChain.resolve",
        return_value=None,
    ):
        result = click.testing.CliRunner().invoke(command, env=env)

    assert result.exit_code == 0, result.output
    assert seen == {attribute: expected}


PROXY = "http://proxy.example.com:3128"


@pytest.mark.parametrize(
    "args,env",
    [
        (["--proxy", PROXY], {}),
        (["--api-proxy", PROXY], {}),
        ([], {"CLOUDSMITH_PROXY": PROXY, "CLOUDSMITH_API_PROXY": "http://legacy"}),
        ([], {"CLOUDSMITH_API_PROXY": PROXY}),
    ],
)
def test_proxy_and_legacy_aliases(args, env):
    @click.command()
    @initialise_session
    def command(opts):
        pass

    with patch("cloudsmith_cli.core.session.create_requests_session") as create_session:
        result = click.testing.CliRunner().invoke(command, args, env=env, obj=Options())

    assert result.exit_code == 0, result.output
    assert create_session.call_args.kwargs["proxy"] == PROXY


def test_proxy_config_key_beats_legacy_alias(telemetry_config_dir):
    path = telemetry_config_dir / "config.ini"
    path.write_text(f"[default]\nproxy={PROXY}\napi_proxy=http://legacy\n")
    opts = Options()
    opts.load_config_file(str(path))
    assert opts.proxy == PROXY


def test_proxy_reaches_sessions_without_api_configuration():
    @click.command()
    @initialise_session
    def command(opts):
        with create_requests_session() as session:
            assert session.proxies == {"http": PROXY, "https": PROXY}

    result = click.testing.CliRunner().invoke(
        command, ["--proxy", PROXY], obj=Options()
    )
    assert result.exit_code == 0, result.output


def test_initialise_session_starts_the_update_check_with_the_proxy():
    @click.command()
    @initialise_session
    def command(opts):
        pass

    with patch("cloudsmith_cli.core.update_check.start") as start:
        result = click.testing.CliRunner().invoke(
            command, ["--proxy", PROXY], obj=Options()
        )
    assert result.exit_code == 0, result.output
    assert start.call_args.args[1].proxy == PROXY


def test_nested_command_starts_the_update_check_with_its_own_proxy():
    @click.group()
    @initialise_session
    def group(opts):
        pass

    @group.command()
    @initialise_session
    def leaf(opts):
        pass

    seen = []
    with patch(
        "cloudsmith_cli.core.update_check.start",
        side_effect=lambda ctx, opts: seen.append(opts.proxy),
    ):
        result = click.testing.CliRunner().invoke(
            group, ["leaf", "--proxy", PROXY], obj=Options()
        )
    assert result.exit_code == 0, result.output
    assert seen == [PROXY]


def test_keyring_options_configure_the_keyring(monkeypatch, tmp_path):
    """The keyring settings come from the environment, with absolute paths."""

    @click.command()
    @keyring_options
    def command():
        pass

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("USERPROFILE", str(tmp_path / "home"))
    monkeypatch.setenv("KEYRING_SUBDIR", "store")
    result = click.testing.CliRunner().invoke(
        command,
        env={
            "CLOUDSMITH_NO_KEYRING": "yes",
            "CLOUDSMITH_KEYRING_BACKEND": "keyring.backends.null.Keyring",
            "CLOUDSMITH_KEYRING_KEY": "secret",
            "CLOUDSMITH_KEYRING_FILE_PATH": "keyring.cfg",
            "CLOUDSMITH_KEYRING_DIR": "~/$KEYRING_SUBDIR",
        },
    )

    assert result.exit_code == 0, result.output
    assert core_keyring.current_settings() == core_keyring.KeyringSettings(
        no_keyring=True,
        backend="keyring.backends.null.Keyring",
        key="secret",
        file_path=str(tmp_path / "keyring.cfg"),
        directory=str(tmp_path / "home" / "store"),
    )


@pytest.mark.parametrize(
    "api_headers",
    ["Authorization=alice", "user-agent=x", "foo"],
    ids=["authorization-without-password", "blocked-header", "missing-equals"],
)
def test_malformed_api_headers_is_a_usage_error(api_headers):
    @click.command()
    @initialise_session
    def command(opts):
        pass

    result = click.testing.CliRunner().invoke(
        command, ["--api-headers", api_headers], obj=Options()
    )

    assert result.exit_code == 2, result.output
    assert "Invalid value for '--api-headers'" in result.output


def test_color_choices_are_text_for_click_before_8_2():
    @click.command()
    @common_cli_output_options
    def command(opts):
        click.echo(click.get_current_context().color)

    color_option = next(param for param in command.params if param.name == "color")
    result = click.testing.CliRunner().invoke(command, ["--color", "NEVER"])

    assert all(isinstance(choice, str) for choice in color_option.type.choices)
    assert result.output == "False\n"


@pytest.mark.parametrize("option", ["--api-host", "--proxy"])
def test_malformed_url_is_a_usage_error(option):
    @click.command()
    @initialise_session
    def command(opts):
        pass

    result = click.testing.CliRunner().invoke(
        command, [option, "http://[bad"], obj=Options()
    )

    assert result.exit_code == 2, result.output
    assert '"http://[bad" is not a valid URL' in result.output


def test_malformed_proxy_in_cwd_config_is_a_usage_error(tmp_path, monkeypatch):
    (tmp_path / "config.ini").write_text("[default]\nproxy = http://[bad\n")
    monkeypatch.chdir(tmp_path)

    result = click.testing.CliRunner().invoke(main, ["whoami"])

    assert result.exit_code == 2, result.output
    assert '"http://[bad" is not a valid URL' in result.output


@pytest.fixture
def nested_output_commands():
    """Return a three-level command tree that reports its output options."""

    def report(level, opts):
        ctx = click.get_current_context()
        click.echo(
            f"{level} color={ctx.color} output={opts.output} verbose={opts.verbose}"
        )

    @click.group()
    @common_cli_output_options
    def top(opts):
        report("top", opts)

    @top.group()
    @common_cli_output_options
    def middle(opts):
        report("middle", opts)

    @middle.command()
    @common_cli_output_options
    def leaf(opts):
        report("leaf", opts)

    @click.command()
    @common_cli_output_options
    def forwarded(opts):
        report("forwarded", opts)

    @middle.command()
    @common_cli_output_options
    @click.pass_context
    def forwarder(ctx, opts):
        ctx.forward(forwarded)

    def invoke(args, env=None):
        result = click.testing.CliRunner().invoke(
            top, args, env={"CLOUDSMITH_FORCE_COLOR": "true", **(env or {})}
        )
        assert result.exit_code == 0, result.output
        return result.output.splitlines()

    return invoke


@pytest.mark.parametrize(
    "args",
    [
        ["--color", "never", "-F", "json", "-v", "middle", "leaf"],
        ["middle", "--color", "never", "-F", "json", "-v", "leaf"],
        ["middle", "leaf", "--color", "never", "-F", "json", "-v"],
    ],
)
def test_output_options_reach_nested_commands(nested_output_commands, args):
    lines = nested_output_commands(args)

    assert lines[-1] == "leaf color=False output=json verbose=True"


@pytest.mark.parametrize(
    "args",
    [
        ["--color", "never", "-F", "json", "-v", "middle", "forwarder"],
        ["middle", "forwarder", "--color", "never", "-F", "json", "-v"],
    ],
)
def test_output_options_reach_forwarded_commands(nested_output_commands, args):
    lines = nested_output_commands(args)

    assert lines[-1] == "forwarded color=False output=json verbose=True"


def test_output_options_given_to_a_group_apply_to_every_level_below_it(
    nested_output_commands,
):
    lines = nested_output_commands(["--color", "never", "-F", "json", "middle", "leaf"])

    assert lines == [
        "top color=False output=json verbose=False",
        "middle color=False output=json verbose=False",
        "leaf color=False output=json verbose=False",
    ]


def test_nested_output_options_override_outer_ones(nested_output_commands):
    lines = nested_output_commands(
        [
            "--color",
            "never",
            "-F",
            "json",
            "middle",
            "leaf",
            "--color",
            "always",
            "-F",
            "pretty",
        ]
    )

    assert lines == [
        "top color=False output=json verbose=False",
        "middle color=False output=json verbose=False",
        "leaf color=True output=pretty verbose=False",
    ]


def test_output_options_default_without_any_flags(nested_output_commands):
    lines = nested_output_commands(["middle", "leaf"])

    assert lines[-1] == "leaf color=True output=pretty verbose=False"


def test_color_env_var_reaches_nested_commands(nested_output_commands):
    lines = nested_output_commands(
        ["middle", "leaf"], env={"CLOUDSMITH_COLOR": "never"}
    )

    assert lines[-1] == "leaf color=False output=pretty verbose=False"
