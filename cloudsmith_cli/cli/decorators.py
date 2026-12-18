"""CLI - Decorators."""

import functools
import logging
import os
import sys

import click
from click.core import ParameterSource

from cloudsmith_cli.cli import validators
from cloudsmith_cli.core.utils import ColorMode, TTYMode, color_enabled

from ..core import keyring, telemetry_common, update_check
from ..core.certificate_errors import describe_certificate_error
from ..core.credentials.chain import CredentialProviderChain
from ..core.credentials.models import CredentialContext
from ..core.credentials.oidc.detectors import (
    disabled_detectors_from_env,
    registered_detectors,
)
from . import config, deprecation, early_access, option_names, usage_capture, utils


def _expired_saml_renewal_message(error):
    """Describe a failed SAML renewal that left only an expired access token."""
    cause = f": {error}\n" if error else ". "
    message = (
        f"The SAML session could not be renewed and its access token has expired{cause}"
        "Check your connection, then run 'cloudsmith auth'; "
        "continuing without SAML authentication."
    )
    hint = describe_certificate_error(error) if error else None
    return f"{message}\nHint: {hint}" if hint else message


def report_retry(seconds: float, context: str | None = None, status: int = 429) -> None:
    if context == "retry-after":
        reason = "Request was throttled" if status == 429 else "Request failed"
        click.echo(err=True)
        click.echo(
            f"{reason} ({status}): Retrying after {click.style(str(seconds), bold=True)} second(s) ... ",
            err=True,
        )
    elif context == "backoff":
        click.echo(err=True)
        click.echo(f"Request failed: retrying in {seconds:g} second(s) ...", err=True)


#: The most time, in seconds, that the shared session waits on Retry-After per request.
SESSION_RETRY_AFTER_BUDGET = 60

_DEBUG_LOG_HANDLER_NAME = "cloudsmith-cli-debug"


def _configure_debug_logging(enabled):
    """Install or remove the stderr handler for this package's debug records."""
    package_logger = logging.getLogger("cloudsmith_cli")
    for handler in list(package_logger.handlers):
        if handler.name == _DEBUG_LOG_HANDLER_NAME:
            package_logger.removeHandler(handler)
    if not enabled:
        package_logger.setLevel(logging.NOTSET)
        package_logger.propagate = True
        return
    package_logger.setLevel(logging.DEBUG)
    package_logger.propagate = False
    handler = logging.StreamHandler()
    handler.name = _DEBUG_LOG_HANDLER_NAME
    handler.setFormatter(logging.Formatter("%(name)s: %(message)s"))
    package_logger.addHandler(handler)


def _pop_boolean_flag(kwargs, name, invert=False):
    """Pop a boolean flag from kwargs, optionally inverting it."""
    value = kwargs.pop(name)
    if value is not None and invert:
        value = not value
    return value


def common_package_action_options(f):
    """Add common options for package actions."""

    @click.option(
        "-s",
        "--skip-errors",
        default=False,
        is_flag=True,
        help="Ignore API errors: print each error, then continue.",
    )
    @click.option(
        "-W",
        "--no-wait-for-sync",
        default=False,
        is_flag=True,
        help="Don't wait for package synchronisation to complete before exiting.",
    )
    @click.option(
        "-I",
        "--wait-interval",
        default=5.0,
        type=float,
        show_default=True,
        help=(
            "The minimum time in seconds to wait between checking sync status after "
            "uploading. This is cumulative, so that status checks happen with less "
            "frequency over time, upto a maximum of 5 minutes of waiting."
        ),
    )
    @click.option(
        "--sync-attempts",
        default=3,
        type=int,
        help="Number of times to attempt package synchronisation. If the "
        "package fails the first time, the client will attempt to "
        "automatically resynchronise it.",
    )
    @click.pass_context
    @functools.wraps(f)
    def wrapper(ctx: click.Context, *args: object, **kwargs: object) -> object:
        # pylint: disable=missing-docstring
        from ..core.api.exceptions import ApiException

        try:
            return ctx.invoke(f, *args, **kwargs)
        except ApiException:
            # handle_api_exceptions prints the error before it re-raises it
            # for --skip-errors, so print only the skip notice here.
            if not kwargs.get("skip_errors"):
                raise
            utils.echo_skipped_error(config.get_or_create_options(ctx))
            return None

    return wrapper


def _absolute_path(ctx, param, value):
    """Expand ``~`` and environment variables in *value* and make it absolute."""
    if not value:
        return value
    return os.path.abspath(os.path.expanduser(os.path.expandvars(value)))


def keyring_options(f):
    """Add hidden options that read the keyring settings from the environment."""

    @click.option(
        "--no-keyring-env",
        "no_keyring",
        envvar="CLOUDSMITH_NO_KEYRING",
        hidden=True,
    )
    @click.option(
        "--keyring-backend-env",
        "keyring_backend",
        envvar="CLOUDSMITH_KEYRING_BACKEND",
        hidden=True,
    )
    @click.option(
        "--keyring-key-env",
        "keyring_key",
        envvar="CLOUDSMITH_KEYRING_KEY",
        hidden=True,
    )
    @click.option(
        "--keyring-file-path-env",
        "keyring_file_path",
        envvar="CLOUDSMITH_KEYRING_FILE_PATH",
        callback=_absolute_path,
        hidden=True,
    )
    @click.option(
        "--keyring-dir-env",
        "keyring_dir",
        envvar="CLOUDSMITH_KEYRING_DIR",
        callback=_absolute_path,
        hidden=True,
    )
    @click.pass_context
    @functools.wraps(f)
    def wrapper(ctx, *args, **kwargs):
        keyring.configure(
            keyring.KeyringSettings(
                no_keyring=(kwargs.pop("no_keyring") or "").strip().lower()
                in ("1", "true", "yes"),
                backend=kwargs.pop("keyring_backend"),
                key=kwargs.pop("keyring_key"),
                file_path=kwargs.pop("keyring_file_path"),
                directory=kwargs.pop("keyring_dir"),
            )
        )
        return ctx.invoke(f, *args, **kwargs)

    return wrapper


def _warn_deprecated_config_keys(ctx, opts):
    """Warn about the deprecated config.ini keys that are in effect.

    Only the command that runs warns, not its parent groups, so a credential
    helper subcommand can stay quiet. A subcommand that inherits the config
    from its group, such as `mcp start`, warns from its session setup.
    """
    if not ctx.invoked_subcommand:
        for key in opts.deprecated_config_keys:
            deprecation.warn_config_key(key, ctx=ctx)


_TELEMETRY_MODES = "`enable`, `disable`, or `log`"


def _warn_unrecognised_telemetry_values(ctx, opts):
    """Warn about a telemetry variable or config.ini key whose value is ignored.

    Only the command that runs warns, as for deprecated config keys. The
    value itself is not repeated.
    """
    if ctx.invoked_subcommand:
        return
    ignored = [
        (f"`{name}`", _TELEMETRY_MODES)
        for name in telemetry_common.MODE_ENVS
        if telemetry_common.unrecognised(name)
    ]
    if telemetry_common.unrecognised(telemetry_common.INSTALL_ID_ENV):
        ignored.append(
            (f"`{telemetry_common.INSTALL_ID_ENV}`", "`enable` or `disable`")
        )
    ignored += [
        (f"the `{key}` key in config.ini", _TELEMETRY_MODES)
        for key in telemetry_common.CONFIG_KEYS
        if telemetry_common.is_unrecognised(getattr(opts, key, None))
    ]
    key = telemetry_common.INSTALL_ID_CONFIG_KEY
    if telemetry_common.is_unrecognised(getattr(opts, key, None), takes_log=False):
        ignored.append((f"the `{key}` key in config.ini", "`enable` or `disable`"))
    for subject, values in ignored:
        deprecation.warn_once(
            f"Warning: The value of {subject} is not recognised, so the CLI "
            f"ignores it. Use {values}.",
            ctx=ctx,
        )


def command_line_value(ctx, name):
    """Return the innermost explicit flag, ignoring defaults and the environment."""
    while ctx is not None:
        if ctx.get_parameter_source(name) == ParameterSource.COMMANDLINE:
            return ctx.params[name]
        ctx = ctx.parent
    return None


class _ConfigOption(click.Option):
    """Don't let Click reapply an environment value over a parent flag."""

    def value_from_envvar(self, ctx):
        # Skip the environment before Click validates the path. An ignored
        # environment variable may point to a file that no longer exists.
        if command_line_value(ctx.parent, self.name) is not None:
            return None
        return super().value_from_envvar(ctx)


def common_cli_config_options(f):
    """Add common CLI config options to commands."""

    @click.option(
        *option_names.CONFIG_FILE,
        cls=_ConfigOption,
        envvar=option_names.CONFIG_FILE_ENV,
        type=click.Path(dir_okay=True, exists=True, writable=False, resolve_path=True),
        help="The path to your config.ini file.",
    )
    @click.option(
        "--credentials-file",
        cls=_ConfigOption,
        envvar=option_names.CREDENTIALS_FILE_ENV,
        type=click.Path(dir_okay=True, exists=True, writable=False, resolve_path=True),
        help="The path to your credentials.ini file.",
    )
    @click.option(
        *option_names.PROFILE,
        default=None,
        cls=_ConfigOption,
        envvar=option_names.PROFILE_ENV,
        help="The name of the profile to use for configuration.",
    )
    @click.pass_context
    @functools.wraps(f)
    def wrapper(ctx, *args, **kwargs):
        # pylint: disable=missing-docstring
        opts = config.get_or_create_options(ctx)
        profile = kwargs.pop("profile")
        if profile is None:
            profile = ctx.meta.get("profile")
        config_file = kwargs.pop("config_file") or ctx.meta.get("config_file")
        creds_file = kwargs.pop("credentials_file") or ctx.meta.get("creds_file")

        # A group such as "list" may already have configured the SDK. Each new
        # SDK client copies those defaults, including the host and API key.
        sources = {
            "profile": profile,
            "config_file": config_file,
            "creds_file": creds_file,
        }
        if opts.api_config is not None and any(
            ctx.meta.get(key) != value for key, value in sources.items()
        ):
            from cloudsmith_api import Configuration

            Configuration.set_default(None)
            opts.api_config = None

        # Store in context for subcommands to inherit
        ctx.meta.update(sources)
        if config_file or creds_file:
            ctx.find_root().call_on_close(opts.restore_reader_paths)

        opts.load_files(config_file, creds_file, profile)
        usage_capture.record_config(ctx)
        opts.api_key_from_file = opts.api_key
        _warn_deprecated_config_keys(ctx, opts)
        _warn_unrecognised_telemetry_values(ctx, opts)
        kwargs["opts"] = opts
        return ctx.invoke(f, *args, **kwargs)

    return wrapper


def _inherit_output_option(ctx, name, resolve):
    """Resolve an output option, inheriting it from an outer command if left unset.

    The output options are declared on every group and command, so without this a
    subcommand's default would replace a value given to its parent (e.g.
    ``cloudsmith --color=never list repos``). A command run through ``ctx.invoke``
    or ``ctx.forward`` has no parameter source, and inherits too.
    """
    key = f"cloudsmith_cli.output_options.{name}"
    source = ctx.get_parameter_source(name)
    if source in (ParameterSource.DEFAULT, None) and key in ctx.meta:
        return ctx.meta[key]
    ctx.meta[key] = resolve()
    return ctx.meta[key]


def common_cli_output_options(f):
    """Add common CLI output options to commands."""

    @click.option(
        "--color",
        envvar="CLOUDSMITH_COLOR",
        default="auto",
        type=click.Choice(
            [mode.name.lower() for mode in ColorMode], case_sensitive=False
        ),
        help="Control whether ANSI colour output is used: auto, always or never.",
    )
    @click.option(
        "--no-color-env",
        envvar="NO_COLOR",
        default=None,
        hidden=True,
    )
    @click.option(
        "--force-color-env",
        envvar="CLOUDSMITH_FORCE_COLOR",
        default=None,
        hidden=True,
    )
    @click.option(
        "--term-env",
        envvar="TERM",
        default=None,
        hidden=True,
    )
    @click.option(
        "-d",
        "--debug",
        default=False,
        is_flag=True,
        help="Produce debug output during processing.",
    )
    @click.option(
        "-F",
        "--output-format",
        default="pretty",
        type=click.Choice(["pretty", "json", "pretty_json"]),
        help="Determines how output is formatted. This is only supported by a "
        "subset of the commands at the moment (e.g. list).",
    )
    @click.option(
        "-v",
        "--verbose",
        is_flag=True,
        default=False,
        help="Produce more output during processing.",
    )
    @click.pass_context
    @functools.wraps(f)
    def wrapper(ctx, *args, **kwargs):
        # pylint: disable=missing-docstring
        opts = config.get_or_create_options(ctx)

        color_env = {
            "NO_COLOR": kwargs.pop("no_color_env"),
            "CLOUDSMITH_FORCE_COLOR": kwargs.pop("force_color_env"),
            "TERM": kwargs.pop("term_env"),
        }
        color_mode = ColorMode[kwargs.pop("color").upper()]
        ctx.color = _inherit_output_option(
            ctx,
            "color",
            lambda: color_enabled(
                color_env,
                color_mode,
                TTYMode.ENABLED if sys.stdout.isatty() else TTYMode.DISABLED,
            ),
        )

        opts.debug = kwargs.pop("debug") or opts.debug
        _configure_debug_logging(opts.debug)
        output_format = kwargs.pop("output_format")
        opts.output = _inherit_output_option(
            ctx, "output_format", lambda: output_format
        )
        verbose = kwargs.pop("verbose")
        opts.verbose = _inherit_output_option(ctx, "verbose", lambda: verbose)
        early_access.warn_for_command(ctx)
        kwargs["opts"] = opts
        return ctx.invoke(f, *args, **kwargs)

    return early_access.defer_warning(wrapper)


def common_cli_list_options(f):
    """Add common list options to commands."""

    @click.option(
        "-l",
        "--page-size",
        default=30,
        type=validators.IntOrWildcard(),
        help="The amount of items to view per page for lists. Use '*' to show all results.",
        callback=validators.validate_page_size,
    )
    @click.option(
        "-p",
        "--page",
        default=1,
        type=int,
        help="The page to view for lists, where 1 is the first page",
        callback=validators.validate_page,
    )
    @click.option(
        "--page-all",
        default=False,
        is_flag=True,
        help="Show all results. Cannot be used with --page (-p) or --page-size (-l).",
    )  # Validation performed post-parse for order-independence.
    @deprecation.alias_options(deprecation.PAGE_ALL_ALIASES, is_flag=True)
    @click.pass_context
    @functools.wraps(f)
    def wrapper(ctx, *args, **kwargs):
        # pylint: disable=missing-docstring
        opts = config.get_or_create_options(ctx)

        show_all = deprecation.pop_alias_options(
            ctx, kwargs, deprecation.PAGE_ALL_ALIASES
        )
        page_all = kwargs["page_all"] = bool(kwargs.get("page_all") or show_all)
        # `list repos` forwards ctx.params, which no longer holds --show-all.
        ctx.params["page_all"] = page_all

        # Handle wildcard page_size (converts to page_all behavior)
        page_size = kwargs.get("page_size")
        if page_size == -1:
            kwargs["page_all"] = True
            # Validate that wildcard isn't used with explicit --page
            validators.enforce_page_all_exclusive(ctx, wildcard_used=True)

        # Order-independent validation: perform after all options parsed.
        if page_all:
            validators.enforce_page_all_exclusive(ctx, page_all=page_all)
        kwargs["opts"] = opts
        return ctx.invoke(f, *args, **kwargs)

    return wrapper


def _api_key_from_source(ctx, source):
    """Find the nearest API key Click parsed from this source.

    A group can supply --api-key before the subcommand. Also, ctx.forward
    copies values but not their sources (e.g. list repos to repositories get).
    """
    while ctx is not None:
        if ctx.get_parameter_source("api_key") == source:
            return ctx.params["api_key"]
        ctx = ctx.parent
    return None


def common_api_auth_options(f):
    """Add common API authentication options to commands."""

    @click.option(
        "-k",
        "--api-key",
        hide_input=True,
        envvar="CLOUDSMITH_API_KEY",
        help="The API key for authenticating with the API.",
    )
    @click.pass_context
    @functools.wraps(f)
    def wrapper(ctx, *args, **kwargs):
        # pylint: disable=missing-docstring
        opts = config.get_or_create_options(ctx)
        kwargs.pop("api_key")
        opts.api_key_from_flag = _api_key_from_source(ctx, ParameterSource.COMMANDLINE)
        opts.api_key_from_env = _api_key_from_source(ctx, ParameterSource.ENVIRONMENT)

        kwargs["opts"] = opts
        return ctx.invoke(f, *args, **kwargs)

    return wrapper


PROXY_ENVVARS = ("CLOUDSMITH_PROXY", "CLOUDSMITH_API_PROXY")
PROXY_SUFFIX_ENVVARS = (
    "CLOUDSMITH_ALLOWED_PROXY_SUFFIXES",
    "CLOUDSMITH_ALLOWED_API_PROXY_SUFFIXES",
)
WORKSPACE_ENVVARS = ("CLOUDSMITH_WORKSPACE", "CLOUDSMITH_ORG")


def _resolve_alias(ctx, kwargs, name, envvars, aliases):
    """Pop option `name` and its deprecated spellings, warning for each one used.

    The current spelling wins on the command line, then a deprecated spelling,
    then the environment (where the current variable name wins). The resolved
    value is stored in `ctx.params`, so `ctx.forward` passes it on.
    """
    value = kwargs.pop(name)
    alias_value = deprecation.pop_alias_options(ctx, kwargs, aliases)
    if (
        alias_value is not None
        and ctx.get_parameter_source(name) != ParameterSource.COMMANDLINE
    ):
        value = alias_value
        deprecation.keep_alias_source(ctx, name, aliases)
    else:
        deprecation.warn_deprecated_envvar(ctx, name, envvars)
    ctx.params[name] = value
    return value


def _parse_suffixes(value):
    """Split a CSV of trusted host suffixes into a normalised tuple."""
    return tuple(
        token.strip().lstrip(".") for token in (value or "").split(",") if token.strip()
    )


def _guard_untrusted_endpoints(
    ctx, opts, host_suffixes, proxy_suffixes, proxy_trusted=False
):
    """Reject api_host/proxy redirections from directory-relative config.

    Enforcement applies only when the effective value originated from an
    untrusted (relative) config file and was not supplied via a CLI flag or
    environment variable. Both must match their allow-listed host suffixes;
    proxy has no public default suffixes, so it is rejected unless one is
    supplied via the environment. `proxy_trusted` marks a proxy given by the
    deprecated `--api-proxy` flag, which is a separate parameter.
    """
    trusted_sources = (ParameterSource.COMMANDLINE, ParameterSource.ENVIRONMENT)
    profile = ctx.meta.get("profile")

    if ctx.get_parameter_source("api_host") not in trusted_sources:
        relative_host = config.ConfigReader.read_relative_config_value(
            "api_host", profile=profile
        )
        if relative_host and opts.api_host == relative_host:
            validators.validate_untrusted_api_host(opts.api_host, host_suffixes)

    if not proxy_trusted and ctx.get_parameter_source("proxy") not in trusted_sources:
        _guard_untrusted_proxy(ctx, opts, proxy_suffixes)


def _guard_untrusted_proxy(ctx, opts, proxy_suffixes):
    """Reject a proxy that came from a directory-relative config."""
    relative_proxy = config.ConfigReader.read_relative_config_value(
        "proxy", profile=ctx.meta.get("profile")
    )
    if relative_proxy and opts.proxy == relative_proxy:
        validators.validate_untrusted_proxy(opts.proxy, proxy_suffixes)


def _first_envvar(names):
    """Return the first non-empty environment variable, as Click resolves it."""
    return next((os.environ[name] for name in names if os.environ.get(name)), None)


def resolve_default_proxy(ctx, opts):
    """Set the default proxy for HTTP clients outside initialise_session.

    The proxy is resolved as initialise_session does: the environment takes
    precedence over config, and an untrusted directory-relative proxy is
    rejected. A rejected proxy leaves no default set rather than failing the
    run, so error reporting and the update check still work. Return False if
    the proxy was rejected.
    """
    from ..core.session import set_default_proxy

    env_proxy = _first_envvar(PROXY_ENVVARS)
    if env_proxy:
        opts.proxy = env_proxy
    else:
        proxy_suffixes = _parse_suffixes(_first_envvar(PROXY_SUFFIX_ENVVARS))
        try:
            _guard_untrusted_proxy(ctx, opts, proxy_suffixes)
        except click.UsageError:
            set_default_proxy(None)
            return False
    set_default_proxy(opts.proxy)
    return True


def _api_host_override(ctx, param, value):
    """Treat a blank override as absent for both trust checks and launchers."""
    if value is not None and validators.normalize_api_host(value) is None:
        # Options.api_host keeps the configured host for a blank value. Its
        # source must not gain the trust of a command-line or environment value.
        ctx.set_parameter_source(param.name, ParameterSource.DEFAULT)
        return None
    return value


def initialise_session(f):
    """Create a shared HTTP session with proxy/SSL/user-agent settings."""

    @click.option(
        option_names.API_HOST,
        envvar=option_names.API_HOST_ENV,
        callback=_api_host_override,
        help="The API host to connect to",
    )
    @click.option(
        "--proxy",
        "proxy",
        envvar=list(PROXY_ENVVARS),
        help="The proxy to connect through for all HTTP requests.",
    )
    @deprecation.alias_options(deprecation.PROXY_ALIASES)
    @click.option(
        f"{option_names.SSL_VERIFY}/{option_names.WITHOUT_SSL_VERIFY}",
        default=None,
        envvar=option_names.SSL_VERIFY_ENV,
        help="Verify SSL certificates for HTTPS connections (enabled by default). "
        "Disabling verification is dangerous; prefer --without-ssl-verify-strict "
        "if a TLS-intercepting proxy issues certificates that fail strict checks.",
    )
    @deprecation.alias_options(
        deprecation.SSL_VERIFY_ALIASES,
        envvars={
            "--without-api-ssl-verify": option_names.WITHOUT_SSL_VERIFY_LEGACY_ENV
        },
        is_flag=True,
    )
    @click.option(
        "--ssl-verify-strict/--without-ssl-verify-strict",
        default=None,
        is_flag=True,
        envvar="CLOUDSMITH_SSL_VERIFY_STRICT",
        help="Apply strict X.509 certificate verification (VERIFY_X509_STRICT) "
        "for HTTPS connections (enabled by default). Python 3.13+ enables this "
        "by default, which rejects some certificates issued by TLS-intercepting "
        "corporate proxies. Certificates are still verified when disabled.",
    )
    @click.option(
        "--api-user-agent",
        envvar="CLOUDSMITH_API_USER_AGENT",
        help="The user agent to use for requests.",
    )
    @click.option(
        "--api-headers",
        envvar="CLOUDSMITH_API_HEADERS",
        help="A CSV list of extra headers (key=value) to send to the API.",
    )
    @click.option(
        "--allowed-api-host-suffixes",
        envvar="CLOUDSMITH_ALLOWED_API_HOST_SUFFIXES",
        hidden=True,
        help="Comma-separated extra trusted api_host suffixes (internal use).",
    )
    @click.option(
        "--allowed-proxy-suffixes",
        "allowed_proxy_suffixes",
        envvar=list(PROXY_SUFFIX_ENVVARS),
        hidden=True,
        help="Comma-separated trusted proxy host suffixes (internal use).",
    )
    @deprecation.alias_options(deprecation.PROXY_SUFFIXES_ALIASES)
    @click.pass_context
    @functools.wraps(f)
    def wrapper(ctx, *args, **kwargs):
        # pylint: disable=missing-docstring
        from ..core.session import create_requests_session as _create_session
        from ..core.session import set_default_proxy

        opts = config.get_or_create_options(ctx)
        _warn_deprecated_config_keys(ctx, opts)
        _warn_unrecognised_telemetry_values(ctx, opts)
        host_suffixes = _parse_suffixes(kwargs.pop("allowed_api_host_suffixes"))
        proxy_suffixes = _parse_suffixes(
            _resolve_alias(
                ctx,
                kwargs,
                "allowed_proxy_suffixes",
                PROXY_SUFFIX_ENVVARS,
                deprecation.PROXY_SUFFIXES_ALIASES,
            )
        )
        opts.api_host = kwargs.pop("api_host")
        opts.proxy = _resolve_alias(
            ctx, kwargs, "proxy", PROXY_ENVVARS, deprecation.PROXY_ALIASES
        )
        proxy_from_alias = deprecation.used_on_command_line(
            ctx, deprecation.PROXY_ALIASES
        )
        ssl_verify = kwargs.pop("ssl_verify")
        legacy_without_ssl_verify = deprecation.pop_alias_options(
            ctx, kwargs, deprecation.SSL_VERIFY_ALIASES
        )
        legacy_ssl_verify = (
            None if legacy_without_ssl_verify is None else not legacy_without_ssl_verify
        )
        if (
            ctx.get_parameter_source("ssl_verify") != ParameterSource.COMMANDLINE
            and deprecation.used_on_command_line(ctx, deprecation.SSL_VERIFY_ALIASES)
        ) or ssl_verify is None:
            ssl_verify = legacy_ssl_verify
            deprecation.keep_alias_source(
                ctx, "ssl_verify", deprecation.SSL_VERIFY_ALIASES
            )
            # Warn about the variable only when its value is the one used.
            legacy_envvar = deprecation.alias_envvar(
                ctx, deprecation.SSL_VERIFY_ALIASES
            )
            if legacy_envvar:
                deprecation.warn_envvar(legacy_envvar, "CLOUDSMITH_SSL_VERIFY=0")
        ctx.params["ssl_verify"] = ssl_verify
        opts.ssl_verify = ssl_verify
        usage_capture.record_session(ctx)
        opts.ssl_verify_strict = kwargs.pop("ssl_verify_strict")
        opts.api_user_agent = kwargs.pop("api_user_agent")
        opts.api_headers = kwargs.pop("api_headers")

        validators.validate_url("api_host", opts.api_host)
        validators.validate_url("proxy", opts.proxy)
        _guard_untrusted_endpoints(
            ctx, opts, host_suffixes, proxy_suffixes, proxy_trusted=proxy_from_alias
        )

        set_default_proxy(opts.proxy)
        opts.session = _create_session(
            proxy=opts.proxy,
            ssl_verify=opts.ssl_verify,
            ssl_verify_strict=opts.ssl_verify_strict,
            user_agent=opts.api_user_agent,
            headers=opts.api_headers,
            error_retry_cb=report_retry,
            retry_after_budget=SESSION_RETRY_AFTER_BUDGET,
        )
        # A group (e.g. `mcp`) defers to its subcommand, whose options win.
        if not ctx.invoked_subcommand:
            update_check.start(ctx, opts)

        kwargs["opts"] = opts
        return ctx.invoke(f, *args, **kwargs)

    return wrapper


def _parse_detector_ids(value):
    """Split a comma-separated detector id string into stripped, lowercased ids."""
    return [
        token.strip().lower() for token in (value or "").split(",") if token.strip()
    ]


def _config_disabled_detectors(value):
    """Detector ids disabled via the config-file ``oidc_disabled_detectors`` key."""
    return frozenset(_parse_detector_ids(value))


def _warn_on_oidc_detector_controls(order, disabled):
    """Warn when the OIDC detector order/disable controls look misconfigured.

    Advisory only — detection itself is resolved in the core detectors module;
    these warnings surface user-facing mistakes (a typo'd id, or controls that
    leave nothing enabled) without aborting the credential fallback chain.
    """
    valid_ids = [detector_cls.id for detector_cls in registered_detectors()]
    order_ids = _parse_detector_ids(order)

    unknown_ids = [
        identifier for identifier in order_ids if identifier not in valid_ids
    ]
    if unknown_ids:
        click.secho(
            "OIDC: ignoring unknown detector id(s) in --oidc-detector-order: "
            f"{', '.join(unknown_ids)}. Valid ids: {', '.join(valid_ids)}.",
            fg="yellow",
            err=True,
        )

    candidate_ids = [i for i in order_ids if i in valid_ids] if order_ids else valid_ids
    enabled_ids = [i for i in candidate_ids if i not in disabled]
    if (order_ids or disabled) and not enabled_ids:
        click.secho(
            "OIDC: no detectors are enabled after applying the detector "
            "order/disable controls; OIDC auto-discovery will be skipped.",
            fg="yellow",
            err=True,
        )


def resolve_credentials(f=None, *, defer=False):
    """Resolve credentials via the provider chain. Depends on initialise_session.

    With ``defer=True``, the command resolves them from ``opts.credential_context``.
    """
    if f is None:
        return functools.partial(resolve_credentials, defer=defer)

    @click.option(
        "--oidc-audience",
        envvar="CLOUDSMITH_OIDC_AUDIENCE",
        help="The OIDC audience for token requests.",
    )
    @click.option(
        "-w",
        "--workspace",
        "org",
        envvar=list(WORKSPACE_ENVVARS),
        help="The Cloudsmith Workspace slug.",
    )
    @deprecation.alias_options(deprecation.WORKSPACE_ALIASES)
    @click.option(
        "--oidc-service-slug",
        envvar="CLOUDSMITH_SERVICE_SLUG",
        help="The Cloudsmith service slug for OIDC token exchange.",
    )
    @click.option(
        "--oidc-discovery-disabled",
        default=None,
        is_flag=True,
        envvar="CLOUDSMITH_OIDC_DISCOVERY_DISABLED",
        help="Disable OIDC auto-discovery.",
    )
    @click.option(
        "--oidc-detector-order",
        envvar="CLOUDSMITH_OIDC_DETECTOR_ORDER",
        help="Comma-separated OIDC detector ids to control which detectors "
        "are considered and the order they are tried in.",
    )
    @click.pass_context
    @functools.wraps(f)
    def wrapper(ctx, *args, **kwargs):
        # pylint: disable=missing-docstring
        opts = config.get_or_create_options(ctx)

        oidc_audience = kwargs.pop("oidc_audience")
        org = _resolve_alias(
            ctx, kwargs, "org", WORKSPACE_ENVVARS, deprecation.WORKSPACE_ALIASES
        )
        oidc_service_slug = kwargs.pop("oidc_service_slug")
        oidc_discovery_disabled = _pop_boolean_flag(kwargs, "oidc_discovery_disabled")
        oidc_detector_order = kwargs.pop("oidc_detector_order")

        if oidc_audience:
            opts.oidc_audience = oidc_audience
        if org:
            opts.org = org
        if oidc_service_slug:
            opts.oidc_service_slug = oidc_service_slug
        if oidc_discovery_disabled:
            opts.oidc_discovery_disabled = oidc_discovery_disabled
        if oidc_detector_order:
            opts.oidc_detector_order = oidc_detector_order

        oidc_disabled_detectors = disabled_detectors_from_env(
            os.environ
        ) | _config_disabled_detectors(opts.oidc_disabled_detectors)
        _warn_on_oidc_detector_controls(
            opts.oidc_detector_order, oidc_disabled_detectors
        )

        is_auth_command = ctx.command.name in ("authenticate", "login")
        context = CredentialContext(
            session=opts.session,
            api_key_from_flag=opts.api_key_from_flag,
            api_key_from_env=opts.api_key_from_env,
            api_key_from_file=opts.api_key_from_file,
            api_host=opts.api_host or "https://api.cloudsmith.io",
            creds_file_path=ctx.meta.get("creds_file"),
            profile=ctx.meta.get("profile"),
            debug=opts.debug,
            oidc_audience=opts.oidc_audience,
            org=opts.org,
            oidc_service_slug=opts.oidc_service_slug,
            oidc_discovery_disabled=opts.oidc_discovery_disabled,
            oidc_detector_order=opts.oidc_detector_order,
            oidc_disabled_detectors=oidc_disabled_detectors,
            warning_writer=lambda message: click.echo(message, err=True),
            skip_keyring_refresh=is_auth_command,
        )

        credential = None if defer else CredentialProviderChain().resolve(context)

        if context.keyring_refresh_failed and not is_auth_command:
            if credential:
                message = (
                    "Using the existing access token until it expires."
                    if credential.source_name == "keyring"
                    else (
                        "The SAML session could not be renewed. "
                        "Falling back to alternative authentication."
                    )
                )
            elif context.keyring_refresh_rejected:
                message = (
                    "Your SAML session has expired. Run 'cloudsmith auth' to "
                    "authenticate again; continuing without SAML authentication."
                )
            elif context.keyring_refresh_unrenewable:
                message = (
                    "The SAML session has no refresh token and its access token "
                    "has expired. Run 'cloudsmith auth' to authenticate again; "
                    "continuing without SAML authentication."
                )
            else:
                message = _expired_saml_renewal_message(context.keyring_refresh_error)
            click.secho(message, fg="yellow", err=True)

        opts.credential = credential
        if defer:
            opts.credential_context = context
        usage_capture.record_credential(ctx, credential)

        kwargs["opts"] = opts
        return ctx.invoke(f, *args, **kwargs)

    return initialise_session(wrapper)


def initialise_api(f=None, *, defer_credentials=False, allow_http_debug=True):
    """Initialise the Cloudsmith API for use. Depends on resolve_credentials."""
    if f is None:
        return functools.partial(
            initialise_api,
            defer_credentials=defer_credentials,
            allow_http_debug=allow_http_debug,
        )

    @click.option(
        "-R",
        "--without-rate-limit",
        default=None,
        is_flag=True,
        help="Don't obey the suggested rate limit interval. The CLI will "
        "otherwise automatically sleep between commands to ensure that you do "
        "not hit the server-side rate limit.",
    )
    @click.option(
        "--rate-limit-warning",
        default=30,
        help="When rate limiting, display information that it is happening "
        "if wait interval is higher than this setting. By default no "
        "information will be printed. Set to zero to always see it.",
    )
    @click.option(
        "--error-retry-max",
        default=6,
        help="The maximum amount of times to retry on errors received from "
        "the API, as determined by the --error-retry-codes parameter.",
    )
    @click.option(
        "--error-retry-backoff",
        default=1.0,
        type=float,
        help="The backoff factor determines how long to wait in seconds "
        "between error retries. The backoff factor is multiplied by the "
        "amount of retries so far. So if 1.0, then the wait is 1.0s then "
        "2.0s, then 4.0s, and so forth.",
    )
    @click.option(
        "--error-retry-codes",
        default="429,500,502,503,504",
        help="The status codes that when received from the API will cause "
        "a retry (if --error-retry-max is > 0). By default this will be for "
        "429, 500, 502, 503 and 504 error codes.",
    )
    @click.pass_context
    @functools.wraps(f)
    def wrapper(ctx, *args, **kwargs):
        # pylint: disable=missing-docstring
        from ..core.api.init import initialise_api as _initialise_api

        opts = config.get_or_create_options(ctx)
        opts.rate_limit = _pop_boolean_flag(kwargs, "without_rate_limit", invert=True)
        opts.rate_limit_warning = kwargs.pop("rate_limit_warning")
        opts.error_retry_max = kwargs.pop("error_retry_max")
        opts.error_retry_backoff = kwargs.pop("error_retry_backoff")
        opts.error_retry_codes = kwargs.pop("error_retry_codes")
        opts.error_retry_cb = report_retry

        def call_print_rate_limit_info_with_opts(rate_info):
            utils.print_rate_limit_info(opts, rate_info)

        opts.api_config = _initialise_api(
            debug=opts.debug and allow_http_debug,
            host=opts.api_host,
            credential=opts.credential,
            proxy=opts.proxy,
            ssl_verify=opts.ssl_verify,
            ssl_verify_strict=opts.ssl_verify_strict,
            user_agent=opts.api_user_agent,
            headers=opts.api_headers,
            rate_limit=opts.rate_limit,
            rate_limit_callback=call_print_rate_limit_info_with_opts,
            error_retry_max=opts.error_retry_max,
            error_retry_backoff=opts.error_retry_backoff,
            error_retry_codes=opts.error_retry_codes,
            error_retry_cb=opts.error_retry_cb,
        )

        kwargs["opts"] = opts
        return ctx.invoke(f, *args, **kwargs)

    return resolve_credentials(wrapper, defer=defer_credentials)


def initialise_mcp(f):
    @click.option(
        "-a",
        "--all-tools",
        default=False,
        is_flag=True,
        help="Show all tools",
    )
    @click.option(
        "-D",
        "--allow-destructive-tools",
        default=False,
        is_flag=True,
        help="Allow destructive tools to be used",
    )
    @click.pass_context
    @functools.wraps(f)
    def wrapper(ctx, *args, **kwargs):
        from ..core.mcp import server

        opts = kwargs.get("opts")

        all_tools = kwargs.pop("all_tools")
        allow_destructive_tools = kwargs.pop("allow_destructive_tools")

        mcp_server = server.DynamicMCPServer(
            api_config=opts.api_config,
            debug_mode=opts.debug,
            allow_destructive_tools=allow_destructive_tools,
            allowed_tool_groups=opts.mcp_allowed_tool_groups,
            allowed_tools=opts.mcp_allowed_tools,
            force_all_tools=all_tools,
        )
        kwargs["mcp_server"] = mcp_server
        return ctx.invoke(f, *args, **kwargs)

    return wrapper
