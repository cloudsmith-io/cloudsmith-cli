"""Tests for the netrc credential provider."""

import pytest

from cloudsmith_cli.core.credentials.models import CredentialContext
from cloudsmith_cli.core.credentials.providers.netrc_provider import NetrcProvider

CONTEXT = CredentialContext(api_host="https://api.cloudsmith.io")


@pytest.fixture()
def netrc_file(monkeypatch, tmp_path):
    path = tmp_path / "netrc"
    monkeypatch.setenv("NETRC", str(path))
    return path


class TestNetrcProvider:
    @pytest.mark.parametrize(
        "content",
        [
            (
                "machine other.example.com login user password other-key\n"
                "machine api.cloudsmith.io login user password netrc-api-key-3456\n"
                "default login user password default-key\n"
            ),
            "default login user password netrc-api-key-3456\n",
        ],
        ids=["api host entry", "default entry"],
    )
    def test_resolves_the_password_as_the_api_key(self, netrc_file, content):
        netrc_file.write_text(content)

        result = NetrcProvider().resolve(CONTEXT)

        assert result.api_key == "netrc-api-key-3456"
        assert result.source_name == "netrc"
        assert result.auth_type == "api_key"
        assert result.source_detail == "netrc file (ends with ...3456)"

    @pytest.mark.parametrize(
        "content",
        [
            "machine other.example.com login user password other-key\n",
            "machine api.cloudsmith.io login user\n",
            "machine api.cloudsmith.io login user netrc-api-key-3456\n",
        ],
        ids=["other host only", "no password", "malformed entry"],
    )
    def test_returns_none_without_a_key_for_the_api_host(self, netrc_file, content):
        netrc_file.write_text(content)

        assert NetrcProvider().resolve(CONTEXT) is None

    def test_returns_none_without_a_netrc_file(self, netrc_file):
        assert NetrcProvider().resolve(CONTEXT) is None
