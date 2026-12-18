# Copyright 2026 Cloudsmith Ltd
# /// script
# requires-python = ">=3.11"
# dependencies = ["requests==2.34.2"]
# ///
"""Ask Dependabot to recreate a pull request until it accepts the command.

Dependabot can ignore a command without a reply. It accepts a command with a
thumbs-up reaction on the comment.
"""

import os
import time

import requests

ATTEMPTS = 5
ACCEPT_WAIT_SECONDS = 120
POLL_SECONDS = 10


def issue_url():
    api_url = os.environ.get("GITHUB_API_URL", "https://api.github.com")
    return f"{api_url}/repos/{os.environ['GITHUB_REPOSITORY']}/issues/{os.environ['PR_NUMBER']}"


def post_recreate(session):
    response = session.post(
        f"{issue_url()}/comments", json={"body": "@dependabot recreate"}, timeout=30
    )
    response.raise_for_status()
    return response.json()["url"]


def is_accepted(session, comment_url):
    response = session.get(f"{comment_url}/reactions", timeout=30)
    response.raise_for_status()
    return any(
        reaction["user"]["login"] == "dependabot[bot]" and reaction["content"] == "+1"
        for reaction in response.json()
    )


def wait_for_acceptance(session, comment_url):
    deadline = time.monotonic() + ACCEPT_WAIT_SECONDS
    while time.monotonic() < deadline:
        time.sleep(POLL_SECONDS)
        if is_accepted(session, comment_url):
            return True
    return False


def main():
    session = requests.Session()
    session.headers["Authorization"] = f"Bearer {os.environ['GH_TOKEN']}"
    for attempt in range(1, ATTEMPTS + 1):
        comment_url = post_recreate(session)
        if wait_for_acceptance(session, comment_url):
            print(f"Dependabot accepted the command on attempt {attempt}")
            return
        print(f"Dependabot did not accept the command on attempt {attempt}")
    raise SystemExit(f"Dependabot did not accept the command in {ATTEMPTS} attempts")


if __name__ == "__main__":
    main()
