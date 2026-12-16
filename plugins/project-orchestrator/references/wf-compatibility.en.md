# Finding files with WF, Project and Assets

[中文](wf-compatibility.md)

**`runtime/wf.py` remains available.** For an ordinary directory, run `python3 runtime/wf.py --project <directory> report`. Without a Project Profile, WF and Assets scan only the directory’s `cases/` tree by default. Existing scripts, legacy layouts and projects with custom tools can keep their current entry points. The user runtime does not install a standalone `wf` command.

In a project with a compatible Profile, try the following commands. Check the paths, version order, platform actions and script output before switching each workflow.

```bash
agenthelm project find report --type md --kind deliverable
agenthelm project p 1
agenthelm project v 1
agenthelm project r 1 --depth 2
```

In text mode, `p 1` prints just the absolute path on one line. Use `v 1` to list the group’s versions in ledger order. The second layer of `r 1` shows which files refer to the first layer of sources.

## Command reference

The table omits the prefixes. Use `python3 runtime/wf.py` for WF, `agenthelm project` for Project and `python3 runtime/assets.py` for Assets. All three accept `--project <directory>` for the root. Project also runs directly as `python3 runtime/project_cli.py`.

| WF | Project | Assets |
|---|---|---|
| `report 0901` | `find report 0901` | `find report 0901` |
| `ext:md in:a` | `find --type md --in a` | `find --ext md --in a` |
| `kind:draft` | `find --kind draft` | `find --kind draft` |
| `-o report` | `find -o report` | Search only |
| `-f report` | `find -f report` | Search only |
| `-c report` | `find -c report` | Search only |
| `o 1`, `f 1`, `c 1` | Same, open, reveal or copy | No numbered actions |
| `p 1`, `v 1` | Same, path or versions | Versions in results |
| `r 1 2` or `refs 1 2` | `r 1 --depth 2` | Use a path |
| `refs path 2` | `refs path --depth 2` | `refs path --depth 2` |
| `recent 15` | `recent --limit 15` | `recent --limit 15` |
| `cases term` | Keep WF or Assets | `cases term` |
| `check --output json` | Keep WF or Assets | `check --output json` |
| `rebuild` | `fix rebuild-index --apply` | `rebuild --force` |
| Use Assets for index status | Use Assets for index status | `status` |
| Use Assets for body text | Use Assets for body text | `find term --content` |

- **Top result and recent changes**. Matching score, file role and item status affect ranking. Within a group, explicit versions and trailing file name dates take precedence over modification time. The `-o` shortcut opens the top group’s first item. The `recent` command takes up to 400 deliverables, drafts and project files by modification time, then groups them and returns 15 groups by default. Neither command records access history.
- **Paths and numbers**. Both `project open 1` and `project refs 1` treat `1` as a literal path. Use `project o 1` and `project r 1` for result numbers. Interactive WF and the Project search menu accept `o1/f1/c1/p1/v1/r1`. Use `r1 --depth 2` in Project for two levels of references.
- **Platform actions**. WF uses `open`, `open -R` and `pbcopy` on macOS. It prints the path on other platforms or if the command is missing. Project also tries system commands on Linux. Set `AGENTHELM_OPEN=print` to skip execution in Project and show an explanation. Scripts relying on path output outside macOS can keep WF or explicitly use `p`.
- **Machine output**. With `--output json`, the `-o/-f/-c` shortcuts only search in both tools. The new Project `o/f/c` commands return the target with `executed: false` in JSON mode. Existing `project find --open N/--reveal N/--copy N` and `project open` still attempt their actions in JSON mode. WF retains its JSON search syntax. Except for `r/refs`, action letters followed by numbers remain search terms in that mode. For structured paths or versions, read `data` from `agenthelm project p 1 --output json` or its `v 1` counterpart.
- **References and audits**. Project keeps `inbound`, `outbound` and `affected`, adding `inbound_details` (including `via` and `depth`) and `outbound_details`. Depth expands incoming references. Custom item tools can change the source for `progress`. The `cases` command uses ledger Cases. For the full report, use WF or Assets `check --output json` instead of the `health` summary. It covers claims, broken references, duplicates, upstream changes, untracked files and skipped items. Assets accepts `--limit` for sample sizes.

## Result numbers and cache lifetime

Project searches (including the menu) share the last search or recent changes list with WF. Text and JSON queries both update the numbers. Standalone Assets commands leave the numbering alone. Demo mode never reads or writes real result numbers. New commands use the last completed write. The menu checks the displayed batch even after you return home and type `p1` or reopen Find. Search again after another terminal replaces it, even with identical results. A new menu session can use the latest valid numbers.

The file `$XDG_CACHE_HOME/agenthelm/assets/v3-<root-digest>/wf-last.json` lives outside the project. The default cache root is `~/.cache`. Queries can refresh the SQLite ledger in the same directory. The file stores one batch of paths, names, titles, modification times, versions and validation data. Searches and numbered actions leave project files untouched.

- Numbers expire 24 hours after saving. Empty results clear earlier numbers. Blank search terms and first-result shortcuts without criteria are usage errors. Running Project `find` alone still lists files.
- Old caches without validation data, a changed project or Profile, a stale or rebuilt index, an invisible version or a replaced file invalidate the entire batch. Search again to get valid numbers. Expiry prevents reuse. The next search replaces the cache file.
- WF keyword searches and Project `find` exit 1 on no matches. An empty `recent` list still exits 0. Invalid result numbers exit 1 and usage errors exit 2. Without a Profile, Project exits 4 and WF and Assets remain available.

## Upgrades and rollbacks

- **Upgrade**. The original plan targeted 6.18. The proposed 7.0.0 layout keeps the ledger, lock, result numbers and offline page in a separate `v3-<root-digest>` directory. The digest is the first 16 hex characters of the SHA-256 hash of the canonical absolute project path. Both the v2 ledger in 6.17 and the v3 ledger in early development builds used the unprefixed digest directory. The old and new layouts support independent searches and rebuilds. Old result numbers are not imported. Search again after upgrading. The collection preference stays in the separate state directory.
- **Old caches**. Static home, previews, cancellation and ordinary searches leave the old directory untouched. Old WF can still read its own numbers. Close old processes and check the intended scope. In a version that uses the separate v3 cache directory, preview with `agenthelm project graph build --exclude-private`, then add `--apply` to confirm. Use `--index-private` to keep private material. Only explicit scope selection attempts to retire this project's old ledger and numbers. The cache must be outside the project and Git worktrees, with a verifiable lock, file ownership and matching project metadata. v2 owned no HTML. Saved copies and already open pages are unaffected.
- **Earlier development builds**. Check for an unprefixed v3 cache too. Even when 6.17 reports `index-incompatible`, WF can read numbers separately and the rebuild can reuse filenames and hashes. Keep the new cache out of the old directory. Explicit scope selection retires only verified caches. An unmarked `graph.html` or v3 numbers with a mismatched scope leave the entire old directory intact and report `unverified`. The separate new ledger can still be built. Check the old directory before rollback because old WF may still read its numbers. If the current directory also contains unverifiable files, follow the [cache recovery instructions](asset-graph.en.md).
- **Missing preference**. If both the current ledger and the preference are missing, a read-only check inspects the older schema and project policy metadata. An explicit v3 choice or uncertain ownership requires a new selection before scanning. Ordinary v2 and first-time users retain legacy search scope.
- **Verify**. Cleanup starts only after the new ledger passes readback with the requested scope. Check `data.legacy_cache` on Project success, `error.legacy_cache` on failure, or the top-level `legacy_cache` on an explicit Assets scope update. Values are `absent` (no old artifacts found), `not-run` (build or readback failed before cleanup), `unverified` (unconfirmed), `partial` (incomplete) and `retired` (verified artifacts removed, lock retained). The `legacy_files` map reports `removed`, `preserved`, `absent`, `changed`, `failed` or `unverified` per file. An empty map means no file details were available.
- **Retry cleanup**. Avoid old numbers and pages if cleanup is incomplete. Check location, permissions, active processes and ownership. For a busy lock or transient write failure, resolve the conflict and confirm scope again. The old ledger is removed last to allow retries. A saved scope can survive a failed build. Check each device, project path and cache root separately.
- **Before rollback**. Verify the loaded host and plugin and what source files the older process can read. 6.17 can rebuild its own ledger and numbers directly from source. It cannot enforce the new exclusion choice or deny list. Where restrictions matter, limit filesystem access or give the old runtime a separate copy of shareable material only. Cache separation cannot restrict source access.
- **Recovery**. Restore matching current host and plugin versions, check the Profile and the selection shown by `agenthelm project graph`, then confirm scope and rebuild. Verify results, search and export again. Recheck old state if an old process rescanned.
