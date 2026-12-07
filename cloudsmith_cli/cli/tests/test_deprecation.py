# Copyright 2026 Cloudsmith Ltd
"""Tests for the deprecation warnings of old option, variable and config names."""

import json
from unittest.mock import patch

import click
import click.testing
import pytest

from .. import deprecation
from ..decorators import (
    common_cli_config_options,
    common_cli_list_options,
    common_cli_output_options,
    resolve_credentials,
)

ENVVARS = (
    "CLOUDSMITH_WORKSPACE",
    "CLOUDSMITH_ORG",
    "CLOUDSMITH_PROXY",
    "CLOUDSMITH_API_PROXY",
    "CLOUDSMITH_SSL_VERIFY",
    "CLOUDSMITH_WITHOUT_API_SSL_VERIFY",
    "CLOUDSMITH_ALLOWED_PROXY_SUFFIXES",
    "CLOUDSMITH_ALLOWED_API_PROXY_SUFFIXES",
    "CLOUDSMITH_CONFIG_FILE",
    "CLOUDSMITH_PROFILE",
    deprecation.SUPPRESS_ENVVAR,
)

EXAMPLE = deprecation.Deprecation(
    id="example-flag",
    what="`--example`",
    use="`--replacement`",
    since="1.32.0",
)


def _report_command():
    @click.command()
    @common_cli_config_options
    @common_cli_output_options
    @common_cli_list_options
    @resolve_credentials
    def report(opts, page, page_size, page_all):  # pylint: disable=unused-argument
        click.echo(
            json.dumps(
                {
                    "org": opts.org,
                    "proxy": opts.proxy,
                    "ssl_verify": opts.ssl_verify,
                    "page_all": page_all,
                }
            )
        )

    return report


@pytest.fixture(autouse=True)
def isolated(monkeypatch, telemetry_config_dir):
    for name in ENVVARS:
        monkeypatch.delenv(name, raising=False)
    with patch(
        "cloudsmith_cli.cli.decorators.CredentialProviderChain.resolve",
        return_value=None,
    ):
        yield telemetry_config_dir


def invoke(args=(), env=None, command=None):
    result = click.testing.CliRunner().invoke(
        command or _report_command(), list(args), env=env, catch_exceptions=False
    )
    assert result.exit_code == 0, result.output
    return result


def values(result):
    return json.loads(result.stdout)


def test_format_warning():
    assert deprecation.format_warning("`--org`", "`--workspace`") == (
        "Warning: `--org` is deprecated and will be removed in version "
        f"{deprecation.REMOVAL_VERSION}. Use `--workspace` instead."
    )


def _warn_command(*deprecation_ids):
    @click.command()
    @common_cli_output_options
    @click.pass_context
    def warns(ctx, opts):  # pylint: disable=unused-argument
        for deprecation_id in deprecation_ids:
            deprecation.warn(deprecation_id, ctx=ctx)
        click.echo("done")

    return warns


@pytest.fixture
def registry(monkeypatch):
    entries = [EXAMPLE]
    monkeypatch.setattr(deprecation, "DEPRECATIONS", entries)
    return entries


def test_every_deprecation_id_is_unique():
    ids = [entry.id for entry in deprecation.DEPRECATIONS]

    assert len(ids) == len(set(ids))


def test_every_deprecation_names_what_and_since():
    for entry in deprecation.DEPRECATIONS:
        assert entry.id and entry.what and entry.since, entry


def test_deprecation_is_removed_in_the_next_major_by_default():
    assert EXAMPLE.removed_in == deprecation.REMOVAL_VERSION


def test_deprecation_is_immutable():
    with pytest.raises(AttributeError):
        EXAMPLE.what = "`--other`"


def test_get_finds_the_entry(registry):  # pylint: disable=unused-argument
    assert deprecation.get("example-flag") is EXAMPLE


def test_get_rejects_an_unknown_id(registry):  # pylint: disable=unused-argument
    with pytest.raises(KeyError, match="no-such-thing"):
        deprecation.get("no-such-thing")


def test_warn_prints_the_entry_to_stderr(registry):  # pylint: disable=unused-argument
    result = invoke(command=_warn_command("example-flag"))

    assert result.stdout == "done\n"
    assert result.stderr == (
        "Warning: `--example` is deprecated and will be removed in version "
        f"{deprecation.REMOVAL_VERSION}. Use `--replacement` instead.\n"
    )


def test_warn_names_the_entry_removal_version(registry):
    registry[0] = deprecation.Deprecation(
        id="example-flag",
        what="`--example`",
        use=None,
        since="1.32.0",
        removed_in="3.0.0",
    )

    result = invoke(command=_warn_command("example-flag"))

    assert result.stderr == (
        "Warning: `--example` is deprecated and will be removed in version 3.0.0.\n"
    )


def test_warn_prints_once_per_run(registry):  # pylint: disable=unused-argument
    result = invoke(command=_warn_command("example-flag", "example-flag"))

    assert result.stderr.count("is deprecated") == 1


@pytest.mark.parametrize(
    "args", [["-F", "json"], ["-F", "pretty_json"], ["--output-format=json"]]
)
def test_warn_is_silent_with_json_output(registry, args):  # pylint: disable=unused-argument
    result = invoke(args, command=_warn_command("example-flag"))

    assert result.stdout == "done\n"
    assert result.stderr == ""


@pytest.mark.parametrize("value", ["1", "true", "YES"])
def test_warn_is_silent_when_suppressed(registry, value):  # pylint: disable=unused-argument
    result = invoke(
        env={deprecation.SUPPRESS_ENVVAR: value},
        command=_warn_command("example-flag"),
    )

    assert result.stderr == ""


@pytest.mark.parametrize("value", ["", "0", "false"])
def test_warn_prints_when_suppression_is_off(registry, value):  # pylint: disable=unused-argument
    result = invoke(
        env={deprecation.SUPPRESS_ENVVAR: value},
        command=_warn_command("example-flag"),
    )

    assert "`--example` is deprecated" in result.stderr


@pytest.mark.parametrize(
    "argv,warns",
    [
        (["cloudsmith", "example", "-F", "json"], False),
        (["cloudsmith", "example"], True),
    ],
)
def test_warn_reads_the_command_line_before_options_are_parsed(
    registry, monkeypatch, capsys, argv, warns
):  # pylint: disable=unused-argument
    """Like `cloudsmith login`, which warns while Click parses its options."""
    monkeypatch.setattr("sys.argv", argv)

    with click.Context(click.Command("example")) as ctx:
        deprecation.warn("example-flag", ctx=ctx)

    captured = capsys.readouterr()
    assert captured.out == ""
    assert ("`--example` is deprecated" in captured.err) is warns


@pytest.mark.parametrize(
    "args,env",
    [
        (["--org", "acme", "-F", "json"], {}),
        (["--org", "acme"], {deprecation.SUPPRESS_ENVVAR: "1"}),
    ],
)
def test_alias_warnings_are_silenced_too(args, env):
    result = invoke(args, env=env)

    assert values(result)["org"] == "acme"
    assert result.stderr == ""


@pytest.mark.parametrize(
    "args,warns",
    [
        (["-F", "json", "report", "--org", "acme"], False),
        (["-F", "json", "report", "-F", "pretty", "--org", "acme"], True),
        (["report", "-F", "json", "--org", "acme"], False),
    ],
)
def test_subcommand_inherits_the_group_output_format(args, warns):
    @click.group()
    @common_cli_output_options
    def group(opts):  # pylint: disable=unused-argument
        pass

    group.add_command(_report_command(), name="report")

    result = invoke(args, command=group)

    assert values(result)["org"] == "acme"
    assert ("`--org` is deprecated" in result.stderr) is warns


@pytest.mark.parametrize(
    "args,env",
    [
        (["-w", "acme", "--proxy", "http://proxy:3128", "--without-ssl-verify"], {}),
        (["--workspace", "acme", "--page-all"], {}),
        (
            [],
            {
                "CLOUDSMITH_WORKSPACE": "acme",
                "CLOUDSMITH_PROXY": "http://proxy:3128",
                "CLOUDSMITH_SSL_VERIFY": "0",
                "CLOUDSMITH_ALLOWED_PROXY_SUFFIXES": "example.com",
            },
        ),
    ],
)
def test_current_names_do_not_warn(args, env):
    assert invoke(args, env=env).stderr == ""


@pytest.mark.parametrize(
    "flag,replacement",
    [
        ("--org", "--workspace"),
        ("-o", "-w"),
    ],
)
def test_workspace_flag_aliases_warn_and_still_work(flag, replacement):
    result = invoke([flag, "acme"])

    assert values(result)["org"] == "acme"
    assert (
        result.stderr
        == deprecation.format_warning(f"`{flag}`", f"`{replacement}`") + "\n"
    )


def test_proxy_flag_alias_warns_and_still_works():
    result = invoke(["--api-proxy", "http://proxy:3128"])

    assert values(result)["proxy"] == "http://proxy:3128"
    assert "Warning: `--api-proxy` is deprecated" in result.stderr
    assert "Use `--proxy` instead." in result.stderr


def test_ssl_flag_alias_warns_and_still_works():
    result = invoke(["-S"])

    assert values(result)["ssl_verify"] is False
    assert "Warning: `-S` is deprecated" in result.stderr
    assert "Use `--without-ssl-verify` instead." in result.stderr


def test_show_all_warns_and_still_works():
    result = invoke(["--show-all"])

    assert values(result)["page_all"] is True
    assert "Warning: `--show-all` is deprecated" in result.stderr
    assert "Use `--page-all` instead." in result.stderr


def test_show_all_still_conflicts_with_page():
    result = click.testing.CliRunner().invoke(
        _report_command(), ["--show-all", "--page", "2"]
    )

    assert result.exit_code == 2
    assert "Cannot be used with --page (-p) or --page-size (-l)." in result.output


@pytest.mark.parametrize("flag", ["--page-all", "--show-all"])
def test_show_all_survives_list_repos_forwarding(flag):
    """`list repos` forwards its parameters to `repos get`."""
    from ..commands.list_ import repos

    with patch(
        "cloudsmith_cli.cli.commands.repos.paginate_results", return_value=([], None)
    ) as paginate:
        result = invoke(
            ["acme", flag, "--api-host", "https://api.example.invalid"], command=repos
        )

    assert paginate.call_args.args[1] is True
    assert result.stderr.count("is deprecated") == (flag == "--show-all")


def test_page_size_wildcard_is_not_a_conflict():
    result = invoke(["--page-size", "*"])

    assert values(result)["page_all"] is True
    assert result.stderr == ""


@pytest.mark.parametrize(
    "args,expected",
    [
        (["--workspace", "new", "--org", "old"], "new"),
        (["--org", "old", "--workspace", "new"], "new"),
    ],
)
def test_current_flag_wins_over_alias(args, expected):
    result = invoke(args)

    assert values(result)["org"] == expected
    assert "`--org` is deprecated" in result.stderr


@pytest.mark.parametrize(
    "args,expected",
    [
        (["--org", "first", "--owner", "last"], "last"),
        (["--owner", "first", "--org", "last"], "last"),
    ],
)
def test_last_deprecated_spelling_wins(args, expected):
    """The spellings were one option, where the last value given won."""
    assert values(invoke(args))["org"] == expected


def test_current_flag_still_wins_after_forwarding():
    @click.command()
    @common_cli_config_options
    @resolve_credentials
    @click.pass_context
    def outer(ctx, opts):  # pylint: disable=unused-argument
        ctx.forward(inner)

    @click.command()
    @common_cli_config_options
    @resolve_credentials
    def inner(opts):
        click.echo(json.dumps({"org": opts.org}))

    result = invoke(["--workspace", "new", "--org", "old"], command=outer)

    assert values(result)["org"] == "new"


def test_alias_flag_wins_over_environment():
    result = invoke(["--org", "flag"], env={"CLOUDSMITH_WORKSPACE": "env"})

    assert values(result)["org"] == "flag"


@pytest.mark.parametrize(
    "env,key,expected,warning",
    [
        (
            {"CLOUDSMITH_ORG": "acme"},
            "org",
            "acme",
            (
                "`CLOUDSMITH_ORG` is deprecated and will be removed in version 2.0.0. "
                "Use `CLOUDSMITH_WORKSPACE` instead."
            ),
        ),
        (
            {"CLOUDSMITH_API_PROXY": "http://proxy:3128"},
            "proxy",
            "http://proxy:3128",
            (
                "`CLOUDSMITH_API_PROXY` is deprecated and will be removed in version 2.0.0. "
                "Use `CLOUDSMITH_PROXY` instead."
            ),
        ),
        (
            {"CLOUDSMITH_WITHOUT_API_SSL_VERIFY": "1"},
            "ssl_verify",
            False,
            (
                "`CLOUDSMITH_WITHOUT_API_SSL_VERIFY` is deprecated and will be removed in "
                "version 2.0.0. Use `CLOUDSMITH_SSL_VERIFY=0` instead."
            ),
        ),
    ],
)
def test_environment_aliases_warn_and_still_work(env, key, expected, warning):
    result = invoke(env=env)

    assert values(result)[key] == expected
    assert warning in result.stderr


@pytest.mark.parametrize(
    "args,env",
    [
        ([], {"CLOUDSMITH_SSL_VERIFY": "1"}),
        (["--ssl-verify"], {}),
    ],
)
def test_overridden_ssl_environment_alias_does_not_warn(args, env):
    result = invoke(args, env={"CLOUDSMITH_WITHOUT_API_SSL_VERIFY": "1", **env})

    assert values(result)["ssl_verify"] is True
    assert result.stderr == ""


def test_proxy_suffixes_environment_alias_warns():
    result = invoke(env={"CLOUDSMITH_ALLOWED_API_PROXY_SUFFIXES": "example.com"})

    assert "`CLOUDSMITH_ALLOWED_API_PROXY_SUFFIXES` is deprecated" in result.stderr
    assert "Use `CLOUDSMITH_ALLOWED_PROXY_SUFFIXES` instead." in result.stderr


def test_unused_environment_alias_does_not_warn():
    result = invoke(env={"CLOUDSMITH_ORG": "old", "CLOUDSMITH_WORKSPACE": "new"})

    assert values(result)["org"] == "new"
    assert result.stderr == ""


@pytest.mark.parametrize(
    "body,replacement",
    [
        ("org = acme", "workspace"),
        ("api_proxy = http://proxy:3128", "proxy"),
        ("api_ssl_verify = false", "ssl_verify"),
    ],
)
def test_config_key_aliases_warn(isolated, body, replacement):
    (isolated / "config.ini").write_text(f"[default]\n{body}\n")
    key = body.split(" ", 1)[0]

    result = invoke()

    assert (
        result.stderr
        == deprecation.format_warning(
            f"The `{key}` key in config.ini", f"`{replacement}`"
        )
        + "\n"
    )


@pytest.mark.parametrize(
    "body",
    [
        "workspace = acme",
        "api_ssl_verify = true",
        "org =",
        "workspace = new\norg = old",
        "proxy = http://new:3128\napi_proxy = http://old:3128",
    ],
)
def test_config_keys_that_change_nothing_do_not_warn(isolated, body):
    (isolated / "config.ini").write_text(f"[default]\n{body}\n")

    assert invoke().stderr == ""


@pytest.mark.parametrize(
    "body,key,expected",
    [
        ("[default]\norg = old\n[profile:ci]\nworkspace = new\n", "org", "new"),
        (
            "[default]\napi_ssl_verify = false\n[profile:ci]\nssl_verify = true\n",
            "ssl_verify",
            True,
        ),
    ],
)
def test_profile_override_clears_default_alias_warning(isolated, body, key, expected):
    (isolated / "config.ini").write_text(body)

    result = invoke(["-P", "ci"])

    assert values(result)[key] == expected
    assert result.stderr == ""


def test_subcommand_inheriting_config_still_warns(isolated):
    """Like `mcp start`, which takes its config options from the `mcp` group."""
    (isolated / "config.ini").write_text("[default]\norg = acme\n")

    @click.group()
    @common_cli_config_options
    def group(opts):  # pylint: disable=unused-argument
        pass

    @group.command()
    @resolve_credentials
    def start(opts):
        click.echo(json.dumps({"org": opts.org}))

    result = invoke(["start"], command=group)

    assert values(result)["org"] == "acme"
    assert "The `org` key in config.ini is deprecated" in result.stderr


def test_each_warning_prints_once_per_run(isolated):
    (isolated / "config.ini").write_text("[default]\norg = acme\n")

    @click.group(invoke_without_command=True)
    @common_cli_config_options
    def group(opts):  # pylint: disable=unused-argument
        pass

    group.add_command(_report_command(), name="report")

    result = invoke(["report", "--org", "acme", "--org", "acme"], command=group)

    assert result.stderr.count("`--org` is deprecated") == 1
    assert result.stderr.count("The `org` key in config.ini is deprecated") == 1


def test_credential_helper_runtimes_do_not_warn(isolated):
    (isolated / "config.ini").write_text(
        "[default]\norg = acme\ntelemetry_usage_reporting = nope\n"
    )

    @click.group(name="credential-helper")
    def credential_helper():
        pass

    credential_helper.add_command(_report_command(), name="terraform")
    command = click.Group(commands={"credential-helper": credential_helper})

    result = invoke(
        ["credential-helper", "terraform", "--org", "acme"],
        env={
            "CLOUDSMITH_API_PROXY": "http://proxy:3128",
            "CLOUDSMITH_TELEMETRY": "nope",
            "CLOUDSMITH_TELEMETRY_ERROR_REPORTING": "nope",
        },
        command=command,
    )

    assert values(result)["org"] == "acme"
    assert result.stderr == ""


def test_credential_helper_management_commands_warn():
    @click.group(name="credential-helper")
    def credential_helper():
        pass

    credential_helper.add_command(_report_command(), name="install")
    command = click.Group(commands={"credential-helper": credential_helper})

    result = invoke(["credential-helper", "install", "--org", "acme"], command=command)

    assert "`--org` is deprecated" in result.stderr


def test_help_hides_the_deprecated_spellings():
    result = invoke(["--help"])

    for spelling in (
        "--org",
        "--organization",
        "--oidc-org",
        "--owner",
        "-o,",
        "--api-proxy",
        "--without-api-ssl-verify",
        "-S,",
        "--show-all",
    ):
        assert spelling not in result.stdout
    assert "--workspace" in result.stdout
