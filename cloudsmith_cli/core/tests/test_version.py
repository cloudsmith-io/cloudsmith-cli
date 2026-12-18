"""Core version utilities - Tests."""

import contextlib
import sys
import types
from unittest import TestCase
from unittest.mock import patch

import cloudsmith_cli

from .. import version


@contextlib.contextmanager
def _generated_version(value):
    """Pretend `cloudsmith_cli._version` has `value`, or does not exist if None.

    Other tests may already have imported the real module, which leaves it as an
    attribute of the package, so both places have to change.
    """
    fake = None if value is None else types.SimpleNamespace(__version__=value)
    with (
        patch.dict(sys.modules, {"cloudsmith_cli._version": fake}),
        patch.dict(cloudsmith_cli.__dict__),
    ):
        if fake is None:
            cloudsmith_cli.__dict__.pop("_version", None)
        else:
            cloudsmith_cli._version = fake
        yield


class TestGetVersion(TestCase):
    def test_reads_the_generated_version_file(self):
        with _generated_version("1.2.3.dev4+gabc123"):
            self.assertEqual("1.2.3.dev4+gabc123", version.get_version())

    def test_falls_back_to_package_metadata(self):
        with (
            _generated_version(None),
            patch.object(
                version.importlib.metadata, "version", return_value="4.5.6"
            ) as metadata,
        ):
            self.assertEqual("4.5.6", version.get_version())
        metadata.assert_called_once_with("cloudsmith-cli")

    def test_falls_back_to_unknown_version(self):
        with (
            _generated_version(None),
            patch.object(
                version.importlib.metadata,
                "version",
                side_effect=version.importlib.metadata.PackageNotFoundError,
            ),
        ):
            self.assertEqual(version.UNKNOWN_VERSION, version.get_version())

    def test_unknown_version_parses(self):
        info = version.parse_version(version.UNKNOWN_VERSION)
        self.assertEqual((0, 0, 0), (info.major, info.minor, info.patch))


class TestParseVersion(TestCase):
    def test_semver_is_unchanged(self):
        info = version.parse_version("1.32.0")
        self.assertEqual((1, 32, 0), (info.major, info.minor, info.patch))
        self.assertIsNone(info.prerelease)

    def test_semver_prerelease_is_unchanged(self):
        self.assertEqual("dev.4", version.parse_version("1.33.0-dev.4").prerelease)

    def test_pep440_dev_with_local_version(self):
        info = version.parse_version("1.32.1.dev3+gabc123.d20261201")
        self.assertEqual((1, 32, 1), (info.major, info.minor, info.patch))
        self.assertEqual("dev.3", info.prerelease)
        self.assertEqual("gabc123.d20261201", info.build)

    def test_pep440_release_candidate(self):
        self.assertEqual("rc.1", version.parse_version("2.0.0rc1").prerelease)

    def test_pep440_post_release_moves_to_build(self):
        info = version.parse_version("1.32.0.post2")
        self.assertIsNone(info.prerelease)
        self.assertEqual("post.2", info.build)

    def test_dev_build_sorts_before_its_release(self):
        dev = version.parse_version("1.32.1.dev3+gabc123")
        self.assertLess(dev, version.parse_version("1.32.1"))
        self.assertGreater(dev, version.parse_version("1.32.0"))

    def test_invalid_version_raises_value_error(self):
        for bad in ("", "latest", "1.2", "1.2.3.dev", "1.2.3+bad_char"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                version.parse_version(bad)

    def test_dev_precedence_over_rc(self):
        rc = version.parse_version("2.0.0-rc.1")
        rc_dev = version.parse_version("2.0.0-rc.1.dev.3")
        self.assertLess(rc, rc_dev)
