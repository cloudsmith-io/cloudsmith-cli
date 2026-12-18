"""Core version utilities."""

import importlib.metadata
import re

#: The version of a checkout with no build, install or git tag to read.
UNKNOWN_VERSION = "0.0.0"


def get_version():
    """Get the raw/unparsed version of the application as a string.

    The version comes from the git tag, through setuptools-scm, which writes
    `cloudsmith_cli/_version.py` when the package is built or installed.
    """
    try:
        from .. import _version  # pylint: disable=import-outside-toplevel
    except ImportError:
        # A source checkout that was never built or installed.
        try:
            return importlib.metadata.version("cloudsmith-cli")
        except importlib.metadata.PackageNotFoundError:
            return UNKNOWN_VERSION
    return _version.__version__


def get_version_info():
    """Get the application version as a VersionInfo object."""
    return parse_version(get_version())


#: A PEP 440 release, optionally with pre, post and dev segments and a local
#: version, as setuptools-scm writes it (for example ``1.32.1.dev3+gabc123``).
_PEP440_RE = re.compile(
    r"""
    ^(?P<release>\d+\.\d+\.\d+)
    (?:\.?(?P<pre_kind>a|b|rc)(?P<pre_num>\d+))?
    (?:\.post(?P<post>\d+))?
    (?:\.dev(?P<dev>\d+))?
    (?:\+(?P<local>[0-9A-Za-z.]+))?$
    """,
    re.VERBOSE,
)

_PRE_KINDS = {"a": "alpha", "b": "beta", "rc": "rc"}


def _pep440_to_semver(version):
    """Convert a PEP 440 version string to its semver equivalent.

    Raises ValueError when `version` is not a PEP 440 version this CLI can
    produce. A ``.postN`` segment has no semver counterpart, so it moves to the
    build metadata and does not affect ordering.
    """
    match = _PEP440_RE.match(version)
    if not match:
        raise ValueError(f"{version} is not valid SemVer or PEP 440 string")

    prerelease = []
    if match["pre_kind"]:
        prerelease += [_PRE_KINDS[match["pre_kind"]], match["pre_num"]]
    if match["dev"]:
        prerelease += ["dev", match["dev"]]

    build = []
    if match["post"]:
        build += ["post", match["post"]]
    if match["local"]:
        build += match["local"].split(".")

    result = match["release"]
    if prerelease:
        result += "-" + ".".join(prerelease)
    if build:
        result += "+" + ".".join(build)
    return result


def parse_version(version):
    """Get a version string as a VersionInfo object.

    Accepts SemVer, and PEP 440 for development builds, so a build between two
    tags still compares correctly.
    """
    import semver

    try:
        return semver.parse_version_info(version)
    except ValueError:
        return semver.parse_version_info(_pep440_to_semver(version))
