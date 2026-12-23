# Contributing

Please refer to Cloudsmith's standard guide on [Open-Source Contributing](https://docs.cloudsmith.com/resources/contributing).


## Contributor License Agreement

By making any contributions to Cloudsmith Ltd projects you agree to be bound by the terms of the Cloudsmith Ltd [Contributor License Agreement](https://docs.cloudsmith.com/resources/contributor-license-agreement).


## Development Environment

The basic requirements are:
- Any [current version](https://endoflife.date/python) of Python.
- The ability to install PyPI packages (preferably in a virtual environment).

All dependencies are declared in [pyproject.toml](./pyproject.toml): production deps under `[project.dependencies]`, with development, binary-build, and release tooling in dependency groups. Exact versions are locked in [uv.lock](./uv.lock).

For most purposes you just want [uv](https://docs.astral.sh/uv/): `uv sync --locked --group dev` creates a virtual environment with the project (editable) and all dev dependencies installed.

Our [direnv config](./.envrc) file codifies the development environment setup which we use internally. It installs the Python, uv and [Entire](https://entire.io) versions pinned in [mise.toml](./mise.toml). Install [mise](https://mise.jdx.dev) and [direnv](https://direnv.net), then allow both once:

```bash
mise trust && direnv allow
```

If you can read the private checkpoint repository, `.envrc` also turns on Entire and installs its Brain plugin. Build this repository's brain and pull its shared memories once with `entire brain setup && entire brain connect`. To record Codex sessions, trust this project in Codex. Then approve the Entire hooks when Codex asks, or with `/hooks`. Approve them again after an Entire upgrade changes them.

## Coding Conventions

Please ensure code conforms to [PEP-8](https://www.python.org/dev/peps/pep-0008/) and [PEP-257](https://www.python.org/dev/peps/pep-0257/).


## Feature gates

Merge unfinished or upcoming features to `master` behind a version gate, so they ship in every build but stay hidden until the release that includes them:

```python
from cloudsmith_cli.cli.feature_gate import gate, gate_option


@gate(since="1.33")  # above the command decorator
@main.command()
@gate_option(
    "--fast", since="1.34", until="2.0", is_flag=True
)  # replaces @click.option
def frobnicate(fast): ...
```

The range is `since <= version < until` on major and minor only, and either bound is optional. While a gate is closed the command or option is missing from help and shell completion, and using it fails with click's "No such command" or "No such option". A gated option's callback parameter still receives the option's default, so the signature does not change. A closed option also ignores its environment variable and config key.

A build between two tags reports a development version of the previous release (for example `1.32.1.dev3` after `v1.32.0`), so a feature gated `since="1.33"` stays hidden on `master` until you tag `v1.33.0`. To use or test it earlier, set `CLOUDSMITH_FEATURE_VERSION=1.33`. In tests, set the same variable and call `feature_gate.reset_cache()` if you patch the build version.

## Early access

Put `@early_access.mark()` above a command or group decorator. A group mark covers all descendants. Replace `@click.option` with `@early_access.option` for one flag or option. To mark only one choice, use `@early_access.value` with the Click parameter name and the selected string.

```python
from cloudsmith_cli.cli import early_access


@early_access.mark()
@main.command()
def example(): ...


@early_access.value("layout", "wide")
@main.command()
@early_access.option("--fast", is_flag=True, help="Skip slow checks.")
@click.option("--layout", type=click.Choice(["standard", "wide"]))
def report(fast, layout): ...
```

The decorators label help and warn once per feature. The warning uses the canonical command path or option spelling. Pass `what="Report export"` to override the displayed name. For commands that always write JSON or speak a protocol, set `machine_readable=True` on their command decorator.

Record the feature under **Added** in `CHANGELOG.md`. Each tagged release attaches an automatically generated `early-access.json` mapping each declaration to its first release tag. The release workflow checks GitHub publication dates and blocks a release on or after the [six-month deadline](./VERSIONING.md#early-access) in UTC. A closed feature gate postpones tracking until the feature ships. Aliases and warning text do not affect the date. Renaming a command path, option or choice starts a new entry.

Decide before tagging the release. To graduate a feature, delete its mark or value decorator, or change `early_access.option` back to `click.option` and remove any `what` override. Otherwise remove the feature. Update the changelog in either case.

## Releasing

To make a new release for `cloudsmith-cli`:

The git tag is the version: setuptools-scm reads it when the package is built, so there is no version file to bump. Choose the version with the breaking change reference in [VERSIONING.md](./VERSIONING.md), then tag the release commit on `master` and push the tag:

```
$ git tag v<major>.<minor>.<patch>
$ git push origin v<major>.<minor>.<patch>
```

Pushing the tag starts the release workflow, which fails unless the built version equals the tag. Tagged releases queue one at a time through publication so each run can read the previous early access inventory. A pending approval holds up later tags. A versioned GitHub draft from another tag also blocks a release, even if it has no early access features, because its files may already be public. Retrying the same tag is allowed.

The workflow checks deadlines again after the `release` environment approves the PyPI job, immediately before the first public upload. If validation expires while waiting, decide on the overdue features and tag a corrected version. The GitHub draft remains unpublished. Cloudsmith and container publishing wait for PyPI to succeed.

If a later publisher fails, use **Re-run failed jobs** on the same workflow run so the remaining jobs can finish the approved version, even after midnight UTC. If PyPI itself fails after a partial upload, check which files are public. Before the deadline, retry the failed job to upload missing files. Once the deadline passes, reconcile the partial publication and its first-shipped history before shipping a corrected version with a new tag. Do not delete a draft to bypass the check if any files are public. If no files were published, remove the abandoned draft before starting the corrected release. Never move a published tag.

Between tags, a build reports a development version such as `1.32.1.dev3+g1a2b3c4`. Reinstall (`uv sync`) after new commits or tags to refresh it.

Please ensure that [CHANGELOG.md](./CHANGELOG.md) is updated appropriately with each release.


## Need Help?

See the section for raising a question in the [Contributing Guide](https://docs.cloudsmith.com/resources/contributing).
