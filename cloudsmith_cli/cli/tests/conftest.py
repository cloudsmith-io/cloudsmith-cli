import os

import click.testing
import pytest

from ...core.api.exceptions import ApiException
from ...core.api.init import initialise_api
from ...core.api.repos import create_repo, delete_repo, list_repos
from ...core.credentials.models import CredentialResult
from .utils import eventually, random_str


def _get_env_var_or_skip(key):
    """Return the environment variable value if set, otherwise skip the test."""
    value = os.environ.get(key)
    if not value:
        pytest.skip(f"{key} not provided")
    return value


@pytest.fixture()
def runner():
    """Return a CliRunner with which to run Commands."""
    return click.testing.CliRunner()


@pytest.fixture()
def username():
    """Return the PYTEST_CLOUDSMITH_USERNAME value."""
    return _get_env_var_or_skip("PYTEST_CLOUDSMITH_USERNAME")


@pytest.fixture()
def password():
    """Return the PYTEST_CLOUDSMITH_PASSWORD value."""
    return _get_env_var_or_skip("PYTEST_CLOUDSMITH_PASSWORD")


@pytest.fixture()
def api_key():
    """Return the PYTEST_CLOUDSMITH_API_KEY value."""
    return _get_env_var_or_skip("PYTEST_CLOUDSMITH_API_KEY")


@pytest.fixture()
def github_token():
    """Return the PYTEST_GITHUB_TOKEN value."""
    return _get_env_var_or_skip("PYTEST_GITHUB_TOKEN")


@pytest.fixture()
def organization():
    """Return the PYTEST_CLOUDSMITH_ORGANIZATION value.
    This is the name of the organization to use for pytest runs.
    """
    return _get_env_var_or_skip("PYTEST_CLOUDSMITH_ORGANIZATION")


@pytest.fixture()
def tmp_repository(organization, api_host, api_key):
    """Yield a temporary repository."""
    initialise_api(
        host=api_host, credential=CredentialResult(api_key=api_key, source_name="test")
    )
    repo_data = create_repo(organization, {"name": random_str()})

    def repository_is_readable():
        try:
            return list_repos(organization, repo=repo_data["slug"])
        except ApiException as exc:
            if exc.status != 404:
                raise
            raise AssertionError("The repository is not readable yet.") from exc

    try:
        eventually(repository_is_readable)
        yield repo_data
    finally:
        delete_repo(organization, repo_data["slug"])


@pytest.fixture()
def api_host():
    """Return the PYTEST_CLOUDSMITH_API_HOST value."""
    return _get_env_var_or_skip("PYTEST_CLOUDSMITH_API_HOST")


@pytest.fixture()
def set_api_host_env_var(api_host, monkeypatch):
    """Set the CLOUDSMITH_API_HOST environment variable."""
    monkeypatch.setenv("CLOUDSMITH_API_HOST", api_host)


@pytest.fixture()
def set_api_key_env_var(api_key, monkeypatch):
    """Set the CLOUDSMITH_API_KEY environment variable."""
    monkeypatch.setenv("CLOUDSMITH_API_KEY", api_key)
