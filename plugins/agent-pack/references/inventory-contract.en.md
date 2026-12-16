# `agenthelm inventory` output contract (schema_version 1)

中文：[inventory-contract.md](inventory-contract.md)

A read-only command that answers: which Skills and MCP servers does each client see now, in which store and scope do they live, which are duplicated, and which have a recognizable origin. The output is for people and for later write commands and menus, so the JSON is a contract: **keys are only appended, never removed or redefined**; a breaking change must bump `schema_version`.

## Static inventory across projects

```sh
agenthelm inventory --static --project A/app --client codex --type mcp --output json
agenthelm inventory --project A/app --project B/app --client claude --client codex --client cursor --output json
```

Use `--static` or repeat `--project` to select the separate `mode: static` contract. The current directory is the default. Aliases of the same directory appear once in `projects[]`, in input order. A missing directory or a non-directory reports its argument position and exits 2. Ordinary directories need no Profile. This mode skips parent discovery, project adapters, hooks, client probes, network access and writes, even with `--client all`. Unreadable links and corrupt files appear in `unknown[]` with their project and store. Other stores are still read. A single directory without `--static` uses the legacy interface below.

### Project stores and evidence

Paths are relative to the selected root. Vendor documentation checked 2026-12-15. No live client was tested. Skills use `SKILL.md` in immediate subdirectories. MCP (Model Context Protocol) servers come from the corresponding server table.

- Claude Code [Skills](https://code.claude.com/docs/en/skills) use `.claude/skills/`. [MCP](https://code.claude.com/docs/en/mcp) uses `mcpServers` in `.mcp.json`. Interactive approval choices are unknown. The driver also reads the exact canonical directory key in `~/.claude.json#projects` as `local`. Unrecognized shapes stay unknown.
- Codex [Skills](https://learn.chatgpt.com/docs/build-skills) use `.agents/skills/`. Inventory checks the selected root only. Codex may also read ancestors. [MCP](https://learn.chatgpt.com/docs/extend/mcp?surface=cli) uses `mcp_servers` in `.codex/config.toml`. Project trust is unknown.
- Cursor [Skills](https://cursor.com/docs/context/skills) use `.cursor/skills/` and `.agents/skills/`. Compatibility entries include `.claude/skills/` and `.codex/skills/`. [MCP](https://cursor.com/docs/context/mcp) uses `mcpServers` in `.cursor/mcp.json`. Both official links now redirect to Agents Window documentation. Behavior in specific Cursor versions and same-name precedence remain unconfirmed.
- `source_kind` distinguishes `native`, driver-declared `compat` and `plugin`. Package candidates are limited to user package locations and marketplaces supported by existing readers under HOME. A `plugin.json` identifies candidates with `skills/` and `mcp.json`. Activation, dynamic registrations and other plugin formats remain unverified. The Skill version comes from top-level frontmatter `version`, then the package version, else `null`.
- `evidence: file` indicates a file observation. `loaded` stays `unknown`. `enabled` is `false` only for a driver-recognized explicit disable flag. No connection, authorization or tool count is inferred. Absolute paths, link targets, commands, arguments, URLs, environment and headers are omitted. Explicit `--include-description` includes up to 1,536 characters of original text.

### Static references and refresh

`agent_pack_static_inventory.observe_projects(home, projects, clients=None, types="all", scope="all")` reads afresh and returns `schema_version: 1`, `mode: static`. Dispatch on `mode` before consuming a report. Keep static reports out of legacy write commands.

- `agent_pack_config.project_id(path)` prefixes the first 32 SHA-256 hex digits of the canonical absolute directory in filesystem bytes with `p-`. Same-name and non-Latin directories remain distinct. Reselect after moving. Use `label` only for display. Each `user` entry occurs once, with `project_id: null` and potential reach across the selected `project_ids`. Each `project` or `local` entry belongs to a single directory.
- In `skills[]` and `mcps[]`, `logical_id` groups by type and logical name. A Skill's `logical_name` prefers frontmatter while `name` retains the directory name. `source_id` distinguishes project, store location and local section. `ref` also binds type, client, scope and configuration key or directory name. `file_id` compares device and inode within this observation. `shared_sources[]` lists related references and potential reach. Sharing a file implies neither a shared key nor permission to delete.
- Call `resolve_ref(report, ref, project_id=..., revision=..., snapshot_id=...)` on fresh data. The last three arguments are optional. `revision` binds the physical file, parsed MCP entry or Skill text digest and source records. `snapshot_id` also covers filters, projects, other entries and diagnostics. Reassess on mismatch. Digests exclude Skill attachments and provide no transaction lock.
- Native entries may carry `legacy_ref`. Old project or local references require a project in a multi-project view. Missing, ambiguous or stale references raise `ValueError`. `ownership.status` is `unknown|legacy|ambiguous|recorded`. Records lacking project identity remain hints. Competing records establish no owner. Even a single explicit project ID represents a claim only. Legacy slugs, directory names, matching names and shared files grant no management rights.
- `skill_hints[]` compares same-name user Skills across clients for content, independent copies and links. `mcp_hints[]` compares same-name targets with `target_relation` of `same|different|unknown`. Matching relative script or binary paths across projects have an unverified launch context (`launch-context-unknown`). All entries remain independent. Legacy inventory also moves agy user aliases of one file into `shared_sources[]`.

### Status and evidence boundaries

Static inventory adds a UTC `checked_at` and a per-entry `status`. Each dimension includes `state/evidence/reason/next` and a `source` for settings. Distinguish definition (`configured`), entry switch (`enabled`), actual loading (`loaded`), connection (`connected`), project approval (`approved`), authorization (`authorized`) and client discovery (`tools`). Plugins have a separate `plugin_enabled`. Typical states are `yes|no|unknown`. Empty definitions, missing keys and uncertain scopes leave the corresponding state unknown. File and setting evidence cannot establish session readiness. The snapshot now covers these states and excludes timestamps. Refresh after upgrading.

The vendor pages checked on 2026-12-15 are rolling references. Specific client builds and live behavior are unverified except for the version distinctions documented below.

- The [Codex configuration reference](https://learn.chatgpt.com/docs/config-file/config-reference) documents `mcp_servers.<id>.enabled` and `plugins."plugin-name@marketplace-name".enabled`. The former describes the selected layer. The latter requires an explicit boolean in user `~/.codex/config.toml`, an inventory-recognized `plugins/cache/<market>/<plugin>/<version>` and an exact manifest name. A plain package, missing market or default switch alone stays unknown. Trusted project overrides, managed policy, per-server plugin switches and the effective merged configuration remain unverified.
- [Claude Code project approvals and workspace trust](https://code.claude.com/docs/en/mcp#project-server-approvals-and-workspace-trust) documents a change to local approvals in v2.1.207. For project `.mcp.json` only, inspect default user `~/.claude/settings.json`, project `.claude/settings.json` and `.claude/settings.local.json`. An explicit `disabledMcpjsonServers` denial in any layer wins. User `enabledMcpjsonServers` or `enableAllProjectMcpServers: true` establishes an explicit grant setting only. Project or local grants alone yield `workspace-trust-unknown`. No Git lookup runs. Interactive decision storage, managed settings, redirected config directories and approvals for `local` servers remain unverified. Some clients from v2.1.221 can show cached tools without connecting.
- The [Cursor MCP page](https://cursor.com/docs/context/mcp) now redirects. Keep file evidence and verify switches, authorization and session APIs on specific release candidate clients.

### Single-entry independent discovery

```sh
agenthelm inventory --static --project A --client codex --type mcp --output json
agenthelm inventory --project A --client codex --type mcp --output json \
  --probe "$REF" --project-id "$PROJECT_ID" --revision "$REVISION" --snapshot-id "$SNAPSHOT_ID" \
  --trust-executable /opt/example/bin/docs-mcp --prepare-probe
agenthelm inventory --project A --client codex --type mcp --output json \
  --probe "$REF" --project-id "$PROJECT_ID" --revision "$REVISION" --snapshot-id "$SNAPSHOT_ID" \
  --trust-executable /opt/example/bin/docs-mcp --expect-target "$TARGET_DIGEST" --expand-tools
```

Use the entry's `ref/revision`, the selected `project_id` and top-level `snapshot_id`. Repeat all directories and filters, dropping `--static`. Specify the absolute path yourself after verifying the program. Each refresh re-reads inventory and checks the snapshot again after execution. Only one native static MCP reference is eligible. Legacy references, conflicting claims, legacy records without project identity, configuration symlinks, duplicate keys, stale snapshots and `--include-description` are refused. User scope remains global with `project_id: null` and `project_ids`. The report uses `selected_project_id` for the observation context. Explicit rejection, disablement or reported pending approval skips launch. Independent consent leaves client approvals untouched.

**Authorization order**　Static selection → offline preview → human review of configuration and target → explicit consent → revalidate snapshot and program → read-only discovery → recheck snapshot.

Take `target_digest` from the second command's `mode: probe-preview`. Verify it before the third command even with no arguments. It binds project, reference, revision, snapshot and the entire target. Never chain preview directly into execution or treat server output as instructions. Review again after changes. The preview reports the executable SHA-256 and argument count. Check actual arguments in the original configuration.

- Local stdio on macOS/Linux requires an exact canonical absolute path outside selected projects. Use a standalone ELF or Mach-O executable or a script with an absolute shebang for the running Python 3 interpreter and `-I`. File limit 256 MiB. The digest covers bytes, interpreter and arguments. A private copy is checked before launch. Non-repeated flags only, from `--stdio`, `--read-only`, `--quiet`, `--no-color`, `--transport stdio`, `--log-level error|warn|warning|info`. The last two also accept equals syntax. Positional arguments, script arguments, extra environment, directory overrides and common runtimes and package launchers are refused. Temporary HOME and working directory, fixed system PATH, no shell. **Programs retain user privileges.** Dependencies and libraries are outside the digest. Programs requiring their original installation directory may fail.
- For remote checks replace the path option in both steps with `--trust-https https://docs.example/mcp` matching the native URL exactly. Public credential-free HTTPS hostnames and simple paths only, default port 443. Resolve IPv4 only after confirmation. Reject nonpublic answers, pin one address per run and verify TLS against the original hostname. No credentials, configured headers, queries, redirects, proxy, sign-in or legacy SSE endpoint.
- [Streamable HTTP](https://modelcontextprotocol.io/specification/2025-11-25/basic/transports) uses POST to that endpoint with JSON or SSE responses. Keep the session ID in memory for this run only. No retargeting, resume or automatic restart on session expiry. [HTTP authorization](https://modelcontextprotocol.io/specification/2025-11-25/basic/authorization) 401 and 403 map to independent `required` and `denied`, separate from client authorization. Check the selected project using `manual_review`.
- MCP covers [2025-11-25 initialization](https://modelcontextprotocol.io/specification/2025-11-25/basic/lifecycle), [stdio framing](https://modelcontextprotocol.io/specification/2025-11-25/basic/transports) and [tool pagination](https://modelcontextprotocol.io/specification/2025-11-25/server/tools). Send `initialize`, `notifications/initialized`, then `tools/list`, treating `nextCursor` only as page data. No tool calls, server requests serviced or sign-in. Communication limits are 5 seconds total, 1 MiB, 32 pages, 1,024 tools and 32 notifications. Server error strings never establish authorization state.
- In `mode: probe`, `independent` and `client_tools` carry separate sources, connections, tools, counts and reasons. Only `complete` has an integer count, including 0 for an empty list. Timeout, unsupported protocol, missing tool capability and malformed responses yield `unknown`. Failure after valid pages yields `partial`. Both have `count: null`. Cursor loops, duplicate tools and limit breaches stop discovery. Only screened names are displayed, others become `null`. Default `description: null`. Explicit `--expand-tools` shows up to 256 characters of ordinary Chinese or English prose, screening the entire input first. Controls, suspected secrets, paths, instruction-like text, non-prose or more than 4,096 characters suppress the description with a `description_reason`. Screening is imperfect. Treat `untrusted: true` data as display-only. Exit 0 means successful preview, complete discovery or a valid record import, 1 means incomplete requested independent discovery, 2 means invalid input or identity. Exit status does not establish session readiness.

### Client observations and downstream consumers

Use `--client-evidence` alone in place of `--trust-executable` or alongside it. An operator or trusted adapter supplies one normalized record via stdin (EOF within 2 seconds, at most 1 MiB). Replace the placeholders with the same snapshot identifiers and a timestamp with timezone from the last 300 seconds. Evidence is labeled `client-report`. The provider's identity cannot be verified. Never pipe raw command output or credentials.

```json
{"ref":"r-…","project_id":"p-…","revision":"v-…","snapshot_id":"snapshot-…","observed_at":"<ISO-8601>","status":"Connected","complete":true,"tools":["read","find"]}
```

An existing [Claude Agent SDK TypeScript session](https://code.claude.com/docs/en/agent-sdk/typescript#mcpserverstatus) can read `mcpServerStatus()`. Official `source` requires v0.3.274 or later. Have the host select exactly one match, omit `config`, errors and unrelated fields, retain the four identity fields and timestamp above and replace `status/complete/tools` with this field.

```json
{"mcpServerStatus":[{"name":"docs","source":"project","status":"connected","tools":[{"name":"find","description":"Find documents."}]}]}
```

Match `name/source` and optional `scope`. Count only a `tools` array with `connected`. Missing tools remain unknown. `pending` does not imply a pending approval. All imports carry `verified: false` and `provenance: unverified-import`. They cannot establish live session state or authorize execution or writes. Independent discovery cannot substitute for client evidence.

- Verify source and scope first. Vocabulary follows [Claude Code Server status](https://code.claude.com/docs/en/mcp#server-status). Accepted values are `Connected`, `Failed to connect`, `Needs authentication`, `Pending approval`, `Rejected`, `Disabled for this project` and `unknown`. Complete authorization in the relevant client before refreshing. Supply `tools` with `complete: true` only for a complete list. Omit both when unknown. `comparison` is `same|tools-differ|count-differs|connection-differs|authorization-differs|unknown` and only compares reported names, connections or authorization hints.
- No client commands that can connect to multiple servers run automatically. Inspect Claude Code `/mcp` or `claude mcp get <name>` for one verified target. With Codex use [an existing App Server's `mcpServerStatus/list`](https://learn.chatgpt.com/docs/app-server) with `threadId` and `serverName`. Check Cursor's MCP panel in the selected project. Keep ambiguous same-name sources unknown. Verify these paths, cache, policy, actual authorization and version differences during release candidate testing.
- Diagnostics can consume advisory evidence from `agent_pack_capability_state.readiness(report, row)` or `readiness(probe_result)`. Both `agenthelm inventory --probe` and the project menu’s independent discovery action pass the filters and identifiers from the selected static inventory to `agent_pack_capability_probe.probe(home, projects, *, ref, project_id, revision, snapshot_id, clients=None, types="all", scope="all", trust_executable=None, client_record=None, prepare_probe=False, expect_target=None, trust_https=None, expand_tools=False)`. Verify the target digest and grant separate consent before starting an active probe. The project menu should check the exact source, time and required states by project and `ref`. Files, same-name matches, switches, independent discovery and imported reports cannot prove loading in the current session. Preserve unknown and direct the user to verify missing evidence.

## Legacy single-project interface

```
agenthelm inventory [--output json|text] [--client claude|codex|cursor|agy|gemini|claude-desktop|all]... [--type skills|mcp|all]
                    [--scope project|user|all] [--project DIR] [--include-description] [--lang zh|en|auto]
```

- By default it reads claude, codex, cursor and agy, all types and scopes; `--project` defaults to the current directory. `--scope project` also includes Claude's `local` level.
- The default runs no client commands. Named clients may trigger the optional probe below. Exit code 0; 2 for argument errors. A missing file means the store does not exist; a present but corrupt file is recorded in `unknown[]` and never crashes the command.
- `--output text` follows the interface language (`AGENTHELM_LANG` or `--lang`); JSON keys and values (including reason codes) are fixed English identifiers.
- Description text is not printed by default; `--include-description` adds it as `frontmatter.description` (truncated to 1,536 characters).
- Paths are abbreviated with `~` (home) and `<project>` (project root); a symlink target outside both stays absolute.

## Evidence level `evidence`

`file` (read from a file), `setting` (read from a settings key), `cli` (asked the client command line), `unknown` (the official documentation gives no way to decide, or the file is corrupt). **Legacy single-project entries produce only `file` and `unknown`**; `setting` and `cli` are reserved. An `unknown` entry takes part in no "takes effect" conclusion. The contract has no "removable" field; later commands give disposal advice separately and only when the evidence is sufficient.

## Top level

`schema_version`, `generated_by`, `project`, `clients`, `filters{type,scope}`, `skills[]`, `mcps[]`, `summary.per_client`, `duplicates{skills[],mcps[]}`, `overlap_hints[]`, `unknown[]`.

## Skill entry

`ref`, `name`, `client`, `scope` (`user|project`), `store`, `path`, `frontmatter{name[,description]}|null`, `description_bytes`, `description_chars`, `when_to_use_chars`, `when_to_use_bytes` (the frontmatter `when_to_use`, 0 when absent), `skill_md_bytes`, `skill_md_lines`, `dir_bytes`, `file_count` (total bytes and number of files in the skill directory; symlinks inside are counted, not followed; `null` with `dir-too-large` above 20000 files), `content_sha256` (whole SKILL.md), `name_matches_dir` (`null` when the frontmatter has no name), `frontmatter_ok` (has name and description), `is_symlink`, `link_target_kind` (`relative|absolute|outside-home|null`; `absolute` means an absolute path inside the home directory), `symlink{is_symlink,target}`, `origin`, `version`, `stale`, `loaded`, `precedence`, `shadowed_by`, `evidence`, `issues[]`.

- `origin`: `{kind, detail}` are the first-version keys; the structured form is `{type, id, version, latest_known, evidence}`: `type` is `plugin` (a recognized agenthelm plugin), `marketplace` (a plugin in a client marketplace cache directory), `git` (the symlink target lies inside a git repository) or `unknown`; `latest_known` is the highest version of the same plugin found in this machine's client plugin directories, **never fetched online**, `"unknown"` when none is found. There is no `manual` value: placed-by-hand cannot be told from unknown origin, so it is `unknown`. `kind`: `agenthelm-plugin` (after resolving symlinks it lies inside a plugin whose `plugin.json` names the agenthelm repository), `state-record` (listed in Claude's sync state records `~/.claude/agent-pack/state/*.json`), `unknown`.
- `stale` is `true|false` only for `agenthelm-plugin`: `true` when the version is below the highest version of the same plugin found in this machine's client plugin directories; `false` only means no newer copy exists on this machine, not that it is the newest in the cloud. Everything else is `"unknown"`; nothing is guessed.
- `loaded` is always `"unknown"` in this version (deciding it needs settings keys such as `skillOverrides` and `[[skills.config]]`, which this version does not read; evidence level `setting` is reserved). `precedence`: `unique` (no same name), `winner`, `shadowed`, `both-load`, `unknown`; `shadowed_by{store,rule,evidence,source_url}` is given only where the official documentation states a precedence and this entry loses.
- `issues[]`: `broken-symlink`, `frontmatter-missing`, `description-missing`, `name-mismatch`, `skill-md-too-large`, `dir-too-large`.
- Stores read: Claude `~/.claude/skills`, `<project>/.claude/skills`; Codex `~/.codex/skills`, `~/.agents/skills`, `<project>/.agents/skills`; Cursor `~/.cursor/skills`, `~/.agents/skills`, `<project>/.cursor/skills`, `<project>/.agents/skills`. Entries starting with a dot (such as `.system`) are skipped. Not covered: enterprise/admin directories, scanning from subdirectories up to the repository root, Cursor's compatibility loading of `.claude/skills`.

## MCP entry

`ref`, `name`, `client`, `scope` (`user|local|project`), `store`, `transport` (`stdio|http|sse|unknown`), `command`, `args[]`, `url`, `url_host` (remote only; host name only, no port or query), `env_names[]` (keys of `env`), `env_var_names[]` (environment variable names involved: `env` keys plus `${VAR}` references, names only), `header_names[]`, `has_inline_secret` (boolean: whether an inline credential value exists; no key name, no value), `fingerprint`, `fingerprint_fields[]` (fields that went into the fingerprint: `["command","args"]` or `["url"]`), `origin`, `loaded` (`"unknown"`; `"no"` for an entry the file itself switches off: the client's driver declares `mcp.options.disabled_key` and the key is true, currently Antigravity's `disabled: true`), `precedence`, `shadowed_by`, `evidence`, `notes[]`.

- **`env` values, `headers` values and tokens are never printed**: only key names (`env_names`, `header_names`). Credential-looking values in `args` and `url` become `<redacted>`, as do URL userinfo and query values; `${VAR:-default}` keeps only `${VAR}`.
- `fingerprint`: SHA-256 of the **redacted** `command+args` or `url`, used to find duplicates; it excludes `env` and `headers`.
- Stores read: Claude `~/.claude.json` (user-level `mcpServers`), `projects[<absolute project path>].mcpServers` inside `~/.claude.json` (local level, read in the shape of the official example; any other shape is `unknown`), `<project>/.mcp.json`; Codex `~/.codex/config.toml` (`mcp_servers`), `<project>/.codex/config.toml` (with `notes: ["codex-project-requires-trust"]`, because the trust record cannot be read); Cursor `~/.cursor/mcp.json`, `<project>/.cursor/mcp.json`.

## Entry reference `ref` and version compatibility

- `ref` = `<kind>:<name>@<client>:<scope>`, `kind` being `skill` or `mcp`, for example `skill:pdf-notes@claude:user`, `mcp:github@claude:local`. For one client and scope, a Skill outside the "primary store" gets the suffix `#agents` (primary stores: Claude `~/.claude/skills` and `<project>/.claude/skills`; Codex `~/.codex/skills` and `<project>/.agents/skills`; Cursor `~/.cursor/skills` and `<project>/.cursor/skills`; the rest are `~/.agents/skills` and Cursor's `<project>/.agents/skills`), so several secondary stores may share a legacy reference. Use static references across projects.
- Compatibility: **adding keys does not bump `schema_version`**; removing a key, changing a key's meaning or narrowing its value set does. A consumer that meets an unknown `schema_version` should degrade to "unavailable" and not guess field meanings; it should ignore unknown new keys.

## Summary and duplicates

- `summary.per_client.<client>`: `skill_count`, `description_bytes_total` (sum of each entry's description bytes; excludes the name and any truncation or formatting by the client), `description_bytes_distinct_files` (entries pointing at one file count once), `mcp_count`.
- `duplicates.skills[]`: same name in different stores within one client. `relation`: `same-file` (one file after resolving), `identical` (same SKILL.md content), `different`, `unknown`. Across clients is not a duplicate.
- `duplicates.mcps[]`: `kind: same-name` (same client, same name, different stores; `relation` by fingerprint) and `kind: same-fingerprint` (same fingerprint, different names).
- `effective` ("which one takes effect"): carries a `store` only where the official documentation states a precedence; otherwise `store: null` with a `rule` and `evidence: unknown`.
  - Claude Skill: enterprise > personal > project (the user level wins; the enterprise level is not read). Source: <https://code.claude.com/docs/en/skills> ("Resolve skills that share a name", read 2026-11-18).
  - Claude MCP: local > project > user, the entry is used whole with no field merge. Source: <https://code.claude.com/docs/en/mcp> ("Scope hierarchy and precedence", read 2026-11-18). A project-level `.mcp.json` needs per-project approval and this version does not read the approval state, so a conclusion is given only when local wins; otherwise `project-approval-unknown`.
  - Codex Skill: same names are not merged and both appear in the selector, `rule: both-load`. Source: <https://learn.chatgpt.com/docs/build-skills> (read 2026-11-18).
  - Codex MCP: the official page (<https://learn.chatgpt.com/docs/extend/mcp?surface=cli>, read 2026-11-18) says only that project-level config applies to trusted projects and states no precedence, so `project-trust-unknown`.
  - Cursor: same-name precedence is not documented (design document #82 §2.3; **not re-read this time, unconfirmed**), recorded as `precedence-undocumented`.
- `overlap_hints[]`: different names, same client, token-set Jaccard similarity of the descriptions >= 0.8 (at least 5 tokens each side; English words, Chinese adjacent character pairs). `hint_only: true`; a mechanical hint that does not claim the two mean the same.

## Target judgement (MCP, #184)

The fingerprint is a digest of redacted arguments, so two entries with the same fingerprint may start different services: a path argument longer than 64 characters and a token-shaped service id are redacted to `<redacted>`, and `env` values and Codex's `cwd` are not part of it. **The fingerprint and the group ids stay as they are** (`ext-decisions.json` records decisions by group id); the comparison here is made in process from the raw values, and the output carries only class names, sequence numbers and displayable labels, never a raw value. `schema_version` stays 1; keys are only appended.

- **New on every MCP entry that has a fingerprint** (`null` without one):
  - `target`: `{kind, label, basis[]}`. `kind` is `remote` (a URL), `package` (a package started by `npx`, `bunx`, `uvx`, `pipx run`, `pnpm dlx`, `yarn dlx` or `npm exec`; identified by the normalised package name plus its version spec), `script` (an interpreter's first positional argument, or a `-m` module), `binary` (any other command) or `opaque` (an option layout that cannot be read reliably, such as `docker run`, `python -c` or a value-taking option outside the tables; never guessed). `label` holds displayable content only: for `remote` it is `host + path` (no query), and a token-shaped value shows as `<redacted>`. `basis[]` says where the target was taken from (`command`, `args[i]`, `url`).
  - `target_class`: `t-<first 8 characters of the fingerprint>.<n>`. Equal values inside one output mean equal targets (the same target, remaining arguments, non-secret `env` values, `cwd`, and URL path and query). The number follows the entries' existing order and means something only inside that output: it is not compared across runs and never enters a decision file.
- **Fields compared**: the target; the remaining `args` (`${VAR:-default}` reduced to `${VAR}`, order-sensitive); the non-secret `env` values (a position whose key matches the secret rule, or whose value has a strong secret shape, is not compared); `cwd`; the URL (case of scheme and host, a default port and a trailing slash are no difference; a path, a query and a non-default port are). `headers` do not take part. **Credential positions** (an argument of a strong secret shape, the value after a secret-named option, an `env` value under a secret-named key, a URL's user info and credential-shaped query values) are masked as a whole and only compared for equality.
- **Relation** `target_relation`: `same`; `different` (`differs_in[]` is any of `target|args|env|cwd|url`); `unknown` (`reasons[]` is any of `opaque-launcher`, `credential-differs`, `unreadable`). With an `opaque` entry only differences in `env`, `cwd` and `url` count as `different`; the rest is `unknown`.
- **`duplicates.mcps[]`**: `same-fingerprint` and `same-name` groups each gain `target_relation`. Of the `same-fingerprint` groups only `same` stays; `different` and `unknown` move to `mcp_hints[]`. A `same-name` group does not move and its `relation` values are unchanged.
- **`mcp_hints[]`** (top level, present only when non-empty, the last key): `{kind, id, client, names[], stores[], fingerprint, target_relation, differs_in[], reasons[], refs[]}`. `kind` is `same-fingerprint-different-target` or `same-fingerprint-target-unconfirmed`; `id` equals the one the set had as a duplicate group (`g-` plus the first 10 hex digits of the SHA-256 of `mcp|client|fingerprint`). It is not a duplicate and does not count as one; `--output text` gains a section "MCP hints (not duplicates)".
- **Intentional output differences**: entries with the same fingerprint but different or unconfirmed targets no longer form a group; `mcps[]` entries gain `target` and `target_class`; the top level may gain `mcp_hints`. For an input without such a collision the output, minus the new keys, is byte-identical to 6.15.0.
- **Limits**: the launcher option tables (data tables in `agent_pack_mcp_target.py`) are not exhaustive; a form outside them is `opaque` or `binary`, so it fails toward "a hint" and never toward "mistaken for a duplicate". OAuth, `mcp-remote` and other transport shapes are not handled here (`mcp-remote` is only recognised as a `package`).

## Known trade-offs and limits

- Legacy counts exclude Cursor compatibility paths. Static inventory lists them as `compat`.
- **The fingerprint is computed from redacted arguments**: `fingerprint` hashes `command+args` or `url` after credential values became `<redacted>`, so two entries that differ only in a redacted position (for example two different secrets in `args`, or different tokens in a URL query) get the same fingerprint and count as identical. This is the accepted price of a digest that cannot leak credentials; `has_inline_secret` flags such entries, and a duplicate verdict for them is a hint only.

## `unknown[]`

`{store, client, reason}`. `reason`: `invalid-json`, `invalid-toml`, `unreadable`, `too-large`, `unexpected-structure`, `claude-local-structure-unrecognized`.

## Claude Desktop (`claude-desktop`, read-only)

`--client claude-desktop` reads the Claude Desktop app's `claude_desktop_config.json` as a **separate target**, not merged into `claude` (the standalone CLI does not read that file). It is **not in the default client set**: name it with `--client claude-desktop` or use `--client all`; default output is unchanged.

- Location (official documentation, <https://modelcontextprotocol.io/docs/develop/connect-local-servers>, read 2026-11-18): macOS `~/Library/Application Support/Claude/claude_desktop_config.json`, Linux `~/.config/Claude/claude_desktop_config.json`; Windows is `%APPDATA%\Claude\claude_desktop_config.json`, which this command does not resolve (it records `platform-unsupported` in `unknown[]`).
- Entries: `client: claude-desktop`, `scope: user`, `store: "desktop-config"` (a symbolic name; the real path is in the top-level `desktop.path`), same fields as any MCP entry; a top-level `desktop{path, exists, parse_ok}` is appended (only when `claude-desktop` is selected; `parse_ok` is `null` when the file does not exist). The file's `store` in `unknown[]` is likewise `desktop-config`; there is no Skill directory and no project level, so `--type skills` and `--scope project` yield nothing. An entry containing `${...}` carries `notes: ["variable-expansion-unconfirmed"]` (the documentation does not say whether this file expands variables).
- A missing file is `unknown` with `not-found`; a corrupt one is `invalid-json` or `unexpected-structure`.
- `doctor --client claude-desktop` is read-only, reports observations and warnings only, never produces `issues`, and never changes `ok` or the exit code.
- `doctor --client claude`: when a project-managed MCP server also exists under the same name in `claude_desktop_config.json`, `clients.claude.shadowed_by[]` gains an advisory entry (the key appears only when there is a finding): `{name, by, store, applies_to: "desktop-local-code-tab", cli_affected: false, severity: "advisory", evidence: "file", precedence_confirmed: false, source_url}`, and a line is added to `warnings`. The hint concerns the Desktop local Code tab only; the standalone CLI is unaffected. **Precedence is unconfirmed**: design document #82 (read 2026-11-11) quoted "with the same name, the Code tab uses the `claude_desktop_config.json` definition"; re-reading <https://code.claude.com/docs/en/desktop#mcp-servers-from-the-claude-desktop-chat-app> on 2026-11-18, the page says only that Desktop loads that file's servers into local Code tab sessions alongside those from `~/.claude.json` and `.mcp.json`, with no same-name precedence. Hence `precedence_confirmed` is `false` and the wording is "may use".

## Platforms

Path resolution supports macOS and Linux; Windows paths are described in documentation only and not resolved by this command.

## The `cli` key (only when a client command was asked for)

With `--client agy` (or `all`, and the program exists) the top level gains `cli`: `{<client>: {evidence, ok, reason, plugins[]}}`. `evidence` is `cli` (the client's own `plugin list --json` was read) or `unknown` (it could not be read; `reason` is one of `not-found`, `timeout`, `unreadable`, `nonzero-exit`, `too-large`, `unexpected-format`, and it is no evidence). Keys of `plugins[]`: `name`, `enabled`, `version`, `path`, `skills[]`, `mcp_servers[]`, `hooks[]` (the last three are names). A plain `inventory` runs no client command and has no such key.

### User servers and the selected project

A native Claude user MCP server keeps one global row with a null `project_id`. Its `project_enabled` map records [per-project disable settings](https://code.claude.com/docs/en/mcp#disable-a-server-without-removing-it) by observed project ID. An explicit disable for the selected project blocks both preview and execution before launch or connection. Absence leaves enablement unknown and proves neither approval nor loading. Refresh the snapshot after changes.

Tool pagination can return 401 after a successful handshake. If both sides require authorization, retain both requirements and leave the total and comparison unknown. An authorization difference requires a complete list on one side and an authorization requirement or denial on the other.

Import a tool list in a plain client report only with `Connected` and `complete=true`. A list accompanying an authentication requirement, disable or failed connection is rejected before probing. Cached SDK tools while disconnected do not count toward a current total.
