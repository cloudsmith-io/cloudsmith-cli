# Copyright 2026 Cloudsmith Ltd

"""CLI - Version gates for commands and options.

A gate keeps a feature hidden until a release, and optionally removes it again
in a later one, so work can merge to master long before it ships. The range is
half-open and uses only the major and minor numbers: ``since="1.33"`` opens at
1.33.0, and ``until="2.0"`` closes at 2.0.0.

The version a gate is checked against is the version of the build. A build
between two tags reports a development version of the *previous* release, such
as 1.32.1.dev3, so a feature gated ``since="1.33"`` stays hidden there. Set
`FEATURE_VERSION_ENVVAR` to try such a feature before it is released.
"""

import functools
import os
import re
from dataclasses import dataclass

import click

from ..core import version as core_version

#: Pretend the build is this version when checking gates. Takes ``MAJOR.MINOR``
#: or a full version.
FEATURE_VERSION_ENVVAR = "CLOUDSMITH_FEATURE_VERSION"

MajorMinor = tuple[int, int]

_MAJOR_MINOR_RE = re.compile(r"^(\d+)\.(\d+)$")


def parse_major_minor(text: str) -> MajorMinor:
    """Parse a gate bound such as ``"1.33"``. Raises ValueError otherwise."""
    match = _MAJOR_MINOR_RE.match(text.strip()) if isinstance(text, str) else None
    if not match:
        raise ValueError(f"{text!r} is not a MAJOR.MINOR version such as '1.33'")
    return int(match[1]), int(match[2])


def _version_to_major_minor(text: str) -> MajorMinor:
    """Reduce ``MAJOR.MINOR`` or a full SemVer / PEP 440 version to its parts."""
    try:
        return parse_major_minor(text)
    except ValueError:
        info = core_version.parse_version(text.strip())
        return info.major, info.minor


@functools.lru_cache(maxsize=1)
def _build_major_minor() -> MajorMinor:
    """Return the major and minor of this build. 0.0 when the build has none."""
    info = core_version.get_version_info()
    return info.major, info.minor


def reset_cache() -> None:
    """Forget the build version. For tests that change what the build reports."""
    _build_major_minor.cache_clear()


def current_gate_version() -> MajorMinor:
    """Return the version that gates are checked against."""
    override = os.environ.get(FEATURE_VERSION_ENVVAR, "").strip()
    if not override:
        return _build_major_minor()
    try:
        return _version_to_major_minor(override)
    except ValueError as exc:
        raise click.ClickException(
            f"Invalid {FEATURE_VERSION_ENVVAR}={override!r}: expected a version "
            f"such as '1.33' or '1.33.0'."
        ) from exc


@dataclass(frozen=True)
class FeatureGate:
    """The releases a command or option exists in: ``since <= version < until``.

    Either bound can be left out. `since` and `until` are ``"MAJOR.MINOR"``.
    """

    since: str | None = None
    until: str | None = None

    def __post_init__(self):
        if self.since is None and self.until is None:
            raise ValueError("A feature gate needs `since`, `until` or both")
        lower = parse_major_minor(self.since) if self.since is not None else None
        upper = parse_major_minor(self.until) if self.until is not None else None
        if lower is not None and upper is not None and lower >= upper:
            raise ValueError(
                f"`since` ({self.since}) must be earlier than `until` ({self.until})"
            )

    def is_open(self, version: MajorMinor | None = None) -> bool:
        """Tell whether the feature exists in `version` (default: this build)."""
        if version is None:
            version = current_gate_version()
        if self.since is not None and version < parse_major_minor(self.since):
            return False
        return self.until is None or version < parse_major_minor(self.until)
