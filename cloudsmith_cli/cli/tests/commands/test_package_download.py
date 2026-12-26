import unittest
from unittest.mock import Mock, patch

import click
import pytest
from click.testing import CliRunner

from cloudsmith_cli.cli import feature_gate
from cloudsmith_cli.cli.commands.main import main
from cloudsmith_cli.cli.commands.package.download import download_package as download
from cloudsmith_cli.core.api.exceptions import ApiException
from cloudsmith_cli.core.tests.test_certificate_errors import certificate_error


class TestDownloadCommand(unittest.TestCase):
    @patch("cloudsmith_cli.core.download.list_packages")
    @patch("cloudsmith_cli.cli.commands.package.download.resolve_auth")
    def test_download_with_tag_filter_integration(
        self, mock_resolve_auth, mock_list_packages
    ):
        """Integration test: download command with --tag filter (end-to-end)."""
        mock_session = Mock()
        mock_resolve_auth.return_value = (mock_session, {}, "none")

        # Simulate two packages, only one matches the tag
        mock_packages = [
            {
                "name": "test-package",
                "version": "1.0.0",
                "format": "deb",
                "tags": {"info": ["latest", "beta"]},
                "filename": "test-package_1.0.0.deb",
                "cdn_url": "https://example.com/test-package_1.0.0.deb",
                "size": 1024,
            },
            {
                "name": "test-package",
                "version": "0.9.0",
                "format": "deb",
                "tags": {"info": ["beta"]},
                "filename": "test-package_0.9.0.deb",
                "cdn_url": "https://example.com/test-package_0.9.0.deb",
                "size": 512,
            },
        ]
        mock_page_info = Mock()
        mock_page_info.is_valid = True
        mock_page_info.page = 1
        mock_page_info.page_total = 1
        mock_list_packages.return_value = (mock_packages, mock_page_info)

        runner = CliRunner()
        result = runner.invoke(
            download,
            [
                "--config-file",
                "/dev/null",
                "testorg/testrepo",
                "test-package",
                "--tag",
                "latest",
                "--dry-run",
            ],
        )

        self.assertEqual(result.exit_code, 0)
        self.assertIn("test-package v1.0.0", result.output)
        self.assertNotIn("test-package v0.9.0", result.output)

    @patch("cloudsmith_cli.cli.commands.package.download.resolve_auth")
    @patch("cloudsmith_cli.cli.commands.package.download.resolve_package")
    @patch("cloudsmith_cli.cli.commands.package.download.get_download_url")
    @patch("cloudsmith_cli.cli.commands.package.download.stream_download")
    def test_download_failure_exits_1_and_explains_certificate_errors(
        self, mock_stream, mock_get_url, mock_resolve_pkg, mock_resolve_auth
    ):
        mock_resolve_auth.return_value = (Mock(), {}, "none")
        mock_resolve_pkg.return_value = {
            "name": "test-package",
            "version": "1.0.0",
            "format": "deb",
            "filename": "test-package_1.0.0.deb",
            "size": 1024,
        }
        mock_get_url.return_value = "https://example.com/test-package_1.0.0.deb"
        error = click.ClickException("Failed to download package: SSLError")
        error.__context__ = certificate_error(10, "certificate has expired")
        mock_stream.side_effect = error

        args = ["--config-file", "/dev/null", "testorg/testrepo", "test-package"]
        for output_args in ([], ["-F", "json"]):
            with self.subTest(output_args=output_args):
                result = CliRunner().invoke(download, args + output_args)

                self.assertEqual(result.exit_code, 1)
                self.assertIn(
                    "Hint: The TLS certificate is not valid: certificate has expired.",
                    result.stderr,
                )

    def setUp(self):
        self.runner = CliRunner()
        self.mock_opts = Mock()
        self.mock_opts.debug = False
        self.mock_opts.output = "pretty"
        self.mock_opts.verbose = False

    @patch("cloudsmith_cli.cli.commands.package.download.resolve_auth")
    @patch("cloudsmith_cli.cli.commands.package.download.resolve_package")
    @patch("cloudsmith_cli.cli.commands.package.download.get_download_url")
    @patch("cloudsmith_cli.cli.commands.package.download.stream_download")
    def test_download_basic_success(
        self, mock_stream, mock_get_url, mock_resolve_pkg, mock_resolve_auth
    ):
        """Test basic successful download."""
        # Mock auth resolution
        mock_session = Mock()
        mock_resolve_auth.return_value = (
            mock_session,
            {"X-Api-Key": "test"},
            "api-key",
        )

        # Mock package resolution
        mock_package = {
            "name": "test-package",
            "version": "1.0.0",
            "format": "deb",
            "filename": "test-package_1.0.0.deb",
            "size": 1024,
        }
        mock_resolve_pkg.return_value = mock_package

        # Mock download URL
        mock_get_url.return_value = "https://example.com/test-package_1.0.0.deb"

        result = self.runner.invoke(
            download,
            [
                "--config-file",
                "/dev/null",
                "--api-key",
                "test-key",
                "testorg/testrepo",
                "test-package",
            ],
        )

        self.assertEqual(result.exit_code, 0)
        self.assertIn("downloaded successfully", result.output)

        # Verify calls
        mock_resolve_pkg.assert_called_once()
        mock_get_url.assert_called_once_with(mock_package)
        mock_stream.assert_called_once()

    @patch("cloudsmith_cli.cli.commands.package.download.resolve_auth")
    @patch("cloudsmith_cli.cli.commands.package.download.resolve_package")
    @patch("cloudsmith_cli.cli.commands.package.download.get_download_url")
    def test_download_dry_run(self, mock_get_url, mock_resolve_pkg, mock_resolve_auth):
        """Test dry run mode."""
        # Mock setup
        mock_session = Mock()
        mock_resolve_auth.return_value = (mock_session, {}, "none")

        mock_package = {
            "name": "test-package",
            "version": "1.0.0",
            "format": "deb",
            "size": 2048,
        }
        mock_resolve_pkg.return_value = mock_package
        mock_get_url.return_value = "https://example.com/test.deb"

        result = self.runner.invoke(
            download,
            [
                "--config-file",
                "/dev/null",
                "--dry-run",
                "testorg/testrepo",
                "test-package",
            ],
        )

        self.assertEqual(result.exit_code, 0)
        self.assertIn("Dry run - would download", result.output)
        self.assertIn("test-package v1.0.0", result.output)

    @patch("cloudsmith_cli.cli.commands.package.download.resolve_auth")
    @patch("cloudsmith_cli.cli.commands.package.download.resolve_package")
    def test_download_package_not_found(self, mock_resolve_pkg, mock_resolve_auth):
        """Test package not found scenario."""
        mock_session = Mock()
        mock_resolve_auth.return_value = (mock_session, {}, "none")

        # Mock package not found
        exc = click.ClickException("No packages found")
        exc.exit_code = 2
        mock_resolve_pkg.side_effect = exc

        result = self.runner.invoke(
            download,
            ["--config-file", "/dev/null", "testorg/testrepo", "nonexistent-package"],
        )

        self.assertEqual(result.exit_code, 2)

    @patch("cloudsmith_cli.cli.commands.package.download.resolve_auth")
    @patch("cloudsmith_cli.cli.commands.package.download.resolve_package")
    def test_download_multiple_packages_no_yes(
        self, mock_resolve_pkg, mock_resolve_auth
    ):
        """Test multiple packages found without --yes flag."""
        mock_session = Mock()
        mock_resolve_auth.return_value = (mock_session, {}, "none")

        # Mock multiple packages found
        exc = click.ClickException("Multiple packages found")
        exc.exit_code = 3
        mock_resolve_pkg.side_effect = exc

        result = self.runner.invoke(
            download,
            ["--config-file", "/dev/null", "testorg/testrepo", "ambiguous-package"],
        )

        self.assertEqual(result.exit_code, 3)

    @patch("cloudsmith_cli.cli.commands.package.download.resolve_auth")
    @patch("cloudsmith_cli.cli.commands.package.download.resolve_package")
    @patch("cloudsmith_cli.cli.commands.package.download.get_download_url")
    @patch("cloudsmith_cli.cli.commands.package.download.stream_download")
    def test_download_with_filters(
        self, mock_stream, mock_get_url, mock_resolve_pkg, mock_resolve_auth
    ):
        """Test download with version and format filters."""
        mock_session = Mock()
        mock_resolve_auth.return_value = (mock_session, {}, "none")

        mock_package = {
            "name": "test-package",
            "version": "2.0.0",
            "format": "rpm",
            "filename": "test-package-2.0.0.rpm",
        }
        mock_resolve_pkg.return_value = mock_package
        mock_get_url.return_value = "https://example.com/test.rpm"

        result = self.runner.invoke(
            download,
            [
                "--config-file",
                "/dev/null",
                "--version",
                "2.0.0",
                "--format",
                "rpm",
                "--arch",
                "x86_64",
                "testorg/testrepo",
                "test-package",
            ],
        )

        self.assertEqual(result.exit_code, 0)

        # Verify filters were passed to resolve_package
        call_args = mock_resolve_pkg.call_args
        self.assertEqual(call_args[1]["version"], "2.0.0")
        self.assertEqual(call_args[1]["format_filter"], "rpm")
        self.assertEqual(call_args[1]["arch_filter"], "x86_64")

    @patch("cloudsmith_cli.cli.commands.package.download.resolve_auth")
    @patch("cloudsmith_cli.cli.commands.package.download.resolve_package")
    @patch("cloudsmith_cli.cli.commands.package.download.get_download_url")
    @patch("cloudsmith_cli.cli.commands.package.download.stream_download")
    def test_download_custom_output_file(
        self, mock_stream, mock_get_url, mock_resolve_pkg, mock_resolve_auth
    ):
        """Test download with custom output filename."""
        mock_session = Mock()
        mock_resolve_auth.return_value = (mock_session, {}, "none")

        mock_package = {"name": "test-package", "version": "1.0.0"}
        mock_resolve_pkg.return_value = mock_package
        mock_get_url.return_value = "https://example.com/test.deb"

        result = self.runner.invoke(
            download,
            [
                "--config-file",
                "/dev/null",
                "--outfile",
                "/tmp/my-custom-name.deb",
                "testorg/testrepo",
                "test-package",
            ],
        )

        self.assertEqual(result.exit_code, 0)

        # Verify custom filename was used
        stream_call_args = mock_stream.call_args
        self.assertIn("/tmp/my-custom-name.deb", str(stream_call_args))

    @patch("cloudsmith_cli.cli.commands.package.download.resolve_auth")
    @patch("cloudsmith_cli.cli.commands.package.download.resolve_package")
    @patch("cloudsmith_cli.cli.commands.package.download.get_download_url")
    @patch("cloudsmith_cli.cli.commands.package.download.stream_download")
    def test_download_overwrite_flag(
        self, mock_stream, mock_get_url, mock_resolve_pkg, mock_resolve_auth
    ):
        """Test download with overwrite flag."""
        mock_session = Mock()
        mock_resolve_auth.return_value = (mock_session, {}, "none")

        mock_package = {"name": "test-package", "version": "1.0.0"}
        mock_resolve_pkg.return_value = mock_package
        mock_get_url.return_value = "https://example.com/test.deb"

        result = self.runner.invoke(
            download,
            [
                "--config-file",
                "/dev/null",
                "--overwrite",
                "testorg/testrepo",
                "test-package",
            ],
        )

        self.assertEqual(result.exit_code, 0)

        # Verify overwrite was passed to stream_download
        stream_call_args = mock_stream.call_args
        self.assertTrue(stream_call_args[1]["overwrite"])

    @patch("cloudsmith_cli.cli.commands.package.download.resolve_auth")
    @patch("cloudsmith_cli.cli.commands.package.download.resolve_package")
    @patch("cloudsmith_cli.cli.commands.package.download.get_download_url")
    @patch("cloudsmith_cli.cli.commands.package.download.get_package_detail")
    @patch("cloudsmith_cli.cli.commands.package.download.stream_download")
    def test_download_fallback_to_package_detail(
        self,
        mock_stream,
        mock_get_detail,
        mock_get_url,
        mock_resolve_pkg,
        mock_resolve_auth,
    ):
        """Test fallback to package detail when download URL not in list result."""
        mock_session = Mock()
        mock_resolve_auth.return_value = (mock_session, {}, "none")

        mock_package = {"name": "test-package", "version": "1.0.0", "slug": "test-slug"}
        mock_resolve_pkg.return_value = mock_package

        # First call returns None, second call returns URL
        mock_get_url.side_effect = [
            click.ClickException("No download URL"),
            "https://example.com/test.deb",
        ]

        mock_detail_package = {
            "name": "test-package",
            "version": "1.0.0",
            "cdn_url": "https://example.com/test.deb",
        }
        mock_get_detail.return_value = mock_detail_package

        result = self.runner.invoke(
            download, ["--config-file", "/dev/null", "testorg/testrepo", "test-package"]
        )

        # Should fail because we're raising an exception
        self.assertEqual(result.exit_code, 1)
        # But verify the right calls were still attempted
        self.assertTrue(mock_get_url.called)

    def test_download_invalid_repo_format(self):
        """Test error handling for invalid repository format."""
        result = self.runner.invoke(
            download,
            ["--config-file", "/dev/null", "invalid-repo-format", "test-package"],
        )

        self.assertEqual(result.exit_code, 2)  # Click validation error

    @patch("cloudsmith_cli.cli.commands.package.download.resolve_auth")
    def test_download_api_exception_handling(self, mock_resolve_auth):
        """Test API exception handling."""
        # Mock API exception during auth resolution
        mock_resolve_auth.side_effect = ApiException(status=401)

        result = self.runner.invoke(
            download, ["--config-file", "/dev/null", "testorg/testrepo", "test-package"]
        )

        self.assertEqual(result.exit_code, 1)

    def test_get_extension_for_format(self):
        """Test file extension mapping for different formats."""
        from cloudsmith_cli.cli.commands.package.download import (
            _get_extension_for_format,
        )

        self.assertEqual(_get_extension_for_format("deb"), "deb")
        self.assertEqual(_get_extension_for_format("rpm"), "rpm")
        self.assertEqual(_get_extension_for_format("python"), "whl")
        self.assertEqual(_get_extension_for_format("npm"), "tgz")
        self.assertEqual(_get_extension_for_format("unknown"), "bin")

    def test_format_package_size(self):
        """Test package size formatting."""
        from cloudsmith_cli.cli.commands.package.download import _format_package_size

        self.assertEqual(_format_package_size({"size": 0}), "Unknown")
        self.assertEqual(_format_package_size({"size": 1024}), "1.0 KB")
        self.assertEqual(_format_package_size({"size": 1048576}), "1.0 MB")
        self.assertEqual(_format_package_size({}), "Unknown")

    @patch("cloudsmith_cli.core.download.list_packages")
    @patch("cloudsmith_cli.cli.commands.package.download.resolve_auth")
    def test_download_with_filename_filter(self, mock_resolve_auth, mock_list_packages):
        """Integration test: --filename filter disambiguates packages."""
        mock_session = Mock()
        mock_resolve_auth.return_value = (mock_session, {}, "none")

        mock_packages = [
            {
                "name": "TestSymbolPkg",
                "version": "1.0.24406",
                "format": "nuget",
                "filename": "TestSymbolPkg.1.0.24406.nupkg",
                "cdn_url": "https://example.com/TestSymbolPkg.nupkg",
                "size": 13000,
            },
            {
                "name": "TestSymbolPkg",
                "version": "1.0.24406",
                "format": "nuget",
                "filename": "TestSymbolPkg.1.0.24406.snupkg",
                "cdn_url": "https://example.com/TestSymbolPkg.snupkg",
                "size": 3200,
            },
        ]
        mock_page_info = Mock()
        mock_page_info.is_valid = True
        mock_page_info.page = 1
        mock_page_info.page_total = 1
        mock_list_packages.return_value = (mock_packages, mock_page_info)

        runner = CliRunner()
        result = runner.invoke(
            download,
            [
                "--config-file",
                "/dev/null",
                "aflac-sandbox/test-repo",
                "TestSymbolPkg",
                "--filename",
                "*.snupkg",
                "--dry-run",
            ],
        )

        self.assertEqual(result.exit_code, 0)
        self.assertIn("TestSymbolPkg.1.0.24406.snupkg", result.output)
        self.assertNotIn("TestSymbolPkg.1.0.24406.nupkg", result.output)

    @patch("cloudsmith_cli.core.download.list_packages")
    @patch("cloudsmith_cli.cli.commands.package.download.resolve_auth")
    def test_download_all_matching_packages(
        self, mock_resolve_auth, mock_list_packages
    ):
        """Integration test: --download-all downloads all matching packages."""
        mock_session = Mock()
        mock_resolve_auth.return_value = (mock_session, {}, "none")

        mock_packages = [
            {
                "name": "TestSymbolPkg",
                "version": "1.0.24406",
                "format": "nuget",
                "filename": "TestSymbolPkg.1.0.24406.nupkg",
                "cdn_url": "https://example.com/TestSymbolPkg.nupkg",
                "size": 13000,
                "slug": "test-slug-1",
            },
            {
                "name": "TestSymbolPkg",
                "version": "1.0.24406",
                "format": "nuget",
                "filename": "TestSymbolPkg.1.0.24406.snupkg",
                "cdn_url": "https://example.com/TestSymbolPkg.snupkg",
                "size": 3200,
                "slug": "test-slug-2",
            },
        ]
        mock_page_info = Mock()
        mock_page_info.is_valid = True
        mock_page_info.page = 1
        mock_page_info.page_total = 1
        mock_list_packages.return_value = (mock_packages, mock_page_info)

        runner = CliRunner()
        result = runner.invoke(
            download,
            [
                "--config-file",
                "/dev/null",
                "aflac-sandbox/test-repo",
                "TestSymbolPkg",
                "--download-all",
                "--dry-run",
            ],
        )

        self.assertEqual(result.exit_code, 0)
        self.assertIn("2 package(s)", result.output)
        self.assertIn("TestSymbolPkg.1.0.24406.nupkg", result.output)
        self.assertIn("TestSymbolPkg.1.0.24406.snupkg", result.output)

    @patch("cloudsmith_cli.core.download.list_packages")
    @patch("cloudsmith_cli.cli.commands.package.download.resolve_auth")
    def test_download_all_with_filename_filter(
        self, mock_resolve_auth, mock_list_packages
    ):
        """Integration test: --download-all + --filename filter combined."""
        mock_session = Mock()
        mock_resolve_auth.return_value = (mock_session, {}, "none")

        mock_packages = [
            {
                "name": "TestPkg",
                "version": "1.0.0",
                "format": "nuget",
                "filename": "TestPkg.1.0.0.nupkg",
                "cdn_url": "https://example.com/TestPkg.nupkg",
                "size": 13000,
                "slug": "slug-1",
            },
            {
                "name": "TestPkg",
                "version": "1.0.0",
                "format": "nuget",
                "filename": "TestPkg.1.0.0.snupkg",
                "cdn_url": "https://example.com/TestPkg.snupkg",
                "size": 3200,
                "slug": "slug-2",
            },
            {
                "name": "TestPkg",
                "version": "2.0.0",
                "format": "nuget",
                "filename": "TestPkg.2.0.0.nupkg",
                "cdn_url": "https://example.com/TestPkg2.nupkg",
                "size": 15000,
                "slug": "slug-3",
            },
        ]
        mock_page_info = Mock()
        mock_page_info.is_valid = True
        mock_page_info.page = 1
        mock_page_info.page_total = 1
        mock_list_packages.return_value = (mock_packages, mock_page_info)

        runner = CliRunner()
        result = runner.invoke(
            download,
            [
                "--config-file",
                "/dev/null",
                "org/repo",
                "TestPkg",
                "--download-all",
                "--filename",
                "*.nupkg",
                "--dry-run",
            ],
        )

        self.assertEqual(result.exit_code, 0)
        self.assertIn("2 package(s)", result.output)
        self.assertIn("TestPkg.1.0.0.nupkg", result.output)
        self.assertIn("TestPkg.2.0.0.nupkg", result.output)
        self.assertNotIn("snupkg", result.output)


if __name__ == "__main__":
    unittest.main()


# `cloudsmith package download` through the CLI, and the deprecated `download`.

CLI_ARGS = ["--config-file", "/dev/null", "--api-key", "test-key"]
DOWNLOAD_ARGS = ["testorg/testrepo", "test-package", "--outfile", "pkg.deb"]


@pytest.fixture()
def download_api():
    module = "cloudsmith_cli.cli.commands.package.download"
    package = {
        "name": "test-package",
        "version": "1.0.0",
        "format": "deb",
        "filename": "test-package_1.0.0.deb",
        "size": 1024,
    }
    with (
        patch(
            f"{module}.resolve_auth", return_value=(Mock(), {"X-Api-Key": "k"}, "key")
        ),
        patch(f"{module}.resolve_package", return_value=package),
        patch(f"{module}.get_download_url", return_value="https://example.com/p.deb"),
        patch(f"{module}.stream_download") as stream,
    ):
        yield stream


@pytest.fixture()
def download_args(tmp_path):
    return ["testorg/testrepo", "test-package", "--outfile", str(tmp_path / "pkg.deb")]


@pytest.mark.parametrize("noun", ["package", "pkg"])
def test_package_download(download_api, download_args, noun):
    result = CliRunner().invoke(
        main, [noun, "download", *download_args, *CLI_ARGS], catch_exceptions=False
    )

    assert result.exit_code == 0, result.output
    assert "downloaded successfully" in result.output
    assert "deprecated" not in result.stderr
    download_api.assert_called_once()


@pytest.mark.parametrize("command", ["download", "down"], ids=["name", "prefix"])
def test_download_runs_package_download_and_warns(download_api, download_args, command):
    result = CliRunner().invoke(
        main, [command, *download_args, *CLI_ARGS], catch_exceptions=False
    )

    assert result.exit_code == 0, result.output
    assert result.stderr.splitlines()[0] == (
        "Warning: `cloudsmith download` is deprecated and will be removed in "
        "version 2.0.0. Use `cloudsmith package download` instead."
    )
    download_api.assert_called_once()


@pytest.fixture()
def two_matches():
    package = {"name": "p", "format": "deb", "filename": "p.deb", "slug": "p"}
    with (
        patch(
            "cloudsmith_cli.core.download._search_packages",
            return_value=[{**package, "version": v} for v in ("1.0.0", "2.0.0")],
        ),
        patch(
            "cloudsmith_cli.cli.commands.package.download.resolve_auth",
            return_value=(Mock(), {}, "none"),
        ),
        patch(
            "cloudsmith_cli.cli.commands.package.download.get_download_url",
            return_value="https://example.com/p.deb",
        ),
    ):
        yield


def test_package_download_has_no_yes_to_pick_a_match(two_matches):  # pylint: disable=unused-argument
    args = ["package", "download", "o/r", "p", *CLI_ARGS]
    several = CliRunner().invoke(main, args)
    with_yes = CliRunner().invoke(main, [*args, "--yes"])

    assert several.exit_code == 3
    assert "--download-all" in several.output
    assert "--yes" not in several.output
    assert with_yes.exit_code == 2
    assert "No such option" in with_yes.output


def test_old_download_still_takes_yes(two_matches):  # pylint: disable=unused-argument
    args = ["download", "o/r", "p", "--dry-run", *CLI_ARGS]
    several = CliRunner().invoke(main, args)
    with_yes = CliRunner().invoke(main, [*args, "--yes"])

    assert several.exit_code == 3
    assert "Use --yes to auto-select" in several.output
    assert with_yes.exit_code == 0, with_yes.output
    assert "Auto-selected: p v2.0.0" in with_yes.output


def test_download_does_not_warn_with_json_output(download_api, download_args):  # pylint: disable=unused-argument
    result = CliRunner().invoke(
        main, ["download", *download_args, "-F", "json", *CLI_ARGS]
    )

    assert result.exit_code == 0, result.output
    assert "deprecated" not in result.stderr


def test_download_is_hidden_from_root_help():
    result = CliRunner().invoke(main, ["--help"])
    names = {
        line.split()[0].split("|")[0]
        for line in result.stdout.split("Commands:")[1].splitlines()
        if line.startswith("  ") and not line.startswith("   ")
    }

    assert "download" not in names


def test_download_is_gone_from_the_removal_release():
    result = CliRunner().invoke(
        main,
        ["download", *DOWNLOAD_ARGS],
        env={feature_gate.FEATURE_VERSION_ENVVAR: "2.0"},
    )

    assert result.exit_code == 2
    assert "No such command 'download'" in result.output
