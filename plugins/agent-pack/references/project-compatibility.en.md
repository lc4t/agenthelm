# Upgrading and rolling back the project entry

[中文](project-compatibility.md)

**Upgrade agent-pack and project-orchestrator together.** The launcher, shell and client caches may select different copies. Run `agenthelm runtime status --offline` with a trusted new host and check the command source and `current`. An older host can show static home with a new project plugin. Extension observations may be missing and that host lacks the rollback checks below.

## Mixed installations

The new host looks for a compatible project entry in the bundle, user runtime and client caches, in that order. The project's `entry.api` alone cannot establish static home or asset privacy support. The host inspects local interfaces without trying the old home.

- With a compatible entry, the terminal menu, `--no-input`, `--output json` and `./menu` routed through the new host use static home. Home leaves project item tools idle.
- With only a recognized legacy entry, `--help`, `scenarios`, explicit `progress` and `show` remain available. The last two may run the project's item command or read Cases. **Use them only with a trusted project and tools.** They do not rely on the asset index.
- The host blocks legacy home, search, numbered actions, open, copy, references, graph, maintenance and other commands without verified compatibility. A missing or unrecognized entry blocks dispatch. Exit code 3 includes upgrade guidance. JSON reports `ok=false`, `exit_code=3`, `error.code=runtime-incompatible` and `error.next`. Do not retry through a legacy home.

## Migrating scripts from 6.17

For `agenthelm project --no-input --output json`, check the exit code, `ok` and `command=home` first. Older output lacks `data.schema_version`. Home may already have run the adapter and a missing index may show zero. Treat absent or unknown versions as unknown. They cannot establish static behavior.

- A real static home has `data.schema_version=1` and `data.mode=static`. A demo uses `demo`. Existing keys such as `data.items` remain, with changes in meaning.
- `items_pending=true` means the adapter has yet to run. Even `items={}` cannot establish an empty list. A value of `false` alone does not prove a check ran. Only `progress.status=checked` with a numeric `progress.visible` of 0 establishes zero visible items in the checked scope. A `partial` result counts only successfully read items.
- Missing or `null` counts such as `progress.visible`, `index.file_count`, `graph.total` and `tools.available` are unknown. Check the associated status before using a number. Empty `health` with `health_checked=false` means no check result. Settings cannot establish what a session loaded.
- For the original item list, explicitly run `agenthelm project progress --all --output json`. On success read the `data.items` array and inspect `data.invalid` separately. The original exit codes apply, including 1 for a filter with no matches.

## Rollback and recovery

When creating a user runtime from the same release, the new installer excludes adjacent `test_*.py` files from both npm and offline sources. Older installers, including 6.17 running `runtime update`, may still copy those files from a release archive. Existing installations retain their original digest checks. If same-version content differs, preserve the installation and use its original source or run the command directly from a trusted complete bundle.

The host executing the command provides `agent-pack.runtime-use`. A standalone 6.17 host can still select an installed version even with asset state present. Generation 2 adds the checks below. Verify the host, stop old writers and privately back up asset state and [native receipts and settings](native-interfaces.en.md). A target unable to handle native ownership is also blocked if receipts exist or cannot be ruled out. Switching versions does not restore data.

The new host blocks incompatible project entries via `runtime install`, `runtime update` and `--use`. Preview with `runtime use <version>`. Applying with `--apply` repeats the check. Explicit rollback to a recognized legacy installation requires a matching installed digest, an executable command and no `agenthelm/assets` under either the default or current XDG cache and state roots. Text and the JSON `warning` describe the risk. Existing directories, links or unverifiable state block the switch with runtime exit code 2 and leave `current` unchanged. Keep the caches intact.

This check covers the present environment only. It cannot govern other accounts or environments, an independent old `wf.py`, historical binaries or launchers pointing to them. Older tools may reuse old numbers or rescan sources outside the newer privacy choice. Legacy home may run tools. Isolating a cache cannot stop a rescan. Run historical tools only in isolation with synthetic projects. Handle existing exports separately.

1. Unpack a trusted complete release in a separate directory. Preview with `python3 <directory>/plugins/agent-pack/runtime/agenthelm.py runtime install`. Verify source and target before adding `--apply`. For a same-version content conflict, preserve the installation and use the command inside the complete bundle directly.
2. If a compatible version is already installed alongside the active one, preview `runtime use <version>` with the new host and add `--apply` after review. Recheck `runtime status --offline`. If needed, set `AGENTHELM_BIN` to the verified new `bin/agenthelm` and run `./menu --output json`.
3. After legacy searches, verify the project and current permissions first. Preview `./menu graph build --exclude-private` following the [asset indexing guide](../../project-orchestrator/references/asset-graph.en.md). Confirm the scope before adding `--apply` to rebuild. Verify the result and search again. Discard old numbers and avoid reusing old indexes or exports. Resolve any rebuild failure before retrying.
