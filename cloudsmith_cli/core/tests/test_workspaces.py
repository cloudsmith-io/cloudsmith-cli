# Copyright 2026 Cloudsmith Ltd
"""Tests for the v2 Workspace API client."""

import json
import ssl

import httpretty
import httpretty.core
import pytest
import requests

from .. import keyring
from ..api import workspaces
from ..api.exceptions import ApiException
from ..api.init import initialise_api
from ..credentials.models import CredentialResult

API_HOST = "https://api.example.com"
DOMAINS_URL = f"{API_HOST}/v2/workspaces/acme/domains/"
CREDENTIAL = CredentialResult(api_key="test-api-key", source_name="test")


@pytest.fixture(autouse=True)
def _setup_api(monkeypatch):
    """Initialise the SDK Configuration and stub keyring lookups."""
    monkeypatch.setattr(keyring, "get_access_token", lambda host, profile=None: None)
    monkeypatch.setattr(keyring, "get_refresh_token", lambda host, profile=None: None)
    monkeypatch.setattr(
        keyring, "should_refresh_access_token", lambda host, profile=None: False
    )
    monkeypatch.setattr(
        httpretty.core.fakesock.socket,
        "shutdown",
        lambda self, how: None,
        raising=False,
    )
    monkeypatch.setattr("time.sleep", lambda _: None)
    initialise_api(host=API_HOST)


def _domain(name, domain_type="DOWNLOAD", scope="GLOBAL", repository=None):
    return {
        "domain_name": name,
        "domain_type": domain_type,
        "domain_scope": scope,
        "repository": repository,
    }


@httpretty.activate(allow_net_connect=False)
def test_list_domains_asks_the_configured_api_host():
    """The lookup goes to whichever API host the CLI is configured for."""
    body = {"results": [_domain("dl.example.com")]}
    httpretty.register_uri(
        httpretty.GET, DOMAINS_URL, body=json.dumps(body), status=200
    )

    assert workspaces.list_domains("acme", credential=CREDENTIAL) == body["results"]
    assert httpretty.last_request().headers.get("X-Api-Key") == "test-api-key"


@httpretty.activate(allow_net_connect=False)
def test_list_domains_follows_the_link_header_to_every_page():
    """The endpoint pages with a Link header, so each next page is fetched."""
    first = [_domain("dl.example.com")]
    second = [_domain("upload.example.com", "UPLOAD")]

    def _respond(request, uri, headers):
        if "page=2" in uri:
            return 200, headers, json.dumps({"results": second})
        headers["Link"] = f'<{DOMAINS_URL}?page=2>; rel="next"'
        return 200, headers, json.dumps({"results": first})

    httpretty.register_uri(httpretty.GET, DOMAINS_URL, body=_respond)

    assert workspaces.list_domains("acme", credential=CREDENTIAL) == first + second
    assert len(httpretty.latest_requests()) == 2


@httpretty.activate(allow_net_connect=False)
def test_list_domains_raises_the_api_status_on_failure():
    """A failure reaches the caller as an ApiException carrying the status."""
    httpretty.register_uri(
        httpretty.GET,
        DOMAINS_URL,
        body=json.dumps({"detail": "Not found."}),
        status=404,
    )

    with pytest.raises(ApiException) as raised:
        workspaces.list_domains("acme", credential=CREDENTIAL)

    assert raised.value.status == 404


@httpretty.activate(allow_net_connect=False)
def test_list_domains_does_not_send_credentials_to_another_origin():
    """A next link on another scheme or host does not get the API key."""
    body = {"results": [_domain("dl.example.com")]}
    httpretty.register_uri(
        httpretty.GET,
        DOMAINS_URL,
        body=json.dumps(body),
        status=200,
        adding_headers={"Link": '<http://api.example.com/v2/x/?page=2>; rel="next"'},
    )

    with pytest.raises(ApiException):
        workspaces.list_domains("acme", credential=CREDENTIAL)

    assert len(httpretty.latest_requests()) == 1


@pytest.mark.parametrize("redirect_page", [1, 2])
@httpretty.activate(allow_net_connect=False)
def test_list_domains_rejects_redirects_on_every_page(redirect_page):
    """No page may redirect domain discovery to an unverified endpoint."""

    def _respond(request, uri, headers):
        if redirect_page == 2 and "page=2" not in uri:
            headers["Link"] = f'<{DOMAINS_URL}?page=2>; rel="next"'
            return 200, headers, json.dumps({"results": [_domain("dl.example.com")]})
        headers["Location"] = "http://api.example.com/unverified/"
        return 302, headers, ""

    httpretty.register_uri(httpretty.GET, DOMAINS_URL, body=_respond)
    with pytest.raises(ApiException):
        workspaces.list_domains("acme", credential=CREDENTIAL)

    assert len(httpretty.latest_requests()) == redirect_page


@pytest.mark.parametrize(
    "strict,require_strict", [(True, True), (True, False), (False, False)]
)
@httpretty.activate(allow_net_connect=False)
def test_domain_tls_does_not_depend_on_python_defaults(
    monkeypatch, strict, require_strict
):
    """Only strict lookups can populate the cache used for Docker credentials."""
    initialise_api(host=API_HOST, ssl_verify_strict=strict)
    client = workspaces.v2.get_client(CREDENTIAL)
    monkeypatch.setattr(
        workspaces.v2, "get_client", lambda credential, **kwargs: client
    )
    httpretty.register_uri(httpretty.GET, DOMAINS_URL, body='{"results": []}')

    workspaces.list_domains(
        "acme", credential=CREDENTIAL, require_strict=require_strict
    )

    adapter = client.rest_client.session.get_adapter(DOMAINS_URL)
    request = requests.Request("GET", DOMAINS_URL).prepare()
    _, kwargs = adapter.build_connection_pool_key_attributes(request, verify=True)
    if strict and not require_strict:
        # Ordinary CLI calls retain the TLS defaults of the installed Python.
        assert "ssl_context" not in kwargs
        return
    context = kwargs["ssl_context"]
    assert bool(context.verify_flags & ssl.VERIFY_X509_STRICT) is strict
    assert context.verify_mode == ssl.CERT_REQUIRED
    assert context.check_hostname


def test_domain_request_rejects_unexpected_unverified_session(monkeypatch):
    client = workspaces.v2.get_client(CREDENTIAL)
    client.rest_client.session.verify = False
    monkeypatch.setattr(workspaces.v2, "get_client", lambda *args, **kwargs: client)
    monkeypatch.setattr(
        workspaces.v2,
        "request",
        lambda *args, **kwargs: pytest.fail("unverified request"),
    )
    with pytest.raises(ApiException):
        workspaces.list_domains("acme", credential=CREDENTIAL, require_strict=True)


@httpretty.activate(allow_net_connect=False)
def test_domain_listing_allows_unknown_type_and_scope():
    future = _domain("new.example", "FUTURE_TYPE", "FUTURE_SCOPE")
    httpretty.register_uri(
        httpretty.GET, DOMAINS_URL, body=json.dumps({"results": [future]})
    )
    assert workspaces.list_domains("acme", credential=CREDENTIAL) == [future]
