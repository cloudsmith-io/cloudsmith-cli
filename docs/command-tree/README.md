# Command tree spec

The target command tree for the Cloudsmith CLI, in `cloudsmith <noun> <verb>` form, and where each of today's commands goes.

- [`tree.yaml`](tree.yaml) is the spec: every node in the target tree, its status, and the commands it replaces. The tree and the migration table below are generated from it.
- [`render.py`](render.py) prints the tree with each command's current options (read from the commands it replaces) and totals. Run it from the repo root: `python docs/command-tree/render.py [package tag] [--no-options] [--global-options]`. With `--current` it prints today's CLI instead, with each command's target (`--collapse-formats` folds the per-format `push` and `upstream` commands).
- [`tree.txt`](tree.txt) and [`current.txt`](current.txt) are rendered snapshots of the target and current trees. Regenerate them after changing `tree.yaml` or the CLI:

  ```
  python docs/command-tree/render.py > docs/command-tree/tree.txt
  python docs/command-tree/render.py --current > docs/command-tree/current.txt
  ```

- Unambiguous prefixes of a command name also resolve (`cloudsmith list repo` runs `list repos`). They aren't part of the CLI's contract (see "What the contract doesn't cover" in [`VERSIONING.md`](../../VERSIONING.md)), so a new name can make one ambiguous: `entitle` stops resolving once `entitlement-token` exists.
- The source of truth is the [Cloudsmith CLI Design Principles](https://app.notion.com/p/Cloudsmith-CLI-Design-Principles-36c3052929548061b246e56a14a61c2e), mainly Principles 13 and 14. Where the older tree attached to ENG-14707 differs, the Design Principles win.
- Tracking ticket: ENG-14707.

## Target tree

Nodes without a marker exist today, under this path or another one. `[new]` is a new command for something today's CLI partly does. `[not built]` is a command the CLI doesn't have yet.

```text
cloudsmith
├── auth
│   ├── login
│   ├── logout
│   └── status
├── api-key
│   ├── create
│   ├── list
│   ├── rotate
│   └── delete  [not built]
├── workspace
│   ├── list  [not built]
│   ├── quota
│   │   └── view
│   └── domain
│       └── list
├── repository (repo)
│   ├── list
│   ├── view  [new]
│   ├── create
│   ├── update
│   ├── delete
│   ├── privilege
│   │   ├── list
│   │   ├── add
│   │   ├── remove
│   │   └── update
│   ├── signing-key
│   │   ├── view
│   │   ├── update
│   │   └── regenerate
│   └── upstream
│       ├── list
│       ├── create
│       ├── update
│       └── delete
├── package (pkg)
│   ├── list
│   ├── view
│   ├── describe  [new]
│   ├── upload
│   ├── download
│   ├── copy
│   ├── move
│   ├── delete
│   ├── resynchronize (resync)
│   ├── quarantine
│   ├── unquarantine
│   ├── verify  [not built]
│   ├── wait  [not built]
│   ├── dependency
│   │   └── list
│   ├── vulnerability (vuln)
│   │   └── list
│   ├── metric
│   │   └── list
│   ├── metadata
│   │   ├── add
│   │   ├── list
│   │   ├── update
│   │   └── remove
│   ├── sbom
│   │   ├── add  [not built]
│   │   └── view  [not built]
│   ├── attestation
│   │   ├── add  [not built]
│   │   ├── view  [not built]
│   │   └── verify -> package verify --check attestation  [not built]
│   └── tag
│       ├── list
│       ├── add
│       ├── remove
│       └── update
├── entitlement-token
│   ├── list
│   ├── create
│   ├── update
│   ├── delete
│   ├── rotate
│   ├── replace
│   └── metric
│       └── list
├── policy
│   ├── deny
│   │   ├── list
│   │   ├── view
│   │   ├── create
│   │   ├── update
│   │   └── delete
│   ├── license
│   │   ├── list
│   │   ├── create
│   │   ├── update
│   │   └── delete
│   └── vulnerability
│       ├── list
│       ├── create
│       ├── update
│       └── delete
├── distribution (distro)
│   └── list
├── agent
│   ├── install  [not built]
│   └── uninstall  [not built]
├── credential-helper
│   ├── install
│   ├── uninstall
│   ├── list
│   ├── cargo
│   ├── docker
│   ├── generic
│   ├── pnpm
│   └── terraform
├── push -> package upload
├── pull -> package download  [not built]
├── verify -> package verify  [not built]
├── setup  [not built]
├── update
├── doctor
├── exec  [not built]
├── mcp
│   ├── configure
│   ├── start
│   ├── list_tools
│   └── list_groups
├── schema  [not built]
├── completion  [not built]
│   └── install  [not built]
├── config  [not built]
│   ├── list  [not built]
│   ├── get  [not built]
│   └── set  [not built]
├── help
│   ├── verbs  [not built]
│   ├── errors  [not built]
│   ├── exit-codes  [not built]
│   └── conditions  [not built]
├── docs
└── telemetry
    ├── id
    ├── reset
    └── status
```

## Placement rules

From Principle 14.

- Resource operations are `cloudsmith <noun> <verb>`. Verbs come from one closed set (published by `cloudsmith help verbs`), and a verb means the same thing on every noun.
- The top-level nouns are `repository`, `package`, `entitlement-token`, `workspace`, `policy`, `auth`, `agent`, `credential-helper`, `api-key` and `distribution`.
- The only other top-level commands are `push`, `pull` and `verify` (ergonomic aliases of `package upload`, `package download` and `package verify`), `setup`, `update`, `doctor`, `exec`, `mcp`, `schema`, `completion`, `config`, `help` and `docs`, plus the deprecated aliases in the migration table below.
- The short aliases `repo`, `pkg`, `distro` and `vuln` work everywhere the full noun does. They're for typing only, and output always uses the full noun.
- To place a resource that isn't in the tree:
  1. A **singleton** (exactly one per parent, nothing to create or delete) nests under its container, for example `workspace quota`.
  2. A **collection** whose items have identity outside their parent (a credential, an actor) is a top-level noun, for example `entitlement-token`.
  3. A **collection** of purely descriptive data about its parent nests under that parent, for example `package tag`, `package metadata` or `package vulnerability`.
- Scope and placement are separate questions. `entitlement-token` is scoped to a repository but is top-level, because it's an independent credential.
- When undecided, choose the placement that keeps the top-level list shorter.

## Migration from today's commands

Each of today's commands stays as a deprecated alias of its target until the deprecation period ends, with a warning that names the target and the removal release (Principle 13). Today's aliases of these commands (`ls`, `rm`, `new`, `set`, `repos`, `ents`, `cp`, `mv`, `promote`, `upload`, `deploy`, `block`, `token`, `auth`, `upgrade`, ...) are deprecated with them.

| Today | Target | Notes |
|---|---|---|
| `authenticate` (`auth`) | `auth login` | A bare `cloudsmith auth` shows help instead of logging in, which is a breaking change |
| `login` (`token`) | `auth login` | Password login goes away |
| `logout` | `auth logout` | |
| `whoami` | `auth status` | |
| `tokens create`, `list` | `api-key create`, `list` | |
| `tokens refresh` | `api-key rotate` | |
| `quota limits` | `workspace quota view` | |
| `quota history` | `workspace quota view --history` | |
| `domains list` | `workspace domain list` | |
| `repositories get`, `list repos` | `repository list` | `repository view` for one repository |
| `repositories create`, `update`, `delete` | `repository create`, `update`, `delete` | |
| `repositories privileges list`, `set`, `revoke`, `replace` | `repository privilege list`, `add`, `remove`, `update` | |
| `repositories gpg get`, `upload`, `regenerate` | `repository signing-key view`, `update`, `regenerate` | `update` and `regenerate` use the severe tier, so `-y`/`--yes` no longer bypasses `regenerate` |
| `upstream <format> list`, `create`, `update`, `delete` | `repository upstream list`, `create`, `update`, `delete` | The format becomes `--format <format>` |
| `list packages` | `package list` | |
| `status` | `package view` | |
| `push <format>` | `package upload` (and `push`) | The format becomes `--format <format>` |
| `download` | `package download` (and `pull`) | |
| `copy`, `move`, `delete` | `package copy`, `move`, `delete` | `copy` and `move` take `--if-exists` |
| `resync` | `package resynchronize` (`resync`) | |
| `quarantine add`, `remove` | `package quarantine`, `unquarantine` | |
| `dependencies`, `list dependencies` | `package dependency list` | |
| `vulnerabilities` | `package vulnerability list` | Lists each vulnerability, as `--show-assessment` does today. The per-severity counts move to `package describe` |
| `metrics packages` | `package metric list` | |
| `metadata add`, `list`, `update`, `remove` | `package metadata add`, `list`, `update`, `remove` | |
| `tags list`, `add`, `remove`, `replace` | `package tag list`, `add`, `remove`, `update` | |
| `tags clear` | `package tag remove --all` | |
| `entitlements list`, `list entitlements` | `entitlement-token list` | No `--show-tokens`: it always masks tokens (Principle 9) |
| `entitlements create`, `update`, `delete` | `entitlement-token create`, `update`, `delete` | |
| `entitlements refresh` | `entitlement-token rotate` | No `--show-tokens`: `create` and `rotate` always show the new token, once (Principle 9) |
| `entitlements restrict` | `entitlement-token update` | Planned: `update` doesn't take the restriction options yet, so keep using `entitlements restrict` until it does. Both send the same API request with different fields |
| `entitlements sync` | `entitlement-token replace <target> --from <repository>` | Severe tier: type the target or pass `--allow-entitlement-token-deletion`. Doesn't print the tokens |
| `metrics entitlements` | `entitlement-token metric list` | |
| `policy deny get` | `policy deny view` | |
| `list distros` | `distribution list` | |
| `check rates` (`limits`), `check service` | `doctor` | |
| `credential-helper install <helper>` | `credential-helper install --helper <helper>` | The argument form is deprecated |
| `update` (`upgrade`) | `update` | Only the `upgrade` alias is deprecated |
| `docs`, `help`, `mcp`, `telemetry` | Unchanged | `mcp` is deprecated once the hosted MCP server ships |

## Moving a command

`tags` → `package tag` (`cloudsmith_cli/cli/commands/package/tag.py` and `tags.py`) is the worked example. `status` → `package view` (`package/view.py` and `status.py`) shows a top-level command.

A noun with many verbs can be a package, as `commands/package/` is: `noun.py` declares the noun and maps each verb to its module (`VERBS`), each verb group has its own module, and `__init__.py` imports only the noun. Running a verb imports only its module, so other modules import a verb from its own module (`from .package.download import download_package`), not from the package.

1. Declare the noun once, in its own module under `cloudsmith_cli/cli/commands/`, with `nouns.noun(...)`. Add the module to `registry.LAZY_COMMANDS` and the noun's aliases to `registry.LAZY_ALIASES`. For a noun whose verbs live in their own modules, pass `verbs` (each verb to its module) and `verb_aliases`, so running one verb imports only its module. `test_lazy_commands.py` checks that they match what the modules register. The noun takes the config, output and API options before the verb too (`package -k KEY list`), as the old groups do. They're hidden from the noun's help, which says where to find them.
2. Move the command body there and register it with `@<noun>.verb("<verb>")`. The verb must be in `nouns.VERBS`. `verb` adds the config, output and API options, so drop those decorators from the moved command. Pass `api=False` for a command that doesn't call the API.
3. Where the old command was registered, replace it with a deprecated alias of the new one, so the old module still shows every path it serves:

   ```python
   nouns.deprecated_alias(
       list_, "widgets", list_widgets, use="widget list", since="1.33.0"
   )
   ```

   The old path then runs the new command with the same options, and warns once on stderr (not with JSON output or `CLOUDSMITH_SUPPRESS_DEPRECATIONS`). It's left out of help and shell completion, prefixes of its name keep working, and usage telemetry records the old path as the command. Its `--help` starts with a line that says it's deprecated and what to use instead, followed by the new command's help. An old command that's the new one with an option set (`tags clear` is `package tag remove --all`) passes `preset`, and its own `help`, because the new command's help describes options the old path doesn't take. When the new command leaves out options that did nothing on the old one (the page options of `quarantine add`), pass their decorators as `options`: the old path still takes and checks them until it's removed, and drops their values. When its arguments or prompts differ from the new command's (`entitlements delete` still takes `-y`), pass its own function as `function`. A `gate(until=...)` from `feature_gate` removes it in the release that `deprecation.REMOVAL_VERSION` names. Pass the old command's aliases (`pkgs` of `list packages`) as `aliases`, so they stay aliases of it: usage telemetry then records `ls pkgs` as `list packages`, as it did before the move. A deprecated top-level command keeps its entry in `registry.LAZY_COMMANDS`.
4. If the command can't be undone, add `decorators.severe_confirmation_options` and call `utils.confirm_severe_operation` (`entitlement-token delete` is the example). The user types a word or the target to confirm, and a script passes an `--allow-<resource>-<action>` flag. `-y` doesn't confirm it.
5. Update `tree.yaml` (set the node's `status` to `exists`) and regenerate `tree.txt` and `current.txt`.

`test_deprecated_commands.py` checks that each deprecated alias runs the command at its `use` path.

## Not in this tree

- **`user-account`, `service-account` and `team`.** The placement rule would make them top-level nouns, and the API supports them fully. They're left out because the Terraform provider already covers this ground and usage data shows admin commands are a very small share of CLI traffic.
- **Policy-as-code.** The CLI doesn't expose it, and adding it is new functionality, not restructuring.
- **VEX and "build insights".** Proposed alongside SBOM and attestation, but their scope is undecided.

## Open questions

1. **Canonical verb set.** It's defined in the CLI Writing Guidelines, which this spec couldn't reference. `verbs` in `tree.yaml` is provisional: the verbs the Design Principles use.
2. **`telemetry`.** Not placed by the Design Principles. Proposed: it stays top-level until `config` exists, then moves under it.
3. **`workspace list`.** Only in the older ENG-14707 tree, not in the Design Principles.
4. **Attestation and SBOM verbs.** `add` and `view` are unconfirmed, apart from `package attestation verify`.
5. **Deprecation period.** The release that removes the deprecated aliases and `push <format>` isn't decided yet. Proposed: follow the versioning policy (at least 6 months and 2 minor releases, removed only in a major version).
6. **Native package identifiers at launch.** Waiting on usage data. Native syntax is only validated for npm, Python and Docker.
