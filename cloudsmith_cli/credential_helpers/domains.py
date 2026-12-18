# Copyright 2026 Cloudsmith Ltd
"""
Helper for discovering the domains that serve a Cloudsmith Workspace.

The v2 API lists both the Cloudsmith-owned domains and a Workspace's own custom
domains, already in preference order. The CLI therefore holds no table of
Cloudsmith hostnames: whichever API host it is configured for supplies its own.

Results are cached on the filesystem, one directory per API host, so that a
Workspace slug on one Cloudsmith never answers for the same slug on another.
Domains change rarely, so the cache is long-lived and ``--refresh`` bypasses
it when one has just been added or validated. The cache keeps the server's
records as sent; bump ``CACHE_FORMAT_VERSION`` when that shape changes.
"""

import hashlib
import json
import logging
import os
import stat
import sys
import time
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import TypedDict
from urllib.parse import urlparse

from ..cli.config import get_default_config_path
from ..core.cache_utils import atomic_write_json
from ..core.credentials.models import CredentialContext, CredentialResult
from .backends import BackendKind

logger = logging.getLogger(__name__)

CACHE_TTL_SECONDS = 7 * 24 * 3600

# Each verified snapshot has an ID for revocations recorded in the ordinary file.
CACHE_FORMAT_VERSION = 10

NATIVE_TYPE_PREFIX = "NATIVE_"

SERVER_FORMAT_NAMES = {"HELM_OCI": "HELM"}


class DomainType(str, Enum):
    """What a Cloudsmith host is for.

    A host that serves a single package format speaks that format's native
    protocol (``NATIVE_API``); the format-less hosts are the download CDN, the
    generic upload endpoint and the Cloudsmith API itself.
    """

    DOWNLOAD = "download"
    UPLOAD = "upload"
    CLOUDSMITH_API = "cloudsmith_api"
    NATIVE_API = "native_api"


class DomainScope(str, Enum):
    """Whom a domain serves: every Workspace, one Workspace, or one repository."""

    GLOBAL = "global"
    WORKSPACE = "workspace"
    REPOSITORY = "repository"


def format_for_backend_kind(backend_kind: int | None) -> str | None:
    """Return the package format a backend kind serves, or None.

    A host with no backend kind serves no single format and resolves to
    ``None``. :class:`BackendKind` is hand-maintained, so a format the CLI does
    not know yet renders as ``unknown`` rather than breaking its caller.
    """
    if backend_kind is None:
        return None

    try:
        return BackendKind(backend_kind).name.lower()
    except ValueError:
        return "unknown"


@dataclass(frozen=True)
class WorkspaceDomain:
    """A domain that serves a Workspace, as the server reported it."""

    host: str
    domain_type: DomainType
    backend_kind: int | None
    scope: DomainScope
    workspace: str | None
    repository: str | None = None

    @property
    def is_custom(self) -> bool:
        """Whether a Workspace owns this domain, rather than Cloudsmith."""
        return self.scope is not DomainScope.GLOBAL

    @property
    def format_label(self) -> str | None:
        """The package format this host serves, or None for no single format."""
        return format_for_backend_kind(self.backend_kind)

    def serves_repository(self, repository: str | None) -> bool:
        """Whether this domain may be used for `repository`."""
        return not self.repository or self.repository == repository


def _classify(server_type) -> tuple[DomainType, int | None] | None:
    """Return the purpose and format a server domain type names, or None.

    The server adds domain types over time. A type this CLI does not know has
    no safe reading, so it resolves to None and the caller skips the domain.
    """
    if not isinstance(server_type, str):
        return None

    if server_type.startswith(NATIVE_TYPE_PREFIX):
        name = server_type.removeprefix(NATIVE_TYPE_PREFIX)
        backend_kind = BackendKind.__members__.get(SERVER_FORMAT_NAMES.get(name, name))
        if backend_kind is None:
            return None
        return DomainType.NATIVE_API, int(backend_kind)

    try:
        return DomainType(server_type.lower()), None
    except ValueError:
        return None


def _scope(server_scope) -> DomainScope | None:
    try:
        return DomainScope(str(server_scope).lower())
    except ValueError:
        return None


def domain_from_payload(raw: dict, workspace: str) -> WorkspaceDomain | None:
    """Build a WorkspaceDomain from one v2 API record, or None to skip it."""
    classified = _classify(raw.get("domain_type"))
    scope = _scope(raw.get("domain_scope"))
    host = raw.get("domain_name")
    if classified is None or scope is None or not isinstance(host, str) or not host:
        logger.debug("Skipping invalid or unsupported domain record")
        return None

    domain_type, backend_kind = classified
    return WorkspaceDomain(
        host=host,
        domain_type=domain_type,
        backend_kind=backend_kind,
        scope=scope,
        workspace=None if scope is DomainScope.GLOBAL else workspace,
        repository=raw.get("repository") or None,
    )


def _domains_from_payload(payload: list, workspace: str) -> list[WorkspaceDomain]:
    return [
        domain
        for raw in payload
        if isinstance(raw, dict)
        and (domain := domain_from_payload(raw, workspace)) is not None
    ]


def _safe_name(name: str) -> str:
    return "".join(c if c.isalnum() or c in "-_" else "_" for c in name)


def _default_api_host() -> str:
    """Return the API host that the SDK calls when no host is given.

    The SDK is read only if it is already loaded, so a cache hit does not
    import it.
    """
    sdk = sys.modules.get("cloudsmith_api")
    return sdk.Configuration().host if sdk else CredentialContext.api_host


def _cache_dir_name(api_host: str | None) -> str:
    """Name the cache directory after the complete API base URL.

    The scheme, port and path are part of the name, so two Cloudsmith
    deployments on one hostname never share a cache.
    """
    api_base = (api_host or _default_api_host()).rstrip("/")
    digest = hashlib.sha256(api_base.encode("utf-8")).hexdigest()[:16]
    return f"{_safe_name(urlparse(api_base).hostname or 'default')}-{digest}"


def _safe_cache_dir(path: Path, *, create: bool = False) -> bool:
    """Check each ancestor before descending, including the config directory."""
    try:
        path = path.absolute()
        if os.name == "nt":
            from . import _windows_cache

            if path.drive.startswith("\\"):
                return False
        for directory in (*reversed(path.parents), path):
            try:
                info = directory.lstat()
            except FileNotFoundError:
                if not create:
                    return False
                directory.mkdir(mode=0o700, exist_ok=True)
                info = directory.lstat()
            if os.name == "nt":
                if (
                    not stat.S_ISDIR(info.st_mode)
                    or info.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT
                    or not _windows_cache.is_safe(directory, ancestor=directory != path)
                ):
                    return False
                continue
            # macOS places temporary user directories under /var and /tmp,
            # both root-owned links into /private.
            if (
                sys.platform == "darwin"
                and directory in (Path("/var"), Path("/tmp"))
                and info.st_uid == 0
                and stat.S_ISLNK(info.st_mode)
            ):
                resolved = directory.resolve(strict=True) / path.relative_to(directory)
                return _safe_cache_dir(resolved, create=create)
            if not stat.S_ISDIR(info.st_mode) or info.st_uid not in (0, os.geteuid()):
                return False
            if sys.platform == "darwin":
                from . import _macos_cache

                if not _macos_cache.is_safe(directory):
                    return False
            # A sticky system temp directory protects its owned children.
            if info.st_mode & 0o022 and not (
                info.st_uid == 0 and info.st_mode & stat.S_ISVTX and directory != path
            ):
                return False
        return True
    except (ImportError, OSError, RuntimeError) as exc:
        logger.debug("Cannot use domain cache directory %s: %s", path, exc)
        return False


def _safe_cache_file(path: Path, *, allow_missing: bool = False) -> bool:
    """Reject links, special files and entries another user can replace or edit."""
    if not _safe_cache_dir(path.parent):
        return False
    try:
        info = path.lstat()
    except FileNotFoundError:
        return allow_missing
    except OSError:
        return False
    if not stat.S_ISREG(info.st_mode):
        return False
    if os.name == "nt":
        from . import _windows_cache

        return (
            not info.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT
            and _windows_cache.is_safe(path)
        )
    if sys.platform == "darwin":
        from . import _macos_cache

        if not _macos_cache.is_safe(path):
            return False
    return info.st_uid == os.geteuid() and not info.st_mode & 0o022


def get_cache_dir(api_host: str | None = None) -> Path:
    """Get the API host's cache directory, creating it privately where possible."""
    cache_dir = (
        Path(get_default_config_path())
        / "domains_cache"
        / f"v{CACHE_FORMAT_VERSION}"
        / _cache_dir_name(api_host)
    )
    _safe_cache_dir(cache_dir, create=True)
    return cache_dir


def get_cache_path(
    workspace: str, api_host: str | None = None, *, require_verified: bool = False
) -> Path:
    """Keep strictly verified Docker entries separate from ordinary lookups."""
    suffix = ".docker.json" if require_verified else ".json"
    # Both cache variants and their shared lock use the same exact slug.
    # Sanitized names collide, especially on case-insensitive filesystems.
    key = hashlib.sha256(workspace.encode("utf-8")).hexdigest()
    return get_cache_dir(api_host) / f"{key}{suffix}"


def is_cache_valid(cache_path: Path) -> bool:
    """Check if a cache file exists and has not expired."""
    if not _safe_cache_file(cache_path):
        return False

    try:
        mtime = cache_path.stat().st_mtime
        age = time.time() - mtime
        return age < CACHE_TTL_SECONDS
    except OSError:
        return False


def _read_cache_data(cache_path: Path) -> dict | None:
    """Return the cached domains at `cache_path`, or None for a miss.

    ``format_version`` is what separates a document this CLI can read from one
    an older build wrote, so anything failing that check needs no further
    handling of its shape.
    """
    if not is_cache_valid(cache_path):
        return None

    try:
        with open(cache_path, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        logger.debug("Failed to read cache %s: %s", cache_path, exc)
        return None

    if not isinstance(data, dict) or data.get("format_version") != CACHE_FORMAT_VERSION:
        logger.debug(
            "Cache %s is not format version %s - treating as miss",
            cache_path,
            CACHE_FORMAT_VERSION,
        )
        return None

    # Copying or restoring the file can reset its mtime. It must not extend
    # the lifetime of a verified listing of credential recipients.
    cached_at = data.get("cached_at")
    now = time.time()
    if not isinstance(cached_at, (int, float)) or not (
        now - CACHE_TTL_SECONDS < cached_at <= now
    ):
        return None
    if not isinstance(data.get("domains"), list):
        return None
    if cache_path.name.endswith(".docker.json") and not isinstance(
        data.get("snapshot"), str
    ):
        return None
    revoked = data.get("revoked_hosts") if "docker_snapshot" in data else []
    if not isinstance(revoked, list) or not all(
        isinstance(host, str) for host in revoked
    ):
        return None

    return data


def read_cache(cache_path: Path) -> list[WorkspaceDomain] | None:
    """Return the domain records, including an empty listing, or None on a miss."""
    data = _read_cache_data(cache_path)
    if data is None:
        return None
    return _domains_from_payload(data["domains"], data.get("workspace", ""))


def _read_docker_cache(
    path: Path,
) -> tuple[list[WorkspaceDomain] | None, list[WorkspaceDomain]]:
    """Revocations require a strict refresh, with surviving hosts as fallback."""
    data = _read_cache_data(path)
    if data is None:
        return None, []
    records = _domains_from_payload(data["domains"], data.get("workspace", ""))
    ordinary = _read_cache_data(path.with_suffix("").with_suffix(".json"))
    if ordinary is None or ordinary.get("docker_snapshot") != data["snapshot"]:
        # A missing or mismatched companion may have held a revocation that could not be
        # written to the verified file. Require a live strict lookup.
        return None, []
    revoked = set(ordinary["revoked_hosts"])
    if data.get("needs_refresh") or revoked:
        return None, [
            d
            for d in records
            if d.backend_kind == BackendKind.DOCKER and d.host.lower() not in revoked
        ]
    return records, []


def _read_only_docker_cache(
    path: Path,
) -> tuple[list[WorkspaceDomain] | None, list[WorkspaceDomain]]:
    """Use a stable pair on a read-only mount without taking the write lock.

    Writers atomically replace each file. A revocation can change either file
    without changing the snapshot ID, so compare the validated results of two
    complete reads. Retry once after a change, then fail closed on churn.
    """
    previous = _read_docker_cache(path)
    for _ in range(2):
        current = _read_docker_cache(path)
        if current == previous:
            return current
        previous = current
    return None, []


def _revoke_removed_hosts(ordinary: Path, data: dict, *, prune: bool) -> None:
    """An ordinary listing can remove verified Docker hosts, never add them."""
    path = ordinary.with_suffix(".docker.json")
    trusted = _read_cache_data(path)
    if trusted is None:
        return
    previous = _read_cache_data(ordinary)
    if previous is None or previous.get("docker_snapshot") != trusted["snapshot"]:
        # Only a strict lookup can pair these files. If either is lost, the
        # new ordinary listing must leave the entire old snapshot unusable.
        return
    revoked = set(previous["revoked_hosts"])
    data["docker_snapshot"] = trusted["snapshot"]
    data["revoked_hosts"] = previous["revoked_hosts"]
    workspace = data["workspace"]
    current = {
        record.host.lower()
        for record in _domains_from_payload(data["domains"], workspace)
        if record.backend_kind == BackendKind.DOCKER
    }
    retained = []
    for raw in trusted["domains"]:
        record = domain_from_payload(raw, workspace) if isinstance(raw, dict) else None
        if record and record.backend_kind == BackendKind.DOCKER:
            host = record.host.lower()
            if host in revoked or host not in current:
                revoked.add(host)
                continue
        retained.append(raw)
    if not revoked:
        return
    # Carry revocations forward even when a write or unlink is denied. A
    # subsequent ordinary listing must never re-authorize these hosts.
    data["revoked_hosts"] = sorted(revoked)
    if prune and len(retained) != len(trusted["domains"]):
        trusted["domains"] = retained
        trusted["needs_refresh"] = True
        _replace_or_invalidate(path, trusted, keep_expiry=True)


def read_all_cached_domains(api_host: str | None = None) -> list[WorkspaceDomain]:
    """Return every domain in a currently-valid cache entry for an API host.

    Lets a run with no configured Workspace list what earlier runs already
    fetched, at no API cost. Each file goes through :func:`read_cache`, so the
    TTL and format-version gates apply and a stale or unreadable entry is
    skipped rather than reported.
    """
    records: list[WorkspaceDomain] = []
    directory = get_cache_dir(api_host)
    if not _safe_cache_dir(directory):
        return []
    # A Docker refresh and an ordinary refresh may happen in either order.
    # An empty listing also supersedes any older records for the Workspace.
    newest: dict[str, tuple[int, list[WorkspaceDomain]]] = {}
    for path in directory.glob("*.json"):
        if path.name.startswith(".tmp_"):
            continue
        name = path.name.partition(".")[0]
        try:
            modified = path.lstat().st_mtime_ns
        except OSError:
            continue
        if name in newest and modified <= newest[name][0]:
            continue
        cached = read_cache(path)
        if cached is not None:
            newest[name] = (modified, cached)
    for name in sorted(newest):
        records.extend(newest[name][1])
    return records


@contextmanager
def _workspace_lock(cache_path: Path, *, fetch: bool = False, optional: bool = False):
    """Serialize cache updates, or elect one Docker caller to fill a cold cache."""
    from filelock import FileLock

    name = cache_path.name.partition(".")[0]
    suffix = "fetch" if fetch else "lock"
    lock_path = cache_path.with_name(f"{name}.{suffix}")
    if not _safe_cache_file(lock_path, allow_missing=True):
        yield False
        return
    lock = FileLock(
        lock_path, mode=0o600, timeout=120 if fetch else 10, preserve_lock_file=True
    )
    try:
        lock.acquire()
    except TimeoutError:
        # An ordinary listing can bypass the cache, but must never write
        # without the lock.
        if optional:
            yield False
            return
        raise
    except OSError as exc:
        logger.debug("Domain cache unavailable at %s: %s", lock_path, exc)
        yield False
        return
    try:
        yield True
    finally:
        lock.release()


def write_cache(cache_path: Path, workspace: str, payload: list[dict]) -> None:
    """Write an already available listing, serializing changes to both caches."""
    try:
        with _workspace_lock(cache_path) as enabled:
            if enabled:
                _write_cache(cache_path, workspace, payload)
    except TimeoutError:
        logger.debug("Timed out waiting to write %s", cache_path)


def _replace_or_invalidate(
    path: Path, data: dict, *, keep_expiry: bool = False
) -> bool:
    """Prefer a cache miss to an obsolete list of credential recipients."""
    if not _safe_cache_file(path, allow_missing=True):
        return False
    try:
        modified = path.stat().st_mtime_ns if keep_expiry else None
        atomic_write_json(path, data, mtime_ns=modified)
        return True
    except OSError as exc:
        logger.debug("Failed to write cache %s: %s", path, exc)
        try:
            path.unlink(missing_ok=True)
        except OSError:
            logger.warning(
                "WARNING: Could not update or remove %s. The stale domain cache "
                "may still authorize removed registries. Remove the file before "
                "using credential helpers.",
                path,
            )
        return False


def _write_cache(cache_path: Path, workspace: str, payload: list[dict]) -> bool:
    """Publish a listing while holding the Workspace lock."""
    data = {
        "format_version": CACHE_FORMAT_VERSION,
        "workspace": workspace,
        "domains": payload,
        "cached_at": time.time(),
    }
    published = True
    if cache_path.name.endswith(".docker.json"):
        # A strict response covers all formats. Update both files independently
        # so a failure replacing one cannot leave the other stale.
        snapshot = os.urandom(16).hex()
        published = _replace_or_invalidate(cache_path, {**data, "snapshot": snapshot})
        cache_path = cache_path.with_suffix("").with_suffix(".json")
        if published:
            data.update(docker_snapshot=snapshot, revoked_hosts=[])
        else:
            _revoke_removed_hosts(cache_path, data, prune=False)
    else:
        _revoke_removed_hosts(cache_path, data, prune=True)
    return _replace_or_invalidate(cache_path, data) and published


class DomainRefreshError(OSError):
    """The requested domain refresh could not be committed safely."""


def _failed_refresh(strict: bool, reason: str) -> list[WorkspaceDomain]:
    message = f"Domain refresh failed. {reason} Retry with --refresh."
    if strict:
        raise DomainRefreshError(message)
    logger.warning(message)
    return []


def _uncached_listing(payload: list[dict], workspace: str) -> list[WorkspaceDomain]:
    logger.warning(
        "Warning: Could not update the domain cache. Showing live results. "
        "Docker may still trust removed registries. Check cache permissions "
        "and disk space, then retry with --refresh."
    )
    return _domains_from_payload(payload, workspace)


class DomainVerificationRequired(Exception):
    """Docker lacks a verified cache entry and cannot make a verified request."""


class DomainTLS(TypedDict):
    """TLS settings for a domain lookup that configures its own API client."""

    ssl_verify: bool
    ssl_verify_strict: bool


def get_workspace_domains(
    workspace: str,
    *,
    credential: CredentialResult | None = None,
    api_host: str | None = None,
    refresh: bool = False,
    strict: bool = False,
    require_verified: bool = False,
    configure_api: bool = True,
    tls: DomainTLS | None = None,
) -> list[WorkspaceDomain]:
    """
    Fetch the domains that serve a Cloudsmith Workspace, most-preferred first.

    Verified HTTPS results are cached for 7 days. Docker uses a separate
    cache populated only by requests with explicit strict X.509 validation.

    Args:
        workspace: Workspace slug
        credential: Optional resolved credential for authentication; it carries
            its own auth scheme (X-Api-Key vs Authorization: Bearer)
        api_host: Cloudsmith API host URL. Taken from the SDK configuration
            default when not provided.
        refresh: When ``True``, skip the cache read and always fetch from the API.
            Saving the result is best effort for ordinary listings. A verified
            Docker refresh also requires a successful cache update.
        require_verified: Only use verified cache entries or fetch over HTTPS
            with full certificate verification.
        strict: When ``True``, a failed lookup re-raises its ``ApiException``
            instead of degrading to an empty list. Use it for callers that show
            results to a user, which must not render a typo'd Workspace, a
            missing permission or an unreachable API as "no domains". No
            failure is ever cached, so a strict lookup can still be served from
            the cache.
        tls: Resolved verification settings to use when configuring the SDK.
        configure_api: When ``True`` (default), configure the SDK from
            ``api_host`` and ``credential``. Pass ``False`` when the caller has
            already done so, since the CLI's ``initialise_api`` also carries
            proxy, user-agent and header settings that this
            narrower configuration would discard.

    Returns:
        List of WorkspaceDomain records in the server's preference order:
        repository domains, then Workspace domains, then Cloudsmith-owned
        domains. Empty if the call fails and ``strict`` is False.

    Note:
        The API layer wraps transport failures (DNS/timeout/SSL) into
        ``ApiException``, so every failure mode lands in the handler below.
        Helpers degrade rather than break the tool wrapping them; pass
        ``strict=True`` to fail loudly instead.
    """
    # Resolve the host once. A cache hit in a standalone helper still
    # avoids importing the SDK, and an initialized caller keeps its headers.
    config = None
    if configure_api:
        api_host = api_host or _default_api_host()
    else:
        from cloudsmith_api import Configuration

        config = Configuration()
        api_host = config.host
    cache_path = get_cache_path(workspace, api_host, require_verified=require_verified)
    try:
        with ExitStack() as stack:
            if require_verified and not refresh:
                # Check the cache before joining a cold lookup. Explicit
                # refreshes and warm reads never wait for the fetch lock.
                with _workspace_lock(cache_path) as enabled:
                    if enabled:
                        cached, _ = _read_docker_cache(cache_path)
                        if cached is not None:
                            return cached
                if enabled:
                    # Do not hold the update lock while waiting. The next
                    # caller rechecks the cache after acquiring the fetch lock.
                    stack.enter_context(_workspace_lock(cache_path, fetch=True))
            return _lookup_workspace_domains(
                workspace,
                cache_path,
                credential=credential,
                api_host=api_host,
                refresh=refresh,
                strict=strict,
                require_verified=require_verified,
                config=config,
                tls=tls,
            )
    except TimeoutError as exc:
        if refresh:
            return _failed_refresh(strict, "Timed out waiting for the domain cache.")
        if strict:
            from ..core.api.exceptions import ApiException

            raise ApiException(
                status=0, detail="Timed out waiting for domain discovery."
            ) from exc
        return []


@dataclass(frozen=True)
class _LookupOrder:
    """Track starts separately from results published under the Workspace lock."""

    epoch: str
    started: int
    published: int


def _lookup_order(path: Path) -> _LookupOrder | None:
    if not _safe_cache_file(path):
        return None
    try:
        epoch, started, published = json.loads(path.read_bytes())
    except (OSError, ValueError, TypeError):
        return None
    if (
        isinstance(epoch, str)
        and isinstance(started, int)
        and isinstance(published, int)
        and 0 <= published <= started
    ):
        return _LookupOrder(epoch, started, published)
    return None


def _begin_lookup(path: Path) -> _LookupOrder | None:
    """Allocate a sequence number without superseding in-flight requests."""
    if not _safe_cache_file(path, allow_missing=True):
        return None
    order = _lookup_order(path)
    if order is None:
        # A lost counter must not make tickets from a previous run valid again.
        order = _LookupOrder(os.urandom(16).hex(), 0, 0)
    token = _LookupOrder(order.epoch, order.started + 1, order.published)
    try:
        atomic_write_json(path, [token.epoch, token.started, token.published])
    except OSError as exc:
        logger.debug("Cannot reserve domain refresh: %s", exc)
        return None
    return token


def _still_current(path: Path, token: _LookupOrder) -> _LookupOrder | None:
    order = _lookup_order(path)
    if (
        order
        and order.epoch == token.epoch
        and order.published < token.started <= order.started
    ):
        return order
    return None


def _cache_files(ticket: Path) -> list[os.stat_result | None]:
    """Identify both atomically replaced entries, including invalidations."""
    entries = []
    for suffix in (".json", ".docker.json"):
        try:
            entries.append(ticket.with_suffix(suffix).lstat())
        except FileNotFoundError:
            entries.append(None)
    return entries


def _publish_lookup(
    ticket: Path,
    order: _LookupOrder,
    token: _LookupOrder,
    cache_path: Path,
    workspace: str,
    payload: list[dict],
) -> bool:
    """Commit a complete API result and its ordering under the same lock."""
    try:
        before = _cache_files(ticket)
        # Record the order before changing either file, so a crash between
        # writes cannot let an older response undo a revocation. No concurrent
        # publisher can observe the new order until we release the lock.
        atomic_write_json(ticket, [order.epoch, order.started, token.started])
        if _write_cache(cache_path, workspace, payload):
            return True
        if _cache_files(ticket) == before:
            # Nothing was updated or invalidated. Earlier requests may still
            # have valid removals to apply.
            atomic_write_json(ticket, [order.epoch, order.started, order.published])
    except OSError as exc:
        logger.debug("Cannot commit domain refresh: %s", exc)
    return False


def _lookup_workspace_domains(
    workspace: str,
    cache_path: Path,
    *,
    credential: CredentialResult | None,
    api_host: str | None,
    refresh: bool,
    strict: bool,
    require_verified: bool,
    config,
    tls: DomainTLS | None,
) -> list[WorkspaceDomain]:
    ticket = cache_path.with_name(cache_path.name.partition(".")[0] + ".request")
    ordinary_refresh = refresh and not require_verified
    with _workspace_lock(cache_path, optional=ordinary_refresh) as enabled:
        cached = None
        fallback = []
        if not refresh:
            if require_verified:
                read = _read_docker_cache if enabled else _read_only_docker_cache
                cached, fallback = read(cache_path)
            else:
                # The ordinary cache is one atomically replaced file, so a
                # read-only mount needs no update lock to read it safely.
                cached = read_cache(cache_path)
        if cached is not None:
            logger.debug("Using cached domains for %s", workspace)
            return cached

        logger.debug("Fetching domains from API for %s", workspace)

        from ..core.api.exceptions import ApiException
        from ..core.api.init import initialise_api
        from ..core.api.workspaces import list_domains

        if config is None:
            config = initialise_api(
                host=api_host, credential=credential, set_default=False, **(tls or {})
            )

        # Docker uses the response to select credential recipients. Refuse an
        # unverified live request before sending any credentials to the API.
        verified = (
            urlparse(config.host).scheme == "https"
            and config.verify_ssl
            and getattr(config, "ssl_verify_strict", True)
        )
        if require_verified and not verified:
            if fallback:
                return fallback
            if strict:
                raise DomainVerificationRequired(
                    "Use HTTPS with full certificate verification and rerun install "
                    "with --refresh to refresh the domain cache."
                )
            return []

        token = _begin_lookup(ticket) if enabled and verified else None
        if require_verified and token is None:
            # Without a ticket we cannot tell whether a later lookup revoked
            # any hosts in a live response. Use only the verified survivors.
            reason = "Could not reserve the update. Check domain cache permissions and disk space."
            if refresh:
                return _failed_refresh(strict, reason)
            if strict and not fallback:
                raise DomainVerificationRequired(reason)
            return fallback

    try:
        payload = list_domains(
            workspace,
            credential=credential,
            require_strict=require_verified,
            config=config,
        )
    except ApiException as exc:
        if fallback and (exc.status == 0 or exc.status >= 500):
            with _workspace_lock(cache_path) as enabled:
                if enabled:
                    cached, remaining = _read_docker_cache(cache_path)
                    if cached is not None or remaining:
                        return cached if cached is not None else remaining
        if strict:
            raise
        logger.debug("Failed to fetch domains for %s: HTTP %s", workspace, exc.status)
        return []

    if ordinary_refresh and verified and token is None:
        return _uncached_listing(payload, workspace)
    if token is not None:
        with _workspace_lock(cache_path, optional=ordinary_refresh) as enabled:
            if not enabled:
                if ordinary_refresh:
                    return _uncached_listing(payload, workspace)
                reason = "The domain cache became unavailable."
                if refresh:
                    return _failed_refresh(strict, reason)
                if require_verified and strict:
                    raise DomainVerificationRequired(reason)
                return []
            order = _still_current(ticket, token)
            if not order:
                if refresh:
                    return _failed_refresh(
                        strict, "Another lookup superseded the request."
                    )
                # A newer result was published. Never return the old response.
                if require_verified:
                    cached, remaining = _read_docker_cache(cache_path)
                    return cached if cached is not None else remaining
                return read_cache(cache_path) or []
            published = _publish_lookup(
                ticket, order, token, cache_path, workspace, payload
            )
            if not published:
                if ordinary_refresh:
                    return _uncached_listing(payload, workspace)
                reason = (
                    "Could not save the domain cache. Check permissions and disk space."
                )
                if refresh:
                    return _failed_refresh(strict, reason)
                if require_verified:
                    # No live credential recipient is trusted until publication
                    # has also excluded older, still-running requests.
                    if strict:
                        raise DomainVerificationRequired(reason)
                    return []

    return _domains_from_payload(payload, workspace)


def get_format_domains(
    workspace: str,
    backend_kind: int,
    *,
    credential: CredentialResult | None = None,
    api_host: str | None = None,
    refresh: bool = False,
    strict: bool = False,
    configure_api: bool = True,
    tls: DomainTLS | None = None,
) -> list[str]:
    """
    Return the hostnames that serve a package format for a Workspace.

    Args:
        workspace: Workspace slug
        backend_kind: BackendKind int value (e.g. BackendKind.DOCKER == 6)
        credential: Optional resolved credential for authentication
        api_host: Cloudsmith API host URL
        refresh: When ``True``, bypass the cache and fetch fresh data from the API.
        strict: Report lookup failures and verification refusals to the caller.
        tls: Resolved verification settings to use when configuring the SDK.
        configure_api: When ``True`` (default), configure the SDK from
            ``api_host`` and ``credential``. Pass ``False`` when the caller has
            already done so, for the reasons :func:`get_workspace_domains` gives.

    Returns:
        Hostnames that speak the given format's native protocol, in the
        server's preference order. Cloudsmith-owned hosts come last.
    """
    domains = get_workspace_domains(
        workspace,
        credential=credential,
        api_host=api_host,
        refresh=refresh,
        strict=strict,
        require_verified=backend_kind == BackendKind.DOCKER,
        configure_api=configure_api,
        tls=tls,
    )
    return [
        domain.host for domain in domains if domain.backend_kind == int(backend_kind)
    ]
