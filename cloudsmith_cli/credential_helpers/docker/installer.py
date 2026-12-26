# Copyright 2026 Cloudsmith Ltd
"""Installer for the Docker credential helper.

Manages writing/removing the ``docker-credential-cloudsmith*`` launchers and
patching ``~/.docker/config.json`` to enable the helper for Cloudsmith
registry hosts.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import shlex
import shutil
import stat
import sys
from contextlib import ExitStack, contextmanager
from pathlib import Path
from typing import TYPE_CHECKING
from urllib.parse import urlparse

from ...core.cache_utils import merge_config_file
from ..backends import BackendKind
from ..common import path_warning
from ..domains import (
    DomainRefreshError,
    DomainTLS,
    DomainVerificationRequired,
    get_format_domains,
)
from ..launchers import (
    helper_command,
    is_on_path,
    is_windows,
    parse_launcher_env,
    remove_launcher,
    resolve_bin_dir,
    stage_launcher,
    write_launcher,
)

if sys.platform == "win32":
    import ctypes
    from ctypes import wintypes

if TYPE_CHECKING:
    from collections.abc import Callable

    from ...core.credentials.models import CredentialResult

logger = logging.getLogger(__name__)


@contextmanager
def _windows_helper_lock(name: str, timeout: float):
    """Use one mutex per Windows account and name across login sessions."""
    # NameSamCompatible includes the domain and is independent of the
    # environment, even with a redirected or read-only user profile.
    account = ctypes.create_unicode_buffer(512)
    size = wintypes.ULONG(len(account))
    get_name = ctypes.WinDLL("secur32", use_last_error=True).GetUserNameExW
    get_name.restype = wintypes.BOOLEAN
    get_name.argtypes = [ctypes.c_int, wintypes.LPWSTR, ctypes.POINTER(wintypes.ULONG)]
    if not get_name(2, account, ctypes.byref(size)):
        raise ctypes.WinError(ctypes.get_last_error())
    user = hashlib.sha256(account.value.casefold().encode()).hexdigest()

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateMutexW.restype = wintypes.HANDLE
    kernel.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
    kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    kernel.WaitForSingleObject.restype = wintypes.DWORD
    kernel.ReleaseMutex.argtypes = [wintypes.HANDLE]
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    handle = kernel.CreateMutexW(None, False, f"Global\\CloudsmithDocker-{user}-{name}")
    if not handle:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        result = kernel.WaitForSingleObject(handle, int(timeout * 1000))
        if result == 0x102:  # WAIT_TIMEOUT
            raise TimeoutError("Docker helper is busy. Retry later.")
        if result not in (0, 0x80):  # WAIT_OBJECT_0 or WAIT_ABANDONED
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            yield
        finally:
            kernel.ReleaseMutex(handle)
    finally:
        kernel.CloseHandle(handle)


def _private_lock_dirs(root: Path) -> list[Path]:
    """Claim a private directory in a sticky system directory across logins.

    A foreign file, symlink or directory can occupy a name. Skip it, and
    reuse our existing directory even after the obstruction disappears.
    """
    from itertools import count

    info = root.stat()
    if info.st_uid not in (0, os.geteuid()) or (
        info.st_mode & 0o022 and not info.st_mode & stat.S_ISVTX
    ):
        raise OSError(f"Unsafe system temporary directory: {root}")

    uid = os.geteuid()
    prefix = f"cloudsmith-docker-{uid}-"

    def private(directory):
        try:
            info = directory.lstat()
        except FileNotFoundError:
            return False
        return (
            stat.S_ISDIR(info.st_mode)
            and info.st_uid == uid
            and not info.st_mode & 0o077
        )

    for index in count():
        directory = root / f"{prefix}{index}"
        try:
            directory.mkdir(mode=0o700)
        except FileExistsError:
            if not private(directory):
                continue
        break

    # An occupied name may have become free between two creators' scans.
    # After publishing our directory, lock every private candidate in order.
    # The later creator must include the earlier one's lock, even if the
    # earlier process has already started installing.
    # iterdir propagates read errors instead of silently skipping a lock.
    directories = sorted(
        path
        for path in root.iterdir()
        if path.name.startswith(prefix)
        and path.name.removeprefix(prefix).isdecimal()
        and private(path)
    )
    if directory not in directories:
        raise OSError("Docker helper lock directory changed. Please retry.")
    return directories


def _user_lock_dirs() -> list[Path]:
    """Choose stable lock locations regardless of login and shell temp settings."""
    if sys.platform == "darwin":
        import subprocess

        result = subprocess.run(
            ["/usr/bin/getconf", "DARWIN_USER_TEMP_DIR"],
            capture_output=True,
            text=True,
            check=False,
        )
        if result.returncode or not result.stdout.startswith("/"):
            raise OSError("Unable to locate the per-user temporary directory.")
        directory = Path(result.stdout.strip()) / "cloudsmith-docker"
        directory.mkdir(mode=0o700, exist_ok=True)
        return [directory]

    # /run/user/<uid> can appear or vanish during an install. Every Linux
    # process must lock the same inode on either side of that transition.
    return _private_lock_dirs(Path("/tmp"))


@contextmanager
def _helper_lock(helper: str, timeout: float):
    """Serialize a name even across different Docker configs and bin directories."""
    name = hashlib.sha256(helper.encode()).hexdigest()
    if os.name == "nt":
        with _windows_helper_lock(name, timeout):
            yield
        return

    from filelock import FileLock

    with ExitStack() as stack:
        for directory in _user_lock_dirs():
            stack.enter_context(
                FileLock(
                    directory / f"{name}.lock",
                    timeout=timeout,
                    mode=0o600,
                    preserve_lock_file=True,
                )
            )
        yield


@contextmanager
def _directory_lock(directory: Path, timeout: float):
    """Use directory locks on Unix where supported, otherwise a writable file."""
    import errno
    import time

    from filelock import FileLock, lock_descriptor

    path = directory / ".cloudsmith-docker.lock"
    if os.name == "nt":
        # Windows uses the directory's inherited ACL for new files.
        with FileLock(path, timeout=timeout, preserve_lock_file=True):
            yield
        return

    fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
    try:
        try:
            locked = lock_descriptor(fd, blocking=False)
        except OSError as exc:
            # Linux NFS implements flock using a write lock, which a read-only
            # directory descriptor cannot take. Only fall back for unsupported
            # operations, never on contention, timeout or a caller's exception.
            if exc.errno not in (
                errno.EBADF,
                errno.EISDIR,
                errno.EINVAL,
                errno.ENOTSUP,
            ):
                raise
            mode = 0o660 if os.fstat(fd).st_mode & stat.S_IWGRP else 0o600
            with FileLock(path, mode=mode, timeout=timeout, preserve_lock_file=True):
                yield
            return
        deadline = time.monotonic() + timeout
        while not locked:
            if time.monotonic() >= deadline:
                raise TimeoutError(f"Docker helper directory is busy: {directory}")
            time.sleep(0.05)
            locked = lock_descriptor(fd, blocking=False)
        yield
    finally:
        os.close(fd)


@contextmanager
def _docker_locks(
    config_dir: Path,
    target_dir: Path,
    helper: str,
    *,
    uninstall_changes_config: Callable[[], bool] | None = None,
    timeout: float = 10,
):
    """Lock the name first, then the directories to be modified in sorted order."""
    config_dir = config_dir.resolve()
    target_dir = target_dir.resolve()
    launcher = _launcher_path(target_dir, helper)

    with ExitStack() as stack:
        # Even separate bin and config directories can share a PATH.
        stack.enter_context(_helper_lock(helper, timeout))
        directories = set()
        if uninstall_changes_config is None or uninstall_changes_config():
            directories.add(config_dir)
        if uninstall_changes_config is None or _entry_exists(launcher):
            directories.add(target_dir)
        for directory in sorted(directories):
            if uninstall_changes_config is None:
                directory.mkdir(
                    mode=0o700 if directory == config_dir else 0o755,
                    parents=True,
                    exist_ok=True,
                )
            stack.enter_context(_directory_lock(directory, timeout))

        # A mapping or launcher may have appeared while waiting for the other lock.
        if uninstall_changes_config is not None and (
            (config_dir not in directories and uninstall_changes_config())
            or (target_dir not in directories and _entry_exists(launcher))
        ):
            raise OSError("Docker helper files changed. Retry the uninstall.")
        yield config_dir in directories, target_dir in directories


def _entry_exists(path: Path) -> bool:
    """Distinguish a missing directory entry from an inaccessible one."""
    try:
        path.lstat()
    except FileNotFoundError:
        return False
    return True


def _docker_config_path() -> Path:
    """Return the path to the Docker client configuration file.

    Respects the ``DOCKER_CONFIG`` environment variable; otherwise returns
    the platform default ``~/.docker/config.json``.
    """
    docker_config_env = os.environ.get("DOCKER_CONFIG")
    if docker_config_env:
        return Path(docker_config_env) / "config.json"
    return Path.home() / ".docker" / "config.json"


# The profile and the Workspace of an install name its helper.
_SCOPE_ENVVARS = ("CLOUDSMITH_PROFILE", "CLOUDSMITH_WORKSPACE")
_SCOPE_FLAGS = ("-P", "-w")


class HelperScopeConflict(ValueError):
    """Raised when the launcher of another profile or Workspace has the name."""


def _scope(profile: str | None, workspace: str | None) -> tuple[str | None, str | None]:
    """Use the same trimmed Workspace that credential resolution uses."""
    return profile or None, (workspace or "").strip() or None


def _helper_name(scope: tuple[str | None, ...]) -> str:
    """Return the ``credHelpers`` value for an install with this scope.

    Each profile and Workspace gets its own launcher, so that installs for
    different configurations can coexist.
    """
    # A nonempty scope must never select the legacy unscoped launcher, even
    # when none of its characters survive sanitisation.
    segments = [
        re.sub(r"[^a-z0-9-]+", "-", value.lower()).strip("-") or "scope"
        for value in scope
        if value
    ]
    return "-".join(["cloudsmith", *segments])


def _shell_quote(value: str) -> str:
    """Return *value* quoted as one argument for the shell of the user."""
    if not is_windows():
        return shlex.quote(value)
    # cmd.exe reads & | < > ^ as text only in double quotes. A backslash
    # before the closing quote must be doubled, or it escapes the quote.
    trailing_backslashes = "\\" * (len(value) - len(value.rstrip("\\")))
    return f'"{value}{trailing_backslashes}"'


def _check_scope(launcher_path: Path, scope: tuple[str | None, ...]) -> None:
    """Raise :class:`HelperScopeConflict` if another scope wrote the launcher.

    Different scopes can give the same name, for example ``-P acme`` and
    ``-w acme``.
    """
    if not launcher_path.exists():
        return
    try:
        env = parse_launcher_env(launcher_path.read_bytes().decode("utf-8"))
    except ValueError as exc:
        raise HelperScopeConflict(
            f"Cannot read the settings in {launcher_path} ({exc}). Delete the"
            " file, then run the command again."
        ) from exc
    # An empty value gives the same helper name as no value.
    installed = _scope(env.get("CLOUDSMITH_PROFILE"), env.get("CLOUDSMITH_WORKSPACE"))
    if installed != scope:
        # A copied or truncated launcher can describe another helper. Its
        # uninstall command would remove that helper and its mappings.
        if (
            _launcher_path(launcher_path.parent, _helper_name(installed))
            != launcher_path
        ):
            raise HelperScopeConflict(
                f"The profile and Workspace in {launcher_path} do not match its "
                "filename. Check the launcher and its Docker mappings before retrying."
            )
        flags = "".join(
            f" {flag} {_shell_quote(value)}"
            for flag, value in zip(_SCOPE_FLAGS, installed)
            if value
        )
        raise HelperScopeConflict(
            f"{launcher_path} is the helper of an install with a different"
            " profile or Workspace. To remove it, run: cloudsmith"
            f" credential-helper uninstall docker{flags}"
            f" --bin-dir {_shell_quote(str(launcher_path.parent))}"
        )


def _precedes_on_path(target_dir: Path, existing_dir: Path) -> bool:
    """Would Docker find a new launcher in target_dir before the existing one?"""
    existing_dir = existing_dir.resolve()
    seen_target = False
    for entry in os.get_exec_path():
        try:
            directory = Path(entry).resolve()
        except (OSError, RuntimeError):
            # Ignore inaccessible directories and symlink loops.
            continue
        if directory == existing_dir:
            return seen_target
        if directory == target_dir:
            seen_target = True
    return False


def _check_scope_of_name(
    target_dir: Path,
    helper: str,
    scope: tuple[str | None, ...],
    *,
    installing: bool,
    allow_shadowed: bool = False,
) -> Path | None:
    """Check ownership and return the active launcher when removing a shadowed copy.

    Docker finds the helper by its name on PATH, so a launcher in another
    directory also owns the name.  A file on PATH that is not a launcher, such
    as a version manager shim, has no scope to compare.
    """
    target = _launcher_path(target_dir, helper)
    _check_scope(target, scope)
    # Docker Desktop can still see a default launcher after it loses all
    # mappings or disappears from this shell's PATH.
    try:
        default_dir = resolve_bin_dir()
    except RuntimeError:
        # Path.home() is unavailable for some container users.
        default_dir = None
    default = None
    if default_dir is not None and default_dir != target_dir:
        default = _launcher_path(default_dir, helper)
        _check_scope(default, scope)

    on_path = _launcher_on_path(helper)
    # Replacing a launcher replaces the directory entry, even for a symlink.
    if on_path and on_path.parent.resolve() / on_path.name != target:
        _check_scope(on_path, scope)
        # which() only sees launchers that exist before the install.
        if installing and _precedes_on_path(target_dir, on_path.parent):
            return None
        # A symlink on PATH that points at the selected file still needs it.
        if allow_shadowed and _is_launcher(target) and on_path.resolve() != target:
            return on_path
        raise HelperScopeConflict(
            f"Docker finds {on_path} on PATH instead of {target}. "
            f"Use --bin-dir {_shell_quote(str(on_path.parent))} to manage that "
            "launcher, or update PATH first."
        )

    # Docker Desktop may still use the matching default launcher after
    # an upgrade, even if neither directory is on this shell's PATH.
    if (
        allow_shadowed
        and default is not None
        and _is_launcher(default)
        and (not target_dir.exists() or not default.parent.samefile(target_dir))
    ):
        if default.resolve() == target:
            raise HelperScopeConflict(
                f"The default launcher {default} links to {target}. "
                "Remove the link before removing its target with --bin-dir."
            )
        return default

    # Docker Desktop can have a different PATH. A scoped mapping alone does
    # not tell us whether the name belongs to a profile or a Workspace.
    if (
        not target.exists()
        and helper != "cloudsmith"
        and helper in _cred_helpers().values()
    ):
        raise HelperScopeConflict(
            f"Cannot verify the profile or Workspace of {helper!r} in "
            f"{_docker_config_path()}. Use --bin-dir to select the directory "
            "of the existing launcher. If it was deleted, preview cleanup with "
            "uninstall docker --remove-stale-mappings --dry-run and the original "
            "profile or Workspace flags."
        )
    return None


def _check_missing_launcher(target_dir: Path, helper: str) -> None:
    """Only permit explicit stale cleanup when no launcher can be found."""
    if helper == "cloudsmith":
        raise HelperScopeConflict(
            "--remove-stale-mappings requires a profile or Workspace flag."
        )
    directories = {target_dir}
    try:
        directories.add(resolve_bin_dir())
    except RuntimeError:
        pass  # An explicit bin directory can be used without a home.
    if any(
        _entry_exists(_launcher_path(directory, helper)) for directory in directories
    ) or shutil.which(_launcher_name(helper)):
        raise HelperScopeConflict(
            f"Found a launcher for {helper!r}. Use normal uninstall with its original scope."
        )


def _is_launcher(path: Path) -> bool:
    """Return whether the file runs the Docker helper, ignoring version manager shims."""
    try:
        return " credential-helper docker" in path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return False


def _launcher_on_path(helper: str) -> Path | None:
    """Find the Docker launcher that the current shell would run."""
    executable = shutil.which(_launcher_name(helper))
    if executable and _is_launcher(Path(executable)):
        return Path(executable)
    return None


def _cred_helpers() -> dict:
    """Return the ``credHelpers`` block of ``config.json``, or ``{}``."""
    config_path = _docker_config_path()
    if not config_path.exists():
        return {}
    try:
        data = json.loads(config_path.read_text(encoding="utf-8"))
    except (ValueError, OSError):
        return {}
    cred_helpers = data.get("credHelpers") if isinstance(data, dict) else None
    return cred_helpers if isinstance(cred_helpers, dict) else {}


def _is_cloudsmith_helper(value) -> bool:
    # Only use generated helper names from config.json in filesystem lookups.
    return (
        isinstance(value, str)
        and re.fullmatch(r"cloudsmith(?:-[a-z0-9-]+)?", value) is not None
    )


def _launcher_name(helper: str) -> str:
    return f"docker-credential-{helper}"


def _launcher_path(target_dir: Path, helper: str) -> Path:
    name = _launcher_name(helper)
    return target_dir / (f"{name}.cmd" if is_windows() else name)


def _publish_launcher(
    staged: Path, launcher: Path, config: Path, mutate: Callable[[dict], None]
) -> bool:
    """Publish a staged launcher and its mappings under the install locks."""
    if not _entry_exists(launcher):
        # A first install must never leave Docker pointing at a missing helper.
        staged.replace(launcher)
        with ExitStack() as rollback:
            rollback.callback(launcher.unlink)
            changed = merge_config_file(config, mutate)
            rollback.pop_all()
        return changed

    # Existing mappings can already invoke this name. Keep the old launcher
    # (including its ownership and ACLs) active until the config write succeeds.
    changed = merge_config_file(config, mutate)
    try:
        staged.replace(launcher)
    except OSError as exc:
        if not changed:
            raise
        # Docker does not participate in our lock. Even comparing contents
        # before a rename cannot rule out a concurrent login or config edit.
        # The text backup also cannot restore all the original metadata.
        raise OSError(
            f"Saved Docker mappings in {config} but could not replace {launcher}. "
            f"The old launcher is still active. Check launcher permissions and "
            f"retry the install before using Docker. To undo the change, review "
            f"credHelpers in {config} and revert only the affected entries."
        ) from exc
    return changed


class DockerInstaller:
    """Manages installation of the Docker credential helper for Cloudsmith.

    This installer writes a ``docker-credential-cloudsmith*`` launcher binary
    and patches ``~/.docker/config.json`` to route the configured registry
    hosts through the Cloudsmith credential helper.

    Usage::

        installer = DockerInstaller()
        actions = installer.install(domains=["my-registry.example.com"])
        for action in actions:
            print(action)
    """

    DEFAULT_HOST = "docker.cloudsmith.io"
    # Docker runs the helper from Docker Desktop, IDEs and other shells, so
    # the launcher keeps the install-time settings.
    KEEPS_INSTALL_TIME_SETTINGS = True

    name = "docker"
    summary = "Docker credential helper for Cloudsmith registries"

    def install(
        self,
        *,
        bin_dir: str | None = None,
        domains: tuple[str, ...] = (),
        discover: bool = True,
        refresh: bool = False,
        org: str | None = None,
        credential: CredentialResult | None = None,
        api_host: str | None = None,
        tls: DomainTLS | None = None,
        launcher_env: dict[str, str] | None = None,
        dry_run: bool = False,
    ) -> list[str]:
        """Install the Docker credential helper.

        Writes the launcher binary and registers Cloudsmith registry hosts in
        ``~/.docker/config.json``.

        Parameters
        ----------
        bin_dir:
            Override for the directory to install the launcher.  Defaults to
            :func:`resolve_bin_dir` auto-detection.
        domains:
            Additional registry hostnames to configure (in addition to the
            default ``docker.cloudsmith.io``).
        discover:
            When ``True`` (default), attempt to auto-discover Docker custom
            domains via the Cloudsmith API. Discovery is best-effort unless
            an explicit refresh is requested.
        refresh:
            When ``True``, bypass the domain cache and fetch fresh data from
            the API. Requires discovery, a Workspace and credentials. A failed
            refresh leaves the launcher and Docker config unchanged.
        org:
            Cloudsmith organisation slug used for custom-domain discovery.
        credential:
            Resolved credential used for custom-domain discovery.
        api_host:
            Cloudsmith API host URL override.
        tls:
            Resolved verification settings for custom-domain discovery.
        launcher_env:
            ``CLOUDSMITH_*`` settings that the launcher sets.  The profile and
            the Workspace in them name the helper.
        dry_run:
            When ``True``, compute and return planned actions without writing
            any files.

        Returns
        -------
        list[str]
            Human-readable descriptions of actions taken (or planned, when
            *dry_run* is ``True``).
        """
        target_dir = resolve_bin_dir(bin_dir)
        config_path = _docker_config_path()
        launcher_env = dict(launcher_env or {})
        scope = _scope(
            launcher_env.get("CLOUDSMITH_PROFILE"),
            launcher_env.get("CLOUDSMITH_WORKSPACE"),
        )
        if scope[1]:
            launcher_env["CLOUDSMITH_WORKSPACE"] = scope[1]
        else:
            launcher_env.pop("CLOUDSMITH_WORKSPACE", None)
        helper = _helper_name(scope)
        launcher_name = _launcher_name(helper)
        _check_scope_of_name(target_dir, helper, scope, installing=True)

        actions: list[str] = []

        hosts: list[str] = [*domains]
        discovered: list[str] = []

        def discovery_failed(message: str) -> None:
            if refresh:
                raise DomainRefreshError(message) from None
            actions.append(f"WARNING: {message}")

        can_discover = bool(org and org.strip() and credential and credential.api_key)
        if refresh:
            if not discover:
                raise DomainRefreshError(
                    "Cannot combine --refresh with --no-discover for Docker."
                )
            if not can_discover:
                raise DomainRefreshError(
                    "Docker --refresh requires a Workspace and credentials. "
                    "Set --workspace and authenticate, then retry."
                )
            if (api_host and urlparse(api_host).scheme != "https") or (
                tls and not (tls["ssl_verify"] and tls["ssl_verify_strict"])
            ):
                raise DomainRefreshError(
                    "Use HTTPS with full certificate verification and retry with --refresh."
                )
        if discover:
            if dry_run:
                # Discovery queries the API and refreshes the on-disk domain
                # cache, neither of which a "no changes" preview may do.
                actions.append("skipped custom-domain auto-discovery (dry run)")
            elif can_discover and org:
                from ...core.api.exceptions import ApiException

                try:
                    discovered = get_format_domains(
                        org,
                        BackendKind.DOCKER,
                        credential=credential,
                        api_host=api_host,
                        refresh=refresh,
                        strict=True,
                        tls=tls,
                    )
                except DomainRefreshError:
                    # No launcher or registry mapping should change on a lost refresh.
                    raise
                except DomainVerificationRequired as exc:
                    discovery_failed(f"Skipped Docker custom-domain discovery. {exc}")
                except ApiException as exc:
                    # API errors can include credentials or URLs.
                    if exc.status:
                        discovery_failed(
                            f"Docker custom-domain discovery failed (status {exc.status})."
                        )
                    else:
                        discovery_failed(
                            "Docker custom-domain discovery failed. Check your API "
                            "connection and certificate configuration, then retry with --refresh."
                        )
                except Exception:  # pylint: disable=broad-except
                    # Best-effort discovery must never expose an exception containing a URL.
                    discovery_failed(
                        "Docker custom-domain discovery failed. Retry with --refresh."
                    )
                else:
                    new_hosts = [
                        h for h in discovered if h not in (*hosts, self.DEFAULT_HOST)
                    ]
                    hosts.extend(discovered)
                    actions.append(
                        f"discovered {len(new_hosts)} new Docker custom domain(s)"
                    )
            else:
                logger.debug(
                    "skipped auto-discovery"
                    " (no organization/credentials; pass --no-discover to silence)"
                )

        # The API lists the Cloudsmith-owned hosts with the custom domains, so
        # the default host is needed only when discovery gave no hosts.
        if not discovered:
            hosts.insert(0, self.DEFAULT_HOST)

        # De-duplicate while preserving order
        seen: set[str] = set()
        deduped: list[str] = []
        for h in hosts:
            if h not in seen:
                seen.add(h)
                deduped.append(h)
        hosts = deduped

        replaced: list[str] = []

        def mutate(config: dict) -> None:
            helpers = config.get("credHelpers")
            if not isinstance(helpers, dict):
                helpers = config["credHelpers"] = {}
            for host in hosts:
                current = helpers.get(host)
                if current != helper and _is_cloudsmith_helper(current):
                    replaced.append(
                        f"WARNING: credHelpers[{host!r}] changes from {current!r}"
                        f" to {helper!r}"
                    )
                helpers[host] = helper

        # A scoped install pins both halves of its scope. An omitted setting
        # must come from the default or the selected config file, never from
        # the shell that happens to run Docker. Leave legacy helpers dynamic.
        unset: tuple[str, ...] = ()
        if any(scope):
            unset = tuple(
                key
                for key in (*_SCOPE_ENVVARS, "CLOUDSMITH_ORG")
                if not launcher_env.get(key)
            )
        launcher_settings = (
            [f"launcher sets {', '.join(launcher_env)}"] if launcher_env else []
        )
        if unset:
            launcher_settings.append(f"launcher clears {', '.join(unset)}")

        if dry_run:
            launcher_path = write_launcher(
                target_dir,
                launcher_name,
                helper_command(self.name),
                dry_run=True,
                env=launcher_env,
                unset=unset,
            )
            actions.append(f"would write launcher {launcher_path}")
            actions.extend(launcher_settings)

            would_change = merge_config_file(config_path, mutate, dry_run=True)
            for host in hosts:
                if would_change:
                    actions.append(
                        f"would set credHelpers[{host!r}]={helper!r} in {config_path}"
                    )
                else:
                    actions.append(
                        f"credHelpers[{host!r}] already set"
                        f" in {config_path} (no change)"
                    )
            return actions + replaced

        # Discovery can take long enough for another install to claim the name.
        with _docker_locks(config_path.parent, target_dir, helper):
            _check_scope_of_name(target_dir, helper, scope, installing=True)
            launcher_path = _launcher_path(target_dir, helper)
            with stage_launcher(
                target_dir, helper_command(self.name), env=launcher_env, unset=unset
            ) as staged:
                changed = _publish_launcher(staged, launcher_path, config_path, mutate)

        actions.append(f"wrote launcher {launcher_path}")
        actions.extend(launcher_settings)
        if changed:
            actions.extend(
                f"set credHelpers[{host!r}]={helper!r} in {config_path}"
                for host in hosts
            )
        else:
            actions.append(f"config.json already up to date ({config_path})")
        actions.extend(replaced)

        if not is_on_path(target_dir):
            actions.append(
                path_warning(target_dir, "Docker", launcher_name, is_windows())
            )

        return actions

    def uninstall(
        self,
        *,
        bin_dir: str | None = None,
        profile: str | None = None,
        workspace: str | None = None,
        dry_run: bool = False,
        remove_stale_mappings: bool = False,
    ) -> list[str]:
        """Uninstall the Docker credential helper.

        Removes the launcher binary and strips Cloudsmith-managed entries from
        ``~/.docker/config.json``.

        Parameters
        ----------
        bin_dir:
            Override for the directory where the launcher was installed.
            Defaults to :func:`resolve_bin_dir` auto-detection.  Pass the same
            value that was given to :meth:`install` so the correct launcher file
            is found and removed.
        profile, workspace:
            The settings of the install to remove.  Without them, the helper
            of an install without them is removed.
        remove_stale_mappings:
            Remove only mappings for a missing scoped helper.
        dry_run:
            When ``True``, return planned actions without writing any files.

        Returns
        -------
        list[str]
            Human-readable descriptions of actions taken (or planned).
        """
        target_dir = resolve_bin_dir(bin_dir)
        config_path = _docker_config_path()
        scope = _scope(profile, workspace)
        helper = _helper_name(scope)
        launcher_name = _launcher_name(helper)

        def mutate(config: dict[str, object]) -> None:
            helpers = config.get("credHelpers")
            if not isinstance(helpers, dict):
                return
            removed = [k for k, v in helpers.items() if v == helper]
            for key in removed:
                del helpers[key]
            if removed and not helpers:
                del config["credHelpers"]

        actions: list[str] = []
        launcher_path = _launcher_path(target_dir, helper)

        def active_launcher():
            if remove_stale_mappings:
                _check_missing_launcher(target_dir, helper)
                return None
            return _check_scope_of_name(
                target_dir,
                helper,
                scope,
                installing=False,
                allow_shadowed=bin_dir is not None,
            )

        def config_will_change():
            # Called under the helper-name lock. Removing a shadowed copy
            # never needs to open the active launcher's Docker config.
            return not active_launcher() and merge_config_file(
                config_path, mutate, dry_run=True
            )

        if dry_run:
            active = active_launcher()
            if launcher_path.exists():
                actions.append(f"would remove launcher {launcher_path}")
            else:
                actions.append(
                    f"launcher not found at {launcher_path} (nothing to remove)"
                )

            if active:
                actions.append(f"would keep credHelpers entries for {active}")
                return actions
            if merge_config_file(config_path, mutate, dry_run=True):
                actions.append(
                    f"would remove credHelpers entries with value"
                    f" {helper!r} from {config_path}"
                )
            else:
                actions.append(f"no credHelpers entries to remove from {config_path}")
            return actions

        with _docker_locks(
            config_path.parent,
            target_dir,
            helper,
            uninstall_changes_config=config_will_change,
        ) as (config_locked, bin_locked):
            active = active_launcher()
            # Keep the launcher available until Docker stops referring to it.
            # If removal fails, uninstall can safely be retried.
            changed = (
                not active
                and config_locked
                and config_path.exists()
                and merge_config_file(config_path, mutate)
            )
            removed = (
                not remove_stale_mappings
                and bin_locked
                and remove_launcher(target_dir, launcher_name)
            )
        if removed:
            actions.append(f"removed launcher {launcher_path}")
        else:
            actions.append(f"launcher not found at {launcher_path} (nothing to remove)")

        if active:
            actions.append(f"kept credHelpers entries for {active}")
        elif changed:
            actions.append(
                f"removed credHelpers entries with value {helper!r} from {config_path}"
            )
        else:
            actions.append(f"no credHelpers entries to remove from {config_path}")

        return actions

    def statuses(self) -> list[dict]:
        """Return the status of each Cloudsmith helper.

        Returns
        -------
        list[dict]
            One dict for each ``cloudsmith`` or ``cloudsmith-*`` helper, in the
            order of the ``credHelpers`` block, then one for each other
            launcher in the default bin directory, with keys:

            ``"name"``
                The ``credHelpers`` value of the helper.
            ``"launcher"``
                The path of the launcher of the helper, or ``None`` if it does
                not exist.
            ``"hosts"``
                List of hostnames that use the helper.

            Without such a helper, the list has only the unscoped helper.
        """
        hosts_by_helper: dict[str, list[str]] = {}
        for host, helper in _cred_helpers().items():
            if _is_cloudsmith_helper(helper):
                hosts_by_helper.setdefault(helper, []).append(host)

        target_dir = resolve_bin_dir()
        # A launcher stays when a later install moves all of its hosts.
        if _launcher_path(target_dir, "cloudsmith").exists():
            hosts_by_helper.setdefault("cloudsmith", [])
        pattern = _launcher_path(target_dir, "cloudsmith-*")
        for launcher_path in sorted(target_dir.glob(pattern.name)):
            name = launcher_path.name.removesuffix(pattern.suffix)
            helper = name.removeprefix(_launcher_name(""))
            if _is_cloudsmith_helper(helper):
                hosts_by_helper.setdefault(helper, [])

        statuses = []
        for helper, hosts in (hosts_by_helper or {"cloudsmith": []}).items():
            launcher_path = _launcher_on_path(helper) or _launcher_path(
                target_dir, helper
            )
            statuses.append(
                {
                    "name": helper,
                    "launcher": str(launcher_path) if launcher_path.exists() else None,
                    "hosts": hosts,
                }
            )
        return statuses
