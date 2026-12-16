"""CLI - Configuration."""

import codecs
import configparser
import locale
import os
import re
import stat
import threading
from typing import ClassVar

import click
from click_configfile import (
    ConfigFileReader,
    Param,
    SectionSchema,
    generate_configfile_names,
    matches_section,
    select_config_sections,
)

from ..core.utils import get_data_path, read_file
from . import deprecation, utils, validators

OPTIONS = threading.local()


class ConfigParam(Param):
    # For compatibility with click>=7.0
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.ctx = None

    def parse(self, text):
        if text:
            text = text.strip()
        if self.type.name == "boolean" and not text:
            return None
        return super().parse(text)

    def get_error_hint(self, ctx):
        if self.ctx:
            files = " or ".join(
                os.path.join(path, filename)
                for path in self.ctx.config_searchpath
                for filename in self.ctx.config_files
            )
            msg = f"{self.name} in {files}"
        else:
            msg = f"{self.name} in a config file"
        return msg


def get_default_config_path():
    """Get the default path to cloudsmith config files."""
    return click.get_app_dir("cloudsmith")  # only returns a single path


_CFG_SEARCH_PATHS = (
    ".",
    get_default_config_path(),
    os.path.expanduser("~/.cloudsmith"),
)


class ConfigSchema:
    """Schema for standard configuration."""

    @matches_section("default")
    class Default(SectionSchema):
        """Default configuration schema."""

        api_headers = ConfigParam(name="api_headers", type=str)
        api_host = ConfigParam(name="api_host", type=str)
        api_proxy = ConfigParam(name="api_proxy", type=str)
        proxy = ConfigParam(name="proxy", type=str)
        api_ssl_verify = ConfigParam(name="api_ssl_verify", type=bool, default=True)
        ssl_verify = ConfigParam(name="ssl_verify", type=bool)
        ssl_verify_strict = ConfigParam(
            name="ssl_verify_strict", type=bool, default=True
        )
        api_user_agent = ConfigParam(name="api_user_agent", type=str)
        mcp_allowed_tools = ConfigParam(name="mcp_allowed_tools", type=str)
        mcp_allowed_tool_groups = ConfigParam(name="mcp_allowed_tool_groups", type=str)
        oidc_audience = ConfigParam(name="oidc_audience", type=str)
        workspace = ConfigParam(name="workspace", type=str)
        org = ConfigParam(name="org", type=str)
        organization = ConfigParam(name="organization", type=str)
        oidc_org = ConfigParam(name="oidc_org", type=str)
        oidc_service_slug = ConfigParam(name="oidc_service_slug", type=str)
        oidc_detector_order = ConfigParam(name="oidc_detector_order", type=str)
        oidc_disabled_detectors = ConfigParam(name="oidc_disabled_detectors", type=str)
        metadata_failure_mode = ConfigParam(name="metadata_failure_mode", type=str)
        check_for_update = ConfigParam(name="check_for_update", type=bool, default=True)
        # Strings, not bools: they also take `log` (see telemetry_common).
        telemetry = ConfigParam(name="telemetry", type=str)
        telemetry_usage_reporting = ConfigParam(
            name="telemetry_usage_reporting", type=str
        )
        telemetry_error_reporting = ConfigParam(
            name="telemetry_error_reporting", type=str
        )
        telemetry_install_id = ConfigParam(name="telemetry_install_id", type=str)

    @matches_section("profile:*")
    class Profile(Default):
        """Profile-specific configuration schema.

        Has no defaults, so a key that a profile leaves out keeps its
        [default] value instead of being reset to the schema default.
        """

        api_ssl_verify = ConfigParam(name="api_ssl_verify", type=bool)
        ssl_verify_strict = ConfigParam(name="ssl_verify_strict", type=bool)
        check_for_update = ConfigParam(name="check_for_update", type=bool)


class ConfigReader(ConfigFileReader):
    """Reader for standard configuration."""

    config_files: ClassVar = ["config.ini"]
    config_name = "standard"
    config_searchpath: ClassVar = list(_CFG_SEARCH_PATHS)
    config_section_schemas: ClassVar = [ConfigSchema.Default, ConfigSchema.Profile]

    @classmethod
    def select_config_schema_for(cls, section_name):
        section_schema = super().select_config_schema_for(section_name)
        for v in section_schema.__dict__.values():
            if isinstance(v, ConfigParam):
                v.ctx = cls
        return section_schema

    @classmethod
    def read_config(cls) -> dict[str, dict[str, object]]:
        """Read the config files, each with its own text encoding."""
        # click_configfile reads all files with the locale encoding only.
        parser = configparser.ConfigParser()
        parser.optionxform = str
        for path in generate_configfile_names(cls.config_files, cls.config_searchpath):
            encoding = _get_file_encoding(path)
            try:
                parser.read(path, encoding=encoding)
            except UnicodeDecodeError as exc:
                raise click.ClickException(
                    f"Cannot read {path} as {encoding} text. Save the file as UTF-8."
                ) from exc

        if not cls.config_sections:
            cls.config_sections = cls.collect_config_sections_from_schemas()
        storage: dict[str, dict[str, object]] = {}
        for section_name in select_config_sections(
            parser.sections(), cls.config_sections
        ):
            cls.process_config_section(parser[section_name], storage)
        return storage

    @classmethod
    def get_storage_name_for(cls, section_name):
        """Get storage name for a configuration section."""
        if not section_name or section_name == "default":
            return "default"
        return section_name

    @classmethod
    def get_default_filepath(cls):
        """Get the default filepath for the configuration file."""
        if not cls.config_files:
            return None
        if not cls.config_searchpath:
            return None
        filename = cls.config_files[0]
        filepath = cls.config_searchpath[0]
        return os.path.join(filepath, filename)

    @classmethod
    def create_default_file(
        cls, data: dict[str, str | None] | None = None, mode: int | None = None
    ) -> bool:
        """Create a config file and override data if specified."""
        filepath = cls.get_default_filepath()
        if not filepath:
            return False

        filename = os.path.basename(filepath)
        config = read_file(get_data_path(), filename)

        # Find and replace data in default config
        data = data or {}
        for k, v in data.items():
            v = v or ""
            config = re.sub(
                rf"^({k})\s*=\s*$",
                f"{k} = {v}",
                config,
                flags=re.MULTILINE,
            )

        dirpath = os.path.dirname(filepath)
        if not os.path.exists(dirpath):
            os.makedirs(dirpath)
        file_mode = 0o666 if mode is None else mode
        with open(
            filepath, "w+", opener=lambda path, flags: os.open(path, flags, file_mode)
        ) as f:
            f.write(config)
            if mode is not None and hasattr(os, "fchmod"):
                os.fchmod(f.fileno(), mode)

        return True

    @classmethod
    def get_user_filepath(cls):
        """Get the user-level config file with the highest precedence, existing or not."""
        user_paths = [
            os.path.join(searchpath, filename)
            for searchpath in cls.config_searchpath
            for filename in cls.config_files
            if os.path.isabs(os.path.join(searchpath, filename))
        ]
        existing_paths = [path for path in user_paths if os.path.isfile(path)]
        return (existing_paths or user_paths)[0]

    @classmethod
    def save_workspace(
        cls, workspace: str, profile: str | None = None, path: str | None = None
    ) -> str | None:
        """Write the Workspace to the profile section; return the path if it changed."""
        if path and os.path.isdir(path):
            path = os.path.join(path, "config.ini")
        path = path or cls.get_user_filepath()
        if os.path.exists(path):
            with open(path, encoding=_get_file_encoding(path)) as config_file:
                content = config_file.read()
        else:
            content = read_file(get_data_path(), "config.ini")

        section = (
            f"profile:{profile}" if profile and profile != "default" else "default"
        )
        if _get_section_value(content, section, "workspace") == workspace:
            return None
        updated = _set_section_value(content, section, "workspace", workspace)
        if _get_section_value(updated, section, "workspace") != workspace:
            raise ValueError(f"the CLI cannot change the [{section}] section of {path}")

        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding=_get_file_encoding(path)) as config_file:
            config_file.write(updated)
        return path

    @classmethod
    def find_default_file(cls) -> str | None:
        """Return the first configuration file that exists, or None."""
        for filename in cls.config_files:
            for searchpath in cls.config_searchpath:
                path = os.path.join(searchpath, filename)
                if os.path.exists(path):
                    return path

        return None

    @classmethod
    def has_default_file(cls):
        """Check if a configuration file exists."""
        return cls.find_default_file() is not None

    @classmethod
    def read_relative_config_value(cls, key, profile=None):
        """Read `key` as loaded from directory-relative (untrusted) configs only.

        Loads via the normal machinery but through a reader narrowed to the
        relative search paths/files (e.g. the current working directory);
        absolute/user-level paths and any explicit ``--config-file`` are
        excluded. The value is parsed and quote-stripped exactly as a real run
        would. Returns None when the key is absent or empty.
        """
        relative_searchpath = [p for p in cls.config_searchpath if not os.path.isabs(p)]
        relative_files = [f for f in cls.config_files if not os.path.isabs(f)]
        if not relative_searchpath or not relative_files:
            return None

        relative_reader = type(
            "RelativeConfigReader",
            (cls,),
            {"config_searchpath": relative_searchpath, "config_files": relative_files},
        )
        probe = Options()
        relative_reader.load_config(probe, profile=profile)
        return probe.opts.get(key)

    @classmethod
    def load_config(cls, opts, path=None, profile=None):
        """Load a configuration file into an options object."""
        if path and os.path.exists(path):
            if os.path.isdir(path):
                cls.config_searchpath.insert(0, path)
            else:
                cls.config_files.insert(0, path)

        try:
            config = cls.read_config()
        except (configparser.Error, UnicodeDecodeError) as exc:
            # A malformed file is the user's to fix, not a CLI bug: keep the
            # error as-is for the user, but never send it to error reporting
            # (see core.telemetry.is_reportable).
            exc.report_to_telemetry = False
            raise
        values = config.get("default", {})
        cls._load_values_into_opts(opts, values)

        if profile and profile != "default":
            values = config.get(f"profile:{profile}", {})
            cls._load_values_into_opts(opts, values)

        return values

    @staticmethod
    def _load_values_into_opts(opts, values):
        preferred_workspace = values.get("workspace")
        if isinstance(preferred_workspace, str):
            preferred_workspace = preferred_workspace.strip()
            if preferred_workspace.startswith(('"', "'")):
                preferred_workspace = preferred_workspace[1:]
            if preferred_workspace.endswith(('"', "'")):
                preferred_workspace = preferred_workspace[:-1]
            preferred_workspace = preferred_workspace.strip()
        has_preferred_workspace = bool(preferred_workspace)
        for k, v in values.items():
            if k == "api_ssl_verify" and values.get("ssl_verify") is not None:
                continue
            if k == "api_proxy" and values.get("proxy"):
                continue
            if has_preferred_workspace and k in ("org", "organization", "oidc_org"):
                continue
            if v is None:
                continue
            if isinstance(v, str):
                if v.startswith(('"', "'")):
                    v = v[1:]
                if v.endswith(('"', "'")):
                    v = v[:-1]
                if not v:
                    continue
            else:
                if v is None:
                    continue
            setting = deprecation.CONFIG_KEY_REPLACEMENTS.get(k, k)
            if setting in deprecation.CONFIG_KEY_REPLACEMENTS.values():
                # Record which key set the value last, so a profile that sets
                # the new key clears a deprecated key from [default]. The
                # schema defaults api_ssl_verify to true, so only false shows
                # that the key is set, and only false changes the result.
                is_alias = k != setting and v is not True
                opts.config_keys_in_effect[setting] = k if is_alias else None
            setattr(opts, k, v)


def _get_file_encoding(path: str | os.PathLike[str]) -> str:
    """Get the text encoding of a config file; a new file is UTF-8."""
    try:
        with open(path, "rb") as config_file:
            data = config_file.read()
    except OSError:
        return "utf-8"
    try:
        data.decode("utf-8")
    except UnicodeDecodeError:
        # A file in the locale encoding (for example cp1252 on Windows) must still load.
        return locale.getpreferredencoding(False)
    return "utf-8-sig" if data.startswith(codecs.BOM_UTF8) else "utf-8"


def _get_section_value(content, section, key):
    """Get `key` from the INI `section` of `content`, or None if it does not parse."""
    parser = configparser.ConfigParser(interpolation=None)
    parser.optionxform = str
    try:
        parser.read_string(content)
    except configparser.Error:
        return None
    return parser.get(section, key, fallback=None)


def _set_section_value(content, section, key, value):
    """Set `key` in the INI `section` of `content`, preserving comments and layout."""
    line = f"{key} = {value}"
    header = re.search(rf"^\[{re.escape(section)}\].*$", content, re.MULTILINE)
    if not header:
        separator = "\n\n" if content.strip() else ""
        return f"{content.rstrip()}{separator}[{section}]\n{line}\n"

    next_header = re.compile(r"^\[", re.MULTILINE).search(content, header.end())
    body_end = next_header.start() if next_header else len(content)
    body = content[header.end() : body_end]
    entry = re.compile(rf"^{re.escape(key)}[ \t]*[=:].*$", re.MULTILINE)
    if entry.search(body):
        body = entry.sub(lambda _: line, body, count=1)
    else:
        body = f"\n{line}{body}"
    return content[: header.end()] + body + content[body_end:]


class CredentialsSchema:
    """Schema for credentials configuration."""

    @matches_section("default")
    class Default(SectionSchema):
        """Default configuration schema."""

        api_key = ConfigParam(name="api_key", type=str)

    @matches_section("profile:*")
    class Profile(Default):
        """Profile-specific configuration schema."""


class CredentialsReader(ConfigReader):
    """Reader for credentials configuration."""

    config_files: ClassVar = ["credentials.ini"]
    config_name = "credentials"
    config_searchpath: ClassVar = list(_CFG_SEARCH_PATHS)
    config_section_schemas: ClassVar = [
        CredentialsSchema.Default,
        CredentialsSchema.Profile,
    ]

    @classmethod
    def find_existing_files(cls):
        """Return a list of existing credentials file paths."""
        paths = []
        seen = set()
        for filename in cls.config_files:
            for searchpath in cls.config_searchpath:
                path = os.path.join(searchpath, filename)
                if os.path.exists(path) and path not in seen:
                    paths.append(path)
                    seen.add(path)
        return paths

    @classmethod
    def _set_api_key(cls, path: str | os.PathLike[str], api_key: str = "") -> None:
        """Write api_key value in a credentials file, preserving structure."""
        # Text mode reads CRLF as LF, so no "\r" reaches the pattern.
        with open(path, encoding=_get_file_encoding(path)) as f:
            content = f.read()
        line = f"api_key = {api_key}" if api_key else "api_key ="
        # "[ \t]" and not "\s": "\s" also matches a newline, so an empty
        # key would consume the next lines and the next section header.
        content = re.sub(
            r"^api_key[ \t]*[=:].*$",
            lambda _: line,
            content,
            flags=re.MULTILINE,
        )
        if api_key:
            # The CLI reads [default] when no profile is selected, so a new
            # key must be saved there even when the file has no api_key line.
            content = _set_section_value(content, "default", "api_key", api_key)
        # "r+" keeps a read-only file unchanged. The mode changes through the open
        # file, so it applies to the file that gets the key.
        with open(path, "r+", encoding=_get_file_encoding(path)) as f:
            # Restrict the mode before the write, so the new key is never readable
            # under the old mode.
            if hasattr(os, "fchmod"):
                try:
                    os.fchmod(f.fileno(), stat.S_IRUSR | stat.S_IWUSR)
                except PermissionError:
                    # Only the owner can change the mode. Another user's
                    # group-shared file still takes the new key.
                    pass
            f.write(content)
            f.truncate()

    @classmethod
    def clear_api_key(cls, path: str | os.PathLike[str]) -> None:
        """Clear api_key values in a credentials file, preserving structure."""
        cls._set_api_key(path)

    @classmethod
    def update_api_key(cls, path: str | os.PathLike[str], api_key: str) -> None:
        """Update api_key value in an existing credentials file, preserving structure."""
        cls._set_api_key(path, api_key)


class Options:  # pylint: disable=too-many-public-methods
    """Options object that holds config for the application."""

    def __init__(self, *args, **kwargs):
        """Initialise a new Options object."""
        super().__init__(*args, **kwargs)
        self.opts = {}
        self.config_keys_in_effect = {}
        self._before_files = {}
        self._reader_paths = {}
        self._loading_files = False
        for k, v in kwargs.items():
            setattr(self, k, v)

    @property
    def deprecated_config_keys(self):
        """The deprecated config.ini keys whose values are in effect."""
        return [key for key in self.config_keys_in_effect.values() if key]

    @staticmethod
    def get_config_reader():
        """Get the non-credentials config reader class."""
        return ConfigReader

    @staticmethod
    def get_creds_reader():
        """Get the credentials config reader class."""
        return CredentialsReader

    def restore_reader_paths(self):
        """Discard the explicit paths that load_config prepended to each reader."""
        for reader, paths in self._reader_paths.items():
            reader.config_files, reader.config_searchpath = paths
        self._reader_paths.clear()

    def load_files(self, config_file, creds_file, profile):
        """Reload both files without inheriting settings from a previous profile."""
        self.restore_reader_paths()
        for reader, path in (
            (self.get_config_reader(), config_file),
            (self.get_creds_reader(), creds_file),
        ):
            if path:
                self._reader_paths[reader] = (
                    reader.config_files,
                    reader.config_searchpath,
                )
                reader.config_files = list(reader.config_files)
                reader.config_searchpath = list(reader.config_searchpath)
        self.opts.update(self._before_files)
        self._before_files.clear()
        self.config_keys_in_effect.clear()
        self._loading_files = True
        try:
            self.load_config_file(config_file, profile=profile)
            self.load_creds_file(creds_file, profile=profile)
        finally:
            self._loading_files = False

    def load_config_file(self, path, profile=None):
        """Load the standard config file."""
        # Telemetry reads config.ini again at the end of the run, and must read
        # the same file and profile (see telemetry_common.read_config_file).
        self.loaded_config = (path, profile)
        config_cls = self.get_config_reader()
        return config_cls.load_config(self, path, profile=profile)

    def load_creds_file(self, path, profile=None):
        """Load the credentials config file."""
        config_cls = self.get_creds_reader()
        return config_cls.load_config(self, path, profile=profile)

    @property
    def api_config(self):
        """Get value for API config dictionary."""
        return self._get_option("api_config")

    @api_config.setter
    def api_config(self, value):
        """Set value for API config dictionary."""
        self._set_option("api_config", value, allow_clear=True)

    @property
    def api_headers(self):
        """Get value for API headers."""
        return self._get_option("api_headers")

    @api_headers.setter
    def api_headers(self, value):
        """Set value for API headers."""
        value = validators.validate_api_headers("api_headers", value)
        self._set_option("api_headers", value)

    @property
    def api_host(self):
        """Get value for API host."""
        return self._get_option("api_host")

    @api_host.setter
    def api_host(self, value):
        """Set value for API host."""
        self._set_option("api_host", validators.normalize_api_host(value))

    @property
    def api_key(self):
        """Get value for API key."""
        return self._get_option("api_key")

    @api_key.setter
    def api_key(self, value):
        """Set value for API key."""
        self._set_option("api_key", value)

    @property
    def api_key_from_flag(self):
        """Get API key set explicitly via --api-key CLI flag."""
        return self._get_option("api_key_from_flag")

    @api_key_from_flag.setter
    def api_key_from_flag(self, value):
        self._set_option("api_key_from_flag", value, allow_clear=True)

    @property
    def api_key_from_env(self):
        """Get API key from CLOUDSMITH_API_KEY environment variable."""
        return self._get_option("api_key_from_env")

    @api_key_from_env.setter
    def api_key_from_env(self, value):
        self._set_option("api_key_from_env", value, allow_clear=True)

    @property
    def api_key_from_file(self):
        """Get API key loaded from credentials.ini."""
        return self._get_option("api_key_from_file")

    @api_key_from_file.setter
    def api_key_from_file(self, value):
        self._set_option("api_key_from_file", value, allow_clear=True)

    @property
    def proxy(self):
        """Get value for the HTTP proxy."""
        return self._get_option("proxy")

    @proxy.setter
    def proxy(self, value):
        """Set value for the HTTP proxy."""
        self._set_option("proxy", value)

    @property
    def api_proxy(self):
        """Get the HTTP proxy using the legacy API-prefixed name."""
        return self.proxy

    @api_proxy.setter
    def api_proxy(self, value):
        """Set the HTTP proxy using the legacy API-prefixed name."""
        self.proxy = value

    @property
    def ssl_verify(self):
        """Get value for SSL verification."""
        return self._get_option("ssl_verify", default=True)

    @ssl_verify.setter
    def ssl_verify(self, value):
        """Set value for SSL verification."""
        self._set_option("ssl_verify", value, allow_clear=False)

    @property
    def api_ssl_verify(self):
        """Get SSL verification using the legacy API-prefixed name."""
        return self.ssl_verify

    @api_ssl_verify.setter
    def api_ssl_verify(self, value):
        """Set SSL verification using the legacy API-prefixed name."""
        self.ssl_verify = value

    @property
    def ssl_verify_strict(self):
        """Get value for strict X.509 SSL verification."""
        return self._get_option("ssl_verify_strict", default=True)

    @ssl_verify_strict.setter
    def ssl_verify_strict(self, value):
        """Set value for strict X.509 SSL verification."""
        self._set_option("ssl_verify_strict", value, allow_clear=False)

    @property
    def api_user_agent(self):
        """Get value for API user agent."""
        return utils.make_user_agent(prefix=self._get_option("api_user_agent"))

    @api_user_agent.setter
    def api_user_agent(self, value):
        """Set value for API user agent."""
        self._set_option("api_user_agent", value)

    @property
    def rate_limit(self):
        """Get value for rate limiting."""
        return self._get_option("rate_limit", default=True)

    @rate_limit.setter
    def rate_limit(self, value):
        """Set value for rate limiting."""
        self._set_option("rate_limit", value)

    @property
    def rate_limit_warning(self):
        """Get value for rate limiting warning (in seconds)."""
        return self._get_option("rate_limit_warning", default=10)

    @rate_limit_warning.setter
    def rate_limit_warning(self, value):
        """Set value for rate limiting warning (in seconds)."""
        self._set_option("rate_limit_warning", value)

    @property
    def always_show_rate_limit(self):
        """Get value for rate limiting warning (in seconds)."""
        return self._get_option("always_show_rate_limit", default=False)

    @always_show_rate_limit.setter
    def always_show_rate_limit(self, value):
        """Set value for rate limiting warning (in seconds)."""
        self._set_option("always_show_rate_limit", value)

    @property
    def debug(self):
        """Get value for debug flag."""
        return self._get_option("debug", default=False)

    @debug.setter
    def debug(self, value):
        """Set value for debug flag."""
        self._set_option("debug", bool(value))

    @property
    def mcp_allowed_tools(self):
        """Get value for Allowed MCP Tools."""
        return self._get_option("mcp_allowed_tools")

    @mcp_allowed_tools.setter
    def mcp_allowed_tools(self, value):
        """Set value for Allowed MCP Tools."""
        if not value:
            return
        tools = [tool.strip() for tool in value.split(",")]

        self._set_option("mcp_allowed_tools", tools)

    @property
    def mcp_allowed_tool_groups(self):
        """Get value for Allowed MCP Tool Groups."""
        return self._get_option("mcp_allowed_tool_groups")

    @mcp_allowed_tool_groups.setter
    def mcp_allowed_tool_groups(self, value):
        """Set value for Allowed MCP Tool Groups."""
        if not value:
            return
        tool_groups = [group.strip() for group in value.split(",")]

        self._set_option("mcp_allowed_tool_groups", tool_groups)

    @property
    def oidc_audience(self):
        """Get value for OIDC audience."""
        return self._get_option("oidc_audience")

    @oidc_audience.setter
    def oidc_audience(self, value):
        """Set value for OIDC audience."""
        self._set_option("oidc_audience", value)

    @property
    def org(self):
        """Get value for the Cloudsmith organisation slug."""
        return self._get_option("org")

    @org.setter
    def org(self, value):
        """Set value for the Cloudsmith organisation slug."""
        if isinstance(value, str):
            value = value.strip() or None
        self._set_option("org", value)

    @property
    def workspace(self):
        """Get the Workspace slug using current terminology."""
        return self.org

    @workspace.setter
    def workspace(self, value):
        """Set the Workspace slug using current terminology."""
        self.org = value

    @property
    def organization(self):
        """Get the organisation slug, spelled in full."""
        return self.org

    @organization.setter
    def organization(self, value):
        """Set the organisation slug, spelled in full."""
        self.org = value

    @property
    def oidc_org(self):
        """Get the organisation slug under its original OIDC-era name."""
        return self.org

    @oidc_org.setter
    def oidc_org(self, value):
        """Set the organisation slug under its original OIDC-era name."""
        self.org = value

    @property
    def oidc_service_slug(self):
        """Get value for OIDC service slug."""
        return self._get_option("oidc_service_slug")

    @oidc_service_slug.setter
    def oidc_service_slug(self, value):
        """Set value for OIDC service slug."""
        self._set_option("oidc_service_slug", value)

    @property
    def oidc_discovery_disabled(self):
        """Get value for OIDC discovery disabled flag."""
        return self._get_option("oidc_discovery_disabled", default=False)

    @oidc_discovery_disabled.setter
    def oidc_discovery_disabled(self, value):
        """Set value for OIDC discovery disabled flag."""
        self._set_option(
            "oidc_discovery_disabled", bool(value) if value is not None else False
        )

    @property
    def oidc_detector_order(self):
        """Get value for the OIDC detector evaluation order."""
        return self._get_option("oidc_detector_order")

    @oidc_detector_order.setter
    def oidc_detector_order(self, value):
        """Set value for the OIDC detector evaluation order."""
        self._set_option("oidc_detector_order", value)

    @property
    def oidc_disabled_detectors(self):
        """Get the comma-separated OIDC detector ids disabled via config."""
        return self._get_option("oidc_disabled_detectors")

    @oidc_disabled_detectors.setter
    def oidc_disabled_detectors(self, value):
        """Set the comma-separated OIDC detector ids disabled via config."""
        self._set_option("oidc_disabled_detectors", value)

    @property
    def metadata_failure_mode(self):
        """Get value for push-time metadata failure mode."""
        return self._get_option("metadata_failure_mode")

    @metadata_failure_mode.setter
    def metadata_failure_mode(self, value):
        """Set value for push-time metadata failure mode."""
        if value is None:
            return
        normalised = str(value).strip().lower()
        if normalised not in {"error", "warn", "0"}:
            raise click.UsageError(
                f"Invalid metadata_failure_mode {value!r}. "
                "Expected one of: 'error', 'warn', '0'."
            )
        self._set_option("metadata_failure_mode", normalised)

    @property
    def check_for_update(self):
        """Get value for the once-a-day update check toggle."""
        return self._get_option("check_for_update", default=True)

    @check_for_update.setter
    def check_for_update(self, value):
        """Set value for the once-a-day update check toggle."""
        if value is None:
            return
        self._set_option("check_for_update", bool(value))

    @property
    def telemetry(self):
        """Get the telemetry mode for error and usage reporting, as written.

        `telemetry_common.parse_mode` reads it; None when it is not set.
        """
        return self._get_option("telemetry")

    @telemetry.setter
    def telemetry(self, value):
        """Set the telemetry mode for error and usage reporting."""
        if value is None:
            return
        self._set_option("telemetry", value)

    @property
    def telemetry_usage_reporting(self):
        """Get the usage reporting mode, as written; None when it is not set."""
        return self._get_option("telemetry_usage_reporting")

    @telemetry_usage_reporting.setter
    def telemetry_usage_reporting(self, value):
        """Set the usage reporting mode."""
        if value is None:
            return
        self._set_option("telemetry_usage_reporting", value)

    @property
    def telemetry_error_reporting(self):
        """Get the error reporting mode, as written; None when it is not set."""
        return self._get_option("telemetry_error_reporting")

    @telemetry_error_reporting.setter
    def telemetry_error_reporting(self, value):
        """Set the error reporting mode."""
        if value is None:
            return
        self._set_option("telemetry_error_reporting", value)

    @property
    def telemetry_install_id(self):
        """Get the install ID switch, as written; None when it is not set."""
        return self._get_option("telemetry_install_id")

    @telemetry_install_id.setter
    def telemetry_install_id(self, value):
        """Set the install ID switch."""
        if value is None:
            return
        self._set_option("telemetry_install_id", value)

    @property
    def output(self):
        """Get value for output format."""
        return self._get_option("output")

    @output.setter
    def output(self, value):
        """Set value for output format."""
        self._set_option("output", value)

    @property
    def verbose(self):
        """Get value for verbose flag."""
        return self._get_option("verbose", default=False)

    @verbose.setter
    def verbose(self, value):
        """Set value for verbose flag."""
        self._set_option("verbose", bool(value))

    @property
    def error_retry_max(self):
        """Get value for error_retry_max."""
        return self._get_option("error_retry_max", default=5)

    @error_retry_max.setter
    def error_retry_max(self, value):
        """Set value for error_retry_max."""
        self._set_option("error_retry_max", int(value))

    @property
    def error_retry_backoff(self):
        """Get value for error_retry_backoff."""
        return self._get_option("error_retry_backoff", default=0.23)

    @error_retry_backoff.setter
    def error_retry_backoff(self, value):
        """Set value for error_retry_backoff."""
        self._set_option("error_retry_backoff", float(value))

    @property
    def error_retry_codes(self):
        """Get value for error_retry_codes."""
        return self._get_option("error_retry_codes", default=[500, 502, 503, 504])

    @error_retry_codes.setter
    def error_retry_codes(self, value):
        """Set value for error_retry_codes."""
        if isinstance(value, str):
            value = [int(x) for x in value.split(",")]
        self._set_option("error_retry_codes", value)

    def _get_option(self, name, default=None):
        """Get value for an option."""
        value = self.opts.get(name)
        if value is None:
            return default
        return value

    def _set_option(self, name, value, allow_clear=False):
        """Set value for an option."""
        if not allow_clear:
            # Prevent clears if value was set
            try:
                current_value = self._get_option(name)
                if value is None and current_value is not None:
                    return
            except AttributeError:
                pass

        # Remember the value before [default] and [profile:...] wrote it.
        # An explicit override after the load belongs to the command.
        if self._loading_files:
            self._before_files.setdefault(name, self.opts.get(name))
        else:
            self._before_files.pop(name, None)
        self.opts[name] = value


def get_or_create_options(ctx):
    """Get or create the options object."""
    try:
        return OPTIONS.value
    except AttributeError:
        OPTIONS.value = ctx.ensure_object(Options)
        return OPTIONS.value
