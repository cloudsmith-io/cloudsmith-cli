"""Tests for core download functionality."""

# pylint: disable=protected-access  # Testing private functions is acceptable in tests

import os
import tempfile
import unittest
from datetime import datetime
from unittest.mock import Mock, patch

import click
import pytest
import requests
from click.testing import CliRunner

from cloudsmith_cli.core import download
from cloudsmith_cli.core.credentials.models import CredentialResult


class TestResolveAuth(unittest.TestCase):
    """Test auth resolution logic."""

    def setUp(self):
        self.mock_opts = Mock()
        self.mock_opts.debug = False
        self.mock_opts.rate_limit = True
        self.mock_opts.error_retry_cb = None
        self.mock_opts.credential = None

    @patch("cloudsmith_cli.core.download.create_requests_session")
    def test_resolve_auth_api_key_credential(self, mock_create_session):
        """Test auth resolution with an API key from the credential chain."""
        mock_session = Mock()
        mock_create_session.return_value = mock_session
        self.mock_opts.credential = CredentialResult(
            api_key="test-api-key", source_name="env_var"
        )

        session, headers, auth_source = download.resolve_auth(self.mock_opts)

        self.assertEqual(session, mock_session)
        self.assertEqual(headers, {"X-Api-Key": "test-api-key"})
        self.assertEqual(auth_source, "api-key")

    @patch("cloudsmith_cli.core.download.create_requests_session")
    def test_resolve_auth_sso_credential(self, mock_create_session):
        """Test that a SAML session resolved by the chain uses a bearer header."""
        mock_create_session.return_value = Mock()
        self.mock_opts.credential = CredentialResult(
            api_key="sso-token", source_name="keyring", auth_type="bearer"
        )

        _session, headers, auth_source = download.resolve_auth(self.mock_opts)

        self.assertEqual(headers, {"Authorization": "Bearer sso-token"})
        self.assertEqual(auth_source, "sso")

    @patch("cloudsmith_cli.core.download.create_requests_session")
    def test_resolve_auth_api_key_override(self, mock_create_session):
        """Test auth resolution with API key override."""
        mock_session = Mock()
        mock_create_session.return_value = mock_session
        self.mock_opts.credential = CredentialResult(
            api_key="chain-key", source_name="keyring", auth_type="bearer"
        )

        _session, headers, auth_source = download.resolve_auth(
            self.mock_opts, api_key_opt="override-key"
        )

        self.assertEqual(headers, {"X-Api-Key": "override-key"})
        self.assertEqual(auth_source, "api-key")

    @patch("cloudsmith_cli.core.download.create_requests_session")
    def test_resolve_auth_no_credentials(self, mock_create_session):
        """Test auth resolution when the chain resolved nothing."""
        mock_create_session.return_value = Mock()

        _session, headers, auth_source = download.resolve_auth(self.mock_opts)

        self.assertEqual(headers, {})
        self.assertEqual(auth_source, "none")


class TestResolvePackage(unittest.TestCase):
    """Test package resolution logic."""

    @patch("cloudsmith_cli.core.download.list_packages")
    def test_resolve_package_single_match(self, mock_list_packages):
        """Test package resolution with single match."""
        mock_package = {"name": "test-package", "version": "1.0.0", "slug": "test-slug"}
        mock_page_info = Mock()
        mock_page_info.is_valid = True
        mock_page_info.page = 1
        mock_page_info.page_total = 1
        mock_list_packages.return_value = ([mock_package], mock_page_info)

        result = download.resolve_package("owner", "repo", "test-package")

        self.assertEqual(result, mock_package)
        mock_list_packages.assert_called_once_with(
            owner="owner",
            repo="repo",
            query="name:test-package AND status:completed",
            page=1,
            page_size=100,
        )

    @patch("cloudsmith_cli.core.download.list_packages")
    def test_resolve_package_no_matches(self, mock_list_packages):
        """Test package resolution with no matches."""
        mock_page_info = Mock()
        mock_page_info.is_valid = True
        mock_page_info.page = 1
        mock_page_info.page_total = 1
        mock_list_packages.return_value = ([], mock_page_info)

        with self.assertRaises(click.ClickException) as cm:
            download.resolve_package("owner", "repo", "nonexistent")

        self.assertEqual(cm.exception.exit_code, 2)

    @patch("cloudsmith_cli.core.download.list_packages")
    @patch("cloudsmith_cli.core.download._select_best_package")
    @patch("click.echo")
    def test_resolve_package_multiple_matches_yes(
        self, mock_echo, mock_select_best, mock_list_packages
    ):
        """Test package resolution with multiple matches and --yes."""
        mock_packages = [
            {"name": "test-package", "version": "1.0.0"},
            {"name": "test-package", "version": "2.0.0"},
        ]
        mock_page_info = Mock()
        mock_page_info.is_valid = True
        mock_page_info.page = 1
        mock_page_info.page_total = 1
        mock_list_packages.return_value = (mock_packages, mock_page_info)
        mock_select_best.return_value = mock_packages[1]

        result = download.resolve_package("owner", "repo", "test-package", yes=True)

        self.assertEqual(result, mock_packages[1])
        mock_select_best.assert_called_once_with(mock_packages)

    @patch("cloudsmith_cli.core.download.list_packages")
    @patch("cloudsmith_cli.core.download.Console")
    @patch("click.echo")
    def test_resolve_package_multiple_matches_no_yes(
        self, mock_echo, mock_console_cls, mock_list_packages
    ):
        """Test package resolution with multiple matches without --yes."""
        mock_packages = [
            {"name": "test-package", "version": "1.0.0"},
            {"name": "test-package", "version": "2.0.0"},
        ]
        mock_page_info = Mock()
        mock_page_info.is_valid = True
        mock_page_info.page = 1
        mock_page_info.page_total = 1
        mock_list_packages.return_value = (mock_packages, mock_page_info)

        with self.assertRaises(click.ClickException) as cm:
            download.resolve_package("owner", "repo", "test-package", yes=False)

        self.assertEqual(cm.exception.exit_code, 3)
        mock_console_cls().print.assert_called_once()

    @patch("cloudsmith_cli.core.download.list_packages")
    def test_resolve_package_with_filters(self, mock_list_packages):
        """Test package resolution with version and format filters."""
        mock_package = {"name": "test-package", "version": "1.0.0"}
        mock_page_info = Mock()
        mock_page_info.is_valid = True
        mock_page_info.page = 1
        mock_page_info.page_total = 1
        mock_list_packages.return_value = ([mock_package], mock_page_info)

        download.resolve_package(
            "owner", "repo", "test-package", version="1.0.0", format_filter="deb"
        )

        mock_list_packages.assert_called_once_with(
            owner="owner",
            repo="repo",
            query="name:test-package AND version:1.0.0 AND format:deb AND status:completed",
            page=1,
            page_size=100,
        )

    @patch("cloudsmith_cli.core.download.list_packages")
    def test_resolve_package_with_tag_filter(self, mock_list_packages):
        """Test package resolution with tag filter."""
        mock_packages = [
            {
                "name": "test-package",
                "version": "1.0.0",
                "format": "deb",
                "tags": {"info": ["latest"], "version": ["stable"]},
            },
            {
                "name": "test-package",
                "version": "0.9.0",
                "format": "rpm",
                "tags": {"info": ["beta"], "version": ["unstable"]},
            },
        ]
        mock_page_info = Mock()
        mock_page_info.is_valid = True
        mock_page_info.page = 1
        mock_page_info.page_total = 1
        mock_list_packages.return_value = (mock_packages, mock_page_info)

        # Test actual tag filtering - should return v1.0.0 (has "latest" tag)
        result = download.resolve_package(
            "owner", "repo", "test-package", tag_filter="latest"
        )
        self.assertEqual(result["version"], "1.0.0")

        # Test tag from version category - should return v0.9.0 (has "unstable")
        result = download.resolve_package(
            "owner", "repo", "test-package", tag_filter="unstable"
        )
        self.assertEqual(result["version"], "0.9.0")

        # Tag filter should NOT match metadata fields like format
        with self.assertRaises(click.ClickException):
            download.resolve_package("owner", "repo", "test-package", tag_filter="deb")

        # Tag filter should NOT match metadata fields like architecture
        with self.assertRaises(click.ClickException):
            download.resolve_package(
                "owner", "repo", "test-package", tag_filter="amd64"
            )

    def test_matches_tag_filter_edge_cases(self):
        """Test _matches_tag_filter function with edge cases."""

        # Test package without tags field
        pkg_no_tags = {"name": "test", "format": "deb"}
        self.assertFalse(download._matches_tag_filter(pkg_no_tags, "latest"))

        # Test package with empty tags
        pkg_empty_tags = {"tags": {}, "format": "rpm"}
        self.assertFalse(download._matches_tag_filter(pkg_empty_tags, "latest"))

        # Test matching actual tags
        pkg_with_tags = {"tags": {"info": ["test", "upstream"]}}
        self.assertTrue(download._matches_tag_filter(pkg_with_tags, "test"))
        self.assertTrue(download._matches_tag_filter(pkg_with_tags, "upstream"))
        self.assertFalse(download._matches_tag_filter(pkg_with_tags, "nonexistent"))

        # Test case-sensitive matching for actual tags
        pkg_case_tags = {"tags": {"info": ["Latest", "Beta"]}}
        self.assertTrue(download._matches_tag_filter(pkg_case_tags, "Latest"))
        self.assertFalse(
            download._matches_tag_filter(pkg_case_tags, "latest")
        )  # case mismatch

        # Test multiple tag categories
        pkg_multi_cats = {"tags": {"info": ["upstream"], "version": ["latest"]}}
        self.assertTrue(download._matches_tag_filter(pkg_multi_cats, "upstream"))
        self.assertTrue(download._matches_tag_filter(pkg_multi_cats, "latest"))

        # Tag filter should NOT match metadata fields
        pkg_metadata = {
            "format": "deb",
            "architectures": [{"name": "arm64"}],
            "distro": {"name": "Ubuntu"},
            "distro_version": {"name": "noble"},
            "identifiers": {"deb_component": "main"},
            "tags": {},
        }
        self.assertFalse(download._matches_tag_filter(pkg_metadata, "deb"))
        self.assertFalse(download._matches_tag_filter(pkg_metadata, "arm64"))
        self.assertFalse(download._matches_tag_filter(pkg_metadata, "Ubuntu"))
        self.assertFalse(download._matches_tag_filter(pkg_metadata, "noble"))
        self.assertFalse(download._matches_tag_filter(pkg_metadata, "main"))
        self.assertFalse(download._matches_tag_filter(pkg_metadata, "Ubuntu/noble"))

    @patch("cloudsmith_cli.core.download.list_packages")
    def test_resolve_package_exact_name_match(self, mock_list_packages):
        """Test that only exact name matches are returned (not partial)."""
        # API returns both partial and exact matches
        mock_packages = [
            {
                "name": "Microsoft.Extensions.DependencyInjection.Abstractions",
                "version": "9.0.7",
            },
            {"name": "Microsoft.Extensions.DependencyInjection", "version": "9.0.7"},
        ]
        mock_page_info = Mock()
        mock_page_info.is_valid = True
        mock_page_info.page = 1
        mock_page_info.page_total = 1
        mock_list_packages.return_value = (mock_packages, mock_page_info)

        # Should only return exact match
        result = download.resolve_package(
            "owner", "repo", "Microsoft.Extensions.DependencyInjection"
        )

        self.assertEqual(result["name"], "Microsoft.Extensions.DependencyInjection")
        self.assertNotEqual(
            result["name"], "Microsoft.Extensions.DependencyInjection.Abstractions"
        )


class TestGetDownloadUrl(unittest.TestCase):
    """Test download URL extraction."""

    def test_get_download_url_cdn_url(self):
        """Test extracting cdn_url."""
        package = {"cdn_url": "https://example.com/file.deb"}
        result = download.get_download_url(package)
        self.assertEqual(result, "https://example.com/file.deb")

    def test_get_download_url_fallback_fields(self):
        """Test fallback to other URL fields."""
        package = {"download_url": "https://example.com/file.deb"}
        result = download.get_download_url(package)
        self.assertEqual(result, "https://example.com/file.deb")

    def test_get_download_url_no_url(self):
        """Test error when no download URL is available."""
        package = {"name": "test-package"}
        with self.assertRaises(click.ClickException):
            download.get_download_url(package)


class TestStreamDownload(unittest.TestCase):
    """Test file streaming and download."""

    def setUp(self):
        self.session = Mock()

    @patch("os.path.exists")
    def test_stream_download_file_exists_no_overwrite(self, mock_exists):
        """Test error when file exists and overwrite is False."""
        mock_exists.return_value = True

        with self.assertRaises(click.ClickException):
            download.stream_download(
                "https://example.com/file.deb",
                "/path/to/file.deb",
                self.session,
                overwrite=False,
            )

    @patch("os.makedirs")
    @patch("click.open_file")
    @patch("click.progressbar")
    def test_stream_download_success(
        self, mock_progressbar, mock_open_file, mock_makedirs
    ):
        """Test successful download."""
        # Mock response
        mock_response = Mock()
        mock_response.headers = {"content-length": "1024"}
        mock_response.iter_content.return_value = [b"data1", b"data2"]
        self.session.get.return_value = mock_response
        mock_response.raise_for_status.return_value = None

        # Mock file operations
        mock_file = Mock()
        mock_open_file.return_value.__enter__.return_value = mock_file

        # Mock progress bar
        mock_progress = Mock()
        mock_progressbar.return_value.__enter__.return_value = mock_progress

        download.stream_download(
            "https://example.com/file.deb",
            "/path/to/file.deb",
            self.session,
            overwrite=True,
        )

        # Verify file was written
        mock_file.write.assert_any_call(b"data1")
        mock_file.write.assert_any_call(b"data2")
        self.assertEqual(
            self.session.get.call_args.kwargs["timeout"],
            download.DOWNLOAD_TIMEOUT_SECONDS,
        )

    @patch("os.makedirs")
    @patch("click.open_file")
    def test_stream_download_stalls_mid_stream(self, mock_open_file, mock_makedirs):
        """Test a read timeout between chunks gives a ClickException."""

        def stalled_body(chunk_size):
            yield b"data1"
            raise requests.exceptions.ConnectionError("Read timed out.")

        mock_response = Mock()
        mock_response.headers = {}
        mock_response.iter_content.side_effect = stalled_body
        self.session.get.return_value = mock_response

        with self.assertRaisesRegex(click.ClickException, "Read timed out"):
            download.stream_download(
                "https://example.com/file.deb",
                "/path/to/file.deb",
                self.session,
                overwrite=True,
                quiet=True,
            )

    def test_stream_download_http_error_closes_response(self):
        """Test an HTTP error closes the response and gives a ClickException."""
        mock_response = Mock(status_code=404)
        mock_response.raise_for_status.side_effect = requests.exceptions.HTTPError(
            response=mock_response
        )
        self.session.get.return_value = mock_response

        with self.assertRaisesRegex(click.ClickException, "HTTP 404"):
            download.stream_download(
                "https://example.com/file.deb",
                "/path/to/file.deb",
                self.session,
                overwrite=True,
            )
        mock_response.close.assert_called_once_with()

    @pytest.mark.windows
    @patch("cloudsmith_cli.core.download._verify_checksum", return_value=True)
    def test_stream_download_prints_on_cp1252_console(self, _mock_verify):
        mock_response = Mock()
        mock_response.headers = {"etag": '"abc123"'}
        mock_response.iter_content.return_value = [b"data"]
        self.session.get.return_value = mock_response

        with tempfile.TemporaryDirectory() as tmp_dir:
            outfile = os.path.join(tmp_dir, "file.deb")
            with CliRunner(charset="cp1252").isolation() as (stdout, _stderr, _output):
                download.stream_download(
                    "https://example.com/file.deb", outfile, self.session
                )
                printed = stdout.getvalue().decode("cp1252")

        self.assertIn("Checksum verified", printed)


class TestSelectBestPackage(unittest.TestCase):
    """Test package selection logic."""

    def test_select_best_package_version_priority(self):
        """Test selection prioritizes higher version."""
        packages = [
            {"version": "1.0.0", "uploaded_at": "2023-01-01"},
            {"version": "2.0.0", "uploaded_at": "2023-01-01"},
            {"version": "1.5.0", "uploaded_at": "2023-01-01"},
        ]

        result = download._select_best_package(packages)
        self.assertEqual(result["version"], "2.0.0")

    def test_select_best_package_date_tiebreaker(self):
        """Test selection uses date as tiebreaker for same version."""
        packages = [
            {"version": "1.0.0", "uploaded_at": "2023-01-01"},
            {"version": "1.0.0", "uploaded_at": "2023-01-02"},
        ]

        result = download._select_best_package(packages)
        self.assertEqual(result["uploaded_at"], "2023-01-02")

    def test_select_best_package_null_version(self):
        """A package with a null version sorts as version 0 (CLOUDSMITH-CLI-31)."""
        packages = [
            {"version": None, "uploaded_at": "2023-01-02"},
            {"version": "1.0.0", "uploaded_at": "2023-01-01"},
        ]

        result = download._select_best_package(packages)
        self.assertEqual(result["version"], "1.0.0")

    def test_select_best_package_all_null_versions_uses_date(self):
        """With no versions, the newest upload wins."""
        packages = [
            {"version": None, "uploaded_at": datetime(2023, 1, 1)},
            {"version": None, "uploaded_at": datetime(2023, 1, 2)},
        ]

        result = download._select_best_package(packages)
        self.assertEqual(result["uploaded_at"], datetime(2023, 1, 2))

    def test_select_best_package_null_uploaded_at(self):
        """A null upload date sorts before a datetime for the same version."""
        packages = [
            {"version": "1.0.0", "uploaded_at": None},
            {"version": "1.0.0", "uploaded_at": datetime(2023, 1, 1)},
            {"version": "1.0.0"},
        ]

        result = download._select_best_package(packages)
        self.assertEqual(result["uploaded_at"], datetime(2023, 1, 1))


class TestUtilityFunctions(unittest.TestCase):
    """Test utility functions."""

    def test_format_size(self):
        """Test size formatting."""
        self.assertEqual(download._format_size(0), "0 B")
        self.assertEqual(download._format_size(1024), "1.0 KB")
        self.assertEqual(download._format_size(1024 * 1024), "1.0 MB")

    def test_format_date(self):
        """Test date formatting."""
        self.assertEqual(download._format_date(""), "")
        self.assertEqual(download._format_date("2023-12-25T10:30:00Z"), "2023-12-25")
        self.assertEqual(download._format_date("short"), "short")

    @patch("cloudsmith_cli.core.download.utils.calculate_file_md5")
    def test_verify_checksum_md5(self, mock_calculate_md5):
        """Test MD5 checksum verification."""
        mock_calculate_md5.return_value = (
            "abc123def456789012345678901234ef"  # 32 chars for MD5
        )

        # Matching checksum
        result = download._verify_checksum(
            "/path/file", "abc123def456789012345678901234ef"
        )
        self.assertTrue(result)

        # Non-matching checksum
        result = download._verify_checksum(
            "/path/file", "different12345678901234567890ab"
        )
        self.assertFalse(result)


class TestGetPackageFiles(unittest.TestCase):
    """Test get_package_files function."""

    def test_get_package_files_with_files_array(self):
        """Test extracting files from package with files array."""
        package = {
            "name": "test-package",
            "version": "1.0.0",
            "cdn_url": "https://example.com/pkg.jar",
            "files": [
                {
                    "filename": "test-1.0.0.jar",
                    "cdn_url": "https://example.com/test-1.0.0.jar",
                    "size": 100000,
                    "tag": "pkg",
                    "is_primary": True,
                    "is_downloadable": True,
                    "checksum_md5": "abc123",
                },
                {
                    "filename": "test-1.0.0.pom",
                    "cdn_url": "https://example.com/test-1.0.0.pom",
                    "size": 2000,
                    "tag": "pom",
                    "is_primary": False,
                    "is_downloadable": True,
                    "checksum_md5": "def456",
                },
                {
                    "filename": "test-1.0.0-sources.jar",
                    "cdn_url": "https://example.com/test-1.0.0-sources.jar",
                    "size": 50000,
                    "tag": "sources",
                    "is_primary": False,
                    "is_downloadable": True,
                    "checksum_md5": "ghi789",
                },
            ],
        }

        files = download.get_package_files(package)

        self.assertEqual(len(files), 3)
        self.assertEqual(files[0]["filename"], "test-1.0.0.jar")
        self.assertEqual(files[1]["filename"], "test-1.0.0.pom")
        self.assertEqual(files[2]["filename"], "test-1.0.0-sources.jar")

    def test_get_package_files_filters_non_downloadable(self):
        """Test that non-downloadable files are filtered out."""
        package = {
            "files": [
                {
                    "filename": "test.jar",
                    "cdn_url": "https://example.com/test.jar",
                    "is_downloadable": True,
                },
                {
                    "filename": "test.pom",
                    "cdn_url": "https://example.com/test.pom",
                    "is_downloadable": False,  # Should be filtered
                },
                {
                    "filename": "test-sources.jar",
                    "cdn_url": None,  # Should be filtered (no URL)
                    "is_downloadable": True,
                },
            ]
        }

        files = download.get_package_files(package)

        self.assertEqual(len(files), 1)
        self.assertEqual(files[0]["filename"], "test.jar")

    def test_get_package_files_no_files_array(self):
        """Test fallback when package has no files array."""
        package = {
            "filename": "package.deb",
            "cdn_url": "https://example.com/package.deb",
            "size": 5000,
            "checksum_md5": "abc123",
            "checksum_sha256": "def456",
        }

        files = download.get_package_files(package)

        self.assertEqual(len(files), 1)
        self.assertEqual(files[0]["filename"], "package.deb")
        self.assertEqual(files[0]["cdn_url"], "https://example.com/package.deb")
        self.assertEqual(files[0]["tag"], "pkg")
        self.assertTrue(files[0]["is_primary"])

    def test_get_package_files_empty_files_array(self):
        """Test fallback when files array is empty."""
        package = {
            "filename": "package.rpm",
            "cdn_url": "https://example.com/package.rpm",
            "size": 3000,
            "files": [],
        }

        files = download.get_package_files(package)

        self.assertEqual(len(files), 1)
        self.assertEqual(files[0]["filename"], "package.rpm")


class TestFilenameFilter(unittest.TestCase):
    """Test filename filtering in _search_packages and resolve functions."""

    def _make_page_info(self):
        """Create a mock page info for single-page results."""
        page_info = Mock()
        page_info.is_valid = True
        page_info.page = 1
        page_info.page_total = 1
        return page_info

    @patch("cloudsmith_cli.core.download.list_packages")
    def test_filename_filter_exact_match(self, mock_list_packages):
        """Test exact filename filtering (server-side via query)."""
        mock_packages = [
            {"name": "TestPkg", "version": "1.0.0", "filename": "TestPkg.1.0.0.nupkg"},
        ]
        mock_list_packages.return_value = (mock_packages, self._make_page_info())

        result = download.resolve_package(
            "owner", "repo", "TestPkg", filename_filter="TestPkg.1.0.0.nupkg"
        )

        self.assertEqual(result["filename"], "TestPkg.1.0.0.nupkg")
        # Verify filename was sent in query (server-side)
        call_query = mock_list_packages.call_args[1]["query"]
        self.assertIn("filename:TestPkg.1.0.0.nupkg", call_query)

    @patch("cloudsmith_cli.core.download.list_packages")
    def test_filename_filter_glob_pattern(self, mock_list_packages):
        """Test glob pattern filename filtering (client-side via fnmatch)."""
        mock_packages = [
            {"name": "TestPkg", "version": "1.0.0", "filename": "TestPkg.1.0.0.nupkg"},
            {"name": "TestPkg", "version": "1.0.0", "filename": "TestPkg.1.0.0.snupkg"},
        ]
        mock_list_packages.return_value = (mock_packages, self._make_page_info())

        # Glob *.snupkg should match only the .snupkg file
        result = download.resolve_package(
            "owner", "repo", "TestPkg", filename_filter="*.snupkg"
        )

        self.assertEqual(result["filename"], "TestPkg.1.0.0.snupkg")
        # Glob patterns should NOT be sent server-side
        call_query = mock_list_packages.call_args[1]["query"]
        self.assertNotIn("filename:", call_query)

    @patch("cloudsmith_cli.core.download.list_packages")
    def test_filename_filter_glob_nupkg(self, mock_list_packages):
        """Test glob pattern *.nupkg filters out .snupkg."""
        mock_packages = [
            {"name": "TestPkg", "version": "1.0.0", "filename": "TestPkg.1.0.0.nupkg"},
            {"name": "TestPkg", "version": "1.0.0", "filename": "TestPkg.1.0.0.snupkg"},
        ]
        mock_list_packages.return_value = (mock_packages, self._make_page_info())

        result = download.resolve_package(
            "owner", "repo", "TestPkg", filename_filter="*.nupkg"
        )

        self.assertEqual(result["filename"], "TestPkg.1.0.0.nupkg")

    @patch("cloudsmith_cli.core.download.list_packages")
    def test_filename_filter_no_match(self, mock_list_packages):
        """Test filename filter with no matches raises error."""
        mock_packages = [
            {"name": "TestPkg", "version": "1.0.0", "filename": "TestPkg.1.0.0.nupkg"},
        ]
        mock_list_packages.return_value = (mock_packages, self._make_page_info())

        with self.assertRaises(click.ClickException) as cm:
            download.resolve_package(
                "owner", "repo", "TestPkg", filename_filter="*.rpm"
            )

        self.assertEqual(cm.exception.exit_code, 2)

    @patch("cloudsmith_cli.core.download.list_packages")
    def test_only_completed_packages_are_searched(self, mock_list_packages):
        """Test failed or in-progress packages never reach --yes or --download-all.

        A duplicate upload that failed is newer than the package it duplicates,
        so --yes would otherwise pick it and the download would 404.
        """
        mock_list_packages.return_value = (
            [{"name": "TestPkg", "version": "1.0.0"}],
            self._make_page_info(),
        )

        for resolve in (download.resolve_package, download.resolve_all_packages):
            with self.subTest(resolve=resolve.__name__):
                resolve("owner", "repo", "TestPkg", version="1.0.0")

                call_query = mock_list_packages.call_args[1]["query"]
                self.assertEqual(
                    call_query, "name:TestPkg AND version:1.0.0 AND status:completed"
                )


class TestResolveAllPackages(unittest.TestCase):
    """Test resolve_all_packages function."""

    def _make_page_info(self):
        page_info = Mock()
        page_info.is_valid = True
        page_info.page = 1
        page_info.page_total = 1
        return page_info

    @patch("cloudsmith_cli.core.download.list_packages")
    def test_resolve_all_returns_all_matches(self, mock_list_packages):
        """Test resolve_all_packages returns all matching packages."""
        mock_packages = [
            {"name": "TestPkg", "version": "1.0.0", "filename": "TestPkg.1.0.0.nupkg"},
            {"name": "TestPkg", "version": "1.0.0", "filename": "TestPkg.1.0.0.snupkg"},
        ]
        mock_list_packages.return_value = (mock_packages, self._make_page_info())

        result = download.resolve_all_packages("owner", "repo", "TestPkg")

        self.assertEqual(len(result), 2)
        filenames = [p["filename"] for p in result]
        self.assertIn("TestPkg.1.0.0.nupkg", filenames)
        self.assertIn("TestPkg.1.0.0.snupkg", filenames)

    @patch("cloudsmith_cli.core.download.list_packages")
    def test_resolve_all_no_packages_raises(self, mock_list_packages):
        """Test resolve_all_packages raises when no packages found."""
        mock_list_packages.return_value = ([], self._make_page_info())

        with self.assertRaises(click.ClickException) as cm:
            download.resolve_all_packages("owner", "repo", "nonexistent")

        self.assertEqual(cm.exception.exit_code, 2)

    @patch("cloudsmith_cli.core.download.list_packages")
    def test_resolve_all_with_filename_filter(self, mock_list_packages):
        """Test resolve_all_packages with filename filter."""
        mock_packages = [
            {"name": "TestPkg", "version": "1.0.0", "filename": "TestPkg.1.0.0.nupkg"},
            {"name": "TestPkg", "version": "1.0.0", "filename": "TestPkg.1.0.0.snupkg"},
            {"name": "TestPkg", "version": "2.0.0", "filename": "TestPkg.2.0.0.nupkg"},
        ]
        mock_list_packages.return_value = (mock_packages, self._make_page_info())

        result = download.resolve_all_packages(
            "owner", "repo", "TestPkg", filename_filter="*.snupkg"
        )

        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["filename"], "TestPkg.1.0.0.snupkg")

    @patch("cloudsmith_cli.core.download.list_packages")
    def test_resolve_all_with_version_filter(self, mock_list_packages):
        """Test resolve_all_packages with version filter."""
        mock_packages = [
            {"name": "TestPkg", "version": "1.0.0", "filename": "TestPkg.1.0.0.nupkg"},
            {"name": "TestPkg", "version": "1.0.0", "filename": "TestPkg.1.0.0.snupkg"},
        ]
        mock_list_packages.return_value = (mock_packages, self._make_page_info())

        result = download.resolve_all_packages(
            "owner", "repo", "TestPkg", version="1.0.0"
        )

        self.assertEqual(len(result), 2)

    @patch("cloudsmith_cli.core.download.list_packages")
    def test_resolve_package_error_mentions_download_all(self, mock_list_packages):
        """Test multiple packages error message mentions --download-all."""
        mock_packages = [
            {"name": "TestPkg", "version": "1.0.0", "filename": "TestPkg.nupkg"},
            {"name": "TestPkg", "version": "1.0.0", "filename": "TestPkg.snupkg"},
        ]
        mock_list_packages.return_value = (mock_packages, self._make_page_info())

        with self.assertRaises(click.ClickException) as cm:
            download.resolve_package("owner", "repo", "TestPkg", yes=False)

        self.assertIn("--download-all", str(cm.exception))
        self.assertIn("--filename", str(cm.exception))


class TestDisplayMultiplePackages(unittest.TestCase):
    """Test _display_multiple_packages function."""

    @patch("cloudsmith_cli.core.download.Console")
    @patch("cloudsmith_cli.core.download.Table")
    @patch("click.echo")
    def test_display_includes_filename_column(
        self, mock_echo, mock_table_cls, mock_console_cls
    ):
        """Test that the multiple packages table includes filename."""
        packages = [
            {
                "name": "TestPkg",
                "version": "1.0.0",
                "format": "nuget",
                "filename": "TestPkg.nupkg",
                "size": 1024,
                "uploaded_at": "2026-01-27",
            },
        ]

        download._display_multiple_packages(packages)

        # Verify that add_column was called with "Filename"
        column_names = [
            call.args[0] for call in mock_table_cls().add_column.call_args_list
        ]
        self.assertIn("Filename", column_names)


if __name__ == "__main__":
    unittest.main()
