"""Core version utilities - Tests."""

from unittest import TestCase
from unittest.mock import ANY, patch

from .. import utils, version


class TestGetVersion(TestCase):
    def setUp(self):
        patcher = patch.object(utils, "read_file", autospec=True)
        self.addCleanup(patcher.stop)
        self.read_file_mock = patcher.start()

    def test_read_version(self):
        self.read_file_mock.return_value = "1.0.0"
        self.assertEqual("1.0.0", version.get_version())
        self.read_file_mock.assert_called_once_with(ANY, "VERSION")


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
