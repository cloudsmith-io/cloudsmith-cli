# Copyright 2026 Cloudsmith Ltd
"""Install/uninstall/list commands for credential helpers.

Provides ``credential-helper install``, ``credential-helper uninstall``, and
``credential-helper list`` to manage the on-PATH launcher binary and the
``config.json`` entries for each supported credential helper.
"""

from __future__ import annotations

import sys
from functools import partial, wraps
from urllib.parse import urlsplit

import click
from click.core import ParameterSource

from cloudsmith_cli.core.cache_utils import ConfigFileParseError
from cloudsmith_cli.credential_helpers.cargo.installer import CargoInstaller
from cloudsmith_cli.credential_helpers.generic import PartialInstallError
from cloudsmith_cli.credential_helpers.gradle.installer import GradleInstaller
from cloudsmith_cli.credential_helpers.launchers import UnsafeLauncherValue
from cloudsmith_cli.credential_helpers.maven.extensions import ExtensionsFileError
from cloudsmith_cli.credential_helpers.maven.installer import (
    MavenInstaller,
    MavenrcNotSupported,
)
from cloudsmith_cli.credential_helpers.maven_tools import (
    BuildToolError,
    ConfigFileConflict,
    ProjectNotFound,
)
from cloudsmith_cli.credential_helpers.nuget.installer import NuGetInstaller
from cloudsmith_cli.credential_helpers.pnpm.installer import PNPMInstaller
from cloudsmith_cli.credential_helpers.sbt.installer import SbtInstaller
from cloudsmith_cli.credential_helpers.terraform.installer import (
    TerraformHelperExeNotFound,
    TerraformInstaller,
    TerraformPluginDirError,
    _terraformrc_path,
)
from cloudsmith_cli.credential_helpers.terraform.terraformrc import (
    TerraformrcConflictError,
)
from cloudsmith_cli.credential_helpers.yarn.installer import YarnInstaller

from ....core.session import create_requests_session
from ....credential_helpers.docker.installer import (
    DockerInstaller,
    HelperScopeConflict,
)
from ... import deprecation, early_access, utils, validators
from ...decorators import (
    command_line_value,
    common_api_auth_options,
    common_cli_config_options,
    common_cli_output_options,
    resolve_credentials,
)
from ...usage_capture import TrackedCommand

# ---------------------------------------------------------------------------
# Helper registry — extend here when new helpers are added
# ---------------------------------------------------------------------------

_INSTALLERS: dict[str, type] = {
    "docker": DockerInstaller,
    "pnpm": PNPMInstaller,
    "cargo": CargoInstaller,
    "terraform": TerraformInstaller,
    "nuget": NuGetInstaller,
    "maven": MavenInstaller,
    "gradle": GradleInstaller,
    "sbt": SbtInstaller,
    "yarn": YarnInstaller,
}


def _get_installer(name: str):
    """Return an instantiated installer for *name*, or exit with a clear error.

    Parameters
    ----------
    name:
        The helper name as supplied by the user (e.g. ``"docker"``).

    Returns
    -------
    BaseInstaller
        An instance of the appropriate installer class.

    Raises
    ------
    SystemExit
        If *name* is not in :data:`_INSTALLERS`.
    """
    cls = _INSTALLERS.get(name)
    if cls is None:
        available = ", ".join(sorted(_INSTALLERS))
        click.echo(
            f"Error: unknown helper {name!r}. Available helpers: {available}",
            err=True,
        )
        sys.exit(1)
    return cls()


class HelperOption(click.Option):
    """A flag that only the helpers in *helpers* accept."""

    def __init__(self, *args, helpers: tuple[str, ...], **kwargs):
        super().__init__(*args, **kwargs)
        self.helpers = helpers


def _helper_options(ctx: click.Context, helper: str) -> dict[str, bool]:
    """Return the helper flags that were given, or fail if *helper* does not accept one."""
    given = {}
    for param in ctx.command.params:
        if not isinstance(param, HelperOption) or not ctx.params[param.name]:
            continue
        if helper not in param.helpers:
            raise click.UsageError(
                f"{param.opts[0]} applies only to {', '.join(param.helpers)}.", ctx
            )
        given[param.name] = True
    return given


def _download_session(opts):
    """Return a session with the proxy and TLS settings of the command.

    The session goes to the public maven-tools repository, so it does not get
    the --api-headers that are for the API host.
    """
    return create_requests_session(
        proxy=opts.proxy,
        ssl_verify=opts.ssl_verify,
        ssl_verify_strict=opts.ssl_verify_strict,
        user_agent=opts.api_user_agent,
    )


def _terraform_helper_args(ctx, opts, repo: str | None = None) -> tuple[str, ...]:
    """Build the terraformrc ``args`` list from the resolved config.

    Baking ``-w``/``-r``/``-P`` into the block means ``terraform init`` works
    with no environment variables and no hand-edited config. Only values
    actually supplied are written, so an install without ``-w``/``--repo``/
    ``-P`` leaves ``args = []``. The API host and proxy are baked in too, so
    the helper looks up domains on the same API host, through the same proxy,
    as the install. A proxy URL with credentials is never baked in: Terraform
    passes ``args`` on the helper's command line, where any local user can read
    them.

    A non-default ``--config-file``/``--credentials-file`` is also baked in: the
    helper is later invoked by ``terraform init`` in a fresh process with none
    of this invocation's flags, so without pinning them Terraform would resolve
    credentials from the default search path instead of the files the operator
    installed with.
    """
    args: list[str] = []
    if opts.org:
        args.extend(["-w", opts.org])
    if repo:
        args.extend(["-r", repo])
    profile = ctx.meta.get("profile")
    if profile:
        args.extend(["-P", profile])
    config_file = ctx.meta.get("config_file")
    if config_file:
        args.extend(["--config-file", config_file])
    creds_file = ctx.meta.get("creds_file")
    if creds_file:
        args.extend(["--credentials-file", creds_file])
    if opts.api_host:
        args.extend(["--api-host", opts.api_host])
    if opts.proxy and not _url_has_credentials(opts.proxy):
        args.extend(["--proxy", opts.proxy])
    return tuple(args)


def _url_has_credentials(url: str) -> bool:
    """Return True if the URL carries a username or password."""
    # Only a leading scheme introduces the authority. A path can contain ://.
    authority = validators.API_HOST_SCHEME_RE.sub("", url.strip()).lstrip("/")
    parsed = urlsplit("//" + authority)
    return parsed.username is not None or parsed.password is not None


def _terraform_proxy_next_steps(opts) -> list[str]:
    """Return the post-install guidance when the proxy was not baked in."""
    if not opts.proxy or not _url_has_credentials(opts.proxy):
        return []
    return [
        (
            "Next steps: the proxy URL contains credentials, so it was not"
            " written to the Terraform config. export CLOUDSMITH_PROXY=<proxy-url>"
            " in the environment that runs `terraform init`."
        ),
    ]


# Other users can read a launcher, so it never holds a secret.  A proxy URL can
# hold credentials.  The colour settings are for the terminal of the install.
# Trust exceptions for directory-relative config belong to the runtime environment.
_NEVER_KEPT = (
    "allowed_api_host_suffixes",
    "allowed_proxy_suffixes",
    "api_key",
    "api_headers",
    "keyring_key",
    "proxy",
    "color",
    "force_color_env",
)


def _main_envvar(option) -> str:
    """Return the main environment variable of *option*."""
    names = option.envvar
    return names if isinstance(names, str) else names[0]


def _launcher_settings_from_cli(ctx: click.Context) -> dict[str, str]:
    """Return the ``CLOUDSMITH_*`` settings that a launcher keeps.

    An option with a ``CLOUDSMITH_*`` environment variable is kept when its
    value came from a flag or from the environment.  A value from a config
    file is not kept, because the helper reads that file itself.  An option
    of this command replaces the same option of a parent command.  A
    deprecated spelling is kept under the environment variable of the option
    that replaces it.
    """
    contexts = [ctx]
    while (parent := contexts[0].parent) is not None:
        contexts.insert(0, parent)

    supplied = (ParameterSource.COMMANDLINE, ParameterSource.ENVIRONMENT)
    settings = {}
    for context in contexts:
        for option in context.command.params:
            if (
                option.name in _NEVER_KEPT
                or option.name not in context.params
                or not option.envvar
            ):
                continue
            envvar = _main_envvar(option)
            source = context.get_parameter_source(option.name)
            if envvar.startswith("CLOUDSMITH_") and source in supplied:
                value = context.params[option.name]
                settings[envvar] = (
                    str(value).lower() if isinstance(value, bool) else value
                )
    return settings


def _validate_launcher_host(f):
    """Reject secrets before credential providers can report the API host."""

    @click.pass_context
    @wraps(f)
    def wrapper(ctx, *args, **kwargs):
        installer = _INSTALLERS.get(kwargs["helper"])
        if getattr(installer, "KEEPS_INSTALL_TIME_SETTINGS", False):
            # Config-file values stay in the file. Only a flag or environment
            # value will be copied into the launcher.
            context = ctx
            while context is not None:
                if context.get_parameter_source("api_host") in (
                    ParameterSource.COMMANDLINE,
                    ParameterSource.ENVIRONMENT,
                ):
                    _check_launcher_host(context.params["api_host"])
                    break
                context = context.parent
        return ctx.invoke(f, *args, **kwargs)

    return wrapper


def _check_launcher_host(api_host: str) -> None:
    """Only allow API host URLs safe to persist in a readable launcher."""
    if "?" in api_host or "#" in api_host:
        raise click.ClickException(
            "Remove the query or fragment from the API host. The CLI needs a base "
            "URL to append API paths. If the URL also contains credentials, keep "
            "the cleaned base URL in a private config.ini profile."
        )
    if "@" in api_host:
        raise click.ClickException(
            "The API host contains credentials and other users can read the launcher. "
            "Set api_host in a profile of a config.ini file that only you can read. "
            "Then install with -P <profile>, without --api-host or CLOUDSMITH_API_HOST."
        )


_REPO_FLAGS = ("-r", "--repo", "--repository")


def _terraform_next_steps(helper_args: tuple[str, ...]) -> list[str]:
    """Return the post-install guidance for the required repository.

    Terraform never tells the credentials helper which repository is being
    requested, so the helper needs the repository supplied out-of-band. If it
    was not baked into the generated ``args`` at install time, tell the user how
    to provide it: set ``CLOUDSMITH_REPO`` or add ``--repo`` to the terraformrc
    ``args``. Returns an empty list when a repository is already configured.
    """
    has_repo = any(
        a in _REPO_FLAGS or a.split("=", 1)[0] in _REPO_FLAGS for a in helper_args
    )
    if has_repo:
        return []
    rc_path = _terraformrc_path()
    return [
        (
            "Next steps: the Terraform helper requires a repository, which"
            " Terraform does not pass to credentials helpers. Provide it in one"
            " of these ways:"
        ),
        (
            "  - export CLOUDSMITH_REPO=<your-repo> in the environment that runs"
            " `terraform init`, or"
        ),
        (
            f"  - add it to the args in {rc_path}, e.g."
            ' args = ["--repo", "<your-repo>", ...].'
        ),
    ]


def _terraform_workspace_next_steps(helper_args: tuple[str, ...]) -> list[str]:
    """Return the post-install guidance when no Workspace is baked in.

    The helper needs a Workspace to match custom domains and to scope the
    token for a Cloudsmith-owned host.
    """
    if "-w" in helper_args:
        return []
    rc_path = _terraformrc_path()
    return [
        (
            "Next steps: the Terraform helper needs a Workspace to match custom"
            " domains and to scope tokens. Provide it in one of these ways:"
        ),
        (
            "  - export CLOUDSMITH_WORKSPACE=<your-workspace> in the environment"
            " that runs `terraform init`, or"
        ),
        (
            f"  - add it to the args in {rc_path}, e.g."
            ' args = ["-w", "<your-workspace>", ...].'
        ),
    ]


# ---------------------------------------------------------------------------
# install
# ---------------------------------------------------------------------------


@early_access.value("helper", "nuget", what="The NuGet credential provider")
@early_access.value("helper", "yarn", what="The Yarn credential helper")
@click.command("install", cls=TrackedCommand)
@click.argument("helper")
@click.option(
    "--bin-dir",
    default=None,
    help="Directory to install the launcher binary. "
    "[default: ~/.cloudsmith/bin, or Terraform's plugin directory]",
)
@click.option(
    "--domain",
    "domains",
    multiple=True,
    help="Additional registry hostname to configure (repeatable).",
)
@click.option(
    "--dry-run",
    is_flag=True,
    default=False,
    help="Show what would be done without making any changes.",
)
@click.option(
    "--no-discover",
    is_flag=True,
    default=False,
    help="Disable automatic discovery of custom domains.",
)
@click.option(
    "--refresh",
    is_flag=True,
    default=False,
    help="Bypass the custom-domain cache and fetch fresh data from the API.",
)
@click.option(
    "-r",
    "--repo",
    "--repository",
    "repo",
    default=None,
    help="Terraform only: bake this repository into the terraformrc `args` "
    "list (as `-r <repo>`) so `terraform init` needs no CLOUDSMITH_REPO env "
    "var. Terraform does not pass the repository to a credentials helper.",
)
@click.option(
    "--local",
    cls=HelperOption,
    helpers=("maven", "sbt", "yarn"),
    is_flag=True,
    default=False,
    help="Maven, sbt and Yarn only: set up the project in the current directory "
    "instead of every build of the user.",
)
@click.option(
    "--mavenrc",
    cls=HelperOption,
    helpers=("maven",),
    is_flag=True,
    default=False,
    help="Maven only: load the extension through ~/.mavenrc instead of "
    "~/.m2/extensions.xml. Use it for Maven 3.9 and earlier.",
)
@common_cli_config_options
@common_cli_output_options
@common_api_auth_options
@_validate_launcher_host
@resolve_credentials
@click.pass_context
def install_cmd(
    ctx,
    opts,
    helper: str,
    bin_dir: str | None,
    domains: tuple[str, ...],
    dry_run: bool,
    no_discover: bool,
    refresh: bool,
    repo: str | None,
    local: bool,
    mavenrc: bool,
) -> None:
    """Install a credential helper launcher and configure the package manager.

    HELPER is the name of the credential helper to install: one of ``cargo``,
    ``docker``, ``gradle``, ``maven``, ``nuget``, ``pnpm``, ``sbt``, ``terraform`` or
    ``yarn``.

    NuGet 6.13+ (.NET SDK 9.0.200+, Visual Studio 17.13+) finds the provider
    on PATH. Add the launcher directory to PATH in the shell or IDE that runs
    NuGet. Use --workspace to discover custom feeds or --domain to name a host.

    Docker keeps the profile and Workspace supplied by flags or environment
    variables in a named launcher. When you supply only one, the other uses
    the configuration or its default. Without either, the launcher reads both
    from the environment where Docker runs. API keys stay out of the launcher.

    Docker may run the launcher from another directory. If you rely on a
    project-local config.ini or credentials.ini, pass --config-file or
    --credentials-file explicitly so the launcher keeps its absolute path.

    Docker requires verified HTTPS to discover custom registries. With
    verification disabled, only previously verified cache entries can
    authorize custom registries. Docker --refresh requires discovery, a
    Workspace and credentials. If the refresh fails, the launcher and
    Docker config stay unchanged.

    Important for pnpm: The tokenHelper directive is only honored in the
    user-level ~/.npmrc file, not in a project-level .npmrc. This is a pnpm
    security restriction. The absolute path to the launcher is automatically
    calculated and configured.

    Examples:

    \b
        # Install credential helper
        $ cloudsmith credential-helper install HELPER

    \b
        # Install with a custom domain
        $ cloudsmith credential-helper install HELPER --domain my.registry.example.com

    \b
        # Preview without making changes
        $ cloudsmith credential-helper install HELPER --dry-run

    \b
        # Disable automatic custom-domain discovery
        $ cloudsmith credential-helper install HELPER --no-discover

    \b
        # Terraform: bake the repository into the terraformrc args so
        # `terraform init` needs no CLOUDSMITH_REPO env var
        $ cloudsmith credential-helper install terraform -w acme --repo my-repo

    \b
        # Install the Maven extension
        $ cloudsmith credential-helper install maven

    \b
        # Import the Yarn plugin into the project in the current directory
        $ cloudsmith credential-helper install yarn --local
    """
    installer = _get_installer(helper)
    helper_options = _helper_options(ctx, helper)
    if local and mavenrc:
        raise click.UsageError("Use --local or --mavenrc, not both.", ctx)

    install_kwargs = {
        "bin_dir": bin_dir,
        "domains": domains,
        "dry_run": dry_run,
        "discover": not no_discover,
        "refresh": refresh,
        "org": opts.org,
        "credential": opts.credential,
        "api_host": opts.api_host,
        **helper_options,
    }
    if getattr(installer, "downloads_files", False):
        install_kwargs["session"] = _download_session(opts)

    # Terraform bakes the resolved org/profile into the terraformrc `args` list
    # so `terraform init` needs neither env vars nor a hand-edited config. The
    # wrapper forwards these to the CLI ahead of the hostname at call time.
    helper_args: tuple[str, ...] = ()
    if helper == "terraform":
        helper_args = _terraform_helper_args(ctx, opts, repo)
        install_kwargs["helper_args"] = helper_args

    if helper == "docker":
        install_kwargs["tls"] = {
            "ssl_verify": opts.ssl_verify,
            "ssl_verify_strict": opts.ssl_verify_strict,
        }
    if getattr(installer, "KEEPS_INSTALL_TIME_SETTINGS", False):
        install_kwargs["launcher_env"] = _launcher_settings_from_cli(ctx)
    install_kwargs.update(_progress_option(installer))

    try:
        actions = installer.install(**install_kwargs)
    except (
        ConfigFileParseError,
        TerraformrcConflictError,
        TerraformHelperExeNotFound,
        TerraformPluginDirError,
        ProjectNotFound,
        ExtensionsFileError,
        ConfigFileConflict,
        UnsafeLauncherValue,
        HelperScopeConflict,
        MavenrcNotSupported,
        BuildToolError,
    ) as exc:
        raise click.ClickException(str(exc))
    except OSError as exc:
        raise click.ClickException(
            f"Failed to install {helper!r} credential helper: {exc}"
        )
    except PartialInstallError as exc:
        actions = exc.actions
        ec = exc.exit_code
    else:
        ec = 0

    use_stderr = utils.should_use_stderr(opts)
    warnings = [a for a in actions if a.startswith("WARNING")]
    normal = [a for a in actions if not a.startswith("WARNING")]

    next_steps: list[str] = list(getattr(installer, "NEXT_STEPS", ()))
    if helper == "terraform":
        next_steps = (
            _terraform_workspace_next_steps(helper_args)
            + _terraform_next_steps(helper_args)
            + _terraform_proxy_next_steps(opts)
        )

    data = {
        "helper": helper,
        "dry_run": dry_run,
        "actions": normal,
        "warnings": warnings,
        "next_steps": next_steps,
    }
    if utils.maybe_print_as_json(opts, data):
        sys.exit(ec)

    if dry_run:
        click.echo("Dry run - no changes will be made:", err=use_stderr)
    for action in normal:
        click.echo(f"  {action}" if dry_run else action, err=use_stderr)
    for warning in warnings:
        click.secho(f"  {warning}" if dry_run else warning, err=True, fg="yellow")
    for line in next_steps:
        click.secho(line, err=use_stderr, fg="cyan")
    sys.exit(ec)


# ---------------------------------------------------------------------------
# uninstall
# ---------------------------------------------------------------------------


@early_access.value("helper", "nuget", what="The NuGet credential provider")
@early_access.value("helper", "yarn", what="The Yarn credential helper")
@click.command("uninstall", cls=TrackedCommand)
@click.argument("helper")
@click.option(
    "--bin-dir",
    default=None,
    help="Directory where the launcher binary was installed. "
    "[default: ~/.cloudsmith/bin, or Terraform's plugin directory]",
)
@click.option(
    "--dry-run",
    is_flag=True,
    default=False,
    help="Show what would be done without making any changes.",
)
@click.option(
    "--local",
    cls=HelperOption,
    helpers=("maven", "sbt", "yarn"),
    is_flag=True,
    default=False,
    help="Maven, sbt and Yarn only: remove the setup of the project in the "
    "current directory.",
)
@click.option(
    "--remove-stale-mappings",
    cls=HelperOption,
    helpers=("docker",),
    is_flag=True,
    help="Docker only: remove mappings for a missing scoped launcher. "
    "Supply the original -P or -w flags and check --dry-run first. "
    "This never deletes a launcher.",
)
@click.option(
    "-w",
    "--workspace",
    "workspace",
    help="Docker only: remove the helper that was installed for this Workspace.",
)
@deprecation.alias_options(deprecation.WORKSPACE_ALIASES)
@common_cli_config_options
@common_cli_output_options
@click.pass_context
def uninstall_cmd(
    ctx,
    opts,
    helper: str,
    bin_dir: str | None,
    dry_run: bool,
    local: bool,
    workspace: str | None,
    **workspace_aliases,
) -> None:
    """Uninstall a credential helper launcher and remove its config entries.

    HELPER is the name of the credential helper to uninstall: one of ``cargo``,
    ``docker``, ``gradle``, ``maven``, ``nuget``, ``pnpm``, ``sbt``, ``terraform`` or
    ``yarn``.

    For Docker, use -P and -w to match the profile and Workspace supplied by
    flags or environment variables at install time. For example, remove a
    Workspace-only install with ``uninstall docker -w acme``. With neither flag,
    uninstall selects the unscoped helper regardless of the current environment.
    If you installed with --bin-dir, pass that directory again.

    If a scoped launcher was deleted, use --remove-stale-mappings only after
    checking that no other installation uses that helper name. The mapping
    records the name alone, so the original scope cannot be verified.

    Examples:

    \b
        # Uninstall Docker credential helper
        $ cloudsmith credential-helper uninstall docker

    \b
        # Preview without making changes
        $ cloudsmith credential-helper uninstall docker --dry-run

    \b
        # Uninstall the Maven extension
        $ cloudsmith credential-helper uninstall maven
    """
    installer = _get_installer(helper)
    alias_workspace = deprecation.pop_alias_options(
        ctx, workspace_aliases, deprecation.WORKSPACE_ALIASES
    )
    if helper != "docker" and (workspace is not None or alias_workspace is not None):
        raise click.UsageError("--workspace applies only to docker.", ctx)
    uninstall_kwargs = {
        "bin_dir": bin_dir,
        "dry_run": dry_run,
        **_helper_options(ctx, helper),
        **_progress_option(installer),
    }
    # The scope comes only from flags, so that a shell with CLOUDSMITH_PROFILE
    # or CLOUDSMITH_WORKSPACE can still remove the unscoped helper.
    if helper == "docker":
        uninstall_kwargs["profile"] = command_line_value(ctx, "profile")
        uninstall_kwargs["workspace"] = (
            workspace if workspace is not None else alias_workspace
        )
    try:
        actions = installer.uninstall(**uninstall_kwargs)
    except (
        ConfigFileParseError,
        ProjectNotFound,
        ConfigFileConflict,
        HelperScopeConflict,
        BuildToolError,
    ) as exc:
        raise click.ClickException(str(exc))
    except OSError as exc:
        raise click.ClickException(
            f"Failed to uninstall {helper!r} credential helper: {exc}"
        )

    use_stderr = utils.should_use_stderr(opts)
    warnings = [a for a in actions if a.startswith("WARNING")]
    normal = [a for a in actions if not a.startswith("WARNING")]
    data = {
        "helper": helper,
        "dry_run": dry_run,
        "actions": normal,
        "warnings": warnings,
    }
    if utils.maybe_print_as_json(opts, data):
        return

    if dry_run:
        click.echo("Dry run - no changes will be made:", err=use_stderr)
    for action in normal:
        click.echo(f"  {action}" if dry_run else action, err=use_stderr)
    for warning in warnings:
        click.secho(f"  {warning}" if dry_run else warning, err=True, fg="yellow")


def _progress_option(installer) -> dict:
    """Return the callback that says why the command waits, for an installer that asks a build tool."""
    if getattr(installer, "ASKS_BUILD_TOOL", False):
        return {"progress": partial(click.echo, err=True)}
    return {}


# ---------------------------------------------------------------------------
# list
# ---------------------------------------------------------------------------


@click.command("list", cls=TrackedCommand)
@common_cli_config_options
@common_cli_output_options
@click.pass_context
def list_cmd(ctx, opts) -> None:
    """List available credential helpers and their installation status.

    Shows which helpers are available, whether their launcher binary is
    present on PATH, and which registry hosts they are configured for.

    For gradle and sbt, list checks only the default locations: init.d in
    $GRADLE_USER_HOME or ~/.gradle, and ~/.sbt/1.0/plugins. Install and
    uninstall ask Gradle and sbt where they read plugins. If gradle.user.home
    or sbt.global.base moves that location, list shows "not installed".

    Example:

    \b
        $ cloudsmith credential-helper list
    """
    use_stderr = utils.should_use_stderr(opts)

    data = []
    for name, cls in sorted(_INSTALLERS.items()):
        installer = cls()
        # Docker can have one helper for each profile and Workspace.
        statuses = getattr(installer, "statuses", None)
        data.extend(
            {
                "helper": name,
                "summary": installer.summary,
                "cred_helper": st.get("name"),
                "launcher": st.get("launcher"),
                "hosts": st.get("hosts", []),
            }
            for st in (statuses() if statuses else [installer.status()])
        )

    if utils.maybe_print_as_json(opts, data):
        return

    for entry in data:
        name = entry["helper"]
        launcher = entry["launcher"]
        hosts = entry["hosts"]
        summary = entry["summary"]

        click.echo(f"{name}  ({summary})", err=use_stderr)
        if entry["cred_helper"]:
            click.echo(f"  helper   : {entry['cred_helper']}", err=use_stderr)
        if launcher:
            click.echo(f"  launcher : {launcher}", err=use_stderr)
        else:
            click.echo("  launcher : not installed", err=use_stderr)
        if hosts:
            click.echo(f"  hosts    : {', '.join(hosts)}", err=use_stderr)
        else:
            click.echo("  hosts    : none configured", err=use_stderr)
