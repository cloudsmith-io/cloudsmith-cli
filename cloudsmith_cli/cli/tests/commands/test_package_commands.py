import json
import time

import pytest

from ....core.api.files import CHUNK_SIZE
from ...commands.package import package
from ...commands.push import push
from ..utils import eventually, random_str


def assert_listed_packages(runner, org_repo, count):
    """List the packages, assert that there are *count* of them, and return them."""
    result = runner.invoke(
        package, args=["list", org_repo, "-F", "json"], catch_exceptions=False
    )
    payload = json.loads(result.output)
    assert "data" in payload, result.output
    assert len(payload["data"]) == count
    return payload["data"]


@pytest.mark.usefixtures("set_api_key_env_var", "set_api_host_env_var")
@pytest.mark.integration
@pytest.mark.parametrize(
    "filesize",
    [
        1,  # A tiny file that will be uploaded using python bindings as a one-off post.
        CHUNK_SIZE * 3,  # A large file that will be uploaded to S3 in multiple chunks.
    ],
)
def test_push_and_delete_raw_package(
    runner, organization, tmp_repository, tmp_path, filesize
):
    # List packages again - should be empty.
    org_repo = f"{organization}/{tmp_repository['slug']}"
    eventually(lambda: assert_listed_packages(runner, org_repo, 0))

    # Create a file of the requested size.
    pkg_file = tmp_path / f"{random_str()}.txt"
    with open(pkg_file, "wb") as f:
        # Fill the file with null bytes.
        f.truncate(filesize)

    # Push it to cloudsmith as a raw package using the push command.
    runner.invoke(
        push, args=["raw", org_repo, str(pkg_file.resolve())], catch_exceptions=False
    )

    # List packages, check that it is there.
    data = eventually(lambda: assert_listed_packages(runner, org_repo, 1))
    small_file_data = data[0]
    assert small_file_data["filename"] == pkg_file.name

    # List packages with --page-all flag
    result = runner.invoke(
        package, args=["list", org_repo, "--page-all"], catch_exceptions=False
    )
    assert "Getting list of packages ... OK" in result.output
    assert "Results: 1 package retrieved" in result.output

    # Wait for the package to sync.
    org_repo_package = f"{org_repo}/{small_file_data['slug']}"
    for _ in range(10):
        time.sleep(5)
        result = runner.invoke(
            package, args=["view", org_repo_package], catch_exceptions=False
        )
        if "Fully Synchronised" in result.output:
            break
    else:
        raise TimeoutError("Test timed out waiting for package sync")

    # Delete the package.
    runner.invoke(
        package,
        args=["delete", "--allow-package-deletion", org_repo_package],
        catch_exceptions=False,
    )

    # Wait for package deletion to take effect.
    for _ in range(10):
        time.sleep(5)
        result = runner.invoke(
            package, args=["view", org_repo_package], catch_exceptions=False
        )
        if "status: 404 - Not Found" in result.output:
            break
    else:
        raise TimeoutError("Test timed out waiting for package deletion")

    # List packages again - should be empty.
    eventually(lambda: assert_listed_packages(runner, org_repo, 0))


@pytest.mark.usefixtures("set_api_key_env_var", "set_api_host_env_var")
@pytest.mark.integration
def test_list_packages_with_sort(runner, organization, tmp_repository, tmp_path):
    """Test listing packages with different sort options."""
    org_repo = f"{organization}/{tmp_repository['slug']}"

    # Create and push two packages with different names
    for name in ["aaa", "zzz"]:
        pkg_file = tmp_path / f"{name}.txt"
        with open(pkg_file, "wb") as f:
            f.write(b"test content")

        runner.invoke(
            push,
            args=["raw", org_repo, str(pkg_file.resolve())],
            catch_exceptions=False,
        )

        # Wait for package to sync
        result = runner.invoke(
            package, args=["list", org_repo, "-F", "json"], catch_exceptions=False
        )
        data = json.loads(result.output)["data"]
        pkg_slug = next(pkg["slug"] for pkg in data if pkg["filename"] == pkg_file.name)
        org_repo_package = f"{org_repo}/{pkg_slug}"

        for _ in range(10):
            time.sleep(5)
            result = runner.invoke(
                package, args=["view", org_repo_package], catch_exceptions=False
            )
            if "Fully Synchronised" in result.output:
                break
        else:
            raise TimeoutError("Test timed out waiting for package sync")

    # Test ascending sort by name
    result = runner.invoke(
        package,
        args=["list", org_repo, "--sort", "name", "-F", "json"],
        catch_exceptions=False,
    )
    data = json.loads(result.output)["data"]
    assert len(data) == 2
    assert data[0]["filename"] == "aaa.txt"
    assert data[1]["filename"] == "zzz.txt"

    # Test descending sort by name
    result = runner.invoke(
        package,
        args=["list", org_repo, "--sort", "-name", "-F", "json"],
        catch_exceptions=False,
    )
    data = json.loads(result.output)["data"]
    assert len(data) == 2
    assert data[0]["filename"] == "zzz.txt"
    assert data[1]["filename"] == "aaa.txt"

    # Test sort by date (newest first)
    result = runner.invoke(
        package,
        args=["list", org_repo, "--sort", "-date", "-F", "json"],
        catch_exceptions=False,
    )
    data = json.loads(result.output)["data"]
    assert len(data) == 2
    assert data[0]["filename"] == "zzz.txt"  # Last uploaded
    assert data[1]["filename"] == "aaa.txt"  # First uploaded

    # Cleanup - delete both packages
    for pkg in data:
        org_repo_package = f"{org_repo}/{pkg['slug']}"
        runner.invoke(
            package,
            args=["delete", "--allow-package-deletion", org_repo_package],
            catch_exceptions=False,
        )

        # Wait for deletion
        for _ in range(10):
            time.sleep(5)
            result = runner.invoke(
                package, args=["view", org_repo_package], catch_exceptions=False
            )
            if "status: 404 - Not Found" in result.output:
                break
        else:
            raise TimeoutError("Test timed out waiting for package deletion")
