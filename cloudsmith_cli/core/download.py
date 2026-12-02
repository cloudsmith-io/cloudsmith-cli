"""Core download functionality for Cloudsmith packages."""

import fnmatch
import hashlib
import os
import sys
from collections.abc import Iterator

import click
import requests
from rich.console import Console
from rich.table import Table

from . import ratelimits, utils
from .api.exceptions import catch_raise_api_exception
from .api.packages import get_packages_api, list_packages
from .session import create_requests_session

# The read timeout limits the wait for each socket read, not the full transfer.
DOWNLOAD_TIMEOUT_SECONDS: tuple[float, float] = (30.0, 60.0)


def resolve_auth(
    opts, api_key_opt: str | None = None
) -> tuple[requests.Session, dict[str, str], str]:
    """
    Resolve authentication method and create session with appropriate headers.

    Args:
        opts: CLI options object containing existing auth config
        api_key_opt: Optional API key override from --api-key

    Returns:
        (session, headers, auth_source) where auth_source is 'api-key', 'sso', or 'none'
    """
    session = create_requests_session(
        error_retry_cb=getattr(opts, "error_retry_cb", None),
        respect_retry_after_header=getattr(opts, "rate_limit", True),
    )
    headers = {}
    auth_source = "none"

    credential = getattr(opts, "credential", None)

    if api_key_opt:
        headers["X-Api-Key"] = api_key_opt
        auth_source = "api-key"
    elif credential:
        headers = credential.auth_headers()
        auth_source = "sso" if credential.auth_type == "bearer" else "api-key"

    return session, headers, auth_source


def _matches_tag_filter(pkg: dict, tag_filter: str) -> bool:
    """
    Check if a package matches the tag filter.

    Only matches against actual package tags (the 'tags' field),
    not metadata fields like format, architecture, or distro.
    Use --format, --arch, and --os for filtering by those fields.

    Args:
        pkg: Package dictionary
        tag_filter: Tag to match against

    Returns:
        True if package matches the tag filter
    """
    pkg_tags = pkg.get("tags", {})
    for tag_category in pkg_tags.values():
        if isinstance(tag_category, list) and tag_filter in tag_category:
            return True

    return False


def _search_packages(
    owner: str,
    repo: str,
    name: str,
    *,
    version: str | None = None,
    format_filter: str | None = None,
    os_filter: str | None = None,
    arch_filter: str | None = None,
    tag_filter: str | None = None,
    filename_filter: str | None = None,
) -> list[dict]:
    """
    Search for packages matching criteria, returning all matches.

    Uses server-side filtering where possible, then applies client-side
    filters for fields not supported by the API query language.

    Args:
        owner: Repository owner
        repo: Repository name
        name: Package name to search for
        version: Optional version filter
        format_filter: Optional format filter
        os_filter: Optional OS filter
        arch_filter: Optional architecture filter
        tag_filter: Optional tag filter
        filename_filter: Optional filename filter (supports glob patterns)

    Returns:
        List of matching package dicts
    """
    # Build search query - use server-side filtering where possible
    query_parts = [f"name:{name}"]
    if version:
        query_parts.append(f"version:{version}")
    if format_filter:
        query_parts.append(f"format:{format_filter}")
    # Use server-side filename filtering for exact matches (no wildcards)
    if filename_filter and not any(c in filename_filter for c in "*?["):
        query_parts.append(f"filename:{filename_filter}")
    # Only a package that finished syncing can be downloaded. A failed duplicate
    # upload is newer than the package it duplicates, so --yes would pick it.
    query_parts.append("status:completed")

    query = " AND ".join(query_parts)

    # Search for packages
    packages = []
    page = 1
    page_size = 100

    while True:
        page_packages, page_info = list_packages(
            owner=owner, repo=repo, query=query, page=page, page_size=page_size
        )

        if not page_packages:
            break

        packages.extend(page_packages)

        if not (page_info.is_valid and page_info.page < page_info.page_total):
            break

        page += 1

    # Apply client-side filters for fields not supported server-side
    filtered_packages = []
    for pkg in packages:
        # Exact name match (case-insensitive, API does partial matching)
        if pkg.get("name", "").lower() != name.lower():
            continue
        # Apply OS filter
        if os_filter and pkg.get("distro_os") != os_filter:
            continue
        # Apply architecture filter
        if arch_filter and pkg.get("architecture") != arch_filter:
            continue
        # Apply tag filter
        if tag_filter and not _matches_tag_filter(pkg, tag_filter):
            continue
        # Apply filename filter (glob patterns are client-side only)
        if (
            filename_filter
            and any(c in filename_filter for c in "*?[")
            and not fnmatch.fnmatch(pkg.get("filename", ""), filename_filter)
        ):
            continue
        filtered_packages.append(pkg)

    return filtered_packages


def resolve_all_packages(
    owner: str,
    repo: str,
    name: str,
    *,
    version: str | None = None,
    format_filter: str | None = None,
    os_filter: str | None = None,
    arch_filter: str | None = None,
    tag_filter: str | None = None,
    filename_filter: str | None = None,
) -> list[dict]:
    """
    Find all packages matching the criteria.

    Args:
        owner: Repository owner
        repo: Repository name
        name: Package name to search for
        version: Optional version filter
        format_filter: Optional format filter
        os_filter: Optional OS filter
        arch_filter: Optional architecture filter
        tag_filter: Optional tag filter
        filename_filter: Optional filename filter (supports glob patterns)

    Returns:
        List of matching package dicts

    Raises:
        click.ClickException: If no packages found (exit code 2)
    """
    packages = _search_packages(
        owner=owner,
        repo=repo,
        name=name,
        version=version,
        format_filter=format_filter,
        os_filter=os_filter,
        arch_filter=arch_filter,
        tag_filter=tag_filter,
        filename_filter=filename_filter,
    )

    if not packages:
        exc = click.ClickException("No packages found matching the specified criteria.")
        exc.exit_code = 2
        raise exc

    return packages


def resolve_package(
    owner: str,
    repo: str,
    name: str,
    *,
    version: str | None = None,
    format_filter: str | None = None,
    os_filter: str | None = None,
    arch_filter: str | None = None,
    tag_filter: str | None = None,
    filename_filter: str | None = None,
    yes: bool = False,
) -> dict:
    """
    Find a single package matching the criteria, handling multiple matches.

    Args:
        owner: Repository owner
        repo: Repository name
        name: Package name to search for
        version: Optional version filter
        format_filter: Optional format filter
        os_filter: Optional OS filter
        arch_filter: Optional architecture filter
        tag_filter: Optional tag filter
        filename_filter: Optional filename filter (supports glob patterns)
        yes: If True, automatically select best match when multiple found

    Returns:
        The package dict

    Raises:
        click.ClickException: If 0 packages found (exit code 2) or >1 found without --yes (exit code 3)
    """
    packages = _search_packages(
        owner=owner,
        repo=repo,
        name=name,
        version=version,
        format_filter=format_filter,
        os_filter=os_filter,
        arch_filter=arch_filter,
        tag_filter=tag_filter,
        filename_filter=filename_filter,
    )

    # Handle results
    if not packages:
        exc = click.ClickException("No packages found matching the specified criteria.")
        exc.exit_code = 2
        raise exc

    if len(packages) == 1:
        return packages[0]

    # Multiple packages found
    if not yes:
        _display_multiple_packages(packages)
        exc = click.ClickException(
            "Multiple packages found. Use --yes to auto-select the best match, "
            "--download-all to download all matches, or add more specific filters "
            "(e.g., --filename '*.nupkg')."
        )
        exc.exit_code = 3
        raise exc

    # Auto-select best match: highest version, then newest created_at
    best_package = _select_best_package(packages)

    click.echo(
        f"Auto-selected: {best_package.get('name')} v{best_package.get('version')} ({best_package.get('format')})"
    )

    return best_package


def _display_multiple_packages(packages: list[dict]) -> None:
    """Display a table of multiple matching packages."""
    click.echo("Multiple packages found:")
    click.echo()

    table = Table(title=None, show_lines=False)
    for header in ["#", "Name", "Version", "Format", "Filename", "Size", "Created"]:
        table.add_column(header)

    for i, pkg in enumerate(packages, 1):
        table.add_row(
            str(i),
            pkg.get("name", ""),
            pkg.get("version", ""),
            pkg.get("format", ""),
            pkg.get("filename", ""),
            _format_size(pkg.get("size", 0)),
            _format_date(pkg.get("uploaded_at", "")),
        )

    Console(width=(None if sys.stdout.isatty() else 1000)).print(table)
    click.echo()


def get_download_url(package: dict) -> str:
    """
    Get the download URL for a package.

    Args:
        package: Package dictionary from API

    Returns:
        Download URL string

    Raises:
        click.ClickException: If no download URL is available
    """
    # Check for common download URL fields
    download_url = (
        package.get("cdn_url")
        or package.get("download_url")
        or package.get("file_url")
        or package.get("url")
    )

    if not download_url:
        raise click.ClickException("Package does not have a download URL available.")

    return download_url


def get_package_files(package: dict) -> list[dict]:
    """
    Get all downloadable files associated with a package.

    Args:
        package: Package dictionary from API

    Returns:
        List of file dictionaries, each containing:
        - filename: The file name
        - cdn_url: Download URL
        - size: File size in bytes
        - tag: File type (pkg, pom, sources, javadoc, etc.)
        - is_primary: Whether this is the primary package file
        - checksum_md5, checksum_sha1, checksum_sha256, checksum_sha512: Checksums
    """
    files = package.get("files", [])

    if not files:
        # If no files array, return the main package as a single file
        return [
            {
                "filename": package.get("filename", "package"),
                "cdn_url": get_download_url(package),
                "size": package.get("size", 0),
                "tag": "pkg",
                "is_primary": True,
                "checksum_md5": package.get("checksum_md5"),
                "checksum_sha1": package.get("checksum_sha1"),
                "checksum_sha256": package.get("checksum_sha256"),
                "checksum_sha512": package.get("checksum_sha512"),
            }
        ]

    # Filter to only downloadable files with CDN URLs
    return [
        file_info
        for file_info in files
        if file_info.get("is_downloadable") and file_info.get("cdn_url")
    ]


def get_package_detail(owner: str, repo: str, identifier: str) -> dict:
    """
    Get detailed package information including download URLs.

    Args:
        owner: Repository owner
        repo: Repository name
        identifier: Package identifier/slug

    Returns:
        Detailed package dictionary
    """
    client = get_packages_api()

    with catch_raise_api_exception():
        data, _, headers = client.packages_read_with_http_info(
            owner=owner, repo=repo, identifier=identifier
        )

    ratelimits.maybe_rate_limit(client, headers)
    return data.to_dict()


def stream_download(
    url: str,
    outfile: str,
    session: requests.Session,
    *,
    headers: dict[str, str] | None = None,
    overwrite: bool = False,
    quiet: bool = False,
) -> None:
    """
    Stream download a file with progress bar and checksum verification.

    Args:
        url: Download URL
        outfile: Output file path
        session: Requests session to use
        headers: Additional headers for the request
        overwrite: Whether to overwrite existing files
        quiet: Whether to suppress progress output
    """
    # Check if file exists
    if os.path.exists(outfile) and not overwrite:
        raise click.ClickException(
            f"File '{outfile}' already exists. Use --overwrite to replace it."
        )

    # Prepare headers
    request_headers = headers.copy() if headers else {}

    # For Cloudsmith downloads, we need to check what type of auth we have
    auth = None

    # Check if this is a /basic/ endpoint that requires Basic Auth
    is_basic_endpoint = "/basic/" in url

    if is_basic_endpoint:
        # /basic/ endpoints require Basic Auth with API keys
        # SAML Bearer tokens cannot be used directly with Basic Auth
        if "Authorization" in request_headers and request_headers[
            "Authorization"
        ].startswith("Bearer "):
            bearer_token = request_headers["Authorization"].split("Bearer ", 1)[1]
            auth = ("token", bearer_token)
            request_headers = {
                k: v for k, v in request_headers.items() if k != "Authorization"
            }
        elif "X-Api-Key" in request_headers:
            api_key = request_headers["X-Api-Key"]
            auth = (
                "token",
                api_key,
            )  # Basic auth: (username='token', password=api_key)
            # Remove X-Api-Key header since we're using Basic Auth instead
            request_headers = {
                k: v for k, v in request_headers.items() if k != "X-Api-Key"
            }
    # For public endpoints (like /public/), keep headers as-is

    # Attempt download with configured auth
    try:
        response = session.get(
            url,
            headers=request_headers,
            auth=auth,
            stream=True,
            timeout=DOWNLOAD_TIMEOUT_SECONDS,
        )
        response.raise_for_status()
    except requests.exceptions.HTTPError as e:
        e.response.close()
        raise click.ClickException(
            f"Failed to download package: HTTP {e.response.status_code}"
        )
    except requests.exceptions.RequestException as e:
        raise click.ClickException(f"Failed to download package: {e!s}")

    # Get content length for progress bar
    total_size = int(response.headers.get("content-length", 0))

    # Create output directory if needed
    os.makedirs(os.path.dirname(outfile), exist_ok=True)

    # Download with progress bar
    downloaded = 0
    chunk_size = 8192

    with click.open_file(outfile, "wb") as f:
        if not quiet and total_size > 0:
            with click.progressbar(
                length=total_size, label="Downloading"
            ) as progress_bar:
                for chunk in _iter_chunks(response, chunk_size):
                    if chunk:
                        f.write(chunk)
                        downloaded += len(chunk)
                        progress_bar.update(len(chunk))
        else:
            # No progress bar for unknown size or quiet mode
            if not quiet:
                click.echo(f"Downloading to {outfile}...")
            for chunk in _iter_chunks(response, chunk_size):
                if chunk:
                    f.write(chunk)
                    downloaded += len(chunk)

    if not quiet:
        click.secho(f"Downloaded {_format_size(downloaded)} to {outfile}", fg="green")

    # Verify checksum if available in response headers
    expected_checksum = response.headers.get("etag", "").strip('"')
    if expected_checksum and not quiet:
        if _verify_checksum(outfile, expected_checksum):
            click.secho("Checksum verified", fg="green")
        else:
            click.secho("Warning: Checksum mismatch", fg="yellow", err=True)


def _iter_chunks(response: requests.Response, chunk_size: int) -> Iterator[bytes]:
    """Yield the response body, and raise a ClickException if a read fails."""
    try:
        yield from response.iter_content(chunk_size=chunk_size)
    except requests.exceptions.RequestException as exc:
        raise click.ClickException(f"Failed to download package: {exc!s}") from exc


def _select_best_package(packages: list[dict]) -> dict:
    """Select the best package from multiple matches."""

    # Sort by version (desc) then by upload date (desc)
    def sort_key(pkg):
        # The API returns null for a package without a version or upload
        # date, so a .get() default is not enough.
        version = pkg.get("version") or "0"
        uploaded_at = pkg.get("uploaded_at")

        # Simple version comparison - split by dots and pad
        version_parts = []
        for part in version.split("."):
            # Extract numeric part, fallback to 0
            try:
                num = int("".join(filter(str.isdigit, part)) or "0")
            except ValueError:
                num = 0
            version_parts.append(num)

        # Pad to 4 parts for consistent comparison
        while len(version_parts) < 4:
            version_parts.append(0)

        # uploaded_at is a datetime from the API (a str in some callers), so
        # never compare it with a placeholder of another type. A package with
        # no date sorts before one with a date.
        return (tuple(version_parts), uploaded_at is not None, uploaded_at)

    return max(packages, key=sort_key)


def _format_size(size_bytes: int) -> str:
    """Format file size in human-readable format."""
    if size_bytes == 0:
        return "0 B"

    for unit in ["B", "KB", "MB", "GB", "TB"]:
        if size_bytes < 1024.0:
            return f"{size_bytes:.1f} {unit}"
        size_bytes /= 1024.0

    return f"{size_bytes:.1f} PB"


def _format_date(date_str):
    """Format date string for display."""
    if not date_str:
        return ""

    # Handle datetime objects
    if hasattr(date_str, "strftime"):
        return date_str.strftime("%Y-%m-%d")

    # Handle string dates - just return first 10 chars (YYYY-MM-DD) for now
    return date_str[:10] if len(date_str) >= 10 else date_str


def _verify_checksum(filepath: str, expected: str) -> bool:
    """Verify file checksum."""
    try:
        # Try MD5 first (most common)
        if len(expected) == 32:
            return utils.calculate_file_md5(filepath) == expected

        # Try SHA1
        if len(expected) == 40:
            sha1_hash = hashlib.sha1(usedforsecurity=False)
            with open(filepath, "rb") as f:
                for chunk in iter(lambda: f.read(4096), b""):
                    sha1_hash.update(chunk)
            return sha1_hash.hexdigest() == expected

        return False
    except (OSError, ValueError):  # File I/O or hash computation errors
        return False
