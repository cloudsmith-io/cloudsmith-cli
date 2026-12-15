# AGENTS.md

This file provides guidance to coding agents when working with code in this repository.

## Development setup

The repo uses `mise` (`mise.toml`, `mise.lock`) to pin Python, `uv` and the Entire CLI. mise creates `.venv` with the pinned Python. `direnv` (`.envrc`) runs `mise install`, installs the project plus dev deps from the lockfile, and runs `pre-commit install`. If you don't use direnv, activate mise in your shell, then run:

```
mise install
uv sync --locked --group dev
pre-commit install
```

Entire records Claude Code and Codex sessions as checkpoints (`.entire/settings.json`, `.claude/settings.json`, `.entire/codex-hooks.json`). This repository is public, so `.entire/settings.json` turns Entire off. When you can read the private `cloudsmith-io/cloudsmith-cli-checkpoints` repository, `.envrc` turns Entire on in the untracked `.entire/settings.local.json`. Entire then pushes checkpoints only to that repository on `git push`. `.envrc` also copies `.entire/codex-hooks.json` to the untracked `.codex/hooks.json`, because Codex asks each user to review the hooks in that file. The first Claude Code session, or the first Codex session after you approve its hooks, installs Entire's git hooks.

All dependencies live in `pyproject.toml` (production under `[project.dependencies]`, tooling under the `dev`, `binary`, and `release` dependency groups); exact versions are pinned in `uv.lock`, which is what CI uses. Regenerate the lock with `uv lock` after editing deps.

Python `>=3.11` is required (CI tests 3.11–3.14). Use at least the patched releases 3.11.18, 3.12.16, 3.13.18 or 3.14.10: earlier patch levels still trust the compromised eMudhra CA keys (CVE-2026-115557). CI pins these exactly, and `mise.toml` pins 3.14.10. To use a different version, run `export MISE_PYTHON_VERSION=3.12.16`, then `direnv reload`.

## Common commands

- Run the CLI locally: `cloudsmith ...` (console_script) or `python -m cloudsmith_cli ...`.
- Run the unit tests: `pytest -m "not integration"`. Run with coverage: `pytest --cov=cloudsmith_cli`.
- Run the live-service tests: `pytest -m integration` (requires the `PYTEST_CLOUDSMITH_*` environment variables). Mark each test that calls the live Cloudsmith service with `@pytest.mark.integration`.
- Run a single test: `pytest cloudsmith_cli/cli/tests/test_push.py::TestClass::test_name` or by node id / `-k <expr>`.
- Lint/format (all run via pre-commit): `pre-commit run --all-files`. Individual tools: `black .`, `isort .`, `flake8 --config=.flake8`, `pylint --rcfile=.pylintrc <path>`, `pyupgrade --py310-plus <files>`.
- Release: use the breaking change reference in `VERSIONING.md` to choose a major, minor or patch release for the changes since the last tag. Then tag the release commit `v<version>` and `git push origin <tag>`. The git tag is the version: setuptools-scm writes the git-ignored `cloudsmith_cli/_version.py` at build or install time.

## Architecture

The CLI is a Click app that wraps the auto-generated `cloudsmith-api` Python SDK plus some non-SDK HTTP/SAML/keyring logic.

### Layered layout

- `cloudsmith_cli/cli/` — Click commands, decorators, output formatting, validators, config-file parsing, SAML browser-callback webserver. API **call sites** belong in `core/api/*`; commands invoke those wrappers rather than calling the SDK directly. (A few commands — `login`, `logout`, `check` — do import `cloudsmith_api` for `Configuration` defaults or exception classes; that's fine, but new request code should go through `core/api/*`.)
  - `cli/commands/main.py` defines the top-level `main` Click group (`cls=AliasGroup`). Every other command module imports `main` and registers itself with `@main.command(...)` or `@main.group(...)`. Command modules are imported lazily: `cli/commands/registry.py` maps each command name (and alias) to its module, and `AliasGroup` imports the module on first use. When you add, rename or alias a top-level command, update the registry; `cli/tests/test_lazy_commands.py` fails on drift.
  - `cli/command.py` provides `AliasGroup` (DYM + alias support) and JSON-aware Click exception formatting — Click errors are serialized to JSON when `-F json|pretty_json` is in effect (checked from both Click context and `sys.argv`).
  - For early access, add an `EarlyAccess(id=..., what=..., since=...)` entry to `EARLY_ACCESS` in `cli/early_access.py`. Put `@early_access.mark("id")` above `@main.command(...)` or the group decorator. A group mark covers all descendants. Use `@early_access.option("--fast", feature="id", ...)` in place of `@click.option`. See "Early access" in `CONTRIBUTING.md`. Record the feature under **Added** in `CHANGELOG.md` and follow the six-month limit in `VERSIONING.md`.
  - `cli/feature_gate.py` hides commands and options by release, so unfinished work can merge to `master`. `@gate(since="1.33", until="2.0")` goes above a command or group decorator, and `@gate_option(...)` replaces `@click.option(...)`. A closed gate makes the command or option behave as if it does not exist: missing from help and completion, and click's own "No such command/option" on use. The gate compares the major and minor of the build version, and `CLOUDSMITH_FEATURE_VERSION` overrides it. See "Feature gates" in `CONTRIBUTING.md`.
  - `cli/decorators.py` is the seam between CLI and API: `@common_cli_config_options`, `@common_cli_output_options`, `@common_api_auth_options`, and `@initialise_api` (which calls `core.api.init.initialise_api` to configure the `cloudsmith_api` SDK with key/host/proxy/SSL/retry/SAML token). `@initialise_mcp` wires up the MCP server.
  - `cli/config.py` reads `config.ini` and `credentials.ini` via `click-configfile`. Search path: cwd, `click.get_app_dir("cloudsmith")`, `~/.cloudsmith`. Profiles use `[profile:NAME]` sections.
  - `cli/metadata_common.py` holds the shared metadata-payload helpers used by both `metadata` subcommands and the `--metadata-*` flags on every `push <format>` subcommand. Don't duplicate metadata-resolution logic in callers.

- `cloudsmith_cli/core/` — non-CLI logic: API initialization, REST helpers, pagination, rate-limit handling, keyring access-token storage, file download streaming, and the MCP server.
  - `core/api/*.py` — one module per resource (packages, repos, entitlements, metadata, ...). These call the generated `cloudsmith_api` SDK and translate its exceptions into `core.api.exceptions.ApiException` for the CLI layer to render.
  - `core/mcp/` — dynamically builds an MCP (Model Context Protocol) server from the Cloudsmith OpenAPI specs at runtime. `server.py` discovers tools from `swagger/?format=openapi` (v1) and `openapi/?format=json` (v2). `mcp_allowed_tools` / `mcp_allowed_tool_groups` config keys gate exposure. `cli/commands/mcp.py` exposes `mcp start`, `mcp list_tools`, `mcp list_groups`, and `mcp configure` (which writes server configs into Claude Desktop / Cursor / VS Code / Gemini-CLI config files).

- `cloudsmith_cli/data/` — packaged data files: default `config.ini`, default `credentials.ini`.

### Push + metadata coupling

`cli/commands/push.py` is the most complex command. The per-format subcommands and their options are generated from the API's package-format model, so format-specific client-side behaviour is layered on top of that loop rather than branching inside it — see the `deb`-only `--dsc-file` registration at the end of `create_push_handlers()`, which pairs with `cli/dsc_parser.py` to derive `sources_file`/`changes_file` from a Debian `.dsc`. Every `push <format>` subcommand accepts `--metadata-*` flags resolved via `metadata_common`. Push validates metadata both locally and against the API **before** any file upload so malformed SBOM/BuildInfo payloads cannot leave orphan packages behind. Failure behavior is configurable with precedence: `--on-metadata-failure` flag > `$CLOUDSMITH_METADATA_FAILURE_MODE` env > `metadata_failure_mode` config key > `error` default. The kwarg names listed in `METADATA_KWARG_NAMES` and `METADATA_FAILURE_MODE_KWARG` must be popped off the kwargs before they reach the API client, which will reject unknown keys.

### Output formatting convention

Most commands support `-F/--output-format {pretty,json,pretty_json}`. The pattern is: do work (often inside `utils.maybe_spinner(opts)`), then `if utils.maybe_print_as_json(opts, data): return` before falling through to the human-readable rendering. Use `utils.should_use_stderr(opts)` to silence "OK"/progress text when JSON mode is on.

### Authentication

Three auth paths feed `core.api.init.initialise_api`:
1. `-k/--api-key` flag, `$CLOUDSMITH_API_KEY`, `credentials.ini`, or the API host's entry in the netrc file (`core/credentials/providers/netrc_provider.py`). `ApiKeySafeSession` stops `requests` from reading the netrc file, so use it, or `create_requests_session`, for every session.
2. SAML SSO via `cloudsmith auth` — opens IdP URL, runs a localhost callback webserver (`cli/webserver.py`, `cli/saml.py`), stores access/refresh tokens in the OS keyring (`core/keyring.py`).
3. `logout` clears keyring entries and the credentials file but only warns about `$CLOUDSMITH_API_KEY` (env vars can't be unset from a child process).

## Tests

Tests live alongside code: `cloudsmith_cli/cli/tests/` and `cloudsmith_cli/core/tests/`. The CLI tests use Click's `CliRunner`; API tests stub HTTP with `httpretty` and freeze time with `freezegun`. `bin/` and `.venv/` are excluded from pytest discovery (`norecursedirs` in `pyproject.toml`). Tests that call the live Cloudsmith service carry the `integration` marker.

## Style notes specific to this repo

- `flake8` ignores `E203,E501,D107,D102,W503` and uses `max-line-length=100` (but `black` enforces 88). `isort` profile lists known third-party packages explicitly — when adding a new third-party import, add it to `.isort.cfg`'s `known_third_party` if isort puts it in the wrong group.
- `pyupgrade --py310-plus` runs on every commit, so use modern syntax (`X | Y` unions, `dict[str, ...]` generics, etc.).
- Adding a new subcommand: create a module under `cli/commands/`, register it in `cli/commands/__init__.py`, and attach it to `main` (or a subgroup) with the `AliasGroup` for alias support.
- Adding a new API call: put SDK wrapping in `core/api/<resource>.py`, translate exceptions to `ApiException`, and call it from the command layer. Avoid making fresh `cloudsmith_api` request calls from `cli/commands/*`; importing `cloudsmith_api` for `Configuration` defaults or exception types is OK and matches what `login`/`logout`/`check` already do.

## Usage telemetry

- **What it is for:** one pseudonymous `cli command executed` event per run, sent to PostHog so the team can see which commands, flags and setups are used; every property states the question it answers.
- **Rules:** only send names defined in code (commands, parameters, declared option spellings, env var names), enums, booleans and numbers, never a value from the user. Never send for shell completion, non-Cloudsmith API hosts, SSL verification off, development builds without the key, or when telemetry is disabled. `telemetry_common.resolve_mode(Kind.USAGE | Kind.ERRORS)` decides that for each kind, and the first setting present wins: `CLOUDSMITH_TELEMETRY_USAGE_REPORTING`/`_ERROR_REPORTING`, then `CLOUDSMITH_TELEMETRY` (all `enable`/`disable`/`log`), then `CLOUDSMITH_NO_TELEMETRY`, then `DO_NOT_TRACK`, then `telemetry_usage_reporting`/`telemetry_error_reporting` in `config.ini`, then `telemetry`. So an `enable` overrides a global `DO_NOT_TRACK`, but never the host, SSL or development-build gates.
- **Per-command policy:** a command (or a group and everything under it) that should send less than everything declares it with `@telemetry.send(telemetry.NONE | ERRORS | USAGE)` from `cloudsmith_cli/cli/telemetry.py`, put directly under its `@<group>.command()` line; `ALL` (Sentry error reports and usage events) is the default and the nearest policy wins. Credential helpers, `mcp start` and the `telemetry` group use `ERRORS`. A policy only narrows what is sent: it cannot send when telemetry is disabled. `test_every_command_that_sends_less_than_all_is_listed_here` in `cli/tests/test_usage_capture.py` lists every such command, so update it in the same change.
- **Adding a property:** declare it in `cloudsmith_cli/core/usage/event.py` (`PROPERTIES`, with the question it answers), fill it in `_values`, and extend `cloudsmith_cli/core/tests/test_usage_event.py`; new commands and flags need no telemetry change because capture reads the Click context.
- **Performance:** `test_startup_imports.py` fails if importing the CLI loads heavy modules (HTTP clients, `cloudsmith_api`, `rich`) or any command module, so the usage code imports its HTTP session inside functions that run at the end of a run; the wait is capped by the shared 1 s budget and failures stay silent.
- **Testing locally:** `CLOUDSMITH_TELEMETRY=log` prints the usage event and any Sentry error report (scrubbed) instead of sending them, and a test project needs `CLOUDSMITH_TELEMETRY_POSTHOG_KEY` (plus `CLOUDSMITH_TELEMETRY_POSTHOG_HOST` for a non-default host), because development builds (source checkouts and editable installs) send nothing without that key. Use the `usage_events` pytest fixture in tests.

Use the Entire Brain guide below only when `.entire/settings.local.json` turns Entire on.

<!-- entire-agent:begin -->
Read .entire/agent-guide.md for this repository's workflow, source inspection, and verification guidance.
@.entire/agent-guide.md
<!-- entire-agent:end -->
