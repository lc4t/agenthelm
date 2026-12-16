# @sakanano-moe/agenthelm

**English** · [简体中文](https://github.com/lc4t/agenthelm/blob/main/packages/cli/README.zh-CN.md)

The command line for [agenthelm](https://github.com/lc4t/agenthelm), a set of cross-agent project management plugins for Claude Code, Codex and Cursor: **agents-init** (project contract), **project-orchestrator** (project lifecycle), **agent-pack** (Plugin / Skill / MCP management) and **opinion-manager** (Agent behavior rules).

> The command-line interface is in English by default and can be switched to Chinese (`AGENTHELM_LANG=zh`, or `agenthelm config language zh --apply`). The Skills and the files written into your project are mostly Chinese. See the [root README](https://github.com/lc4t/agenthelm#readme) for the two language settings.

## What it does

- **Install, check and update the plugins** through each client's own marketplace. Every write previews first; add `--apply` to run it.
- **User-level runtime**: install the deterministic tools once into `~/.local/share/agenthelm/`. After that, project launchers work without npx, without network access and without any AI client.
- **Project menu without an AI agent**: `agenthelm project` (or the project's root launcher, `./menu` by default) finds files, shows progress, explains the project, checks and maintains it, and records work items. It never calls a model.

## Requirements

- Python 3.11 or later
- Node.js 18 or later (only for `npx`)
- Verified on macOS and Linux. The runtime commands do not support Windows.

## Quick start

```bash
npx @sakanano-moe/agenthelm install            # preview installing the plugins into detected clients
npx @sakanano-moe/agenthelm install --apply
npx @sakanano-moe/agenthelm runtime install --apply   # once: the user-level runtime
npx @sakanano-moe/agenthelm project --demo study      # try the project menu on a fictional project
```

In an initialized project:

```bash
./menu                       # interactive menu
./menu find notes 2026-10    # find files by keyword and date
./menu progress              # items grouped by status
./menu health                # checks, each with its reason, impact and next step
./menu --help
```

The static home screen does not run project item tools. `items_pending=true` means the adapter has not run. A `null` count is unknown. In a trusted project, run `./menu progress --all` to request the item list.

Add `--output json` to any subcommand for scripts and agents. Commands never wait for input when they are not in a terminal. Exit codes: 0 success, 1 nothing found or something must be handled, 2 usage error or blocked runtime switch, 3 runtime missing or incompatible, 4 capability unavailable, 5 write conflict, 6 execution failed.

## Offline

Download `agenthelm-v<version>.tar.gz` from [GitHub Releases](https://github.com/lc4t/agenthelm/releases), extract it, then run:

```bash
python3 <extracted>/plugins/agent-pack/runtime/agenthelm.py runtime install --apply
```

Without network access you can still find files, see progress, read the guide and run local checks. Update checks use the cached version information and show when it was fetched.

## Check and update

```bash
npx @sakanano-moe/agenthelm check          # read-only: plugins, project templates and Opinion
npx @sakanano-moe/agenthelm update         # preview
npx @sakanano-moe/agenthelm update --apply
agenthelm runtime update --apply           # new runtime beside the old one
agenthelm runtime status --offline         # check the command source and current version
agenthelm runtime use <version>            # preview switching to an installed version
agenthelm runtime install --apply --use    # a candidate (-rc.N) is installed beside the current one and does NOT become current unless you pass --use
```

**Before switching back**, stop old scripts and MCP services that can still write. Use a trusted new host for both checks above. Review the preview before adding `--apply` to `runtime use`. The check covers asset state in this environment and native ownership records in the current process’s effective home. Check other homes used with `--home` or the tool’s `home` argument separately.

If the target cannot safely handle local asset indexes, numbered search results or Claude ownership records, or the checks are inconclusive, the switch exits with code 2 and keeps `current`. Keep all records and choose a compatible version. Switching does not restore data. Standalone old programs can still switch, rescan source files or overwrite records.

**Claude Code native sync scripts.** Only actual conflict replacements in `sync` or `reconcile` add a digest requirement. Verified managed updates and conflict-free operations need no extra steps, even with `--replace`, `--replace-mcp` or `--replace-skills`.

1. Preview without `--apply` using the same project, scope, type, store and replacement options. Review each target and the changes.
2. Pass that preview’s `plan_digest` with `--apply --expect-plan <digest>`. For MCP tools, review the preview first and pass the digest as `expectPlan` with `apply=true`. If the plan changes, preview and review it again. Never refresh the digest automatically.

Verifying an old installation with `--verify-legacy` still requires its own CLI preview and reviewed digest. Verification alone does not authorize replacement.

See `project-compatibility.en.md` and `native-interfaces.en.md` under `runtime/plugins/agent-pack/references/` in the unpacked npm package or `plugins/agent-pack/references/` at the root of the offline archive.

## Links

- Repository and full documentation: https://github.com/lc4t/agenthelm
- Site and version source: https://agenthelm.sakanano.moe/
- Changes: [CHANGELOG.md](https://github.com/lc4t/agenthelm/blob/main/CHANGELOG.md) · Migration: [MIGRATION.md](https://github.com/lc4t/agenthelm/blob/main/MIGRATION.md)

License: MIT
