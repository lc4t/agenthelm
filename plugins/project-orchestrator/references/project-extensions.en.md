# Managing skills and MCP through the project menu

[简体中文](project-extensions.md) · English translation pending human review.

Route requests to manage extensions through the project menu to `agent-pack`. Check the command and authorization scope first.

Screen 9, Skills and MCP, corresponds to `agenthelm project extensions list|dups|show|check|move|dedupe|scope`.

- `list`, `dups`, `show` and `check` only report facts and thresholds. Do not score, rank, suggest deletion or draw conclusions from `unknown` evidence. Show only MCP names, scopes and fingerprints. Keep parameter values hidden.
- `move` and `dedupe` forward to `agenthelm relocate` and `agenthelm dedupe`. Show their previews verbatim.
- `scope --effective project|user` previews changes to `skill_scope` and `mcp_scope` in the Profile. Back up first, write only the declarations and verify by reading them back. Entries move only when a later `sync` or `reconcile` preview is applied.

The wizard defaults to a preview. Write nothing until the user has seen and approved it. Pass the preview's `--expect-plan` with `--apply` and verify the result. See `skills/agent-pack/SKILL.md` and `references/inventory-contract.md` in the separate `agent-pack` plugin.

The plugin reads `capabilities` for portable plugin roots, external plugin directories, standalone skill roots, portable or native MCP sources, client policies, local credential environment files and import targets. Use its `doctor` and `bootstrap` for machine recovery.

Claude approval prompts for local MCP entries, Desktop loading and symlink behavior on synced drives still require device testing.

## Plain directories and multiple projects

Run `agenthelm project extensions static --project /A/app --also /B/app` or `./menu extensions static`. Repeat `--also` as needed. This skips initialization and project commands. Without a terminal, with `--no-input` or with `--output json`, it returns an offline snapshot. Plain directories also support `extensions list`. From screen 9 press m. Existing entries 1–6 and CLI workflows remain available.

- Verify same-name directories by argument order and project ID. Use a to add, s2 to select project 2 and r to refresh manual edits. Refresh keeps the same project ID. If a redirected link removes the selected project, select a directory again. Select an entry for client, scope, logical capability, source, file identity, timestamps and evidence. A file cannot confirm session loading, connection, approval or authorization.
- For MCP (Model Context Protocol), i imports one redacted JSON line bound to the selection. Imported evidence stays unverified. With p review the trusted executable or public HTTPS address and target digest. Type yes to authorize one handshake and tool discovery with expanded results. Use c to compare both. Only a complete empty list counts as zero. Partial and unknown totals stay unknown. Programs may have side effects. Offline mode blocks launches and network access. Sign in and approve manually in /mcp or MCP settings, then refresh and recheck. Scripts can still use `agenthelm inventory --prepare-probe` and `--expect-target`.
- Use d to disable and u to restore a native Claude Code project entry. Check project ID, setting, shared file and Skill route impacts before typing yes. Stop on uncertain scope, legacy ownership, changed digest or missing recovery receipt. Check `agenthelm inventory --static --project DIR` and client settings. Names grant no authority. Settings are read back locally. Verify in a new session or restart. For partial recovery inspect each unrestored item. This screen cannot change global, plugin, Codex or Cursor settings.

## Plugin checks and updates

Project checks show read-only installation diagnostics, capability declaration problems and confirmed marketplace pins. After an update, the menu checks each client, step status and version change against a fresh installation report. For partial results, unchanged versions or missing evidence, review the marketplace and manual steps before retrying. Migrate legacy copies separately.
