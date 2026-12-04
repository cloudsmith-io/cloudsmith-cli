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


## Releasing

To make a new release for `cloudsmith-cli`:

The git tag is the version: setuptools-scm reads it when the package is built, so there is no version file to bump. Choose the version with the breaking change reference in [VERSIONING.md](./VERSIONING.md), then tag the release commit on `master` and push the tag:

```
$ git tag v<major>.<minor>.<patch>
$ git push origin v<major>.<minor>.<patch>
```

Pushing the tag starts the release workflow, which fails unless the built version equals the tag.

Between tags, a build reports a development version such as `1.32.1.dev3+g1a2b3c4`. Reinstall (`uv sync`) after new commits or tags to refresh it.

Please ensure that [CHANGELOG.md](./CHANGELOG.md) is updated appropriately with each release.


## Need Help?

See the section for raising a question in the [Contributing Guide](https://docs.cloudsmith.com/resources/contributing).
