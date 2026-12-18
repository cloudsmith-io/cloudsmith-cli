# Copyright 2026 Cloudsmith Ltd
"""Block a release when a marked feature reaches six calendar months."""

import calendar
import json
import os
import re
import subprocess
from datetime import UTC, date, datetime
from pathlib import Path

import click

from cloudsmith_cli.cli import early_access
from cloudsmith_cli.cli.commands.main import main


def features(command, path="cloudsmith", parent=None):
    """Track callable features, including commands hidden from help."""
    ctx = click.Context(command, parent=parent, info_name=command.name)
    if command.early_access:
        yield path
    for param in command.params:
        if isinstance(param, early_access.EarlyAccessOption):
            yield f"{path} {param.spelling}"
    for choice in early_access.active_values(ctx):
        yield f"{path} {choice.spelling}"
    if isinstance(command, click.Group):
        for name in command.list_commands(ctx):
            child = command.get_command(ctx, name)
            if child is not None and child.name == name:
                yield from features(child, f"{path} {name}", ctx)


def deadline(start: date) -> date:
    """Clamp to the last day when the target month is shorter."""
    year, month = divmod(start.month - 1 + 6, 12)
    last = calendar.monthrange(start.year + year, month + 1)[1]
    return date(start.year + year, month + 1, min(start.day, last))


def manifest(active, previous, published, tag, today):
    """Keep the original tag for each feature that is still in early access."""
    result = {}
    expired = []
    earliest = date.max
    for name in sorted(active):
        first = previous.get(name, tag)
        result[name] = first
        if first == tag:
            continue
        due = deadline(published[first])
        earliest = min(earliest, due)
        if today >= due:
            expired.append(f"{name} (first shipped in {first}, decision due {due})")
    if expired:
        raise SystemExit(
            "Graduate or remove these early access features before releasing:\n"
            + "\n".join(expired)
        )
    return result, earliest


def output(*args):
    return subprocess.check_output(args, text=True)


def ensure_no_other_drafts(tag):
    """Keep a partial publication from being skipped by a later release."""
    drafts = output(
        "gh",
        "api",
        "--paginate",
        "repos/{owner}/{repo}/releases?per_page=100",
        "--jq",
        ".[] | select(.draft == true) | .tag_name",
    )
    pending = sorted(
        name
        for name in drafts.splitlines()
        if name != tag and re.fullmatch(r"v\d+\.\d+\.\d+", name)
    )
    if pending:
        raise SystemExit(
            "Reconcile these draft releases before releasing another tag: "
            + ", ".join(pending)
        )


def previous_releases(tag, published):
    """Find the last published commits on all lines that merged into HEAD."""
    tags = output(
        "git",
        "tag",
        "--merged",
        "HEAD",
        "--format=%(refname:strip=2) %(objectname) %(*objectname)",
        "v*",
    )
    commits = {}
    for line in tags.splitlines():
        # The last field is the peeled commit for annotated tags, or the
        # object itself for lightweight tags.
        name, *objects = line.split()
        if name != tag and name in published:
            commits[name] = objects[-1]
    if not commits:
        return
    # Drop ancestors of another release. A feature absent from a newer
    # inventory on the same line has already graduated or been removed.
    tips = set(output("git", "merge-base", "--independent", *commits.values()).split())
    for name, commit in commits.items():
        if commit in tips:
            yield name


def history(tag):
    """Reconcile the earliest first release across merged release lines."""
    rows = output(
        "gh",
        "api",
        "--paginate",
        "repos/{owner}/{repo}/releases?per_page=100",
        "--jq",
        ".[] | select(.draft == false and .prerelease == false) | [.tag_name, .published_at] | @tsv",
    )
    published = {}
    for line in rows.splitlines():
        name, timestamp = line.split("\t")
        if re.fullmatch(r"v\d+\.\d+\.\d+", name):
            published[name] = datetime.fromisoformat(timestamp).astimezone(UTC).date()

    combined = {}
    for previous in previous_releases(tag, published):
        # Releases before this check existed have no manifest. For later
        # releases a missing asset must fail the check, never reset the clock.
        if not output(
            "git",
            "ls-tree",
            "--name-only",
            previous,
            "--",
            ".github/scripts/check_early_access.py",
        ):
            continue
        data = output(
            "gh", "release", "download", previous, "-p", "early-access.json", "-O", "-"
        )
        for name, first in json.loads(data).items():
            if first not in published:
                raise SystemExit(f"Cannot verify the first release of {name}: {first}")
            if name not in combined or published[first] < published[combined[name]]:
                combined[name] = first
    return combined, published


if __name__ == "__main__":
    release = os.environ["GITHUB_REF_NAME"]
    ensure_no_other_drafts(release)
    active = set(features(main))
    previous, published = history(release) if active else ({}, {})
    report, earliest = manifest(
        active, previous, published, release, datetime.now(UTC).date()
    )
    print(json.dumps(report, indent=2))
    inventory = Path(os.environ["RUNNER_TEMP"], "early-access.json")
    inventory.write_text(json.dumps(report) + "\n", encoding="utf-8")
    with Path(os.environ["GITHUB_OUTPUT"]).open("a", encoding="utf-8") as outputs:
        print(f"deadline={earliest}", file=outputs)
