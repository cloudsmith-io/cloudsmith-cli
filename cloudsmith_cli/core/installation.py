# Copyright 2026 Cloudsmith Ltd
"""Detect how the CLI was installed and how to upgrade it."""

import glob
import os
import platform
import re
import sys
from importlib import metadata

from .version import get_version_info

CHANNEL_STANDALONE = "standalone"
CHANNEL_HOMEBREW = "homebrew"
CHANNEL_DOCKER = "docker"
CHANNEL_AQUA = "aqua"
CHANNEL_PIP = "pip"
CHANNEL_PIPX = "pipx"
CHANNEL_UV_TOOL = "uv-tool"
CHANNEL_UV_PIP = "uv-pip"
CHANNEL_CONDA = "conda"
CHANNEL_UNKNOWN = "unknown"

_DISTRIBUTION_NAME = "cloudsmith-cli"

#: The page of the latest release, for a changelog link without a version.
RELEASES_LATEST_URL = "https://github.com/cloudsmith-io/cloudsmith-cli/releases/latest"

#: Base for a version's changelog entry on cloudsmith.com. Each entry's slug is
#: ``cli-v<major>-<minor>-<patch>``, so it answers "what do I gain by
#: upgrading?" for the exact version being offered.
_CHANGELOG_URL_TEMPLATE = "https://cloudsmith.com/changelog/cli-v{version}"

_RELEASE_URL_TEMPLATE = (
    "https://github.com/cloudsmith-io/cloudsmith-cli/releases/tag/v{version}"
)


def release_url(release_version):
    """Return the GitHub release page of a version, which has its builds."""
    return _RELEASE_URL_TEMPLATE.format(version=release_version)


def changelog_url(version=None):
    """Return the changelog URL for ``version``, or the releases listing.

    With a version, points at that version's changelog entry
    (``cli-v<major>-<minor>-<patch>``), which shows exactly what changed.
    Without one, points at the releases listing.
    """
    if not version:
        return RELEASES_LATEST_URL
    slug = str(version).lstrip("v").replace(".", "-")
    return _CHANGELOG_URL_TEMPLATE.format(version=slug)


#: The pip, pipx, uv, conda and Docker commands stay in the running major version:
#: ``{major}`` is that major, and ``{next_major}`` is the first version that the
#: command must not install.
_UPGRADE_INSTRUCTIONS = {
    CHANNEL_PIP: 'pip install --upgrade "cloudsmith-cli<{next_major}"',
    CHANNEL_PIPX: (
        "pipx install --force --pip-args=--upgrade "
        '"cloudsmith-cli{extras}<{next_major}"'
    ),
    CHANNEL_UV_TOOL: 'uv tool upgrade "cloudsmith-cli<{next_major}"',
    CHANNEL_UV_PIP: 'uv pip install --upgrade "cloudsmith-cli<{next_major}"',
    CHANNEL_CONDA: 'conda install -c conda-forge "cloudsmith-cli>={major},<{next_major}"',
    CHANNEL_HOMEBREW: "brew update && brew upgrade cloudsmith-cli",
    CHANNEL_DOCKER: "docker pull cloudsmith/cloudsmith-cli:{major}",
    CHANNEL_AQUA: (
        "update the cloudsmith-io/cloudsmith-cli version in your aqua "
        "configuration, then run `aqua install`"
    ),
    CHANNEL_UNKNOWN: 'pip install --upgrade "cloudsmith-cli<{next_major}"',
}

_EXTRA_MARKER = re.compile(r"""extra\s*==\s*["']([^"']+)["']""")
_REQUIREMENT_NAME = re.compile(r"[A-Za-z0-9._-]+")


def _is_installed(distribution_name):
    try:
        metadata.distribution(distribution_name)
    except metadata.PackageNotFoundError:
        return False
    return True


def _pipx_extras():
    """Return the extras for the pipx spec, because ``--force`` drops the rest."""
    names_by_extra = {}
    for requirement in metadata.requires(_DISTRIBUTION_NAME) or []:
        extra = _EXTRA_MARKER.search(requirement)
        if extra:
            names = names_by_extra.setdefault(extra.group(1), set())
            names.add(_REQUIREMENT_NAME.match(requirement).group(0))
    extras = sorted(
        extra
        for extra, names in names_by_extra.items()
        if all(_is_installed(name) for name in names)
    )
    return f"[{','.join(extras)}]" if extras else ""


def running_in_container():
    """Tell whether the CLI runs in a container (Docker, Podman, nspawn, k8s)."""
    if os.path.exists("/.dockerenv") or os.path.exists("/run/.containerenv"):
        return True
    return bool(
        os.environ.get("container") or os.environ.get("KUBERNETES_SERVICE_HOST")
    )


def _distribution_location():
    """Return the installed distribution's directory, or None."""
    try:
        distribution = metadata.distribution(_DISTRIBUTION_NAME)
    except metadata.PackageNotFoundError:
        return None
    return str(distribution.locate_file(""))


def _distribution_installer():
    """Return the INSTALLER record of the installed distribution, or None."""
    try:
        distribution = metadata.distribution(_DISTRIBUTION_NAME)
    except metadata.PackageNotFoundError:
        return None
    installer = distribution.read_text("INSTALLER")
    return installer.strip() if installer else None


def _is_within(path, directory):
    path = os.path.realpath(path)
    directory = os.path.realpath(directory)
    try:
        return os.path.commonpath([path, directory]) == directory
    except ValueError:
        # Different drives on Windows.
        return False


def _imported_package_dir():
    """Return the directory of the ``cloudsmith_cli`` package that is running."""
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _runs_from(location):
    """Tell whether the running code belongs to the distribution at ``location``.

    The distribution metadata can belong to a different copy than the imported
    code, for example when a source checkout on ``PYTHONPATH`` shadows the
    installed package.
    """
    return _is_within(_imported_package_dir(), location)


def _conda_package_record_exists(location, prefix=None):
    """Tell whether conda (or mamba/pixi) installed the CLI found at ``location``.

    The record only counts when the imported distribution lives inside the
    prefix, so a copy picked up from ``PYTHONPATH`` or the user site directory
    is not mistaken for the conda-managed one.
    """
    prefix = prefix or sys.prefix
    if not _is_within(location, prefix):
        return False
    conda_meta = glob.escape(os.path.join(prefix, "conda-meta"))
    pattern = os.path.join(conda_meta, f"{_DISTRIBUTION_NAME}-[0-9]*.json")
    return bool(glob.glob(pattern))


def _detect_frozen_channel(executable_path):
    normalized = os.path.realpath(executable_path).replace("\\", "/")
    if "aquaproj-aqua" in normalized:
        return CHANNEL_AQUA
    if "/Cellar/" in normalized or "/linuxbrew/" in normalized:
        return CHANNEL_HOMEBREW
    if normalized.startswith("/opt/cloudsmith") and running_in_container():
        return CHANNEL_DOCKER
    return CHANNEL_STANDALONE


def _detect_package_channel():
    location = _distribution_location()
    if location is None:
        return CHANNEL_UNKNOWN
    normalized = location.replace("\\", "/")
    if "/pipx/" in normalized:
        return CHANNEL_PIPX
    if "/uv/tools/" in normalized:
        return CHANNEL_UV_TOOL
    installer = _distribution_installer()
    if installer == "conda":
        return CHANNEL_CONDA if _runs_from(location) else CHANNEL_UNKNOWN
    if installer == "uv":
        return CHANNEL_UV_PIP
    if installer == "pip":
        return CHANNEL_PIP
    # Some conda builds leave no INSTALLER record; conda's own package record
    # still identifies the install.
    if _runs_from(location) and _conda_package_record_exists(location):
        return CHANNEL_CONDA
    return CHANNEL_UNKNOWN


def detect_channel(frozen=None, executable_path=None):
    """Detect the install channel of the running CLI."""
    frozen = getattr(sys, "frozen", False) if frozen is None else frozen
    if frozen:
        return _detect_frozen_channel(executable_path or sys.executable)
    return _detect_package_channel()


def detect_target():
    """Detect the standalone build target for this platform, or None."""
    system = platform.system()
    machine = platform.machine().lower()
    arch = {"amd64": "x86_64", "x86_64": "x86_64"}.get(machine)
    arm = machine in ("arm64", "aarch64")
    if system == "Darwin":
        return "macos-arm64" if arm else ("macos-x86_64" if arch else None)
    if system == "Windows":
        return "windows-x86_64" if arch else None
    if system == "Linux":
        if arm:
            arch = "aarch64"
        if arch is None:
            return None
        libc = "gnu" if platform.libc_ver()[0] == "glibc" else "musl"
        return f"linux-{arch}-{libc}"
    return None


def upgrade_instruction(channel):
    """Return the upgrade command for a channel, or None for self-update."""
    if channel == CHANNEL_STANDALONE:
        return None
    major = get_version_info().major
    extras = _pipx_extras() if channel == CHANNEL_PIPX else ""
    return _UPGRADE_INSTRUCTIONS[channel].format(
        major=major, next_major=major + 1, extras=extras
    )


def upgrade_guidance(channel, new_major_version=None, *, global_checked=False):
    """Return package-manager guidance and the command, if available."""
    if channel == CHANNEL_HOMEBREW and new_major_version:
        return (
            f"Homebrew only offers the newer major release ({new_major_version}).",
            None,
        )
    if channel == CHANNEL_HOMEBREW and not global_checked:
        return (
            (
                "Could not check the latest major version. Homebrew may upgrade "
                "across major versions. Run `cloudsmith update` again later."
            ),
            None,
        )
    command = upgrade_instruction(channel)
    if channel == CHANNEL_DOCKER:
        major = get_version_info().major
        return (
            f"To update, pull the `{major}` tag and run the image with that tag:",
            command,
        )
    return "To update, run:", command


def self_update_supported():
    """Whether the standalone binary can replace itself in place.

    False on Windows: the running ``.exe`` is locked, so an in-place swap is
    not possible (a deferred-swap helper is a future follow-up). Callers fall
    back to manual-download instructions.
    """
    return os.name != "nt"
