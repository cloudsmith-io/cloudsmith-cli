"""Tests for the `cloudsmith credential-helper docker` command."""

import io
import json
import os
import stat
import time
from unittest.mock import patch

import httpretty
import httpretty.core
import pytest

from ....cli.commands.credential_helper.docker import docker
from ....core.api.exceptions import ApiException
from ....core.api.init import initialise_api
from ....core.credentials.models import CredentialResult
from ....credential_helpers.backends import BackendKind
from ....credential_helpers.common import (
    REFUSAL_MESSAGE,
    is_cloudsmith_domain,
    is_standard_cloudsmith_domain,
)
from ....credential_helpers.docker.runtime import (
    execute,
)
from ....credential_helpers.docker.runtime import (
    get_credentials as helper_get_credentials,
)
from ....credential_helpers.domains import (
    CACHE_FORMAT_VERSION,
    DomainTLS,
    get_cache_path,
    get_format_domains,
    get_workspace_domains,
    read_all_cached_domains,
    read_cache,
    write_cache,
)

API_HOST = "https://api.cloudsmith.io"


def _server_domain(name, domain_type, scope="WORKSPACE"):
    """Build one entry of the v2 Workspace domains listing."""
    return {
        "domain_name": name,
        "domain_type": domain_type,
        "domain_scope": scope,
        "repository": None,
    }


# ---------------------------------------------------------------------------
# 1. runtime.execute — protocol matrix
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "operation,get_return,stdin_text,expected_code,expected_stdout,stderr_substr",
    [
        # get-success: get_credentials returns a dict → (0, json, None)
        (
            "get",
            {"Username": "token", "Secret": "k_abc"},
            "docker.cloudsmith.io",
            0,
            json.dumps({"Username": "token", "Secret": "k_abc"}),
            None,
        ),
        # get-refusal: get_credentials returns None → (1, not-found, refusal)
        (
            "get",
            None,
            "evil.example.com",
            1,
            "credentials not found in native keychain",
            "Unable to retrieve credentials",
        ),
        # store: drains stdin, returns (0, None, None)
        ("store", None, '{"ServerURL": "docker.cloudsmith.io"}', 0, None, None),
        # erase: drains stdin, returns (0, None, None)
        ("erase", None, '{"ServerURL": "docker.cloudsmith.io"}', 0, None, None),
        # list: returns (0, '{}', None)
        ("list", None, "", 0, "{}", None),
        # unknown: returns (1, None, error containing operation name)
        ("frobnicate", None, "", 1, None, "frobnicate"),
    ],
)
def test_execute_protocol_matrix(
    operation, get_return, stdin_text, expected_code, expected_stdout, stderr_substr
):
    """execute() returns the expected (code, stdout, stderr) for each operation."""
    stdin = io.StringIO(stdin_text)

    if operation == "get" and get_return is not None or operation == "get":
        with patch(
            "cloudsmith_cli.credential_helpers.docker.runtime.get_credentials",
            return_value=get_return,
        ):
            code, stdout, stderr = execute(operation, stdin)
    else:
        code, stdout, stderr = execute(operation, stdin)

    assert code == expected_code
    assert stdout == expected_stdout
    if stderr_substr is None:
        assert stderr is None
    else:
        assert stderr_substr in stderr


# ---------------------------------------------------------------------------
# 2. execute get-path boundary guards (broken-pipe + RuntimeError)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("scenario", ["raising_get_credentials", "broken_pipe_stdin"])
def test_execute_get_boundary_guard(scenario):
    """Exceptions inside execute('get', ...) never escape — degrade to (1, None, refusal).

    Retained guards:
    - broken-pipe: an OSError from stdin.read() is caught at the protocol boundary.
    - RuntimeError from get_credentials is caught the same way.
    """
    if scenario == "raising_get_credentials":
        stdin = io.StringIO("docker.cloudsmith.io")
        with patch(
            "cloudsmith_cli.credential_helpers.docker.runtime.get_credentials",
            side_effect=RuntimeError("boom"),
        ):
            code, stdout, stderr = execute("get", stdin)
    else:
        # broken-pipe guard: stdin.read() itself raises an OSError
        class BrokenPipeStdin:
            def read(self):
                raise OSError("broken pipe")

        credential = CredentialResult(api_key="k_abc", source_name="test")
        code, stdout, stderr = execute(
            "get", BrokenPipeStdin(), credential=credential, api_host=None
        )

    assert code == 1
    assert stdout is None
    assert stderr == REFUSAL_MESSAGE


# ---------------------------------------------------------------------------
# 3. get_credentials
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "server_url,credential,is_cloudsmith_return,expected",
    [
        # cloudsmith domain + creds → dict
        (
            "docker.cloudsmith.io",
            CredentialResult(api_key="k_xyz", source_name="test"),
            True,
            {"Username": "token", "Secret": "k_xyz"},
        ),
        # no credential → None (short-circuits before domain check)
        ("docker.cloudsmith.io", None, None, None),
        # non-cloudsmith domain → None
        (
            "evil.example.com",
            CredentialResult(api_key="k_xyz", source_name="test"),
            False,
            None,
        ),
    ],
)
def test_get_credentials(server_url, credential, is_cloudsmith_return, expected):
    """get_credentials returns a creds dict for valid CS domains, None otherwise."""
    if is_cloudsmith_return is None:
        # No domain check needed when credential is absent
        result = helper_get_credentials(server_url, credential=credential)
    else:
        with patch(
            "cloudsmith_cli.credential_helpers.docker.runtime.is_cloudsmith_domain",
            return_value=is_cloudsmith_return,
        ) as mock_check:
            result = helper_get_credentials(server_url, credential=credential)
        assert mock_check.call_args.kwargs["credential"] is credential

    assert result == expected


# ---------------------------------------------------------------------------
# 4. CLI wiring smoke test
# ---------------------------------------------------------------------------


def test_cli_no_arg_defaults_to_get(runner):
    """Invoking docker with no OPERATION defaults to 'get', emitting creds JSON.

    Proves the click shim is correctly wired to execute().
    """
    fake_creds = {"Username": "token", "Secret": "k_abc"}

    with patch(
        "cloudsmith_cli.credential_helpers.docker.runtime.get_credentials",
        return_value=fake_creds,
    ):
        result = runner.invoke(
            docker,
            args=[],
            input="docker.cloudsmith.io",
            catch_exceptions=False,
        )

    assert result.exit_code == 0
    assert json.dumps(fake_creds) in result.stdout


def test_execute_get_blank_stdin_returns_exit_1():
    """execute get with whitespace-only stdin → (1, missing-URL, 'No server URL...')."""
    stdin = io.StringIO(" \n")
    code, stdout, stderr = execute("get", stdin)

    assert code == 1
    assert stdout == "no credentials server URL"
    assert "No server URL provided" in stderr


# ---------------------------------------------------------------------------
# 5. BackendKind load-bearing values
# ---------------------------------------------------------------------------


def test_backend_kind_values():
    """DOCKER == 6 and NPM == 9 are load-bearing (used as integer wire values)."""
    assert BackendKind.DOCKER == 6
    assert BackendKind.NPM == 9


# ---------------------------------------------------------------------------
# 6. get_workspace_domains — HTTP status matrix
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _cache_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "cloudsmith_cli.credential_helpers.domains.get_default_config_path",
        lambda: str(tmp_path),
    )
    monkeypatch.setattr(
        httpretty.core.fakesock.socket,
        "shutdown",
        lambda self, how: None,
        raising=False,
    )


@pytest.fixture(autouse=True)
def _no_retry_sleep(monkeypatch):
    monkeypatch.setattr("time.sleep", lambda _: None)


@pytest.mark.parametrize(
    "status,expect_domains,expect_cached",
    [
        # 200 → records built and cached
        (200, True, True),
        # 404 → [] but NOT cached
        (404, False, False),
        # 403 → [] but NOT cached (may succeed after auth)
        (403, False, False),
        # 401 → [] but NOT cached (same branch as 403)
        (401, False, False),
        # 500 → [] and NOT cached
        (500, False, False),
    ],
)
@httpretty.activate(allow_net_connect=False)
def test_get_workspace_domains_status_matrix(
    tmp_path, monkeypatch, status, expect_domains, expect_cached
):
    """get_workspace_domains() caches or not based on HTTP status."""
    # redirect per-test (autouse fixture already set module-level path)
    monkeypatch.setattr(
        "cloudsmith_cli.credential_helpers.domains.get_default_config_path",
        lambda: str(tmp_path),
    )

    if status == 200:
        body = json.dumps(
            {"results": [_server_domain("docker.acme.com", "NATIVE_DOCKER")]}
        )
    else:
        body = json.dumps({"detail": "error"})

    httpretty.register_uri(
        httpretty.GET,
        f"{API_HOST}/v2/workspaces/acme/domains/",
        body=body,
        status=status,
        content_type="application/json",
    )

    credential = CredentialResult(api_key="k_abc", source_name="test")
    result = get_workspace_domains("acme", credential=credential, api_host=API_HOST)
    cache = read_cache(get_cache_path("acme", API_HOST))

    if expect_domains:
        assert len(result) == 1
        assert result[0].host == "docker.acme.com"
    else:
        assert result == []

    if expect_cached:
        assert cache is not None  # [] is falsy but not None
    else:
        assert cache is None

    # For the 200 case specifically, verify the auth header (X-Api-Key)
    if status == 200:
        assert httpretty.last_request().headers.get("X-Api-Key") == "k_abc"


@pytest.mark.parametrize(
    "status,expect_raise",
    [
        (200, False),
        (401, True),
        (403, True),
        (404, True),
        (500, True),
    ],
)
@httpretty.activate(allow_net_connect=False)
def test_get_workspace_domains_strict_raises_on_failure(
    tmp_path, monkeypatch, status, expect_raise
):
    """strict=True re-raises failures instead of degrading to [].

    Consumers presenting results to a user (`cloudsmith domains list`) must
    not render a typo'd org or an unreachable API as "no custom domains".
    """
    monkeypatch.setattr(
        "cloudsmith_cli.credential_helpers.domains.get_default_config_path",
        lambda: str(tmp_path),
    )
    body = (
        json.dumps({"results": []})
        if status == 200
        else json.dumps({"detail": "error"})
    )
    httpretty.register_uri(
        httpretty.GET,
        f"{API_HOST}/v2/workspaces/acme/domains/",
        body=body,
        status=status,
        content_type="application/json",
    )

    credential = CredentialResult(api_key="k_abc", source_name="test")
    if expect_raise:
        with pytest.raises(ApiException):
            get_workspace_domains(
                "acme", credential=credential, api_host=API_HOST, strict=True
            )
    else:
        result = get_workspace_domains(
            "acme", credential=credential, api_host=API_HOST, strict=True
        )
        assert result == []


def test_domain_cache_versions_cannot_overwrite_each_other(tmp_path, monkeypatch):
    """Writing an older format leaves a newer verified listing intact."""
    from ....credential_helpers import domains

    monkeypatch.setattr(domains, "get_default_config_path", lambda: str(tmp_path))
    current = get_cache_path("acme", API_HOST)
    write_cache(current, "acme", [_server_domain("docker.acme.com", "NATIVE_DOCKER")])
    with monkeypatch.context() as old:
        old.setattr(domains, "CACHE_FORMAT_VERSION", CACHE_FORMAT_VERSION - 1)
        previous = get_cache_path("acme", API_HOST)
        assert current.parent != previous.parent
        write_cache(previous, "acme", [])
    cached = read_cache(current)
    assert cached is not None
    assert [domain.host for domain in cached] == ["docker.acme.com"]


@httpretty.activate(allow_net_connect=False)
def test_get_workspace_domains_caches_an_empty_listing(tmp_path, monkeypatch):
    """A Workspace with no domains answers 200 with an empty array.

    That is a real answer rather than a failure, so it is cached like any
    other: a second lookup within the TTL must be served from the cache
    instead of asking again.
    """
    monkeypatch.setattr(
        "cloudsmith_cli.credential_helpers.domains.get_default_config_path",
        lambda: str(tmp_path),
    )
    httpretty.register_uri(
        httpretty.GET,
        f"{API_HOST}/v2/workspaces/acme/domains/",
        body=json.dumps({"results": []}),
        status=200,
        content_type="application/json",
    )
    credential = CredentialResult(api_key="k_abc", source_name="test")

    assert get_workspace_domains("acme", credential=credential, api_host=API_HOST) == []
    assert read_cache(get_cache_path("acme", API_HOST)) == []
    assert len(httpretty.latest_requests()) == 1

    assert get_workspace_domains("acme", credential=credential, api_host=API_HOST) == []
    assert len(httpretty.latest_requests()) == 1


@httpretty.activate(allow_net_connect=False)
def test_get_workspace_domains_bearer_credential_sends_authorization_header(
    tmp_path, monkeypatch
):
    """A bearer credential authenticates the lookup with its own header scheme.

    The credential object flows through to the API layer unmodified, so an
    SAML access token goes out as ``Authorization: Bearer``, never ``X-Api-Key``.
    """
    monkeypatch.setattr(
        "cloudsmith_cli.credential_helpers.domains.get_default_config_path",
        lambda: str(tmp_path),
    )
    httpretty.register_uri(
        httpretty.GET,
        f"{API_HOST}/v2/workspaces/acme/domains/",
        body=json.dumps({"results": []}),
        status=200,
        content_type="application/json",
    )

    initialise_api(
        host=API_HOST,
        credential=CredentialResult(api_key="k_stale", source_name="test"),
    )
    credential = CredentialResult(
        api_key="jwt_token", source_name="test", auth_type="bearer"
    )
    get_workspace_domains("acme", credential=credential, api_host=API_HOST)

    headers = httpretty.last_request().headers
    assert headers.get("Authorization") == "Bearer jwt_token"
    assert headers.get("X-Api-Key") is None


@pytest.mark.parametrize(
    "host,verify,strict",
    [
        (API_HOST, False, True),
        (API_HOST, True, False),
        ("http://api.example.com", True, True),
    ],
)
def test_domain_cache_requires_verified_transport(
    tmp_path, monkeypatch, host, verify, strict
):
    """The preconfigured client used by domains list follows the same cache policy."""
    monkeypatch.setattr(
        "cloudsmith_cli.credential_helpers.domains.get_default_config_path",
        lambda: str(tmp_path),
    )
    monkeypatch.setattr(
        "cloudsmith_cli.core.api.workspaces.list_domains",
        lambda *args, **kwargs: [_server_domain("docker.acme.com", "NATIVE_DOCKER")],
    )
    initialise_api(host=host, ssl_verify=verify, ssl_verify_strict=strict)
    result = get_workspace_domains("acme", api_host=host, configure_api=False)
    assert result[0].host == "docker.acme.com"
    assert not get_cache_path("acme", host).exists()

    # Even on a forced refresh, Docker must never issue an unverified request.
    monkeypatch.setattr(
        "cloudsmith_cli.core.api.workspaces.list_domains",
        lambda *args, **kwargs: pytest.fail("unverified Docker domain request"),
    )
    assert (
        get_format_domains(
            "acme", BackendKind.DOCKER, api_host=host, configure_api=False, refresh=True
        )
        == []
    )


# ---------------------------------------------------------------------------
# 7. get_workspace_domains — cache edge cases
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "scenario,expected",
    [
        # legacy string-list cache → miss (re-fetch required); retains legacy-cache guard
        ("legacy_string_list", None),
        # empty [] cache → hit (valid cached 'no domains')
        ("empty_list", []),
    ],
)
def test_get_workspace_domains_cache_edge(tmp_path, monkeypatch, scenario, expected):
    """Cache format edge cases: legacy string-list is a miss; empty list is a hit."""
    monkeypatch.setattr(
        "cloudsmith_cli.credential_helpers.domains.get_default_config_path",
        lambda: str(tmp_path),
    )

    cache_path = get_cache_path("acme")

    if scenario == "legacy_string_list":
        # A real legacy document predates format_version, which is what makes
        # it a miss - stamping the current version on it would describe a
        # document no build has ever written.
        data = {"domains": ["docker.acme.com"], "cached_at": time.time()}
    else:
        data = {
            "format_version": CACHE_FORMAT_VERSION,
            "domains": [],
            "cached_at": time.time(),
        }

    cache_path.write_text(json.dumps(data), encoding="utf-8")
    assert read_cache(cache_path) == expected


def test_cache_that_is_not_utf8_reads_as_a_miss(tmp_path, monkeypatch):
    """A cache file of undecodable bytes is a miss, not a crash."""
    monkeypatch.setattr(
        "cloudsmith_cli.credential_helpers.domains.get_default_config_path",
        lambda: str(tmp_path),
    )

    cache_path = get_cache_path("acme")
    cache_path.write_bytes(b"\xff\xfe not utf-8 at all")

    assert read_cache(cache_path) is None
    assert not read_all_cached_domains()


def test_unwritable_config_dir_reads_as_no_cached_domains(tmp_path, monkeypatch):
    """An unwritable config directory yields no cached domains, not a crash."""
    read_only = tmp_path / "read-only"
    read_only.mkdir(mode=0o500)
    monkeypatch.setattr(
        "cloudsmith_cli.credential_helpers.domains.get_default_config_path",
        lambda: str(read_only),
    )

    assert not read_all_cached_domains()


# ---------------------------------------------------------------------------
# 8. get_format_domains
# ---------------------------------------------------------------------------


@httpretty.activate(allow_net_connect=False)
def test_get_format_domains_filters_correctly(tmp_path, monkeypatch):
    """get_format_domains returns only the Docker hosts, in the server's order.

    Mixed body: a custom and a Cloudsmith-owned Docker host (included), an npm
    host and the download CDN (excluded).
    """
    monkeypatch.setattr(
        "cloudsmith_cli.credential_helpers.domains.get_default_config_path",
        lambda: str(tmp_path),
    )
    body = {
        "results": [
            _server_domain("docker.acme.com", "NATIVE_DOCKER"),
            _server_domain("npm.acme.com", "NATIVE_NPM"),
            _server_domain("dl.acme.com", "DOWNLOAD"),
            _server_domain("docker.cloudsmith.io", "NATIVE_DOCKER", "GLOBAL"),
        ]
    }
    httpretty.register_uri(
        httpretty.GET,
        f"{API_HOST}/v2/workspaces/acme/domains/",
        body=json.dumps(body),
        status=200,
        content_type="application/json",
    )

    hosts = get_format_domains(
        "acme",
        BackendKind.DOCKER,
        credential=CredentialResult(api_key="k", source_name="test"),
        api_host=API_HOST,
    )

    assert hosts == ["docker.acme.com", "docker.cloudsmith.io"]


def test_get_format_domains_forwards_configure_api(monkeypatch):
    """A caller that has already configured the SDK can say so."""
    recorded = {}

    def _fake_get_workspace_domains(workspace, **kwargs):
        recorded.update(kwargs)
        return []

    monkeypatch.setattr(
        "cloudsmith_cli.credential_helpers.domains.get_workspace_domains",
        _fake_get_workspace_domains,
    )

    get_format_domains("acme", BackendKind.DOCKER, configure_api=False)

    assert recorded["configure_api"] is False


# ---------------------------------------------------------------------------
# 9. is_cloudsmith_domain
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "host,org,cached_domains,backend_kind,expected",
    [
        # Standard *.cloudsmith.io → True (no API)
        ("docker.cloudsmith.io", None, None, None, True),
        ("dl.cloudsmith.io", None, None, None, True),
        # Standard *.cloudsmith.com → True (no API)
        ("docker.cloudsmith.com", None, None, None, True),
        # Non-cloudsmith → False
        ("evil.example.com", None, None, None, False),
        # Custom domain the server listed → True
        (
            "docker.acme.com",
            "acme",
            [_server_domain("docker.acme.com", "NATIVE_DOCKER")],
            None,
            True,
        ),
        # Host the server did not list → False
        (
            "docker.acme.com",
            "acme",
            [_server_domain("npm.acme.com", "NATIVE_NPM")],
            None,
            False,
        ),
        # backend_kind=DOCKER: docker custom domain → True
        (
            "docker.acme.com",
            "acme",
            [_server_domain("docker.acme.com", "NATIVE_DOCKER")],
            BackendKind.DOCKER,
            True,
        ),
        # backend_kind=DOCKER: npm custom domain → False
        (
            "npm.acme.com",
            "acme",
            [_server_domain("npm.acme.com", "NATIVE_NPM")],
            BackendKind.DOCKER,
            False,
        ),
        # UPPERCASE custom host row with backend_kind=DOCKER — guards the
        # get_format_domains() casing path (the branch the lowercase fix touched)
        (
            "DOCKER.ACME.COM",
            "acme",
            [_server_domain("docker.acme.com", "NATIVE_DOCKER")],
            BackendKind.DOCKER,
            True,
        ),
    ],
)
def test_is_cloudsmith_domain(
    tmp_path, monkeypatch, host, org, cached_domains, backend_kind, expected
):
    """is_cloudsmith_domain returns correct bool for standard, custom, and edge cases."""
    monkeypatch.setattr(
        "cloudsmith_cli.credential_helpers.domains.get_default_config_path",
        lambda: str(tmp_path),
    )

    if cached_domains is not None:
        write_cache(
            get_cache_path(
                org, API_HOST, require_verified=backend_kind == BackendKind.DOCKER
            ),
            org,
            cached_domains,
        )

    result = is_cloudsmith_domain(
        host,
        credential=CredentialResult(api_key="k_abc", source_name="test"),
        api_host=API_HOST,
        org=org,
        backend_kind=backend_kind,
    )
    assert result is expected


@pytest.mark.parametrize(
    "url,expected",
    [
        # Standard apex + subdomains, any scheme/path/casing → True
        ("cloudsmith.io", True),
        ("cloudsmith.com", True),
        ("docker.cloudsmith.io", True),
        ("https://terraform.cloudsmith.io/acme/repo/", True),
        ("TERRAFORM.CLOUDSMITH.COM", True),
        # Custom domains and foreign hosts → False (never standard)
        ("tf.acme.com", False),
        ("docker.acme.com", False),
        ("evil.example.com", False),
        # Lookalikes that must not match the suffix check
        ("notcloudsmith.io", False),
        ("cloudsmith.io.evil.com", False),
        ("", False),
    ],
)
def test_is_standard_cloudsmith_domain(url, expected):
    """Only *.cloudsmith.io/.com (and the apexes) are standard; custom domains
    and lookalikes are not — no API/auth is consulted."""
    assert is_standard_cloudsmith_domain(url) is expected


# ---------------------------------------------------------------------------
# 10. Docker runtime backend_kind wiring
# ---------------------------------------------------------------------------


def test_get_credentials_refuses_npm_custom_domain(tmp_path, monkeypatch):
    """get_credentials for an NPM custom domain → None (runtime passes BackendKind.DOCKER).

    Proves the runtime passes backend_kind=DOCKER to is_cloudsmith_domain.
    """
    monkeypatch.setattr(
        "cloudsmith_cli.credential_helpers.domains.get_default_config_path",
        lambda: str(tmp_path),
    )
    monkeypatch.setenv("CLOUDSMITH_ORG", "acme")

    write_cache(
        get_cache_path("acme", API_HOST, require_verified=True),
        "acme",
        [_server_domain("npm.acme.com", "NATIVE_NPM")],
    )

    credential = CredentialResult(api_key="k_xyz", source_name="test")
    result = helper_get_credentials(
        "npm.acme.com", credential=credential, api_host=API_HOST
    )

    assert result is None


@pytest.mark.skipif(os.name == "nt", reason="Unix cache permissions")
def test_domain_cache_creates_private_directories(tmp_path, monkeypatch):
    from ....credential_helpers import domains

    config = tmp_path / "new" / "config"
    monkeypatch.setattr(domains, "get_default_config_path", lambda: str(config))
    old_mask = os.umask(0o002)
    try:
        path = get_cache_path("acme", API_HOST)
        write_cache(path, "acme", [])
    finally:
        os.umask(old_mask)
    assert read_cache(path) == []
    for directory in path.parents:
        if directory == tmp_path:
            break
        assert stat.S_IMODE(directory.stat().st_mode) == 0o700


@pytest.mark.skipif(os.name == "nt", reason="Unix cache permissions")
@pytest.mark.parametrize("level", ["config", "cache", "version", "host", "file"])
def test_domain_cache_rejects_writable_paths(tmp_path, level):
    path = get_cache_path("acme", API_HOST)
    write_cache(path, "acme", [_server_domain("untrusted.example", "NATIVE_DOCKER")])
    target = dict(zip(("host", "version", "cache", "config"), path.parents))
    target["file"] = path
    unsafe = target[level]
    unsafe.chmod(unsafe.stat().st_mode | stat.S_IWGRP)
    before = path.read_bytes()
    assert read_cache(path) is None
    assert not read_all_cached_domains(API_HOST)
    write_cache(path, "acme", [])
    assert path.read_bytes() == before


@pytest.mark.skipif(os.name == "nt", reason="Unix cache permissions")
@pytest.mark.parametrize("directory", [True, False])
def test_domain_cache_does_not_follow_symlinks(tmp_path, directory):
    path = get_cache_path("acme", API_HOST)
    write_cache(path, "acme", [_server_domain("untrusted.example", "NATIVE_DOCKER")])
    target = path.parent if directory else path
    moved = target.rename(tmp_path / "moved")
    target.symlink_to(moved, target_is_directory=directory)
    assert read_cache(path) is None
    assert not read_all_cached_domains(API_HOST)
    write_cache(path, "acme", [])
    assert target.is_symlink()
    assert "untrusted.example" in path.read_text()


def test_docker_only_trusts_strict_domain_lookups(monkeypatch):
    calls = []

    def lookup(workspace, *, credential, config, require_strict=False):
        calls.append(require_strict)
        answer = [
            _server_domain("strict.example", "NATIVE_DOCKER"),
            _server_domain("npm.example", "NATIVE_NPM"),
        ]
        if not require_strict:
            answer.append(_server_domain("ordinary.example", "NATIVE_DOCKER"))
        return answer

    monkeypatch.setattr("cloudsmith_cli.core.api.workspaces.list_domains", lookup)
    assert get_format_domains("acme", BackendKind.NPM, api_host=API_HOST) == [
        "npm.example"
    ]
    assert (
        get_format_domains(
            "acme",
            BackendKind.DOCKER,
            api_host=API_HOST,
            tls={"ssl_verify": False, "ssl_verify_strict": False},
        )
        == []
    )
    assert get_format_domains("acme", BackendKind.DOCKER, api_host=API_HOST) == [
        "strict.example"
    ]
    assert get_format_domains(
        "acme", BackendKind.NPM, api_host=API_HOST, refresh=True
    ) == ["npm.example"]
    assert get_format_domains("acme", BackendKind.DOCKER, api_host=API_HOST) == [
        "strict.example"
    ]
    assert calls == [False, True, False]
    assert len(read_all_cached_domains(API_HOST)) == 3


@pytest.mark.parametrize("removed", [True, False])
def test_newer_workspace_listing_can_revoke_but_cannot_grant_docker_access(
    monkeypatch, removed
):
    docker = get_cache_path("acme", API_HOST, require_verified=True)
    write_cache(docker, "acme", [_server_domain("old.example", "NATIVE_DOCKER")])
    earlier = time.time() - 60
    os.utime(docker, (earlier, earlier))
    calls = []

    def lookup(workspace, *, credential, config, require_strict):
        calls.append(require_strict)
        if require_strict:
            return [_server_domain("verified.example", "NATIVE_DOCKER")]
        if removed:
            return []
        return [_server_domain("old.example", "NATIVE_NPM")]

    monkeypatch.setattr("cloudsmith_cli.core.api.workspaces.list_domains", lookup)
    get_workspace_domains("acme", api_host=API_HOST, refresh=True)
    assert not get_format_domains(
        "acme",
        BackendKind.DOCKER,
        api_host=API_HOST,
        tls={"ssl_verify": False, "ssl_verify_strict": False},
    )
    assert calls == [False]
    assert get_format_domains("acme", BackendKind.DOCKER, api_host=API_HOST) == [
        "verified.example"
    ]
    assert calls == [False, True]
    assert get_format_domains("acme", BackendKind.DOCKER, api_host=API_HOST) == [
        "verified.example"
    ]
    assert calls == [False, True]


@pytest.mark.parametrize("mode", ["offline", "unavailable", "verified"])
def test_docker_keeps_unchanged_verified_hosts_when_one_is_removed(monkeypatch, mode):
    def listing(*hosts):
        return [_server_domain(host, "NATIVE_DOCKER") for host in hosts]

    docker = get_cache_path("acme", API_HOST, require_verified=True)
    write_cache(docker, "acme", listing("keep.example", "removed.example"))
    earlier = time.time() - 60
    os.utime(docker, (earlier, earlier))
    write_cache(
        get_cache_path("acme", API_HOST), "acme", listing("keep.example", "new.example")
    )

    def lookup(workspace, *, credential, config, require_strict):
        assert require_strict and mode != "offline"
        if mode == "unavailable":
            raise ApiException(status=0)
        return listing("keep.example", "new.example")

    monkeypatch.setattr("cloudsmith_cli.core.api.workspaces.list_domains", lookup)
    hosts = get_format_domains(
        "acme",
        BackendKind.DOCKER,
        api_host=API_HOST,
        strict=True,
        tls={"ssl_verify": mode != "offline", "ssl_verify_strict": True},
    )
    assert hosts == (
        ["keep.example", "new.example"] if mode == "verified" else ["keep.example"]
    )


def test_ordinary_refresh_cannot_restore_revoked_docker_access(monkeypatch):
    docker = get_cache_path("acme", API_HOST, require_verified=True)
    ordinary = get_cache_path("acme", API_HOST)
    keep = _server_domain("keep.example", "NATIVE_DOCKER")
    revoked = _server_domain("revoked.example", "NATIVE_DOCKER")
    write_cache(docker, "acme", [keep, revoked])
    earlier = time.time() - 60
    os.utime(docker, (earlier, earlier))
    original_mtime = docker.stat().st_mtime_ns
    original_time = json.loads(docker.read_text())["cached_at"]
    # No Docker invocation between these two ordinary refreshes.
    write_cache(ordinary, "acme", [keep])
    write_cache(ordinary, "acme", [keep, revoked])
    assert docker.stat().st_mtime_ns == original_mtime
    assert json.loads(docker.read_text())["cached_at"] == original_time
    relaxed = DomainTLS(ssl_verify=False, ssl_verify_strict=False)
    assert get_format_domains(
        "acme", BackendKind.DOCKER, api_host=API_HOST, tls=relaxed
    ) == ["keep.example"]

    def refresh(workspace, *, credential, config, require_strict):
        assert require_strict
        return [keep, revoked]

    monkeypatch.setattr("cloudsmith_cli.core.api.workspaces.list_domains", refresh)
    assert get_format_domains("acme", BackendKind.DOCKER, api_host=API_HOST) == [
        "keep.example",
        "revoked.example",
    ]
    assert get_format_domains(
        "acme", BackendKind.DOCKER, api_host=API_HOST, tls=relaxed
    ) == ["keep.example", "revoked.example"]


@pytest.mark.parametrize("second_is_docker", [False, True])
def test_superseded_domain_lookup_cannot_return_or_write_older_hosts(
    monkeypatch, second_is_docker
):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    started, release, waiting, newer = (Event() for _ in range(4))

    def lookup(workspace, *, credential, config, require_strict):
        if not started.is_set():
            started.set()
            assert release.wait(5)
            return [_server_domain("old.example", "NATIVE_DOCKER")]
        newer.set()
        return []

    def refresh():
        waiting.set()
        return get_workspace_domains(
            "acme", api_host=API_HOST, refresh=True, require_verified=second_is_docker
        )

    monkeypatch.setattr("cloudsmith_cli.core.api.workspaces.list_domains", lookup)
    with ThreadPoolExecutor(2) as pool:
        first = pool.submit(
            get_format_domains,
            "acme",
            BackendKind.DOCKER,
            api_host=API_HOST,
            refresh=True,
        )
        assert started.wait(5)
        second = pool.submit(refresh)
        try:
            assert waiting.wait(5)
            assert newer.wait(2)
            assert second.result(timeout=2) == []
        finally:
            release.set()
        assert first.result() == []
    assert not read_cache(get_cache_path("acme", API_HOST, require_verified=True))


def test_strict_docker_refresh_also_updates_ordinary_domains(monkeypatch):
    old = _server_domain("old.example", "NATIVE_NPM")
    write_cache(get_cache_path("acme", API_HOST), "acme", [old])
    calls = []

    def lookup(workspace, *, credential, config, require_strict):
        calls.append(require_strict)
        return [_server_domain("new.example", "NATIVE_NPM")]

    monkeypatch.setattr("cloudsmith_cli.core.api.workspaces.list_domains", lookup)
    assert (
        get_format_domains("acme", BackendKind.DOCKER, api_host=API_HOST, refresh=True)
        == []
    )
    assert get_format_domains("acme", BackendKind.NPM, api_host=API_HOST) == [
        "new.example"
    ]
    assert [d.host for d in get_workspace_domains("acme", api_host=API_HOST)] == [
        "new.example"
    ]
    assert calls == [True]


@pytest.mark.parametrize("strict_lookup", [False, True])
@pytest.mark.parametrize("can_remove", [False, True])
def test_refresh_invalidates_unwritable_cache(
    monkeypatch, caplog, strict_lookup, can_remove
):
    from pathlib import Path
    from ....credential_helpers import domains

    docker = get_cache_path("acme", API_HOST, require_verified=True)
    write_cache(docker, "acme", [_server_domain("old.example", "NATIVE_DOCKER")])
    write = domains.atomic_write_json
    unlink = Path.unlink

    def fail_docker_write(path, data, **kwargs):
        if path == docker:
            raise OSError("disk full")
        write(path, data, **kwargs)

    def remove(path, **kwargs):
        if path == docker and not can_remove:
            raise PermissionError("read only")
        unlink(path, **kwargs)

    monkeypatch.setattr(domains, "atomic_write_json", fail_docker_write)
    monkeypatch.setattr(Path, "unlink", remove)
    monkeypatch.setattr(
        "cloudsmith_cli.core.api.workspaces.list_domains", lambda *a, **k: []
    )
    assert (
        get_workspace_domains(
            "acme", api_host=API_HOST, refresh=True, require_verified=strict_lookup
        )
        == []
    )
    assert docker.exists() is not can_remove
    assert ("may still authorize removed registries" in caplog.text) is not can_remove
    assert read_cache(get_cache_path("acme", API_HOST)) == []
    relaxed = DomainTLS(ssl_verify=False, ssl_verify_strict=False)
    assert not get_format_domains(
        "acme", BackendKind.DOCKER, api_host=API_HOST, tls=relaxed
    )
    # An ordinary listing cannot undo the recorded revocation.
    old = [_server_domain("old.example", "NATIVE_DOCKER")]
    write_cache(get_cache_path("acme", API_HOST), "acme", old)
    assert not get_format_domains(
        "acme", BackendKind.DOCKER, api_host=API_HOST, tls=relaxed
    )
    monkeypatch.setattr(domains, "atomic_write_json", write)
    write_cache(docker, "acme", old)
    assert get_format_domains(
        "acme", BackendKind.DOCKER, api_host=API_HOST, tls=relaxed
    ) == ["old.example"]


@pytest.mark.windows
@pytest.mark.parametrize(
    "first,second", [("a.b", "a_b"), ("Acme", "acme"), ("a/b", "a:b")]
)
def test_domain_cache_and_lock_use_exact_workspace_name(first, second):
    ordinary = get_cache_path(first, API_HOST)
    docker = get_cache_path(first, API_HOST, require_verified=True)
    other = get_cache_path(second, API_HOST)
    other_docker = get_cache_path(second, API_HOST, require_verified=True)
    write_cache(docker, first, [_server_domain("private.example", "NATIVE_DOCKER")])
    relaxed = DomainTLS(ssl_verify=False, ssl_verify_strict=False)
    assert not get_format_domains(
        second, BackendKind.DOCKER, api_host=API_HOST, tls=relaxed
    )
    assert read_cache(other) is None
    write_cache(other, second, [])
    assert get_format_domains(
        first, BackendKind.DOCKER, api_host=API_HOST, tls=relaxed
    ) == ["private.example"]
    assert ordinary.name != other.name and docker.name != other_docker.name
    assert {path.stem for path in ordinary.parent.glob("*.lock")} == {
        ordinary.stem,
        other.stem,
    }
    assert docker.name == f"{ordinary.stem}.docker.json"


@pytest.mark.parametrize("configure", [True, False])
@httpretty.activate(allow_net_connect=False)
def test_domain_request_uses_the_config_that_selected_its_cache(monkeypatch, configure):
    from ....core.api import workspaces

    other = "https://other.example.com"
    initialise_api(host=API_HOST)
    original = workspaces.list_domains

    def changed_defaults(*args, **kwargs):
        # Another command configures the SDK before the domain request starts.
        initialise_api(host=other, ssl_verify=False)
        return original(*args, **kwargs)

    monkeypatch.setattr(workspaces, "list_domains", changed_defaults)
    for host in (API_HOST, other):
        httpretty.register_uri(
            httpretty.GET, f"{host}/v2/workspaces/acme/domains/", body='{"results": []}'
        )
    get_workspace_domains(
        "acme",
        api_host=API_HOST,
        credential=CredentialResult(api_key="dummy", source_name="test"),
        require_verified=True,
        configure_api=configure,
        strict=True,
    )
    assert httpretty.last_request().headers["Host"] == "api.cloudsmith.io"
    assert read_cache(get_cache_path("acme", API_HOST, require_verified=True)) == []
    assert read_cache(get_cache_path("acme", other, require_verified=True)) is None


def test_cached_docker_lookup_does_not_wait_for_refresh(monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    started, release = Event(), Event()
    docker = get_cache_path("acme", API_HOST, require_verified=True)
    write_cache(docker, "acme", [_server_domain("cached.example", "NATIVE_DOCKER")])

    def slow(*args, **kwargs):
        started.set()
        assert release.wait(5)
        return []

    monkeypatch.setattr("cloudsmith_cli.core.api.workspaces.list_domains", slow)
    with ThreadPoolExecutor(2) as pool:
        refresh = pool.submit(
            get_format_domains,
            "acme",
            BackendKind.DOCKER,
            api_host=API_HOST,
            refresh=True,
        )
        try:
            assert started.wait(2)
            pull = pool.submit(
                get_format_domains, "acme", BackendKind.DOCKER, api_host=API_HOST
            )
            assert pull.result(timeout=2) == ["cached.example"]
        finally:
            release.set()
        assert refresh.result() == []
    assert read_cache(docker) == []


def test_concurrent_docker_requests_share_a_cold_lookup(monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    started, release, duplicate, waiting = (Event() for _ in range(4))

    def lookup(*args, **kwargs):
        if started.is_set():
            duplicate.set()
        started.set()
        assert release.wait(5)
        return [_server_domain("cached.example", "NATIVE_DOCKER")]

    def pull():
        if started.is_set():
            waiting.set()
        return get_format_domains("acme", BackendKind.DOCKER, api_host=API_HOST)

    monkeypatch.setattr("cloudsmith_cli.core.api.workspaces.list_domains", lookup)
    with ThreadPoolExecutor(2) as pool:
        first = pool.submit(pull)
        assert started.wait(2)
        second = pool.submit(pull)
        try:
            assert waiting.wait(2)
            assert not duplicate.wait(0.25)
        finally:
            release.set()
        assert first.result() == second.result() == ["cached.example"]
    assert not duplicate.is_set()


@pytest.mark.parametrize("require_verified", [True, False])
@pytest.mark.parametrize("bad_page", [1, 2])
@pytest.mark.parametrize(
    "body",
    [
        "{}",
        "[]",
        '{"results": null}',
        '{"results": {}}',
        '{"results": [null]}',
        '{"results": [{"domain_type":"NATIVE_DOCKER","domain_scope":"GLOBAL"}]}',
        '{"results": [{"domain_name":"registry.example","domain_type":"   ","domain_scope":"GLOBAL"}]}',
        '{"results": [{"domain_name":"registry.example","domain_type":"NATIVE_DOCKER","domain_scope":1}]}',
        "invalid",
    ],
)
@httpretty.activate(allow_net_connect=False)
def test_incomplete_listing_preserves_both_caches(require_verified, bad_page, body):
    """A malformed response on any page cannot revoke an existing registry."""
    docker = get_cache_path("acme", API_HOST, require_verified=True)
    write_cache(docker, "acme", [_server_domain("existing.example", "NATIVE_DOCKER")])
    before = {p: p.read_bytes() for p in (docker, get_cache_path("acme", API_HOST))}
    url = f"{API_HOST}/v2/workspaces/acme/domains/"

    def respond(request, uri, headers):
        if bad_page == 2 and "page=2" not in uri:
            headers["Link"] = f'<{url}?page=2>; rel="next"'
            return (
                200,
                headers,
                json.dumps(
                    {"results": [_server_domain("new.example", "NATIVE_DOCKER")]}
                ),
            )
        return 200, headers, body

    httpretty.register_uri(httpretty.GET, url, body=respond)
    with pytest.raises(ApiException, match="domain listing"):
        get_workspace_domains(
            "acme",
            api_host=API_HOST,
            refresh=True,
            strict=True,
            require_verified=require_verified,
        )
    assert len(httpretty.latest_requests()) == bad_page
    assert {p: p.read_bytes() for p in before} == before


@pytest.mark.parametrize(
    "loss", ["deleted", "corrupt", "missing_revocations", "unreadable_docker"]
)
def test_ordinary_refresh_cannot_repair_lost_docker_revocations(monkeypatch, loss):
    from ....credential_helpers import domains

    docker = get_cache_path("acme", API_HOST, require_verified=True)
    ordinary = get_cache_path("acme", API_HOST)
    records = [
        _server_domain(host, "NATIVE_DOCKER")
        for host in ("keep.example", "revoked.example")
    ]
    write_cache(docker, "acme", records)
    # Simulate the case where a revocation was only persisted in the companion.
    replace = domains._replace_or_invalidate

    def write_ordinary(path, data, **kwargs):
        return path != docker and replace(path, data, **kwargs)

    relaxed = DomainTLS(ssl_verify=False, ssl_verify_strict=False)

    def cached():
        return get_format_domains(
            "acme", BackendKind.DOCKER, api_host=API_HOST, tls=relaxed
        )

    with monkeypatch.context() as patch_cache:
        patch_cache.setattr(domains, "_replace_or_invalidate", write_ordinary)
        write_cache(ordinary, "acme", records[:1])
        assert cached() == ["keep.example"]
        if loss == "deleted":
            ordinary.unlink()
        elif loss == "corrupt":
            ordinary.write_bytes(b"{")
        elif loss == "missing_revocations":
            data = json.loads(ordinary.read_text())
            del data["revoked_hosts"]
            ordinary.write_text(json.dumps(data))
        else:
            read = domains._read_cache_data
            patch_cache.setattr(
                domains,
                "_read_cache_data",
                lambda path: None if path == docker else read(path),
            )
        write_cache(ordinary, "acme", records)
    assert cached() == []
    write_cache(ordinary, "acme", records)
    assert cached() == []
    write_cache(docker, "acme", records)
    assert cached() == ["keep.example", "revoked.example"]


@pytest.mark.parametrize("prior", ["cold", "warm", "revoked"])
def test_failed_reservation_only_allows_verified_survivors(monkeypatch, prior):
    from ....credential_helpers import domains

    keep = _server_domain("keep.example", "NATIVE_DOCKER")
    if prior != "cold":
        write_cache(
            get_cache_path("acme", API_HOST, require_verified=True),
            "acme",
            [keep, _server_domain("removed.example", "NATIVE_DOCKER")],
        )
    if prior == "revoked":
        write_cache(get_cache_path("acme", API_HOST), "acme", [keep])

    monkeypatch.setattr(domains, "_begin_lookup", lambda path: None)
    monkeypatch.setattr(
        "cloudsmith_cli.core.api.workspaces.list_domains",
        lambda *args, **kwargs: pytest.fail("unreserved request"),
    )
    expected = {
        "cold": [],
        "warm": ["keep.example", "removed.example"],
        "revoked": ["keep.example"],
    }
    assert (
        get_format_domains("acme", BackendKind.DOCKER, api_host=API_HOST)
        == expected[prior]
    )


def test_ordinary_lookup_uses_valid_cache_on_read_only_mount():
    write_cache(
        get_cache_path("acme", API_HOST),
        "acme",
        [_server_domain("npm.example", "NATIVE_NPM")],
    )
    with (
        patch("filelock.FileLock.acquire", side_effect=PermissionError("read-only")),
        patch("cloudsmith_cli.core.api.workspaces.list_domains") as lookup,
    ):
        hosts = get_format_domains("acme", BackendKind.NPM, api_host=API_HOST)
    lookup.assert_not_called()
    assert hosts == ["npm.example"]


@pytest.mark.parametrize(
    "state", ["warm", "revoked", "expired", "restored", "missing", "refresh"]
)
def test_docker_read_only_cache_validates_both_files(monkeypatch, state):
    import filelock
    from ....credential_helpers import domains

    docker = get_cache_path("acme", API_HOST, require_verified=True)
    ordinary = get_cache_path("acme", API_HOST)
    keep = _server_domain("keep.example", "NATIVE_DOCKER")
    write_cache(
        docker, "acme", [keep, _server_domain("removed.example", "NATIVE_DOCKER")]
    )
    if state == "revoked":
        write_cache(ordinary, "acme", [keep])
    elif state == "expired":
        os.utime(docker, (0, 0))
    elif state == "restored":
        # Restoring a backup gives an old verified snapshot a fresh mtime.
        data = json.loads(docker.read_text())
        data["cached_at"] = time.time() - domains.CACHE_TTL_SECONDS
        docker.write_text(json.dumps(data))
    elif state == "missing":
        ordinary.unlink()

    def read_only(*args, **kwargs):
        raise PermissionError("read-only cache")

    monkeypatch.setattr(filelock.FileLock, "acquire", read_only)
    monkeypatch.setattr(
        "cloudsmith_cli.core.api.workspaces.list_domains",
        lambda *args, **kwargs: pytest.fail("unreserved request"),
    )
    if state == "refresh":
        with pytest.raises(domains.DomainRefreshError):
            get_format_domains(
                "acme", BackendKind.DOCKER, api_host=API_HOST, refresh=True, strict=True
            )
        return
    expected = {
        "warm": ["keep.example", "removed.example"],
        "revoked": ["keep.example"],
    }
    assert get_format_domains(
        "acme", BackendKind.DOCKER, api_host=API_HOST
    ) == expected.get(state, [])


def test_docker_read_only_cache_rechecks_concurrent_revocation(monkeypatch):
    import filelock
    from ....credential_helpers import domains

    docker = get_cache_path("acme", API_HOST, require_verified=True)
    ordinary = get_cache_path("acme", API_HOST)
    keep = _server_domain("keep.example", "NATIVE_DOCKER")
    write_cache(
        docker, "acme", [keep, _server_domain("removed.example", "NATIVE_DOCKER")]
    )
    read = domains._read_cache_data
    revoked = False

    def read_only(*args, **kwargs):
        raise PermissionError("read-only mount")

    def read_then_revoke(path):
        nonlocal revoked
        data = read(path)
        if path == ordinary and not revoked:
            revoked = True
            # A writer on a different mount records a revocation while the
            # read-only client is still processing the old companion.
            assert data is not None
            data_new = dict(data, revoked_hosts=["removed.example"])
            domains.atomic_write_json(path, data_new)
        return data

    monkeypatch.setattr(filelock.FileLock, "acquire", read_only)
    monkeypatch.setattr(domains, "_read_cache_data", read_then_revoke)
    assert get_format_domains("acme", BackendKind.DOCKER, api_host=API_HOST) == [
        "keep.example"
    ]
    assert revoked


@pytest.mark.parametrize("newer", ["api_error", "no_write", "invalidated", "pending"])
def test_only_published_or_invalidated_results_supersede_a_docker_refresh(
    monkeypatch, newer
):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event
    from ....credential_helpers import domains

    docker = get_cache_path("acme", API_HOST, require_verified=True)
    old = _server_domain("removed.example", "NATIVE_DOCKER")
    new = _server_domain("new.example", "NATIVE_DOCKER")
    write_cache(docker, "acme", [old])
    started, second, release, finish = (Event() for _ in range(4))

    def lookup(*args, **kwargs):
        if not started.is_set():
            started.set()
            assert release.wait(5)
            return []
        second.set()
        if newer == "pending":
            assert finish.wait(5)
        if newer == "api_error":
            raise ApiException(status=503)
        return [new]

    def refresh():
        return get_format_domains(
            "acme", BackendKind.DOCKER, api_host=API_HOST, refresh=True, strict=True
        )

    monkeypatch.setattr("cloudsmith_cli.core.api.workspaces.list_domains", lookup)
    with ThreadPoolExecutor(2) as pool:
        first = pool.submit(refresh)
        try:
            assert started.wait(2)
            with monkeypatch.context() as later:
                if newer == "no_write":
                    later.setattr(domains, "_write_cache", lambda *args: False)
                elif newer == "invalidated":
                    write = domains.atomic_write_json

                    def fail_cache(path, data, **kwargs):
                        if path.suffix == ".json":
                            raise OSError("disk full")
                        write(path, data, **kwargs)

                    later.setattr(domains, "atomic_write_json", fail_cache)
                other = pool.submit(refresh)
                assert second.wait(2)
                if newer != "pending":
                    error = (
                        ApiException
                        if newer == "api_error"
                        else domains.DomainRefreshError
                    )
                    with pytest.raises(error):
                        other.result(timeout=2)
            release.set()
            if newer == "invalidated":
                with pytest.raises(domains.DomainRefreshError, match="superseded"):
                    first.result(timeout=2)
                assert read_cache(docker) is None
            else:
                assert first.result(timeout=2) == []
                assert read_cache(docker) == []
            if newer == "pending":
                finish.set()
                assert other.result(timeout=2) == ["new.example"]
                cached = read_cache(docker)
                assert cached is not None
                assert [entry.host for entry in cached] == ["new.example"]
        finally:
            release.set()
            finish.set()


@pytest.mark.parametrize("cycle", ["self", "previous", "fragment"])
@httpretty.activate(allow_net_connect=False)
def test_domain_pagination_cycle_releases_cold_lock_without_publishing(cycle):
    url = f"{API_HOST}/v2/workspaces/acme/domains/"
    page = f"{url}?page=2"
    partial = _server_domain("partial.example", "NATIVE_DOCKER")
    calls = []

    def respond(request, uri, headers):
        calls.append(uri)
        if len(calls) > 2:
            return (
                200,
                headers,
                json.dumps(
                    {"results": [_server_domain("retry.example", "NATIVE_DOCKER")]}
                ),
            )
        link = page
        if len(calls) == 2:
            link = {"self": page, "previous": url, "fragment": page + "#part"}[cycle]
        headers["Link"] = f'<{link}>; rel="next"'
        return 200, headers, json.dumps({"results": [partial]})

    httpretty.register_uri(httpretty.GET, url, body=respond)
    with pytest.raises(ApiException, match="repeated domain pagination"):
        get_format_domains("acme", BackendKind.DOCKER, api_host=API_HOST, strict=True)
    assert len(calls) == 2
    assert not get_cache_path("acme", API_HOST, require_verified=True).exists()
    assert not get_cache_path("acme", API_HOST).exists()
    assert get_format_domains("acme", BackendKind.DOCKER, api_host=API_HOST) == [
        "retry.example"
    ]
    assert len(calls) == 3
