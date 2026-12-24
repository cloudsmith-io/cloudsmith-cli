# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](http://keepachangelog.com/en/1.0.0/)
and this project adheres to [Semantic Versioning](http://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added

- Added `cloudsmith credential-helper install yarn` and `uninstall yarn` in early access. The command adds the Cloudsmith Yarn plugin, [`yarn-plugin-cloudsmith-auth`](https://github.com/cloudsmith-labs/yarn-plugin-cloudsmith-auth), to `~/.yarnrc.yml`, so Yarn 3.1 or later gets credentials from the CLI in every project. Use `--local` to import the plugin into the project in the current directory with `yarn plugin import`. The plugin still works when you install it by hand.
- You can now start the Cloudsmith MCP server with `uvx cloudsmith-cli@<version> mcp start`, so it can be listed in MCP registries that use `uvx`.
- Added a NuGet credential provider in early access. Run `cloudsmith credential-helper install nuget --workspace <workspace>` once. Then `dotnet restore`, MSBuild and Visual Studio authenticate to Cloudsmith feeds with your CLI credentials. Put the launcher directory (by default `~/.cloudsmith/bin`) on PATH for NuGet 6.13 or later (.NET SDK 9.0.200+, Visual Studio 17.13+) to find it. The provider also covers the NuGet custom domains of the Workspace. To name feed hosts yourself, use `--domain`. To skip the domain lookup, use `--no-discover`. No token is stored in `nuget.config`.
- Added the `cloudsmith package` command (alias `pkg`) and the `cloudsmith entitlement-token` command. They are the first commands in the new `cloudsmith <noun> <verb>` form, and replace the commands in the table below. The old commands still work until version 2.0.0, see **Deprecated**. (#671, #681, #688–#697)

  | New command | Replaces |
  | -- | -- |
  | `package list` | `list packages` |
  | `package view` | `status` |
  | `package download` | `download` |
  | `package copy`, `move`, `delete` | `copy`, `move`, `delete` |
  | `package resynchronize` (`resync`) | `resync` |
  | `package quarantine`, `unquarantine` | `quarantine add`, `quarantine remove` |
  | `package tag list`, `add`, `remove`, `update` | `tags list`, `add`, `remove`, `replace` |
  | `package tag remove --all` | `tags clear` |
  | `package metadata list`, `add`, `update`, `remove` | `metadata list`, `add`, `update`, `remove` |
  | `package dependency list` | `dependencies`, `list dependencies` |
  | `package vulnerability list` (`package vuln list`) | `vulnerabilities` |
  | `package metric list` | `metrics packages` |
  | `entitlement-token list` | `entitlements list`, `list entitlements` |
  | `entitlement-token create`, `update`, `delete` | `entitlements create`, `update`, `delete` |
  | `entitlement-token rotate` | `entitlements refresh` |
  | `entitlement-token metric list` | `metrics entitlements` |

- `cloudsmith entitlement-token update` takes the options of `cloudsmith entitlements restrict`, which it replaces. They have the same names, except that `--refresh-token` is now `--limit-reset-period`: it sets how often the counted usage resets, and doesn't change the token. Two values also work differently:
  - A limit of `0` removes the limit. `entitlements restrict` ignores it.
  - `--limit-date-range-from` and `--limit-date-range-to` keep the time that you give. `entitlements restrict` changes it to 00:00:00.
- Added `cloudsmith distribution list` (alias `distro`), which replaces `cloudsmith list distros`.
- Added `cloudsmith entitlement-token replace <owner>/<repo> --from <repo>`, which replaces `cloudsmith entitlements sync`. It deletes the target's tokens, so it asks you to type the target to confirm. In a script, pass `--allow-entitlement-token-deletion`: `-y`/`--yes` doesn't confirm it. It always shows tokens as `********`.
- Added `cloudsmith policy deny view`, which replaces `cloudsmith policy deny get`.

### Changed

- Large multipart uploads now release the completed response and part bytes before reading the next part, avoiding overlap between consecutive request bodies.
- `cloudsmith update` now updates within the installed major version. It reports newer majors separately, with release notes and a `new_major_version` field in JSON output. The background notice announces each newer major once.
- Upgrade instructions for pip, pipx, uv, conda, Docker and Windows standalone builds target the installed major. For Homebrew, the CLI omits the upgrade command if it finds a newer major or cannot check the latest major version.
- The netrc file is now a credential source of the CLI. The CLI uses the password of the entry for the API host, or of the `default` entry, as the API key, and sends it to every Cloudsmith host that the command calls. For example, with `machine api.cloudsmith.io login token password <API key>`, the CLI also sends the key to `upload.cloudsmith.io`. The CLI reads the file that the `NETRC` environment variable names. Without that variable, the CLI reads `~/.netrc`, or `~/_netrc` when `~/.netrc` does not exist. (#699)
  - The old order of credential sources was: the `--api-key` option, `CLOUDSMITH_API_KEY`, `credentials.ini`, a SAML session in the system keyring, OIDC auto-discovery.
  - The new order is: the `--api-key` option, `CLOUDSMITH_API_KEY`, `credentials.ini`, the netrc file, a SAML session in the system keyring, OIDC auto-discovery.
  - Earlier versions did not read the netrc file. The HTTP library added the netrc entry of each host to the requests for that host. The CLI now stops this, so it no longer uses the entries for other hosts.
- The `cloudsmith entitlement-token` commands have no `--show-tokens`. `entitlement-token create` and `entitlement-token rotate` always show the new token, with a warning on stderr to store it, because no other `entitlement-token` command shows it. `entitlement-token list` and `entitlement-token update` always show tokens as `********`. Until version 2.0.0, the `entitlements` commands still take `--show-tokens`, and hide tokens without it. (#692, #724)
- `cloudsmith entitlement-token delete` asks you to type `delete` to confirm, because it can't be undone. In a script, pass `--allow-entitlement-token-deletion`: `-y`/`--yes` doesn't confirm it, and without a terminal the command fails and changes nothing. Until version 2.0.0, `entitlements delete` still takes `-y`.
- `cloudsmith package delete` asks you to type the package's name and version, such as `lodash@4.18.1`, because it can't be undone. For a Python package, type the filename. For a Docker image, type the name and the first 12 characters of the digest. In a script, pass `--allow-package-deletion`: `-y`/`--yes` doesn't confirm it, and without a terminal, or in CI, the command fails and changes nothing. Until version 2.0.0, `cloudsmith delete` still takes `-y`.
- `cloudsmith package tag remove`, `package tag update`, `package quarantine` and `package unquarantine` ask you to confirm. `-y`/`--yes` skips the question, so pass it in a script. The old commands, such as `tags remove` and `quarantine add`, still don't ask.
- These `package` commands differ from the commands they replace, which don't change until version 2.0.0:
  - `cloudsmith package copy`, `package move` and `package resynchronize` no longer wait for the package to synchronise. To wait, pass `--wait`, which replaces `--no-wait-for-sync`. Without it, the command succeeds even if the synchronisation fails later.
  - `cloudsmith package metadata add` requires `--source-identity`, the name of the system that the metadata comes from.
  - `cloudsmith package download` has no `-y`/`--yes` to pick the best of several matches. Add options that match one package, such as `--version`, or use `--download-all`.
  - `cloudsmith package vulnerability list` always lists each vulnerability, so it has no `--show-assessment`.
- The shortened names `enti` to `entitlement` no longer run `cloudsmith entitlements`, because they now also match `entitlement-token`. Use `entitlements`, its alias `ents`, or `entitlement-token`. Shortened names are not part of the CLI's contract, see [`VERSIONING.md`](VERSIONING.md). (#692)

### Deprecated

- The commands that the new `package` and `entitlement-token` commands replace (see **Added**) are deprecated, and version 2.0.0 will remove them, with their aliases such as `ls`, `rm`, `cp`, `mv`, `promote`, `deps` and `ents`. Until then, they work as before, but they print a warning to stderr, once per run, that names the new command. `--help` and shell completion no longer list them, and `cloudsmith --help` no longer lists the `download`, `copy`, `move`, `delete`, `resync`, `status`, `tags`, `metadata`, `quarantine`, `dependencies`, `vulnerabilities` and `metrics` commands. (#681, #688–#697)
- `cloudsmith list distros` is deprecated, and version 2.0.0 will remove it. Use `cloudsmith distribution list` instead. Until then, it works as before, but it prints a warning to stderr, once per run, and `cloudsmith list --help` no longer lists it.
- `cloudsmith policy deny get` is deprecated, and version 2.0.0 will remove it. Use `cloudsmith policy deny view` instead. Until then, it works as before, but it prints a warning to stderr, once per run, and `cloudsmith policy deny --help` no longer lists it.
- `cloudsmith entitlements sync` is deprecated, and version 2.0.0 will remove it. Use `cloudsmith entitlement-token replace` instead. Until then, it works as before, including `-y` and `--show-tokens`, but it prints a warning to stderr, once per run, and `cloudsmith entitlements --help` no longer lists it.
- `cloudsmith entitlements restrict` is deprecated, and version 2.0.0 will remove it. Use `cloudsmith entitlement-token update` instead. Until then, it works as before, but it prints a warning to stderr, once per run. All the `entitlements` commands are now deprecated, so `cloudsmith --help` no longer lists `entitlements`.

### Fixed

- When `REQUESTS_CA_BUNDLE` or `CURL_CA_BUNDLE` names a file that does not exist, the CLI now shows an error that names the variable, and explains that the shell does not expand `~` inside quotes. Before, `cloudsmith auth` and other commands stopped with `OSError: Could not find a suitable TLS CA certificate bundle` and sent an error report.
- When the API host returns an HTML page instead of an API response, the CLI now shows an error and exits with code 1. Examples are a proxy login page, a captive portal, or an `--api-host` that points to a website. Before, commands such as `entitlements list`, `check service`, and `metadata list` stopped with an unexpected error and sent an error report.
- The `cloudsmith push` progress bar for a single-part upload now shows the real upload progress. Before, it showed 100% long before the upload was complete.
- A POST request to the API no longer waits without a limit when the API does not reply. A POST or PATCH request now fails after 120 seconds without data. The CLI does not retry a POST or PATCH request after a read timeout or a dropped connection, because the API can have processed it. This also applies to the POST request that uploads a file.
- The CLI now shows the API error when the field errors of the error contain objects, for example `{"non_field_errors": [{"code": 1}]}` or nested serializer errors. Previously, the CLI stopped with `TypeError: sequence item 0: expected str instance, dict found` and did not show the API error.
- `docker pull` of a public image from a Cloudsmith registry no longer fails when the Docker credential helper has no credential. The helper now writes `credentials not found in native keychain` to stdout, so Docker continues without credentials. A pull from a private repository now fails with the 401 error of the registry. The helper still writes its guidance to stderr.
- `cloudsmith push` no longer fails with `Failed to upload file! (status: 404 - Not Found)` for a file of 100 MiB or more when the API key is only in the netrc file. (#699)
- The help text of each `cloudsmith push <format>` command now says that it uploads the package to a repository. Before, it said that it uploaded the package upstream.
- `cloudsmith push` now sends the full file again when it retries an upload after a server error. It also sends the full file again after a 307 or 308 redirect from the upload host. Before, the second request sent an empty body and the upload failed with a read timeout or stopped responding.
- A `cloudsmith push` upload attempt now times out when the upload host sends or accepts no data for 120 seconds. The CLI retries timed-out PUT requests for multipart uploads. Before, a stalled upload host made the command wait forever. A slow upload that continues to move does not time out.
- `cloudsmith tags list`, `tags add`, `tags remove`, `tags replace` and `tags clear` no longer fail with `AttributeError: 'list' object has no attribute 'items'` or `'NoneType' object has no attribute 'items'` when the API returns the tags of a package as a list or as null. The table shows `Unknown` when the response lacks the type or immutability information. The JSON output does not change.
- `cloudsmith auth` no longer crashes and sends an error report when it cannot reach Cloudsmith, for example after a DNS failure or a timeout. The CLI now prints `Failed to authenticate via SAML! (status: 0 - Unknown Status)` and the network error, as other commands do. (#687)
- `cloudsmith auth` no longer crashes when a custom keyring lookup accepts only the API host. The default profile can still renew its session. Named profiles prompt for login if the lookup cannot select a profile.
- `cloudsmith entitlements delete -F json` now prints `{"data": {"status": "OK"}}`, as other commands do. Before, it printed `OK` to stdout instead of JSON. (#692)

## [1.32.2] - 2026-12-04

### Fixed

- The CLI now detects installs from conda-forge (with conda, mamba, or pixi). The update notice shows `conda update -c conda-forge cloudsmith-cli` instead of a `pip` command, and usage telemetry reports the install method as `conda` instead of `unknown`. (#656)

## [1.32.1] - 2026-12-02

### Fixed

- On Windows, the CLI no longer sends an error report when it writes to a closed pipe and gets `[Errno 22] Invalid argument`. For example, this occurs when the output goes to a command that has exited. The CLI handles the error in the same way as before. (#646)
- `cloudsmith download --yes` no longer fails with `AttributeError: 'NoneType' object has no attribute 'split'` when more than one package matches and one of them has no version, such as a raw package. A package without a version now counts as version 0. A package without an upload date now sorts before a package with one, instead of failing when two packages have the same version. (#655)
- `cloudsmith auth` no longer crashes when the system keyring cannot store the SAML tokens, for example with Windows error 1312 from Credential Manager in an SSH session. The CLI now prints `SAML tokens not stored: Windows Credential Manager isn't available. To use a different keyring, set CLOUDSMITH_KEYRING_BACKEND.` and completes the login. The message names the macOS Keychain, the Secret Service keyring or KWallet on those systems. Token renewal, OIDC token storage and `cloudsmith logout` handle the same errors. (#654)

## [1.32.0] - 2026-11-26

### Added

- Added `VERSIONING.md`, the versioning policy of the CLI. It explains what each type of release can change, which behaviors scripts can depend on, and how early access and deprecation work. (#640)
- Added `CLOUDSMITH_SUPPRESS_DEPRECATIONS`. Set it to `1`, `true`, or `yes` to turn off the deprecation warnings. (#617)
- Each release now also publishes the install manifest of its major version, `cloudsmith-cli-v<MAJOR>-manifest-<target>`. It holds the highest release of that major version. The `cloudsmith-cli-manifest-<target>` manifest stays the highest release of any major version. (#627)
- Added pseudonymous usage telemetry. After each command, the CLI sends one event to Cloudsmith through PostHog (EU). Usage telemetry is on by default, also in CI. For more information, see <https://docs.cloudsmith.com/developer-tools/cli-telemetry>. (#568, #569, #570, #571, #573, #584, #585)
  - An event contains the command name, the names of the options and of the environment variables that you set, the output format, how the command ended (exit code and API status), and how long it took. It also contains where the credential came from (for example, an option, an environment variable, `credentials.ini`, the keyring, or OIDC, not the credential), where each setting came from (an option, an environment variable, or a config file, not the value), the CLI version and install method, the operating system and its version, the CPU architecture, and the Python version. It also shows whether the command ran in CI and which CI provider, or from an AI coding agent and which agent. It also lists the names of the keys that are set in `config.ini` and `credentials.ini`, as written (for example, `org` or `workspace`), but never their values.
  - The CLI never sends option or argument values, file names, credentials, workspace, repository, or package names, or host names. PostHog discards the IP address.
  - The CLI stores a random install ID in `telemetry.json` in its config directory, so that repeat use from the same machine can be counted. In CI, in containers, and in the Docker image, the CLI uses a new random ID for each command and stores nothing. To not store an ID, set `CLOUDSMITH_TELEMETRY_INSTALL_ID=disable`, or `telemetry_install_id = disable` in `config.ini`. The variable wins over the key.
  - The first time you run a command in a terminal, the CLI shows a notice and sends nothing for that command. In CI, in containers, in the Docker image, when input or output is not a terminal (for example, in a script), or when the CLI cannot write `telemetry.json`, the CLI does not show the notice and sends an event from the first command.
  - The CLI does not send an event for the credential helpers, `cloudsmith mcp start`, the `cloudsmith telemetry` commands, shell completion, an API host that is not a Cloudsmith host, or when certificate verification is off.
  - The CLI waits a maximum of 1 second for the event to send, shared with the update check. After a failed send, the CLI sends nothing for 24 hours.
  - PostHog deletes the events 12 to 13 months after the CLI sends them. The events are not linked to your account, so Cloudsmith cannot delete them on request before then.
  - To turn it off, set `CLOUDSMITH_TELEMETRY_USAGE_REPORTING=disable`, or use the settings that also turn off error reports (see `CLOUDSMITH_TELEMETRY` below). When you turn it off, the CLI deletes the stored install ID.
- Added the `cloudsmith telemetry` command group for usage telemetry. (#572, #585)
  - `cloudsmith telemetry status` shows whether usage reporting and error reporting are each `enabled`, `disabled`, or `log`, and the reason. The reason is the setting that decided, such as `CLOUDSMITH_TELEMETRY_USAGE_REPORTING`, `DO_NOT_TRACK`, `telemetry in config.ini`, or `default`. For usage reporting, it can also be an API host that is not a Cloudsmith host, or certificate verification that is off.
  - `cloudsmith telemetry id` shows the install ID that the CLI stores in `telemetry.json` in its config directory, or `none`.
  - `cloudsmith telemetry reset` deletes the stored install ID. The CLI creates a new, unrelated ID on the next command.
  - All three commands support `-F json` and `-F pretty_json`.
- Added `CLOUDSMITH_TELEMETRY` to control error reports and usage telemetry together, and `CLOUDSMITH_TELEMETRY_USAGE_REPORTING` and `CLOUDSMITH_TELEMETRY_ERROR_REPORTING` to control each one separately. Set them to `enable`, `disable`, or `log`. They also accept `enabled`, `on`, `true`, `yes`, and `1`, or `disabled`, `off`, `false`, `no`, and `0`. (#584, #585)
  - With `log`, the CLI writes what it would send to stderr, and sends nothing. When a command fails with an unexpected error, the CLI writes the error report after it removes the private data. The CLI also writes the usage event.
  - The matching `telemetry_usage_reporting` and `telemetry_error_reporting` keys in `config.ini` control each one separately. The `telemetry` key now takes the same values, including `log`. `telemetry = false` and `telemetry = true` work as before.
  - For each kind, the first of these settings that is set decides: `CLOUDSMITH_TELEMETRY_USAGE_REPORTING` or `CLOUDSMITH_TELEMETRY_ERROR_REPORTING`, then `CLOUDSMITH_TELEMETRY`, then `CLOUDSMITH_NO_TELEMETRY`, then `DO_NOT_TRACK`, then `telemetry_usage_reporting` or `telemetry_error_reporting` in `config.ini`, then `telemetry` in `config.ini`. So `CLOUDSMITH_TELEMETRY=enable` turns telemetry on for this CLI when `DO_NOT_TRACK=1` turns it off for every tool. `CLOUDSMITH_NO_TELEMETRY` and `DO_NOT_TRACK` still count only when set to `1`, `true`, or `yes`.
  - If one of these variables or keys, or `CLOUDSMITH_TELEMETRY_INSTALL_ID` or `telemetry_install_id`, has a value that the CLI does not recognise, the CLI prints a warning to stderr and ignores it.

### Changed

- The CLI no longer prints deprecation warnings with `-F json` or `-F pretty_json`. The warnings went to stderr, so the JSON on stdout was not affected, but scripts that read both streams saw them. (#617)
- When a command line gives `-F`/`--output-format` more than one time, a usage error now uses the last value to decide whether to print the error as JSON, as Click does for the command. Previously, a `json` value anywhere on the command line printed the error as JSON. (#617)
- The `latest`, `MAJOR` and `MAJOR.MINOR` tags on Docker Hub, and the GitHub "Latest" release, now move only for the highest release. A 1.x release after 2.0.0 moves `1` and `1.N`, but not `latest`. (#627)
- The update notice and `cloudsmith update` now link to the version's entry in the Cloudsmith changelog (`https://cloudsmith.com/changelog/cli-v<major>-<minor>-<patch>`) instead of its GitHub release page. (#609)

### Fixed

- `cloudsmith metadata add` and `update`, and the `--metadata-*` file options of `push`, no longer crash with a `UnicodeDecodeError` when the metadata file starts with a UTF-16 byte order mark, as Windows PowerShell 5 writes when you redirect output with `>`. The CLI now reads UTF-8 (with or without a BOM) and UTF-16 files. Other unreadable files fail with a clear error that asks you to re-save the file as UTF-8. (#613)
- The CLI no longer sends an error report when a write fails with an input/output error (EIO). For example, this occurs when the terminal closes or the SSH session drops while a command runs. The CLI handles the error in the same way as before. (#588)
- An `api_host` or `proxy` with a host or port that is not valid, such as `http://[bad` or `https://host:99999`, now gives a usage error. Before, the CLI stopped with `ValueError` or `LocationParseError` and sent an error report. (#589)
- `cloudsmith download` now stops with an error when the server stops sending the file. Before, the command waited without a limit. Each connection attempt has a 30-second limit. Each read from the server has a 60-second limit, so large files still download. (#523)
- `cloudsmith download` no longer stops responding after four files fail with an HTTP error. Before, the next file waited for a free connection without a limit. (#523)

## [1.31.4] - 2026-11-23

### Fixed

- `cloudsmith mcp start` now percent-encodes each path parameter before it adds the value to the request URL. The MCP server rejects a path parameter that is empty, `.` or `..`, or that contains `/`. A tool argument can no longer send the request to a different API endpoint. The package name of a badge can contain `/`, for example `@scope/name`, but each part must not be empty, `.` or `..`. (#621)
- `cloudsmith auth` no longer crashes with `ValueError: MAC check failed` when the encrypted keyring file holds a saved token that the keyring key cannot decrypt, for example a token written under another key. The CLI now treats the token as missing and starts a new login, which replaces it.
- `auth --request-api-key --save-config`, `tokens create --save-config` and `tokens refresh --save-config` now update the `credentials.ini` file that the CLI found, and show its path. Previously they updated `./credentials.ini`. When the file was only in another folder, such as `~/.cloudsmith`, the update failed with "No such file or directory" and the CLI did not write the new key. After a refresh, the previous key had already stopped working. A file in the current directory still takes precedence.
- `repos create`/`update`, `upstream <format> create`/`update` and `policy deny|license|vulnerability create`/`update` now report a usage error when the config file isn't valid JSON or doesn't hold a JSON object, for example a file with a trailing comma. Previously the command crashed with a `JSONDecodeError` or `AttributeError` traceback.
- Fixed commands hanging with no output when Cloudsmith throttled the renewal of a stored SAML session. The CLI now waits at most 60 seconds for a throttled renewal, SAML login, or OIDC token exchange, and prints a message before each wait. When the server asks for a longer wait, `cloudsmith auth` starts a new SAML login.

## [1.31.3] - 2026-11-17

### Fixed

- `cloudsmith mcp start` now percent-encodes each path parameter before it adds the value to the request URL. The MCP server rejects a path parameter that is empty, `.` or `..`, or that contains `/`. A tool argument can no longer send the request to a different API endpoint. The package name of a badge can contain `/`, for example `@scope/name`, but each part must not be empty, `.` or `..`. (#621)
- `cloudsmith auth` now erases what you enter at the 2FA prompt once you submit it, so a password or token pasted there by mistake no longer stays in the terminal. The input is still visible while you type. (#618)
- The 2FA prompt of `cloudsmith auth` is shorter: `Enter the code from your authenticator app, or press Ctrl+C to cancel:`. When the code is rejected, the CLI now shows `That code was rejected. Please try again.` without the HTTP status code. (#618)
- `--color`, `-F/--output-format` and `-v/--verbose` given to a group, such as `cloudsmith --color=never list repos` or `cloudsmith -F json list repos`, now apply to its subcommands too. Before, a subcommand used its own default, so the output still had colour, or was not JSON. (#623)

## [1.31.2] - 2026-11-16

### Security

- `cloudsmith auth` now accepts the SAML callback only when it carries a random state that the CLI makes for each login. Before, a web page or a local process could send its own tokens to the callback while you logged in, and the CLI stored them. The CLI now rejects such a callback and continues to wait for the correct one. An idle connection to the callback no longer blocks the login. (#619)

## [1.31.1] - 2026-11-12

### Fixed

- The help of `cloudsmith credential-helper`, `credential-helper install` and `credential-helper uninstall` now lists every helper, including `maven`, `gradle` and `sbt`, and has examples for Maven. The help also explains that Maven, Gradle and sbt have no runtime command of their own. (#610)

## [1.31.0] - 2026-11-11

### Added

- Added `cloudsmith credential-helper install maven`, `install gradle`, and `install sbt`. They set up the Cloudsmith Maven tools, which get repository credentials from `cloudsmith credential-helper generic`. Each command installs the newest release from the public `cloudsmith/maven-tools` repository, for every build of the user. (#520, #594, #595)
  - `maven` puts the extension in the local repository that Maven reports (`~/.m2/repository` when the command cannot run `mvn`) and adds it to `~/.m2/extensions.xml`, which Maven 3.10 and later read. When `mvn -v` reports an earlier Maven, the command shows a warning. With `--local`, the command adds the extension to `.mvn/extensions.xml` of the Maven project in the current directory instead. With `--mavenrc`, it adds a block to `~/.mavenrc` instead, which the `mvn` and `mvnw` scripts of all Maven versions read. `--mavenrc` does not work on Windows or when the path of the local Maven repository contains a space or a `:`. In these cases the command stops and tells you to use `--local` or Maven 3.10.
  - `gradle` writes an init script to `init.d` of the Gradle user home that `gradle` reports (`$GRADLE_USER_HOME` or `~/.gradle` when the command cannot run `gradle`), which applies the plugin to every Gradle build.
  - `sbt` writes a global plugin to the global plugins directory that `sbt` reports (`~/.sbt/1.0/plugins` when the command cannot run `sbt`), which adds the plugin to every sbt 1 build. With `--local`, it writes `project/cloudsmith.sbt` of the sbt project in the current directory instead.
  - To find these locations, the commands run Maven, Gradle or sbt, which can take a few seconds. The commands show a message while they wait. When Maven, Gradle or sbt reports a relative path for these locations, the command stops, because each build would look in its own directory.
  - `credential-helper list` checks only the default locations of Gradle and sbt, so a location that `gradle.user.home` or `sbt.global.base` moves shows as not installed.
  - The commands add to existing files and keep their other content. `uninstall` removes only what `install` added.
- Added `skills` to `cloudsmith upstream`. Use `cloudsmith upstream skills list`, `create`, `update`, and `delete` to manage AI Skills upstreams. An AI Skills upstream caches skills and plugins from a GitHub repository. (#575)
- Added `--changelog` to `cloudsmith push skills`. Use it to add release notes to an AI Skills package. The option is available only for the `skills` format. (#564)
- Added `--compress` to `cloudsmith push skills`. With this option, you can pass a skill folder instead of a `.zip` archive. The CLI compresses the contents of the folder into a `.zip` archive, then uploads it. If you pass a folder without `--compress`, the command fails with a usage error. The archive leaves out files and folders named `.git`, `.env`, `.DS_Store`, or `__MACOSX`, and names that start with `._`. If the folder contains a symbolic link, the command fails with a usage error. The option is available only for the `skills` format. (#564, #599)

### Changed

- After a SAML login, `cloudsmith auth` saves the Workspace to `config.ini`. It writes to the `[profile:NAME]` section of the selected profile, or to `[default]` when you do not select a profile. The CLI writes to the file or directory that `--config-file` gives, or else to your user-level `config.ini`. If the `config.ini` does not exist, the CLI creates it.
- The credential-helper launchers on Linux and macOS now start with `#!/usr/bin/env sh` instead of `#!/bin/sh`, so they also work on systems that have no `/bin/sh`. (#586)
- The minimum version of `cloudsmith-api` is now 2.0.43. (#575, #608)

### Deprecated

- The old names of renamed options, environment variables, and `config.ini` keys are deprecated, and version 2.0.0 will remove them. Until then, they work as before, but the CLI prints a warning to stderr, once per run, that names the replacement. For example: ``Warning: `--org` is deprecated and will be removed in version 2.0.0. Use `--workspace` instead.`` `--help` no longer lists the old names, except `cloudsmith auth --help`, which marks `--token`, `--force`, and `--json` as deprecated. (#574)

  | Setting | Deprecated name | Replacement |
  | -- | -- | -- |
  | Proxy | `--api-proxy` | `--proxy` |
  | | `CLOUDSMITH_API_PROXY` | `CLOUDSMITH_PROXY` |
  | | `api_proxy` config key | `proxy` |
  | | `--allowed-api-proxy-suffixes`, `CLOUDSMITH_ALLOWED_API_PROXY_SUFFIXES` (hidden) | `--allowed-proxy-suffixes`, `CLOUDSMITH_ALLOWED_PROXY_SUFFIXES` |
  | SSL verification | `--without-api-ssl-verify`, `-S` | `--without-ssl-verify` |
  | | `CLOUDSMITH_WITHOUT_API_SSL_VERIFY` | `CLOUDSMITH_SSL_VERIFY=0` |
  | | `api_ssl_verify` config key | `ssl_verify` |
  | Workspace | `--org`, `--organization`, `--oidc-org`, `--owner` | `--workspace` |
  | | `-o` | `-w` |
  | | `CLOUDSMITH_ORG` | `CLOUDSMITH_WORKSPACE` |
  | | `org`, `organization`, `oidc_org` config keys | `workspace` |
  | Pagination | `--show-all` | `--page-all` |
  | `cloudsmith auth` | `--token`, `--force` | `--request-api-key` |
  | | `--json` | `--output-format json` |

  - The CLI warns only when an old name changes the result. It does not warn for a config key that the new key in the same section overrides, for an environment variable that the new variable overrides, for an empty value, or for `api_ssl_verify = true`, which is the default.
  - The credential helpers that Docker, Cargo, pnpm, Terraform, and other tools run (`cloudsmith credential-helper docker`, `cargo`, `pnpm`, `terraform`, and `generic`) do not print the warning. This includes a `~/.terraformrc` block with `--org` that an earlier version of `cloudsmith credential-helper install terraform` wrote. To update the block, run the install again.
  - `cloudsmith auth --token`, `--force`, and `--json`, and the `cloudsmith login` and `cloudsmith token` commands, now use the same warning format. The warning prefix is now `Warning:` instead of `DEPRECATION WARNING:`. `cloudsmith login` still stops working on November 20, 2026.
  - When you give an old and a new option on the same command line, such as `--org a --workspace b`, the new option now wins. Previously, the last option won.

### Fixed

- `cloudsmith list dependencies --help` now shows the help for the dependencies list. Before, it showed the help for the entitlements list. (#546)
- `cloudsmith credential-helper install terraform` now escapes the `terraformrc` args. Previously, a Windows path such as `C:\Users\jo\config.ini` in `--config-file` or `--credentials-file` made Terraform reject the full CLI config file. A `"` in an arg also made Terraform reject the file. A `${` in an arg could change the value that Terraform read. A `}` in an arg made the next install write an incorrect file. To fix a file that an earlier version wrote, run the install command again. (#543)
- `cloudsmith logout` no longer damages `credentials.ini` when a line follows an empty `api_key`. Previously, the CLI removed the next line that is not blank, for example on the second `logout`. When that line was a section header, such as `[profile:NAME]`, and that section also had a key, each later command failed with `DuplicateOptionError`. `cloudsmith logout` now also clears an `api_key` that uses `:` instead of `=`. The same fix applies when `cloudsmith login`, `cloudsmith tokens create --save-config`, `cloudsmith tokens refresh --save-config`, or `cloudsmith auth --request-api-key --save-config` write the API key. (#533)
- When `credentials.ini` has no `api_key` in the `[default]` section, `cloudsmith login` and the `--save-config` options now add the API key to that section. If the section does not exist, the CLI creates it. Previously, the CLI showed `UPDATED` but did not save the key. (#533)
- `cloudsmith credential-helper list` now shows the pnpm hosts in `.npmrc` when the pnpm launcher is missing. Previously, the command showed no hosts, and pnpm still tried to run the missing launcher for those hosts. (#554)
  - `list` also shows the pnpm hosts that you installed with `--bin-dir`. `cloudsmith credential-helper uninstall pnpm` now removes these `.npmrc` entries, as the Docker and Cargo uninstall commands do.
- A `[profile:NAME]` section in `config.ini` now keeps the `[default]` values of `telemetry`, `check_for_update`, `ssl_verify`, `api_ssl_verify`, and `ssl_verify_strict` when it does not set them. Previously, a profile that left out one of these keys reset it to `true`, so `--profile`/`-P` turned telemetry and the update check back on, and turned certificate verification back on. A key that no section sets is still `true`. (#597)
- The CLI now reads `config.ini` and `credentials.ini` as UTF-8. On Windows, a UTF-8 file with characters such as Cyrillic letters caused a `UnicodeDecodeError` in every command. A file in the Windows code page (for example cp1252) still loads. When the CLI changes a file, it keeps the encoding of that file and its UTF-8 byte order mark. The CLI creates new files as UTF-8. (#562)
- When the CLI cannot decode a `config.ini` or `credentials.ini`, for example a UTF-16 file, the error now gives the file path and tells you to save the file as UTF-8. (#562)
- `cloudsmith credential-helper list` now shows a helper as not configured when its config file is not valid, and it still lists the other helpers. This applies to a Docker `config.json` with a `credHelpers` value that is not an object, and to a Docker or Terraform config file that is not UTF-8. It also applies to a pnpm `.npmrc` that the CLI cannot read or decode. Previously, the command stopped with an error such as `AttributeError`. (#549)
- **Breaking:** `cloudsmith login`, `cloudsmith logout`, and `--save-config` on `cloudsmith auth` and `cloudsmith tokens` now set `credentials.ini` to mode `0600`. Only your user can read or change the file and its API key. Previously, the CLI created the file with mode `0660`, so all members of your group could read and change the API key. When the CLI writes an existing `credentials.ini` that you own, it also sets the mode to `0600`. The CLI does not change the mode when it only reads the file. Other users in your group can no longer read a `credentials.ini` that the CLI writes. On Windows, the CLI does not change the access to the file. (#553)
- `cloudsmith copy`, `move`, and `resync` with `--skip-errors` now ignore an API error, the same as `cloudsmith push`. The CLI prints the error one time, then `Skipping error and moving on.`, and exits with code 0. Previously, the CLI also printed the error a second time as an unexpected error (`Error: ApiException: ...`), sent an error report, and exited with code 1. (#552)
- The `--skip-errors` help text no longer says "when copying packages" for `move`, `resync`, and `push`. (#552)
- An empty optional trailing part in an `OWNER/REPO` argument now means that you did not give the part. For example, `cloudsmith repos get myorg/` lists the repositories in `myorg`. Before, it requested a repository with an empty name and printed a row of `None` values. `cloudsmith metrics entitlements myorg/` now works the same as `myorg`, and a `push` target such as `myorg/myrepo/ubuntu/` works the same as `myorg/myrepo/ubuntu`. An empty `OWNER` before a `REPO`, such as `/myrepo`, now gives a usage error. (#550)
- `cloudsmith credential-helper --help` now shows a correct summary for the `pnpm` helper. Before, it showed a part of the input description. The `pnpm` help also shows the correct output format, and its examples no longer join on one line. The `cargo` help examples no longer join on one line. (#547)
- `cloudsmith credential-helper install pnpm`, `uninstall pnpm`, and `list` now read and write `.npmrc` as UTF-8, as npm and pnpm do. On Windows, a home directory with characters such as Cyrillic or CJK letters caused a `UnicodeEncodeError`, and UTF-8 text in `.npmrc` was read incorrectly. The CLI keeps bytes that are not UTF-8 unchanged, and it reads a `.npmrc` that starts with a UTF-8 byte order mark. (#555)
- `cloudsmith mcp start`, `list_tools`, and `list_groups` now show the standard API error when the CLI cannot load the API schema. An API key that is not valid is one cause. The error includes the API detail and a hint, and `-F json` prints the standard JSON error. Previously, the commands printed an `HTTPStatusError` and sent an error report. `cloudsmith mcp start` writes the error to stderr, so the MCP client does not get it on stdout. (#561)
- When the API or a proxy answers the SAML IdP request with an HTML page or a JSON value that is not an object, `cloudsmith auth` now shows "Failed to authenticate via SAML!" with the reason. Before this fix, the CLI stopped with a `JSONDecodeError` or an `AttributeError`. The 2FA code exchange and the SAML token refresh now also reject a response that is not a JSON object. The 2FA code exchange also rejects a response without an access token. (#559)
- List commands that return no results now print `Results: 0 <items>`, not `Results: 1-0 (0) of 0 <items> (page: 1/1, ...)`. When the API response has no pagination headers, list commands print only the result count, not `of None`. (#545)
- An API request no longer waits without a limit when the API host accepts the connection but does not reply. A request now fails when it cannot connect in 30 seconds, or when it gets no data for 90 seconds. The API CDN waits 60 seconds for the API, so the CLI does not stop a slow request before the CDN does. If a request fails, the CLI retries it up to 6 times by default (`--error-retry-max`). A POST request has only the 30-second connection timeout, because a retry after a read timeout can create a second entry. File uploads and downloads do not change. (#538)
- Every command, including `--help`, no longer stops with `TypeError` or `AttributeError` about `ColorMode` when the installed `click` is older than 8.2. The CLI needs `click` 8.2 or later, but the install of another package can replace it with an older `click`. (#582)
- `cloudsmith credential-helper install cargo` no longer replaces a `credential-provider` that you set on a Cloudsmith registry in `config.toml`. The install keeps your provider and shows a warning that names the registry. Previously, the install replaced your provider, and `uninstall cargo` then removed it. (#532)
- `cloudsmith credential-helper uninstall pnpm` now removes the `pnpm-credential-cloudsmith` launcher when the `.npmrc` file does not exist. Previously, it printed `.npmrc file doesn't exist, nothing to do` and did not remove the launcher. The command does not create the `.npmrc` file. (#539)
- `cloudsmith credential-helper install` and `uninstall` no longer replace a Docker `config.json` or a Cargo `config.toml` that does not parse. Previously, the CLI read such a file as empty and wrote over it, so your settings were lost. Now the command stops with an error that names the file, and it does not write to the file. Correct or remove the file. Then run the command again. (#540)
- `cloudsmith credential-helper install` and `uninstall` no longer rewrite a config file when they make no change to its data. Previously, the CLI always rewrote a file in a different formatting, such as the tab-indented `config.json` that Docker writes. The command also made a `.bak` copy and reported changes that it did not make. (#540)
- When the API host name or the proxy host name does not exist, for example because of a typo in `--api-host`, commands now fail immediately. Previously, they retried for approximately 62 seconds without output. The CLI still retries a DNS failure that the operating system reports as temporary. (#542)
- When the CLI waits before it retries a failed connection or a 5xx response, it now writes `Request failed: retrying in N second(s) ...` to stderr. Previously, it waited without output. (#542)
- `cloudsmith mcp start` now stops without an error when the MCP client closes the connection while the server writes a reply. Previously, the command stopped with `BrokenPipeError` and exit status 1. (#583)
- The CLI now exits with status 1 when you interrupt it with Ctrl+C after the reader of its stderr has closed the pipe. Before, the CLI sent an error report and exited with status 120. (#567)
- `cloudsmith check rates` no longer stops with `TypeError` when the API does not give a value for an interval, limit, remaining count, reset time or throttled status. The command now shows `None` for that value. (#581)
- `cloudsmith whoami --verbose` now shows a credential from OIDC auto-discovery as `Authentication Method: OIDC Auto-Discovery`, with its source, for example `OIDC via GitHub Actions (org: acme, service: ci-service)`. Since 1.26.0, it showed these credentials as `SAML Token (primary)` with no source. In the JSON output, `auth.active_method` is now `oidc` instead of `sso_token`, and the new `auth.oidc.source` field gives the source. (#521)
- The source of a cached OIDC token now names the CI vendor, for example `OIDC via GitHub Actions [cached] (org: acme, service: ci-service)`. The OIDC token cache now stores the name of the vendor. A token that an earlier version cached still shows `OIDC [cached]` until it expires. (#521)

## [1.30.1] - 2026-10-28

### Changed

- After a SAML login, `cloudsmith auth` saves the Workspace to `config.ini`. It writes to the `[profile:NAME]` section of the selected profile, or to `[default]` when you do not select a profile. The CLI writes to the file or directory that `--config-file` gives, or else to your user-level `config.ini`. If the `config.ini` does not exist, the CLI creates it. (#517)
- The standalone binaries and the Docker image now use Python 3.14.10. Earlier Python 3.14 releases still trust the compromised eMudhra CA keys (CVE-2026-115557). (#565)
- The minimum version of `certifi` is now 2026.10.23. (#565)

### Fixed

- `cloudsmith credential-helper install pnpm` now ends `.npmrc` with a newline. Previously, a line that a shell appended to the file, such as `echo '//host/:_authToken=...' >> ~/.npmrc`, joined the last `tokenHelper` line. This made the `tokenHelper` path incorrect, and npm did not read the appended token. The install now also shows each `tokenHelper` line that it sets and the file that it writes to. To add the newline to an existing `.npmrc`, run the install again. If a line is already joined, split it into two lines before you run the install. If you do not, the install removes the appended token. (#528)
- OIDC authentication now works when the CLI cannot create its config directory, for example in a CI container with a read-only home directory. Previously, the CLI did not exchange the OIDC token and ran the command without credentials. Now the CLI exchanges the token. If the CLI cannot write the token to the disk cache, it continues without the cache. A malformed entry in the disk cache no longer stops the token exchange. (#531)
- `cloudsmith vulnerabilities` no longer stops with `IndexError` when a package has no vulnerability scan results. The command now shows the error "The package has no vulnerability scan results." and exits with the status of a 404 error. With `-F json`, it prints this error in the usual JSON error format. (#529)
- `cloudsmith vulnerabilities` no longer stops with `TypeError` or `AttributeError` when the API returns scan data without a list of scans, a list of results, or a severity. The command counts a result with no severity as `Unknown`. (#529)
- With `-F json`, list commands now give the correct `meta.pagination.page_results_len`. Earlier versions gave a value that was one less than the number of results on the page. (#524)
- List commands no longer fail with `ValueError` when the server sends a pagination header that is not an integer, such as `many`. The JSON output then has no `meta.pagination` data. (#524)
- `cloudsmith credential-helper uninstall docker` no longer creates the Docker `config.json` when the file does not exist. The command also no longer reports that it removed `credHelpers` entries when there is no file. This also applies to `--dry-run`. (#522)
- Fixed `cloudsmith mcp configure`, `cloudsmith download` and `cloudsmith update` when their output goes to a pipe or a file on Windows. Windows then uses a legacy encoding, such as cp1252, and these commands failed with `UnicodeEncodeError` after they did their work. The CLI now prints only ASCII text in the messages of these commands and in the dry-run message of `cloudsmith credential-helper`. (#525)
- Fixed `cloudsmith mcp configure` on Windows when a client configuration file contains non-ASCII text. The command read the UTF-8 file with the legacy Windows encoding. It then wrote incorrect characters back to the file, or it failed with `UnicodeDecodeError`. The CLI now reads the file as UTF-8. (#525)
- When the API returns an error body that is a JSON list, string, number, or `null`, the CLI now shows the HTTP status and the API message. Before this fix, the CLI stopped with `AttributeError: 'list' object has no attribute 'get'`, and `-F json` wrote nothing to stdout. (#526)
- `--api-headers "Authorization=username:password"` accepts a password that contains a colon. Before, all commands stopped with a `ValueError`. (#527)
- `--api-headers "Authorization=username"` without a password shows a usage error for `--api-headers`. Before, the CLI showed a traceback. (#527)
- `--api-headers` with a blocked header, such as `user-agent=x`, or with a value that has no `=`, shows a usage error. Before, the CLI showed a traceback. (#527)

## [1.30.0] - 2026-10-22

### Added

- Added anonymous error reporting. When a command fails with an unexpected error, the CLI sends a report to Cloudsmith through Sentry. Reporting is on by default, also in CI, and the CLI does not print a notice when it sends a report. (#459, #480, #504)
  - Not reported: usage errors, errors that the API returns, failed TLS certificate checks, a `config.ini` that cannot be parsed, and `Ctrl+C`.
  - A report contains the exception type and message (and those of any chained exceptions), the stack trace, the command name without its arguments, the CLI version and install method, the operating system, the CPU architecture, and the Python version.
  - Before the CLI sends a report, it removes API keys, passwords, email addresses, IP addresses, your user and machine names, host names that are not Cloudsmith hosts, and entitlement tokens that appear in URLs, in credential options, or in credential environment variables. It replaces local file paths with placeholders. The error message can still include workspace, repository, and package names.
  - The CLI never sends environment variables, local variables, or source code.
  - A failed command waits a maximum of 2 seconds for the report to send.
  - To turn it off, set `DO_NOT_TRACK` or `CLOUDSMITH_NO_TELEMETRY` to `1`, `true`, or `yes`, or set `telemetry = false` in the `[default]` section or a `[profile:NAME]` section of `config.ini`. Any other value of the environment variables, such as `0` or `false`, leaves reporting on. There is no command-line option.
  - The CLI now depends on `sentry-sdk` 2.x.
- Added `--ssl-verify/--without-ssl-verify` (environment variable `CLOUDSMITH_SSL_VERIFY`, config key `ssl_verify`) to control certificate verification for API, SAML, upload, download, MCP, and update connections. Verification stays on by default. `--without-api-ssl-verify` (`-S`), `CLOUDSMITH_WITHOUT_API_SSL_VERIFY`, and the `api_ssl_verify` config key still work. When the old and the new name are both set in the same place, the new one wins. (#499)
- Added `--ssl-verify-strict/--without-ssl-verify-strict` (environment variable `CLOUDSMITH_SSL_VERIFY_STRICT`, config key `ssl_verify_strict`) to control strict X.509 certificate verification (`VERIFY_X509_STRICT`) for the same connections. To turn it off, use `--without-ssl-verify-strict`, set `CLOUDSMITH_SSL_VERIFY_STRICT=0`, or set `ssl_verify_strict = false` in `config.ini`. Python 3.13 and later turn strict verification on by default, so certificates from TLS-intercepting proxies that lack some extensions fail verification. The standalone binaries use Python 3.14, so this applies to them. With `--without-ssl-verify-strict`, the CLI still verifies the certificate chain and the host name. On Python 3.11 and 3.12, the option has no effect. (#499)
- Added `--proxy` (environment variable `CLOUDSMITH_PROXY`, config key `proxy`) to set the proxy for all HTTP requests of the CLI: API, SAML, upload, download, MCP, update, credential helper, OIDC, and error report connections. `--api-proxy`, `CLOUDSMITH_API_PROXY`, and `api_proxy` still work. When the old and the new name are both set in the same place, the new one wins. Without a configured proxy, the CLI uses `HTTPS_PROXY`, `HTTP_PROXY`, and `NO_PROXY`. The hidden `CLOUDSMITH_ALLOWED_PROXY_SUFFIXES` setting replaces `CLOUDSMITH_ALLOWED_API_PROXY_SUFFIXES`, which still works. (#505)
- Added the connection options, such as `--proxy` and `--without-ssl-verify-strict`, to `cloudsmith update`. The daily background update check now uses the proxy and certificate options of the command that runs it. Commands that make no HTTP requests no longer run the check; the next command that makes requests runs it. `cloudsmith --version` still runs it. (#499, #505)

### Changed

- The minimum version of `requests` is now 2.32.5. (#499)
- `cloudsmith domains list` and the credential helpers now get the domains from `GET /v2/workspaces/{workspace}/domains/` on the configured API host. This list includes the Cloudsmith-owned hosts, so the CLI no longer has a built-in table of Cloudsmith hostnames. The CLI caches the domains for 7 days, separately for each API host. Use `--refresh` to bypass the cache. (#476)
- **Breaking:** `cloudsmith domains list` keeps version 1 of its JSON document, but `primary` and `created_at` are now always `null`, because the API does not return them. Previously, the built-in Cloudsmith hosts had `primary` set to `true`. For a workspace, the hosts are in the preference order of the API, so a script that picked hosts by `primary` can use the list order instead. `domain_type` can also be `cloudsmith_api`. (#476)
- Without a workspace, `cloudsmith domains list` lists the domains that earlier runs cached. If no domains are cached, it gets the domains of the first workspace that the credential is a member of. Without a credential, the list is empty. Previously, it always listed the built-in Cloudsmith hosts. (#476)
- `cloudsmith credential-helper install` now configures the Cloudsmith-owned hosts that the API lists for the workspace. It falls back to its built-in default host, such as `docker.cloudsmith.io`, when it gets no domains: with `--no-discover` or `--dry-run`, without a workspace or an API key, when the API lists no host for that format, or when the API request fails. (#476)
- The Terraform credential helper now adds the workspace to the token for every host that the API lists as Cloudsmith-owned. Previously, it did this only for `*.cloudsmith.io` and `*.cloudsmith.com` hosts. (#476)
- `cloudsmith credential-helper install terraform` now writes `-w <workspace>` into the `terraformrc` args, not `--org`. A block that has `--org` continues to work. The install also writes `--api-host` and `--proxy` when you set them, so the helper gets the domains from that API host through that proxy. Without a workspace, the install tells you how to set one. (#488, #505)
- **Breaking:** `cloudsmith credential-helper install` and `uninstall` now use `~/.cloudsmith/bin` for the launcher when you do not give `--bin-dir`. Previously, they used the directory of the `cloudsmith` executable if it was writable, and otherwise `~/.local/bin` (`%LOCALAPPDATA%\Cloudsmith\bin` on Windows). Terraform still uses its plugin directory. If `~/.cloudsmith/bin` is not on `PATH`, `install` for docker and cargo shows the command that adds it. `cloudsmith credential-helper list` looks only in `~/.cloudsmith/bin`, so it reports a launcher from an earlier version as not installed. To remove that launcher, run `uninstall` with `--bin-dir` set to its directory. (#482, #491)
- The hint shown for a `401 - Unauthorized` error when no credential is set no longer suggests `cloudsmith token`. It now suggests `CLOUDSMITH_API_KEY` or `cloudsmith auth`. The `cloudsmith login` messages now say "API key" instead of "API token", and the hint for an expired session says "SAML" instead of "SSO". (#489)
- Messages, help text, and the README now say SAML instead of SSO for the session and its tokens, for example `The SAML session has expired`. JSON keys and values, such as `"method": "sso"` and the `sso` key of `cloudsmith whoami`, do not change. (#504)

### Deprecated

- `cloudsmith login` and its `cloudsmith token` alias are deprecated, and will stop working on November 20, 2026, when Cloudsmith disables username and password login. See the [Cloudsmith changelog](https://cloudsmith.com/changelog). Until then, both commands work as before, but they print a deprecation warning to stderr before they prompt for credentials. Once the server disables password login (`410 Gone`, or `404` after the endpoint is deleted), they fail with a message that explains how to get an API key instead. Other errors, such as outages or wrong credentials, are reported as before. To replace them, set `CLOUDSMITH_API_KEY` to an API key from the Cloudsmith web app (your user menu, then **Personal API Keys**), or run `cloudsmith auth --workspace <workspace>` to log in with SAML. See [Getting your API key](https://docs.cloudsmith.com/developer-tools/cli#getting-your-api-key). (#489)

### Removed

- **Breaking:** Removed support for the `[domains]` section of `config.ini`. The CLI ignores an existing section without a warning. The section set the table of hosts for a dedicated deployment. Set `api_host` to the deployment's API host instead; that API host supplies the domains. (#476)

### Fixed

- The configured proxy now also applies to the domain lookups of the credential helpers, the background update check, the AWS and Google Cloud OIDC detectors, and error reports. Previously, these connections did not use `--api-proxy`. The Google Cloud metadata server uses plain HTTP, so the CLI connects to it directly. (#505)
- The configured proxy now takes precedence over the `HTTPS_PROXY` and `HTTP_PROXY` environment variables. Previously, these variables replaced `--api-proxy` for API, upload, and download connections. (#505)
- The docker, pnpm, cargo, and terraform launchers of the standalone binary now quote the path of the binary correctly. A path with `$` or a backtick no longer breaks the launcher on Linux and macOS. (#492)
- The `cloudsmith policy vulnerability create` and `update` help examples now use the `on_violation_quarantine` field. Previously, they showed `quarantine_on_violation`. (#501)
- A failed TLS certificate check now stops the command at once, and the error shows a hint with the cause. For a failed strict X.509 check, the hint gives `--without-ssl-verify-strict` and `CLOUDSMITH_SSL_VERIFY_STRICT=0`. For a certificate from a CA that is not trusted, it gives `REQUESTS_CA_BUNDLE`. Previously, the CLI retried the request for up to 63 seconds with no output, and the error did not say what to do. (#504)
- When the CLI cannot renew an expired SAML session, the message now includes the error, in `cloudsmith auth`, the credential helpers, and every other command. Previously, every network failure showed the same message, also with `--debug`. (#504)
- `cloudsmith push` now reports a failed connection to the upload host, and a failed completion of a multi-part upload, as `Failed to upload file!`, the same as other API errors. Previously, it stopped with an unexpected error. (#504)
- `cloudsmith download` now exits with code 1 when a file does not download. Files without a download URL are skipped and still exit with code 0. Previously, it exited with code 0 even when every file failed. (#504)
- `cloudsmith tokens create` now shows the error and exits with a non-zero code when the API request fails. Previously, it showed nothing, or only the detail of a `401`, and exited with code 0. With `--save-config`, it no longer stops with an `AttributeError` after JSON output or when you decline to replace an existing token. (#504, #508)
- `cloudsmith upstream FORMAT create`, `cloudsmith repositories create`, and the `cloudsmith policy` `create` commands now show a usage error when the config file has no `name`. Previously, they stopped with an `AttributeError`. (#504)
- `cloudsmith credential-helper install cargo` now registers the credential provider when `~/.cargo/config.toml` exists but has no `[registry]` table. Previously, it wrote an empty `[registry]` table and reported success, and the provider was registered only after a second install. (#506)

## [1.29.0] - 2026-10-15

### Added

- Added Google Cloud (GCP) support to OIDC credential auto-discovery. Install with the `gcp` extra (`pip install cloudsmith-cli[gcp]`) to use an attached service account, a `GOOGLE_APPLICATION_CREDENTIALS` service-account key, or local service-account impersonation via ADC. The CLI requests an ID token with audience `cloudsmith` by default, using IAM `generateIdToken` if the metadata identity endpoint returns 404 (requires `iam.serviceAccounts.getOpenIdToken`). User ADC requires its OAuth client ID as the explicitly configured audience. Unsupported ADC types and installations without the extra are skipped. The detector supports the existing order/disable controls using the id `gcp`.
- Added `--include-connected` to `cloudsmith list packages`. The flag includes packages from the active connected repositories of the repository. The table output adds an `Origin Repository` column that shows where each package is stored. The JSON output gives this value in `origin_repository`, which is `null` for local packages. Download URLs such as `cdn_url` point at the requesting repository, not the origin repository.
- Added Buildkite support to OIDC credential auto-discovery. In Buildkite jobs, the CLI requests an ID token from `buildkite-agent` using audience `cloudsmith` by default. The detector supports the existing order/disable controls using the id `buildkite`.

### Changed

- The minimum version of `cloudsmith-api` is now 2.0.38.
- `cloudsmith repos list` now shows the repository identifier (`WORKSPACE/REPOSITORY`) in the first column. The table no longer shows the repository display name. (#465)
- The standalone binaries now include the Python 3.14 runtime. (#467)

### Removed

- Removed support for Python 3.10. The Python package now requires Python 3.11 or later. (#469)

### Fixed

- The package metadata commands no longer wait without a limit for a v2 API that does not respond. A connection that takes more than 30 seconds fails. A request that gets no data for 30 seconds also fails, except a request to add or validate metadata. The CLI then retries the request as `--error-retry-max` sets.
- The CLI no longer sends the API key to another host when a request is redirected there. This applies to all API calls, uploads and downloads.

## [1.28.0] - 2026-10-07

### Added

- Added `cloudsmith update` to update standalone binary installs in place. The CLI also checks for new versions in the background and prints a notice with the release link and the update command for your install method. See [Updating](https://docs.cloudsmith.com/developer-tools/cli#updating) for more information. (#419)

### Fixed

- MCP tools that use the v2 API, such as `analytics_logs_package_list`, no longer fail with a 404 error. Previously, the MCP server sent these requests without the `/v2` prefix.
- The CLI no longer prompts for a keyring password when no user can answer. A run is non-interactive when `CI` is set or when no controlling terminal is available. In such a run, a keyring call that needs a password that was not supplied fails without a prompt. OIDC tokens then use the on-disk cache, and `cloudsmith auth` prints why it did not store the SSO tokens. Previously, headless Linux agents printed `GetPassWarning: Can not control echo on the terminal` after each OIDC exchange. To keep a keyring in CI, set `CLOUDSMITH_KEYRING_BACKEND` to a backend that does not prompt, or to an encrypted backend together with `CLOUDSMITH_KEYRING_KEY`.
- `CLOUDSMITH_KEYRING_KEY`, `CLOUDSMITH_KEYRING_DIR`, and `CLOUDSMITH_KEYRING_FILE_PATH` now apply to the default keyring on headless Linux. That keyring is a chain of backends. Previously, the CLI applied these settings to the chain and not to the encrypted backend that stores the values, so the settings had no effect.
- A `CLOUDSMITH_KEYRING_KEY` that does not unlock the keyring file no longer stops commands such as `logout` and `whoami` with a `ValueError`. The CLI treats the keyring as not available. The CLI also unlocks an encrypted keyring file once for each run, not once for each keyring call.

## [1.27.0] - 2026-09-08

### Added

- Added `-w` and `--workspace` as the shared Workspace option used by authentication, OIDC, and custom-domain discovery. Set `CLOUDSMITH_WORKSPACE` or `workspace` in `config.ini` to configure it once for every command.
- Added a Terraform credentials helper for Cloudsmith registries. `cloudsmith credential-helper install terraform` writes a `terraform-credentials-cloudsmith` launcher into Terraform's plugin directory (`~/.terraform.d/plugins` by default; override with `--bin-dir`) and adds a `credentials_helper "cloudsmith"` block to `~/.terraformrc`, so `terraform init` authenticates against a Cloudsmith Terraform registry with no token on disk, using your existing CLI credentials (env, config, keyring, or OIDC). The resolved `--org`, `-r/--repo`, `-P/--profile`, and any non-default `--config-file`/`--credentials-file` are baked into the terraformrc `args` list, so `terraform init` resolves the same credentials as the install invocation with no environment variables. `get` returns `{"token": "..."}` for a Cloudsmith host (including custom domains) and `{}` for any other host so Terraform falls back to its own credential sources; `store`/`forget` are unsupported (`store` drains its stdin payload before erroring, per the protocol). Missing credentials for a Cloudsmith host produce an actionable error rather than a traceback. Manage with `cloudsmith credential-helper uninstall terraform` and `cloudsmith credential-helper list`.
- Added `--color {auto,always,never}` and support for `NO_COLOR`, `CLOUDSMITH_FORCE_COLOR`, and `TERM=dumb` to control ANSI output.
- Failed OIDC token exchanges now print diagnostics for the configured Workspace, service, API host, detector, and decoded JWT header and claims without printing the raw token.

### Changed

- `cloudsmith domains list` now includes the Workspace slug in a `workspace` field.
- `cloudsmith auth` now reuses an existing SSO session when it can be renewed.
- `cloudsmith auth` now reports the SSO access-token expiry in normal and JSON output.
- SAML two-factor codes are now visible while entered, making numeric input errors easier to spot.

### Fixed

- SSO access tokens now refresh based on their JWT expiry. Transient refresh failures retain usable tokens, while expired or rejected sessions fall back to other authentication.
- SAML authentication now tries callback ports `12400` through `12404` instead of failing when port `12400` is occupied.
- Raised minimum dependency versions to incorporate current security fixes for Cryptography, PyJWT, MCP, Pydantic Settings, and Starlette.

## [1.26.0] - 2026-08-26

### Added

- `cloudsmith repos gpg`: view, upload, or regenerate the GPG key your repository signs its package indexes with. No more trips to the web app.
- `cloudsmith repos privileges`: see who has explicit access to a repository, then grant, revoke, or replace it wholesale, all from the terminal.
- A Cargo credential provider. Run `cloudsmith credential-helper install cargo` once and Cargo authenticates to your Cloudsmith registries with your existing CLI credentials. No `cargo login`, no token on disk, and crates.io is left untouched.

### Changed

- The CLI starts noticeably faster. Heavy dependencies now load only when a command needs them.
- `cloudsmith copy` now tells you exactly what it copied, including the `slug_perm`, just like `push`.

### Fixed

- macOS finally remembers "Always Allow". The CLI now updates keychain items in place instead of recreating them, so the recurring permission prompts stop for good.
- Every profile now keeps its own SSO session. Profiles that point at the same API host no longer clobber each other.
- A dead SSO session now cleans itself up and asks you to log in again, instead of nagging you every half hour.
- Retry notices for throttled requests go to stderr, keeping stdout clean for scripts.
- The pnpm credential helper now always sends `Bearer`, fixing authentication in Docker containers and other places pnpm's own detection missed.

## [1.25.0] - 2026-08-24

### Added

- Added Nix package and upstream support. Use `cloudsmith push nix` to upload Nix packages and `cloudsmith upstream nix` to manage Nix channel upstreams.
- Added a pnpm credential helper. `cloudsmith credential-helper install pnpm` registers `pnpm-credential-cloudsmith` in the user-level `.npmrc`, using existing CLI credentials for Cloudsmith registries. It supports custom-domain discovery, additional `--domain` values, `--no-discover`, `--dry-run`, listing, and uninstalling.
- Added `CLOUDSMITH_KEYRING_FILE_PATH` and `CLOUDSMITH_KEYRING_DIR` to relocate tokens stored by the bundled file-based keyring backends. An explicit file path takes precedence over the directory, and `KEYRING_PROPERTY_FILE_PATH` takes precedence over its Cloudsmith alias.

### Changed

- API hosts supplied by `--api-host`, `CLOUDSMITH_API_HOST`, or `api_host` are now normalised by trimming whitespace and trailing slashes and adding `https://` when no scheme is present. If a previously configured host ended in a slash, run `cloudsmith auth` again because its keyring key has changed.
- Non-MCP commands now start faster by loading the MCP dependency only when an `mcp` command runs.

### Fixed

- Failed package synchronisation in JSON output mode now returns a machine-readable error containing the API's reason, status, and stage.
- `cloudsmith entitlements list` now shows pagination details in human-readable output and correctly distinguishes the visible page from results retrieved with `--page-all`.
- SAML authentication now directs users from the browser to the terminal for 2FA, retries rejected codes until cancelled, and includes API error details when authentication fails.

## [1.24.0] - 2026-08-18

### Added

- `CLOUDSMITH_KEYRING_BACKEND` is now accepted as an alias for `PYTHON_KEYRING_BACKEND`. If both are set, `PYTHON_KEYRING_BACKEND` takes precedence.
- `CLOUDSMITH_KEYRING_KEY` is now accepted as an alias for `KEYRING_PROPERTY_KEYRING_KEY`, letting the bundled `keyrings.cryptfile`/`keyrings.alt` encrypted backends be unlocked non-interactively (e.g. in headless containers) without an interactive `getpass()` prompt. If both are set, `KEYRING_PROPERTY_KEYRING_KEY` takes precedence. Note: both bundled backends override `KeyringBackend.__init__` without calling `super().__init__()`, so `keyring`'s own automatic `KEYRING_PROPERTY_*` handling never runs for them — we apply it ourselves after resolving the backend.
- `cloudsmith auth --no-browser` skips the automatic browser launch and prints the SAML IDP URL to open manually, for shells where launching a browser is unwanted or unreliable.

### Fixed

- `cloudsmith auth` no longer fails when it can't launch a browser. `webbrowser.open()` raises `webbrowser.Error` where no runnable browser is found (Cygwin, headless shells) and returns `False` on other launch failures; neither outcome was handled, so the command either crashed or silently waited on a callback the user had no way to trigger. Either outcome now prints the IDP URL with instructions to open it manually, and authentication continues against the same local callback.
- `python -m cloudsmith_cli` now exits non-zero when a command fails. `AliasGroup.main` runs click with `standalone_mode=False` so click returns the exit code from `ctx.exit()` rather than raising `SystemExit`, and the module entrypoint discarded that return value — so a failed push, or an unauthorised request, exited 0. The `cloudsmith` console script and the standalone binaries already wrapped `main()` in `sys.exit()` and were unaffected.
- The hint shown for a 401 when a credential is set no longer claims the cause is a missing permission. A 401 does not tell the CLI whether the credential is invalid, expired, or simply has no access to the resource, so the hint now names those possibilities and asks the user to check their credentials, instead of contradicting the `401 - Unauthorized` status it accompanies.
- The AWS OIDC detector now resolves the AWS region for its STS client with the AWS CLI precedence: explicit session region, `AWS_REGION`, `AWS_DEFAULT_REGION`, the shared config file, then EC2 instance metadata. botocore's own session resolution does not read `AWS_REGION` and never consults instance metadata, so on hosts that configure the region only through those sources the client targeted the legacy global STS endpoint instead of the regional one.
- `--debug` now prints the CLI's debug log records to stderr; previously the flag was recorded but no log handler was installed, so the records went nowhere. The flag is also honoured when set on the group (`cloudsmith -d <command>`) or through the config file, where the subcommand's own flag default used to overwrite it.

### Changed

- The minimum supported `click` version is now 8.2.

## [1.23.0] - 2026-08-14

### Added

- The packaged binary now bundles `keyrings.cryptfile` and `keyrings.alt`, encrypted/file-based `keyring` backends, so a host with no OS keyring (e.g. a headless Linux container) can still persist SSO/OIDC tokens via `PYTHON_KEYRING_BACKEND`.

## [1.22.0] - 2026-08-11

### Added

- `cloudsmith push deb` now derives a Debian source package's members from its `.dsc`, so `cloudsmith push deb <owner>/<repo>/<distro>/<release> foo_1.0-1.dsc` is enough where `--sources-file` and `--changes-file` previously had to be worked out by hand (and their suffixes vary: `.orig.tar.gz`, `.orig.tar.bz2`, `.debian.tar.xz`, `.diff.gz`, ...). The `Checksums-Sha256:` or `Files:` field of the `.dsc` is read — plain or OpenPGP-clearsigned — and the upstream/native source archive becomes `--sources-file` while the Debian packaging archive becomes `--changes-file`, for the `1.0`, `2.0`, `3.0 (native)` and `3.0 (quilt)` source formats. `--dsc-file` names a `.dsc` other than `PACKAGE_FILE`, and an explicit `--sources-file` or `--changes-file` still wins for its own field. A detached upstream signature (`*.orig.tar.*.asc`) is skipped with a warning, since the deb package format has no field to carry it; a multi-component source package (`*.orig-<component>.tar.*`) is rejected outright, because leaving a component behind would upload incomplete source.
- `cloudsmith domains list` lists the hosts Cloudsmith can authenticate as a versioned JSON document: `{"version": 1, "domains": [{"host": ..., "format": ..., "type": ..., "domain_type": ..., "org": ..., "repository": ..., "primary": ..., "created_at": ...}]}`. The built-in list can be replaced by a `[domains]` section in a trusted `config.ini` — each entry maps a hostname to the format it serves, or to `download`/`upload` — for dedicated deployments. An organisation's own custom domains are listed ahead of the built-in hosts, and a custom domain that is disabled or not yet validated is left out entirely, since it serves nothing. `--format` and `--repo` narrow the list to the hosts usable for a package format or repository, most-preferred first, and `--domain-type` to those with one purpose: `download`, `upload`, `api` or `native_api`.
- The Cloudsmith organisation is now named by `--org`, with `--organization` and `--oidc-org` accepted as aliases for the same option, and `org`, `organization` or `oidc_org` accepted in `config.ini`. `--oidc-org` named the setting after the first feature that wanted it; it is read by custom-domain discovery as well as OIDC token exchange, so it is now named after what it is. The `CLOUDSMITH_ORG` environment variable is unchanged, and `credential-helper install` no longer has a separate `--org` of its own.

### Fixed

- Logging in via SSO no longer leaves a previously loaded API key attached to later requests. `initialise_api()` reset request headers on every call but never cleared the underlying API key, which `Configuration.set_default()` makes sticky across calls — so a session that had read an API key from `credentials.ini` could carry both an `Authorization: Bearer` header and a stale `X-Api-Key` after SSO login, with the API able to authenticate as the pre-login identity while the CLI reported a successful login.
- `cloudsmith credential-helper install docker --dry-run` no longer makes a live API call or overwrites the on-disk custom-domain cache. Custom-domain discovery ran before the dry-run short-circuit, so a dry run had the same side effects as a real install; discovery is now skipped under `--dry-run` and reported as such in the planned actions.

## [1.21.0] - 2026-08-03

### Added

- `cloudsmith credential-helper generic` resolves a credential through the full provider chain (API key, `credentials.ini`, system keyring, OIDC) and emits it as a versioned JSON document — `{"version": 1, "username": "token", "password": "<token>"}` — for tools that shell out to the CLI rather than importing it. It takes no arguments: a Cloudsmith token is organisation-wide, so the host it will be used against does not change which credential resolves. Errors exit non-zero with a message on stderr and never emit a partial document.

## [1.20.2] - 2026-07-31

### Fixed

- Files larger than 100MB now upload correctly when authenticated via SSO or OIDC. The multi-part upload read its credentials from `opts.api_key`, which is only populated by `--api-key`, `CLOUDSMITH_API_KEY` or `credentials.ini` — so with an SSO session or OIDC auto-discovery it was empty, the auth header was dropped, and the part upload failed with a misleading `404 - Not Found` ("this usually means the user/org is wrong or not visible") even though every preceding API call had succeeded. Credentials are now taken from the resolved credential chain, with SSO access tokens sent as a bearer `Authorization` header and API keys/OIDC tokens as `X-Api-Key`.
- `cloudsmith download` now authenticates with OIDC credentials. It resolved its own auth from `opts.api_key` plus a direct keyring read, which between them cover neither OIDC auto-discovery nor any future credential source, so downloads from a private repository in an OIDC-authenticated pipeline were attempted anonymously. It now uses the same resolved credential as every other command.
- The hint shown on a `401 - Unauthorized` now reflects how the session actually authenticated. It branched on `opts.api_key`, so an OIDC-authenticated session was told "You don't have an API key or access token set" despite being authenticated, and an SSO session whose token had expired could be told to check its permissions instead of to re-run `cloudsmith auth`.

## [1.20.1] - 2026-07-30

### Fixed

- Standalone binaries again propagate CLI exit codes. In 1.20.0 the frozen entry point discarded the command's return value, so API failures exited 0 — for example `cloudsmith whoami` with an invalid API key reported success — breaking scripted authentication checks. Installs from PyPI (pip) were unaffected.

## [1.20.0] - 2026-07-30

### Added

- Standalone, self-contained CLI binaries built with PyInstaller for Linux (x86_64/aarch64, glibc and musl), macOS (arm64/x86_64) and Windows (x86_64). Each release attaches the per-platform archives and SHA256 checksums to the GitHub release and pushes them to Cloudsmith. The binaries bundle Python and all native dependencies, so no Python installation is required.
- Linux binary archives are GPG-signed. Each `cloudsmith-<version>-linux-*.tar.gz` ships a detached `.sig` alongside it, verifiable with `gpg --verify` against the published Cloudsmith CLI signing key.
- Released binaries are tagged on Cloudsmith by platform — `os`, `arch`, `libc` (Linux), the full target, and a type tag (`standalone-binary`/`signature`) — so CI/CD can select the right artifact via the package query API, for example `version:1.20.0 AND tag:standalone-binary AND tag:linux AND tag:x86_64 AND tag:musl`.
- Each release publishes a per-target install manifest (`cloudsmith-cli-manifest-<target>`) to Cloudsmith alongside the binaries, recording the archive name, download URL and SHA256 checksum, so install scripts can resolve and verify the correct binary via `.../raw/names/cloudsmith-cli-manifest-<target>/versions/{<version>|latest}/manifest.txt`.

### Changed

- **`cloudsmith whoami` now exits with code 1 when not authenticated** (and 0 when authenticated), across all output formats, so scripts and CI pipelines can check authentication status without parsing the output. The command's output itself is unchanged.
- The Homebrew tap (`cloudsmith-io/cloudsmith-cli`) now installs the standalone binary instead of the Python zipapp, so `python@3.10` is no longer a dependency — existing installs transition transparently via `brew upgrade cloudsmith-cli` (the orphaned `python@3.10` can be removed with `brew autoremove`), and `brew install cloudsmith-io/cloudsmith-cli/cloudsmith` now works as a shorter alias.
- The official Docker image now ships the standalone musl binary on a plain Alpine base instead of the Python zipapp — the image no longer contains a Python runtime.
- The Docker image now carries standard OCI labels (`org.opencontainers.image.*`: source, version, revision, licenses); the Docker Hub image additionally publishes the conventional floating tags (`latest`, major, and major.minor).
- Packaging migrated to `pyproject.toml` + `uv` (`setup.py`/`setup.cfg` retired); builds now use `uv build` with a committed `uv.lock`. This does not change how the CLI is installed from PyPI.

### Removed

- The multi-platform PEX zipapp (`cloudsmith.pyz`) is no longer built or published; the standalone per-platform binaries replace it. Anything that consumed `cloudsmith.pyz` from GitHub releases or the Cloudsmith raw repository (for example `cloudsmith-cli-action` with `executable: true`) must switch to the new binary archives.

### Security

- Stricter acceptance of API hosts and proxies. When `api_host` or `api_proxy` comes from a directory-relative `config.ini` (one found in the current working directory), the host must now match an allow-listed suffix — `api_host` allows `*.cloudsmith.io`/`*.cloudsmith.com` by default, `api_proxy` has no default and is rejected — preventing a checked-in config from redirecting credentials to an attacker-controlled endpoint. Values from CLI flags, environment variables, user-level config or an explicit `--config-file` are unaffected; additional trusted suffixes can be supplied via the `CLOUDSMITH_ALLOWED_API_HOST_SUFFIXES`/`CLOUDSMITH_ALLOWED_API_PROXY_SUFFIXES` environment variables.

## [1.19.0] - 2026-06-11

### Added

- Added a Docker credential helper for Cloudsmith registries. `cloudsmith credential-helper install docker` installs a `docker-credential-cloudsmith` launcher binary and registers it in `~/.docker/config.json`, so Docker authenticates to Cloudsmith registries automatically using your existing CLI credentials — no manual `docker login` required. Custom Cloudsmith registry domains are discovered via the API and cached locally; add extra hostnames with `--domain` (repeatable), disable discovery with `--no-discover`, or preview changes with `--dry-run`. Manage installed helpers with `cloudsmith credential-helper uninstall docker` and `cloudsmith credential-helper list`.
- Added Bitbucket Pipelines to OIDC credential auto-discovery. When a pipeline step sets `oidc: true`, the CLI reads the OIDC token from the `BITBUCKET_STEP_OIDC_TOKEN` environment variable and exchanges it for a Cloudsmith access token. Works out of the box with no extra dependencies.
- Added CircleCI to OIDC credential auto-discovery. When running in CircleCI, the CLI reads the OIDC token from the `CIRCLE_OIDC_TOKEN_V2` (preferred) or `CIRCLE_OIDC_TOKEN` environment variable and exchanges it for a Cloudsmith access token. Works out of the box with no extra dependencies.
- Added Azure DevOps to OIDC credential auto-discovery. When running in an Azure DevOps pipeline, the CLI fetches an OIDC token from the `SYSTEM_OIDCREQUESTURI` endpoint using the pipeline's `SYSTEM_ACCESSTOKEN` and exchanges it for a Cloudsmith access token. Works out of the box with no extra dependencies.
- Added GitHub Actions to OIDC credential auto-discovery. When running in GitHub Actions (with `id-token: write` permission), the CLI fetches an OIDC token from the Actions runtime endpoint and exchanges it for a Cloudsmith access token. Works out of the box with no extra dependencies.
- Added a generic fallback to OIDC credential auto-discovery. When no dedicated environment is detected, the CLI reads an OIDC token from the `CLOUDSMITH_OIDC_TOKEN` environment variable (useful for Jenkins or any custom CI/CD) and exchanges it for a Cloudsmith access token. Works out of the box with no extra dependencies.
- Added GitLab CI to OIDC credential auto-discovery. When running in GitLab CI/CD, the CLI reads the OIDC token from the `CLOUDSMITH_OIDC_TOKEN` environment variable (configured via `id_tokens` in `.gitlab-ci.yml`) and exchanges it for a Cloudsmith access token. Works out of the box with no extra dependencies.
- Added controls for OIDC detector selection. Set `CLOUDSMITH_OIDC_<DETECTOR>_DISABLED=true` to skip a specific detector (only the literal `true` disables), or use `--oidc-detector-order` (env var `CLOUDSMITH_OIDC_DETECTOR_ORDER`) with a comma-separated list of detector ids to override which detectors are considered and the order they are tried in. When both are set, disable flags take precedence over the order list. Both controls can also be set in `config.ini` via the `oidc_detector_order` and `oidc_disabled_detectors` keys (the latter additive with the `*_DISABLED` env vars). Unknown ids in the order, or controls that leave no detector enabled, are surfaced as a warning. Detector ids: `aws`, `azure_devops`, `bitbucket`, `circleci`, `generic`, `github`, `gitlab`.

### Fixed

- The official Docker image now runs as a dedicated non-root `cloudsmith` user (uid 1000) instead of root.
- The PyJWT dependency now declares the `crypto` extra (`PyJWT[crypto]`), fixing zipapp (`.pyz`) builds that previously shipped without cryptography wheels and failed at startup on macOS.

### Security

- Upgraded vulnerable dependencies — `mcp` 1.9.1 → 1.27.2 plus transitive upgrades (`urllib3`, `requests`, `starlette`, `python-multipart`, `python-dotenv`, `idna`, `pygments`, `pytest`) — resolving all open Dependabot alerts.


## [1.18.0] - 2026-06-09

### Added

- OIDC credential auto-discovery for CI/CD. When `CLOUDSMITH_ORG` and `CLOUDSMITH_SERVICE_SLUG` are set, the CLI auto-detects a supported cloud environment, obtains a vendor OIDC token, and exchanges it for a short-lived Cloudsmith API token — no static API key required. Initial support is for AWS (install the extra with `pip install cloudsmith-cli[aws]`). Tunable via `--oidc-org`, `--oidc-service-slug`, `--oidc-audience`, and `--oidc-discovery-disabled` (and matching `CLOUDSMITH_OIDC_*` env vars). The detector skips itself silently when its dependencies are not installed.
- `cloudsmith mcp configure` now supports Claude Code as a client (`--client claude-code`), registering the Cloudsmith MCP server in `~/.claude.json`.

### Changed

- Authentication now resolves credentials through an explicit, predictable provider chain: CLI flag → environment variable → credentials file → keyring → OIDC. This separates the previously combined credential sources and makes precedence deterministic.

### Fixed

- `metadata list` filters (`--source-kind`, `--classification`) now send the enum name the v2 API expects instead of an integer, fixing an HTTP 400 on every filtered list. Valid source kinds: `unknown, system, upstream, custom, third_party`; classifications: `unknown, intrinsic, security, provenance, sbom, generic`.

## [1.17.0] - 2026-05-18

### Added

- Added `metadata` command group for managing arbitrary JSON metadata (SBOM, BuildInfo, custom) attached to a package.
  - `metadata add`: Attach a new metadata entry to a package. Accepts inline `--content` or `--file` (with `-` for stdin), a required `--content-type`, and an optional `--source-identity`.
  - `metadata list`: List metadata entries for a package, or fetch a single entry by slug. Supports filtering by `--source-kind` and `--classification`, with pagination flags.
  - `metadata update`: Replace content or source identity on an existing entry. Content type is immutable after creation.
  - `metadata remove`: Remove a metadata entry from a package. Supports `-y` to skip the confirmation prompt.
  - Supports `--output-format json | pretty_json` for programmatic usage.
- Added push-time metadata flags to every `cloudsmith push <format>` subcommand. Metadata is validated locally and against the API before any file upload, then attached to the package immediately after creation.
  - `--metadata-content-file PATH`: Path to a JSON file containing the metadata content. Use `-` for stdin.
  - `--metadata-content JSON`: Inline JSON content. Mutually exclusive with `--metadata-content-file`.
  - `--metadata-content-type MIME`: MIME type of the metadata payload. Required when content is provided.
  - `--metadata-source-identity TEXT`: Identifier indicating where the metadata originated. Defaults to `cloudsmith-cli@<version>`.
  - `--on-metadata-failure [error|warn]`: Per-push override for how validation/attach failures are handled. `error` (default) aborts the push; `warn` downgrades to a warning and uploads the package anyway. Overrides `$CLOUDSMITH_METADATA_FAILURE_MODE` and the `metadata_failure_mode` config key for the current push.
  - Failures abort the push by default with the HTTP status as the exit code. Downgrade failures to a warning (and emit a copy-paste `cloudsmith metadata add` retry hint) via any of: the `--on-metadata-failure warn` CLI flag, `CLOUDSMITH_METADATA_FAILURE_MODE=warn` (or `0`) env var, or the new `metadata_failure_mode` key in `config.ini`. Precedence: CLI flag → env var → config key → `error` default.
  - Push JSON output now includes a `metadata_attachment` field on success and error envelopes.

## [1.16.0] - 2026-03-24

### Added

- Added Alpine Upstream support for managing upstream configurations.

## [1.15.0] - 2026-03-19

### Added

- Added `--tag` option to `download` command for filtering packages by tags
- Added download command documentation to README with comprehensive usage examples
- Added `--filename` option to `download` command for filtering by package filename, with support for glob patterns (e.g., `--filename '*.snupkg'`)
- Added `--download-all` flag to `download` command to download all matching packages instead of erroring on multiple matches
- Multiple packages table now includes a Filename column for easier disambiguation

## [1.14.0] - 2026-03-11

### Added

- Added `vulnerabilities` command to retrieve security scan results for a package
  - Summary View (Default): Displays a high-level count of vulnerabilities broken down by severity (Critical, High, Medium, Low, Unknown).
  - Assessment View `--show-assessment` (`-A`): Provides a detailed breakdown where vulnerabilities are:
    - Grouped by the specific affected upstream package / dependency.
    - Sorted by severity (Critical first).
    - Richly formatted tables.
  - Filtering Capabilities:
    - By Severity: `--severity` Show only specific levels (e.g., just Critical and High).
    - By Status: `--fixable | --non-fixable` Filter to show only "Fixable" vulnerabilities (where a patch exists) or "Non-Fixable" ones.
  - Supports `--output-format json | pretty_json` for programmatic usage

## [1.14.0] - 2026-03-13

### Added

- Added `vulnerabilities` command to retrieve security scan results for a package
  - Summary View (Default): Displays a high-level count of vulnerabilities broken down by severity (Critical, High, Medium, Low, Unknown).
  - Assessment View `--show-assessment` (`-A`): Provides a detailed breakdown where vulnerabilities are:
    - Grouped by the specific affected upstream package / dependency.
    - Sorted by severity (Critical first).
    - Richly formatted tables.
  - Filtering Capabilities:
    - By Severity: `--severity` Show only specific levels (e.g., just Critical and High).
    - By Status: `--fixable | --non-fixable` Filter to show only "Fixable" vulnerabilities (where a patch exists) or "Non-Fixable" ones.
  - Supports `--output-format json | pretty_json` for programmatic usage


## [1.13.0] - 2026-02-16

### Added

- Added `CLOUDSMITH_NO_KEYRING` environment variable to disable keyring usage globally. Set `CLOUDSMITH_NO_KEYRING=1` to skip system keyring operations.
- Added `--request-api-key` flag to `cloudsmith auth` command for fully automated, non-interactive API token retrieval. Auto-creates a token if none exists, or auto-rotates (with warning) if one already exists. Compatible with `--save-config` and `CLOUDSMITH_NO_KEYRING`.
- Added `--verbose` (`-v`) flag to `cloudsmith whoami` to show detailed authentication information including active method (API Key or SSO Token), credential source, token metadata, and SSO status. Supports `--output-format json`.
- Added `cloudsmith logout` command to clear stored authentication credentials and SSO tokens.
  - Clears credentials from `credentials.ini` and SSO tokens from the system keyring
  - `--keyring-only` to only clear SSO tokens from the system keyring
  - `--config-only` to only clear credentials from `credentials.ini`
  - `--dry-run` to preview what would be removed without making changes
  - Supports `--output-format json` for programmatic usage

### Deprecation Notices

- The `--token` flag on `cloudsmith auth` is deprecated. Use `--request-api-key` instead.
- The `--force` flag on `cloudsmith auth` is deprecated. Use `--request-api-key` instead (force behavior is implied).
- The `--json` flag on `cloudsmith auth` is deprecated. Use `--output-format json` instead.

## [1.12.1] - 2026-02-03

### Added

- Added Model Context Protocol (MCP) server support via `cloudsmith mcp` commands. Only STDIO transport is supported for now.
- Auto-configure supported clients (Claude Desktop, Cursor, VS Code, Gemini CLI) with `cloudsmith mcp configure`
- List available tools with `cloudsmith mcp list_tools` and tool groups with `cloudsmith mcp list_groups`
- Filter tools via `mcp_allowed_tools` and `mcp_allowed_tool_groups` configuration options to control which API operations are exposed

## [1.12.0] - 2026-02-02

### Added

- Added Generic Format support for pushing packages to repositories.
- Added Upstream support for managing upstream proxy configurations.

## [1.11.2] - 2026-01-22

## Added

- Migrate from CircleCI to GitHub Actions for testing and release workflows.
- Remove CircleCI workflows.
- Migrate from using `shiv` for zipapp generation to `pex` in order to support specific platform/arch and improve testing framework.
- Add zizmor for GitHub Actions code scans, part of workflow and pre-commit.
- Support output format for `--version` in order to allow JSON parsing.

## [1.10.3] - 2026-01-08

### Deprecation Notice

- The `--json` flag used in `cloudsmith auth` command will be removed in upcoming releases. Please migrate to `--output-format json` instead.

### Fixed

- Fixed JSON output for all commands
  - Informational messages, warnings, and interactive prompts are now routed to stderr when `--output-format json` is active.
  - Error messages are now formatted as structured JSON on stdout when JSON output is requested.

### Added

- Set `--show-all` to alias `--page-all`
- Add the ability to use a shortcut within `--page-size` to use pass `-1` or `*` to retrieve all pages i.e. `--page-size -1` or `--page-size *` (note the wildcard may require escaping in some shell environments)
- Added support for deny policy management commands (list, create, get, update, delete)

## [1.10.2] - 2026-01-07

### Fixed
- [Issue #250](https://github.com/cloudsmith-io/cloudsmith-cli/issues/250) - Updated `requests_toolbelt` dependency to `>=1.0.0` to ensure compatibility with `urllib3>=2.5` and avoid `urllib3.contrib.appengine` import errors.

## [1.10.1] - 2025-12-16

### Fixed

- Fixed quarantine block/add command

## [1.10.0] - 2025-12-16

### Fixed

- Upgraded `urllib3` from `v1.26.20` to `v2.5.0`.
- Added `mock_keyring` fixture to prevent SSO token refresh attempts during individual `test_rest.py` test which runs in pipelines (full suite passes). Caused by [HTTPretty issue 484](https://github.com/gabrielfalcao/HTTPretty/issues/484).
- Entitlement token list command now fixed
- Drop click dependency from `v8.2.0` to `v8.1.8` to fix dependency issue for Python 3.9

## [1.9.4] - 2025-11-07

> No code changes in this release. Version bump performed for release process consistency and to address packaging/metadata updates.

## [1.9.3] - 2025-11-07

- [[Issue-170]](https://github.com/cloudsmith-io/cloudsmith-cli/issues/170) - Add flag to get all pages

## [1.9.2] - 2025-11-06

### Fixed

- [Issue-235](https://github.com/cloudsmith-io/cloudsmith-cli/issues/235) - Fix for latest zipapp releases not working on < python@3.14

## [1.9.1] - 2025-11-05

### Fixed

- Click v8.3.0 was a breaking update which impacted conversion of Sentinel.UNSET values which impacted the auth --token workflow. Locking to 8.2.x versions and restricted 8.3.0 explicitly.

## [1.9.0] - 2025-11-05

### Added

- New minor version release includes v1.8.8 changes.

## [1.8.8] - 2025-11-05

### Fixed

- `--json` flag for the auth command now outputs json only.

### Added

- Added Python 3.14 support
- Added `download` command to download package binaries directly from Cloudsmith repositories
  - Support for downloading packages with version, format, OS, and architecture filters
  - Progress bar with download speed and size information
  - Automatic checksum verification (MD5, SHA256, SHA1)
  - Dry-run mode to preview downloads without downloading
  - Auto-selection mode with `--yes` flag for scripting
  - `--all-files` option to download all associated files (POM, sources, javadoc, SBOM, etc.) for Maven, NuGet, and other multi-file packages
    - Downloads all files into a folder named `{package-name}-{version}`
    - Supports custom output directory with `--outfile` option
    - Shows file type tags (pkg, pom, sources, javadoc, cyclonedx, sbom)
    - Reports download progress and success/failure summary for each file
## [1.8.7] - 2025-10-27

### Added

- `Cloudsmith auth -o <org> --token` now creates a new token if none previously existed.
- Added support for json output for auth via `--json` param.
- Added new `create` command for tokens. If authenticated and no previous token exists, this allows for new token creation.

## [1.8.6] - 2025-10-16

### Added

- Added `--force` parameter to the Auth command to be used in conjunction with `--token` to refresh tokens without interactive prompts i.e automatic.
- Added `--force` parameter to the Tokens refresh command to automatically refresh without an interactive prompt.

## [1.8.5] - 2025-10-16

### Added

## [1.8.4] - 2025-10-06

### Added

- Support for Conda, Cargo, Go, and Hugging Face upstreams ([#214](https://github.com/cloudsmith-io/cloudsmith-cli/pull/214))

## [1.8.3] - 2025-06-02

- Added 'swift' and 'hex' as available upstream formats.

## [1.8.2] - 2025-06-02

- Make an sdist available as part of the release.

## [1.8.1] - 2025-05-07

- Fix bug that caused configuration to be dropped in the authenticate command.
- Fix bug in the default configuration schema.

## [1.8.0] - 2025-05-02

### Added

- Added support for managing User API Tokens ([#192](https://github.com/cloudsmith-io/cloudsmith-cli/pull/192))

## [1.7.2] - 2025-04-28

### Added

- Added a fix for certain login error messages being suppressed ([#196](https://github.com/cloudsmith-io/cloudsmith-cli/pull/196))

## [1.7.1] - 2025-04-25

### Added

- Added support for 2FA authentication when logging in ([#188](https://github.com/cloudsmith-io/cloudsmith-cli/pull/188))

## [1.7.0] - 2025-03-31

### Added

- Added `--extra-files` parameter for Maven upload command ([#190](https://github.com/cloudsmith-io/cloudsmith-cli/pull/190))

## [1.6.2] - 2025-03-27

- Added html templates for saml response endpoints
- Added json support for whoami
- Added support for additional headers to be passed to the saml authentication flow

## [1.5.0] - 2025-03-21

### Added

- Added `--sort` flag for package list command ([#185](https://github.com/cloudsmith-io/cloudsmith-cli/pull/185))

### Fixed

- Fixed `cloudsmith auth` command where it results in `403` ([#183](https://github.com/cloudsmith-io/cloudsmith-cli/pull/183))

## [1.4.1] - 2024-11-26

### Added

 - Update cloudsmith-api to v2.0.16 ([#181](https://github.com/cloudsmith-io/cloudsmith-cli/pull/181))


## [1.4.0] - 2024-11-04

### Added

- Dropped support for Python 3.8. ([#137](https://github.com/cloudsmith-io/cloudsmith-cli/pull/137))

## [1.3.1] - 2024-10-08

### Fixed

 - Missing dependency from `setup.py` file ([#177](https://github.com/cloudsmith-io/cloudsmith-cli/pull/177))

## [1.3.0] - 2024-10-08

### Added

- The `auth` command, enabling users to authenticate against the API with their organization's configured SAML provider ([#174](https://github.com/cloudsmith-io/cloudsmith-cli/pull/174))

## [1.2.5] - 2024-06-11

### Added

- Produce CLI zipapp artefact on release ([#164](https://github.com/cloudsmith-io/cloudsmith-cli/pull/164))

## [1.2.3] - 2024-04-10

### Fixed

- Show pagination info for `repos get` ([#163](https://github.com/cloudsmith-io/cloudsmith-cli/pull/163))

## [1.2.2] - 2024-04-05

### Added

- Support for Swift package uploads ([#161](https://github.com/cloudsmith-io/cloudsmith-cli/pull/161))

## [1.2.0] - 2024-03-13

### Added

- Support for CRAN upstreams ([#157](https://github.com/cloudsmith-io/cloudsmith-cli/pull/157))

## [1.1.1] - 2023-09-13

### Fixed

- Revert change to urllib3 Retry constructor `method_whitelist`/`allowed_methods` kwarg ([#148](https://github.com/cloudsmith-io/cloudsmith-cli/pull/148))

## [1.1.0] - 2023-09-08

### Added

- Added support for large file uploads ([#143](https://github.com/cloudsmith-io/cloudsmith-cli/pull/143))

### Fixed

- Removed more unused dependencies relating to python 2.7 compatibility ([#142](https://github.com/cloudsmith-io/cloudsmith-cli/pull/142))

## [1.0.0] - 2023-08-10

### Breaking change

- Dropped support for EOL versions of Python (<3.8). ([#134](https://github.com/cloudsmith-io/cloudsmith-cli/pull/134))

## [0.44.0] - 2023-08-07

### Added

- Added `upstream` commands ([#131](https://github.com/cloudsmith-io/cloudsmith-cli/pull/131))

## [0.43.0] - 2023-06-03

### Added

- Added `--sbt-version` and `--scala-version` support for maven upload ([#128](https://github.com/cloudsmith-io/cloudsmith-cli/pull/128))

## [0.42.0] - 2023-05-25

### Added

- Added `--ivy-file` support for maven upload ([#125](https://github.com/cloudsmith-io/cloudsmith-cli/pull/125))

## [0.41.1] - 2023-05-18

### Fixed

- Removed type annotations from `maybe_truncate_list` and `maybe_truncate_string` to fix python 2.7 support ([#120](https://github.com/cloudsmith-io/cloudsmith-cli/pull/120))

## [0.41.0] - 2023-05-18

### Added

- Added support for `package_query_string` to license and vulnerability policy management ([#118](https://github.com/cloudsmith-io/cloudsmith-cli/pull/118))

## [0.40.1] - 2023-05-11

### Fixed

- `cloudsmith whoami` no longer errors for Services ([#116](https://github.com/cloudsmith-io/cloudsmith-cli/pull/116))

## [0.40.0] - 2023-05-11

### Added

- Added support for license policy management ([#113](https://github.com/cloudsmith-io/cloudsmith-cli/pull/113))

## [0.39.0] - 2023-05-09

### Added

- Added support for vulnerability policy management ([#111](https://github.com/cloudsmith-io/cloudsmith-cli/pull/111))

## [0.38.1] - 2023-05-08

### Fixed

- Write Python 2 deprecation message to stderr. ([#109](https://github.com/cloudsmith-io/cloudsmith-cli/pull/109))

## [0.38.0] - 2023-05-08

### Added

- Added deprecation warning to output for Python 2. ([#106](https://github.com/cloudsmith-io/cloudsmith-cli/pull/106))

## [0.37.2] - 2023-05-01

### Fixed

- Updated incorrect push format parameter descriptions.

## [0.37.1] - 2023-04-30

### Fixed

- Pinned urllib3 due to it dropping support for py2.

## [0.37.0] - 2023-03-29

### Fixed

- Try harder to find a user's `~/.cloudsmith` across operating systems, so config files are found.

## [0.36.1] - 2023-02-21

### Fixed

- Revert minimum allowed version of `click` to `7.0.0`.

## [0.36.0] - 2023-02-21

### Fixed

- Bump minimum allowed version of `click` to `8.0.3`.

## [0.35.2] - 2022-12-15

### Fixed

- Temporarily disable client-side validation within the cloudsmith-api.

## [0.35.1] - 2022-12-14

### Fixed

- Fixed an issue where datetime objects couldn't be serialised when outputting as JSON.

## [0.35.0] - 2022-12-14

### Fixed

- Updated to support cloudsmith-api v.2.0.0

## [0.34.0] - 2022-09-30

### Fixed

- Fixed a typo in permission exceptions.
- Removed linting noqas from help docs.

## [0.33.0] - 2022-05-20

### Fixed

- add '.' to config search paths ([#78](https://github.com/cloudsmith-io/cloudsmith-cli/pull/78))

### Preview

- add quarantine add/rm command ([#80](https://github.com/cloudsmith-io/cloudsmith-cli/pull/80))

## [0.32.0] - 2022-03-03

### Fixed

- Update API client initialization to support newer versions of `cloudsmith-api`.

## [0.31.1] - 2021-12-22

### Fixed

- Fixed issue with JSON-based output for the `dependencies` command.

## [0.31.0] - 2021-12-21

### Added

- Added the `cloudsmith dependencies` sub-command, to list package dependencies.

## [0.30.2] - 2021-12-20

### Fixed

- The ordering of the columns in the quota command has been fixed.

## [0.30.1] - 2021-11-32

### Fixed

- `cloudsmith push` will now pause/sleep the process when calling the status endpoint during pushes (thanks to bagoston).

## [0.30.0] - 2021-10-18

### Fixed

- Documentation generation for PyPi was broken; converted to markdown and fixed.

## [0.29.0] - 2021-10-11

Documentation release.

## [0.28.2] - 2021-10-09

Documentation release.

## [0.28.1] - 2021-10-09

### Fixed

- Automatic releasing of CLI via CircleCI fixed.

## [0.28.0] - 2021-05-18

### Fixed

- Support for Python 2 with the new package and token metrics changes

## [0.27.0] - 2021-05-17

Note: This release requires `cloudsmith-api` >= `0.57.1`.

### Breaking change

- Rework package and token metrics

## [0.26.0] - 2020-11-18

Note: This release requires `cloudsmith-api` >= `0.54.15`.

### Added

- Support for Organization Usage Metrics API
- Fix for rendering Entitlement Token restrictions via the CLI

## [0.25.5] - 2020-11-05

- Fixed formatting JSON results for the `metrics` and `quota` commands; `-F json` should work now.

## [0.25.4] - 2020-10-20

Note: This release requires `cloudsmith-api` >= `0.53.79`.

### Changed

- Resolves breaking changes in Bandwidth Usage Metrics.

## [0.25.3] - 2020-09-25

### Changed

- Implements Bandwidth controls for Entitlment Tokens.

## [0.25.2] - 2020-09-23

### Changed

- The builtin rate-limiting will no longer throttle at exit (prevents hanging on shutdown).
- The builtin rate-limiting will display a message when throttled by 429 responses.

## [0.25.1] - 2020-09-21

### Added

- The push command will now display how long it took to sync/fail a package upload.

### Changed

- The synch wait interval is now a minimum bound, and increases over time.

### Fixed

- The synch progress bar will now display immediately, instead of being delayed.

## [0.25.0] - 2020-09-16

Note: This release requires `cloudsmith-api` >= `0.53.3`.

### Added

- Support for Quota API limits & history

## [0.24.2] - 2020-09-08

### Fixed

- Fixed Python3 compatibility (removed f-string)

## [0.24.1] - 2020-09-04

Note: This release requires `cloudsmith-api` >= `0.52.92`.

### Added

- Support for Package Usage Metrics API

## [0.24.0] - 2020-09-01

Note: This release requires `cloudsmith-api` >= `0.52.79`.

### Added

- Support for Usage Metrics API

## [0.23.0] - 2020-07-07

Note: This release requires `cloudsmith-api` >= `0.52.0`.

### Added

- Support for package tagging: `list`, `add`, `clear`, `remove` and `replace` tags.
- Support for debian DSC (source file) uploading.

### Fixed

- Publishing a duplicate package without specifying `--publish` or `--no-republish` will now default to the repository republish settings.

## [0.22.2] - 2020-06-11

### Added

- Support for Terraform modules.
- Update for (C/C++) Conan push command to allow an optional name and version to be provided.

## [0.22.1] - 2020-06-10

### Added

- Update for (C/C++) Conan packages.

## [0.22.0] - 2020-06-05

### Added

- Support for (C/C++) Conan packages.

## [0.21.0] - 2020-04-16

### Added

- Support for repositories API and subcommands (`list`, `create`, `retrieve`, `update` and `delete`).

## [0.20.1] - 2020-03-27

### Fixed

- Version specifier set by `0.20.0` wasn't compatible with older versions of Python.

## [0.20.0] - 2020-03-27

**Note:** This release pins the Cloudsmith API library to version 0.x due to
changes in the versioning of the library. If you're having issues with an older
version of the CLI that installs the latest API, please upgrade your CLI
version, or install `cloudsmith-api==0.49.94`.

### Changed

- Pinned the Cloudsmith API library version to 0.x+ (excl. 1.x+ series).

## [0.19.2] - 2020-03-27

### Fixed

- Credentials config file not being populated with API key by `cloudsmith login`.

## [0.19.1] - 2020-02-07

### Fixed

- Missing README information on PyPi.

## [0.19.0] - 2020-02-06

### Added

- Support for (Objective-C and Swift) CocoaPod packages.

## [0.18.0] - 2019-12-20

### Added

- Support for (Google) Dart packages.

## [0.17.3] - 2019-10-18

### Fixed

- Fixed issue with displaying entitlements.

## [0.17.2] - 2019-10-17

### Fixed

- Regression with the `cloudsmith login` and `cloudsmith token` commands where they didn't execute correctly.

## [0.17.1] - 2019-10-04

### Fixed

- `cloudsmith login` command (so that it is properly recognised) (thanks to @robmadole for reporting).

## [0.17.0] - 2019-09-20

### Changed

- Upgraded suggested version of python-click to >=7.0.
- Renamed the `cloudsmith token` command to `cloudsmith login` (token still works).

### Fixed

- Parsing of booleans from config files.
- Tolerance of booleans without values in config files (thanks to @Mno-hime for reporting).

## [0.16.0] - 2019-09-18

### Added

- Support for --content-type when uploading Raw packages.

## [0.15.0] - 2019-09-03

### Added

- Support for NuGet packages (via API update).

## [0.14.0] - 2019-08-29

### Added

- Support for --without-api-ssl-verify to turn off SSL verification.

## [0.13.0] - 2019-08-20

### Added

- Support for Go modules.

## [0.12.0] - 2019-08-14

### Added

- Support for R/CRAN packages.

### Fixed

- Ordering of parameter decorators.

## [0.11.0] - 2019-08-07

### Added

- Support for LuaRocks modules.

### Fixed

- Removed duplicated --dry-run parameter in push command (thanks to @SeanTAllen of @ponylang).


## [0.10.0] - 2019-04-25

### Added

- Support for Cargo registry crates.


## [0.9.0] - 2019-04-16

### Added

- Support for Docker registry image containers.


## [0.8.2] - 2019-04-03

### Fixed

- Issue with executing in py2/py3 using entrypoint.


## [0.8.0] - 2019-04-03

### Added

- Support for Helm repository charts/packages (https://github.com/helm/charts).
- Support for republishing packages (overwrite existing versions).


## [0.7.2] - 2019-02-19

### Fixed

- Python 3.x compatibility due to not decoding request responses properly.


## [0.7.1] - 2019-02-13

### Added

- 501, 502, 503 and 504 errors received from the API will now be retried, with exponential backoff.

### Fixed

- Entitlement command output will now respect pretty format properly and not send non-output to sysout.


## [0.7.0] - 2018-10-13

### Added

- Support for Alpine Linux and NPM/npm packages.
- Updated and pinned cloudsmith-api dependency to 0.32.11.


## [0.6.3] - 2018-08-17

### Added

- Compatibility with upcoming API changes for listing repositories.

### Fixed

- Regression in listing packages caused by typo.


## [0.6.2] - 2018-08-16

### Changed

- When calling `ls repos`, the CLI will now list all repositories that the user can see.

### Fixed

- Compatibility with API changes for listing repositories.


## [0.6.1] - 2018-08-01

### Fixed

- Pinned cloudsmith-cli to 0.30.7 to fix issues with entitlements actions.


## [0.6.0] - 2018-07-31

### Added

- Updated and pinned cloudsmith-api dependency to 0.30.3.
- Added support for latest API (0.30.x+) which changed how packages are referenced (slug -> identifier).
- Added support for latest API (0.30.x+) which changed how entitlements are referenced (slug_perm -> identifier).


## [0.5.7] - 2018-05-07

### Added

- Always print rate limit information at exit (if throttled).

### Fixed

- #5: Credentials file not loading when explicitly specified via command-line parameter.
- #6: Ensure that a non-zero status is always returned on errors/failures.
- Exit with an error after running out of sync attempts.


## [0.5.6] - 2018-03-25

### Fixed

- Issue with entitlements create command crashing because `--name` was left off.


## [0.5.5] - 2018-03-25

### Fixed

- Issue with the move subcommand due to typo in string formatting.


## [0.5.4] - 2018-03-25

### Fixed

- Issue with entitlements due to issue in API library.


## [0.5.3] - 2018-03-25

### Fixed

- Issue with status subcommand failing due to API mismatch.


## [0.5.2] - 2018-03-25

### Fixed

- Issue with package synchronisation stalling due to typo in status check.


## [0.5.1] - 2018-03-25

### Added

- Display status reason text when a package fails, and give up attempting if it was fatal.


## [0.5.0] - 2018-03-25

### Added

- Support for aliased subcommands, starting with `delete` = `rm`, `list` = `ls` and `push` = `upload`.
- Support for retrieving rate limits from the API via `check limits`.
- Support for searching packages via `-q|--query` search query parameter.
- Support for `copy` (`cp`), move (`mv`) and `resync` package subcommands.
- Support for automatic resyncing when the sync fails (attempts can be controlled using `--sync-attempts`).
- Support for formatting the output of `list` subcommands (`distros`, `packages` and `json`) as JSON using `-F` or `--output-format`).
- Support for entitlements API and subcommands (`list`, `create`, `update`, `delete`, `refresh` and `sync`).
- Automatic rate limiting based on usage across all API calls (it can be turned off using `-R`).
- Utility for printing tables (internal only, but expect consistent tables for list-based results).


## Changed

- Minimum API version required is now 0.26.0+.
- The check command is now a list of sub-commands, and `check service` is now for checking the service status.


## [0.4.1] - 2018-03-12

### Added

- Support for pagination (page and page size) for lists, such as listing packages and repositories.


## [0.3.4] - 2018-03-05

### Fixed

- Made documentation for cloudsmith push clearer for formats that support distro/release.
- Serialization for API headers (especially Authorization) - No impact for most users.


## [0.3.2] - 2018-01-05

### Security

- When writing a default `credentials.ini` file, use `ug+rw` for permissions instead of world-readable.

### Fixed

- Issue #2: Not able to upload in Python3-based environments due to code incompatibility.


## [0.3.1] - 2017-12-06

### Added

- Silly (but nice) ASCII art banner for help command.
- Default creds/non-creds config files are now created/initialised on `cloudsmith token`.
- Support for `CLOUDSMITH_CONFIG_FILE` and `CLOUDSMITH_CREDENTIALS_FILE` environment variables.
- Support for adding arbitrary headers to the API via `--api-headers` and `CLOUDSMITH_API_HEADERS`.


## [0.2.2] - 2017-12-03

### Fixed

- Pin for `cloudsmith-api` is now correctly set to `0.21.3`.


## [0.2.1] - 2017-12-03

Phase 2 release.

### Added

- Configuration profiles, to support multiple environments.
- Options for `api_host`, `api_proxy` and `api_user_agent` in config file.
- The `help` command for those who need more than `-h` and `--help`.
- Support for uploading multiple package files at once.
- Tox-based testing for Python2.x and Python3.x.
- Pre-flight checks to push/upload command.
- The `list` command with support for listing distros, packages and repos.

### Changed

- Environment variables to use a `CLOUDSMITH_` prefix (not backwards compatible).

### Fixed

- Validation for `push` commands that require a distribution.
- Token endpoint failing because API key overrides login/password.
- Python3 compatibility so that it now runs with Py3. :-)


## [0.1.0] - 2017-11-23

Phase 1 release (initial release).
