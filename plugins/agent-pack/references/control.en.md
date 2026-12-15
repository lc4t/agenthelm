# Project Skill and MCP switches in Claude Code

[中文](control.md) · [Static inventory](inventory-contract.en.md) · [Route checks](check-routes.en.md)

## Select one entry

No Profile is required. Match B by input order in `projects`, then select its native Claude project row in `skills` or `mcps`. Set `PID` and `REF` from that result. In this Bash example each digest comes from the immediately preceding preview.

```bash
projects=(--project /work/A/app --project /work/B/app)
agenthelm control refresh "${projects[@]}" --output json
selection=("${projects[@]}" --client claude --selected-project-id "$PID" --ref "$REF")
agenthelm control disable "${selection[@]}" --output json
agenthelm control disable "${selection[@]}" --apply --expect-plan "$DIGEST"
agenthelm control restore "${selection[@]}" --output json
agenthelm control restore "${selection[@]}" --apply --expect-plan "$RESTORE_DIGEST"
```

Review `plan.effects`, `aliases`, `routes.impacts`, `routes.unknown_projects` and `plan_digest` each time. Both `enable` and `restore` reinstate the setting from before this tool disabled the entry. For a pre-existing disable, a mismatched receipt or changed configuration, refresh and inspect the original client. Exit codes are 0 for success, 1 for blockers, stale plans or failed writes, and 2 for usage errors.

- Select a regular `.claude/skills/<name>/SKILL.md` with a description and a matching declared name. Following [Claude Code skillOverrides](https://code.claude.com/docs/en/skills#override-skill-visibility-from-settings), set only this name to `off` in `.claude/settings.local.json`. Check `/skills`. Plugin skills are independent and may still satisfy the route. Manage them in `/plugin`. An ordinary personal skill or visible command with the same name blocks the edit.
- Project Model Context Protocol (MCP) definitions stay in `.mcp.json`. Following [Claude Code's project toggle](https://code.claude.com/docs/en/mcp#disable-a-server-without-removing-it), edit only `projects[absolute project path].disabledMcpServers` in `~/.claude.json`. The path index follows the existing Claude adapter and awaits client version testing. A matching user, local or plugin entry blocks the edit. Check `/mcp` in a new session. Project approval rules remain intact and approval or login may still be needed.
- Both operations preserve source files, other clients and the Profile. Coverage is limited to explicit directories and supported inventory stores. Aliased projects, unknown routes, malformed settings, unsafe links and conflicts block the write. This interface reads Codex and Cursor only. Inspect the native store or plugin manager indicated by `manual`. Manage global entries at their source.

## API

`agent_pack_control.refresh(home, projects)` returns a fresh static snapshot. `control(home, projects, *, selected_project_id, client, ref, action, manager=None, apply=False, expect_plan=None)` returns `{schema_version, mode, plan, applied}`. Use absolute `Path` objects. The host resolves the trusted opinion-manager root for `manager` on Skill operations. Without it route impacts are unknown. Legacy references, client reports, independent probes and ownership records cannot authorize writes. Provide the same selection and action, `apply=True` and the preview digest as `expect_plan`. The runtime rechecks the snapshot, routes, contents, paths and permissions. `applied.readback.readiness` covers settings only. Removing a disable can leave `enabled` unknown. Check session loading, connectivity, authorization and tool counts separately.

The 0600 receipt in `~/.agent-pack/control/<ref>.json` records identities, digests, edit position and prior switch, without saving configuration payloads or launch arguments. A verified inverse edit removes the receipt and any unchanged switch file created by the operation. Restore multiple edits to the same file in reverse order. Client reformatting invalidates a pending plan. A fresh preview can recover the verified switch while preserving unrelated edits. Check the client menu if the switch itself changed. Pre-replacement checks do not lock the client. On `partial`, review `setting` and `receipt` in `restored` and `unrestored` and preserve external changes.

Use [relocate](relocate-contract.en.md) with `--keep-source` to add a copy. Preview migrations and [dedupe](dedupe-contract.en.md) retirements separately with the ordinary inventory's `legacy_ref`. They use manual recovery and may affect every project. For slug-only ownership, identify the original project, back up configuration and ownership records, then manage the entry in the native client. Never infer ownership from a matching directory name.

## Incomplete recovery

Native sync, Skill relocation and deduplication check file identity, permissions, link targets and content on archive and restore. On `partial`, stop retries and separately back up every `unrestored` path, the usable target and the recovery directory. Compare each original and copy before restoring manually. Preserve external additions. A newly created parent that was replaced or now contains other files stays in place and appears in `unrestored`. Avoid recursive deletion. The recovery directory may contain withdrawn copies under `rollback-*`. Interpret relative links from their original locations. A damaged archive cannot establish restoration. Pause concurrent edits because checks and renames have no shared process lock.

Native sync binds the user configuration, local project section, selected project file and ownership record at planning time. A file replacement or a content or permission change before writing stops the operation and preserves the concurrent edit. Refresh and inspect the preview before confirming again.

## Claude native sync ownership and upgrades

Check `capabilities` in `agenthelm check --project . --client claude --output json` or `clients.claude` in the runtime's `agent_pack_config.py doctor` output. An `ownership_conflict` makes `in_sync` false even when content matches. A slug only locates a package. Verify the original absolute path when directories share a name or use the same fallback slug.

- `legacy-state` indicates a missing project ID, `project-mismatch` a different project and `invalid-state` a damaged or malformed record.
- `missing-state` means a dedicated package, install record or reference survives without ownership. For an unverifiable `legacy-install`, inspect `coupled` for the original external location. Preserve originals when evidence is missing.
- `installation-drift`, `skill-drift` and `mcp-drift` indicate an unverifiable installation or retirement. `competing-claim` indicates conflicting ownership. For `legacy-selection`, check the original types, scope, store and project revision.

### In-place 6.17 upgrades and targeted recovery

1. Pause concurrent writers. Use `agenthelm control refresh --project /path/to/project --output json` to check the original absolute path and ID. Under `~/.claude/agent-pack/`, inspect `state/<slug>.json`, `packages/<slug>` and `plugins/<slug>`. Check the associated Skill links, MCP declarations and actual stores. Back up privately outside the project, preserving bytes, modes and literal links. Restrict credential backups to the owner. Leave the full configuration in place.
2. Preview the original project and selection. If declarations have changed, check the old installation against its receipt without reverting the project. Preserve the original `--scope`, `--only` and `--project-store`. User entries live at the top level of `~/.claude.json`, local entries in the original absolute project section, file entries in the project's `.mcp.json`. Avoid switching to defaults during recovery. Older receipts omit some command options. Stop at preview if the original selection is uncertain.
3. `upgrade=verified` requires an existing project ID or a generated project-local credential launcher verified against the package and live entry with a unique project root. Nested projects can expand `__REPO_ROOT__` to the same path. Use a separate identity review if expansion is the only evidence. When content matches, ordinary apply upgrades only the receipt, preserving settings and permissions. Review each update when sources change. `upgrade=external` also requires a matching registered driver package, install record and links. Apply installs a dedicated package and redirects verified links while leaving the external package intact.
4. `upgrade=review` with `content_matches=true` establishes matching content only. Ordinary preview and an unchanged check leave identity unbound. Use `--verify-legacy` only after confirming the original project, scope and all targets from trusted history and approving the binding. It upgrades only the existing receipt. This example is for an installation originally limited to project-file MCP entries. Run it from the plugin's `runtime` directory. Keep local in both calls if the original store was local.

```bash
selection=(--project /path/to/project --client claude --scope project --only mcp --project-store file)
python3 agent_pack_config.py --output json sync "${selection[@]}" --verify-legacy
# Review the path, ID, stores and changes. Set DIGEST to this plan_digest.
python3 agent_pack_config.py --output json sync "${selection[@]}" --verify-legacy --apply --expect-plan "$DIGEST"
```

5. Recheck configuration, permissions, all project sections and `unverified_mcps`. Older sync could record matching personal servers. These remain under personal management. For a deliberate replacement, preview in the same scope and store. Proceed only if all listed conflicts are approved. User and local stores keep existing `headers` and `env` override rules. Omit `--reset-overrides` during recovery and keep local credentials out of project files.
6. In-place upgrades keep a private `state.json.before` in recovery. To undo a receipt-only upgrade, verify that the upgraded receipt has not changed again, then restore just that receipt. For uncertain identities, installations, revisions or entries, preserve the originals and compare each with trusted backups. Restore only verified items, retaining personal edits and other projects. Never insert IDs, claim entries by name or overwrite the whole client configuration.

New state adds identity and digest evidence under `installation`. Only impact advisories use `declared_mcps`. Matching personal entries remain unmanaged. Preview replacements of differing Skills or MCP entries with `--replace-skills` or `--replace-mcp` respectively, then confirm with `--apply --expect-plan "$DIGEST"`. Neither flag nor `--replace` bypasses ownership checks or forces retirement. User and local stores keep existing credential rules. Confirm `--reset-overrides` separately. Project files never inherit local credentials.

### Matching server and directory names

An entry in `project_receipts` covers only that project. Check the original root and top-level `project_id`. Even with `--allow-widen`, a nested project cannot use the top-level identity to move to user scope. After a targeted replacement, review identity first or move within the project or retire the entry before previewing `--verify-legacy` against the current store. Preserve the original receipt and stores. Review checks the vacated location, any destination and recorded transitions. For manual deletion, recreation or missing data, check private backups without fabricating receipts.

Claims are checked by project ID, store and server name. User entries are shared. Separate local sections and project files can manage the same server name independently. When another directory occupies the package slug, use explicit `--scope project` for independent project entries and retain the original `--project-store` and `--only`. The separate record in `state/<slug>.<project-id>.json` grants no access to the user package, its links or dependent launchers. Ambiguous claims and shared file aliases cannot authorize replacement.

For project Skills in synchronized folders, sync checks the source identity and resolved path around copying and compares staged content with the plan. A change stops publication, preserves the source and triggers restoration of the previous target. Inspect the source before previewing again.

### Confirmation across processes

**Claude native `sync` and `reconcile` require both replacement permission and the reviewed digest when the current plan replaces a conflict.** For each `conflict-*` in `operations`, check the name, scope, store, destination and future update and retirement rights in `management`. This covers user and project Skill links, project copies, user MCP entries and both local and file project stores. The same rule covers edited managed targets, unverified legacy entries and targeted project replacements.

1. **Already reviewed the plan?** Keep the same command and options, including `--replace-mcp`, `--replace-skills` or `--replace`. Add just `--expect-plan "$DIGEST"` to your existing `--apply` command. Set `DIGEST` to that preview's `plan_digest`. With `agent_pack_sync` or `agent_pack_reconcile`, keep the original `replaceMcp`, `replaceSkills` or `replace` and add `expectPlan` alongside `apply=true`.
2. **Scripts that replaced conflicts directly in 6.17** need one additional read-only preview. Keep the replacement options and omit `--apply` or set `apply=false`. Wait for user review and approval, then apply as above. Previews save no confirmation state. Check that both the command and the MCP service in use have been updated. Independently running older programs can still write under their own rules.
3. **If a new conflict appears after preview**, omitting the digest or using the old digest blocks the entire batch. Review a new preview if the project, source, configuration, installed targets, scope, types, store or recovery location change. An explicitly empty or incorrect digest also fails. Never fetch a new digest automatically or retry without it.

Both MCP tools accept only their declared arguments. Pass the value of the preview's `plan_digest` as `arguments.expectPlan`. Using `expect_plan` or `plan_digest` as an argument name fails before any write, even alongside a correct field or during a conflict-free update. Remove the extra fields and keep the reviewed digest.

Fresh installs, unchanged entries (`keep-*`) and normal updates to managed entries need no extra steps. This also holds when a replacement flag is present but conflicts fall outside the selected types or scopes. Identity review with `--verify-legacy` still requires separate CLI confirmation. Relocate, dedupe and control retain their own authorization and confirmation requirements.

### Entries without evidence of creation

A legacy launcher can help identify the package's project. An identical client entry may predate installation. Identity review or a Skills-only sync leaves it and its runtime dependencies in place. For mixed legacy stores, preview each original location separately using `--scope project --only mcp` with the original `--project-store`. Check the actual replacement targets in `management`.

6.17 could record identical ownership fields when it created or kept a matching MCP entry, Skill link or sync-folder Skill directory. A retained personal link stays in place when you remove the declaration. A link into the package retains its payload. Only a link actually created or replaced by this sync can be retired automatically. Project identity and `--verify-legacy` cannot establish who created an individual copy. `unverified_mcps` and `unverified_skills` retain the original locations. `observations` only supports comparison. The target change is `unknown` when an older receipt lacks a digest.

Preview shows the current receipt. After applying, `unverified_mcps`, `unverified_skills` and `pending` reflect readback. Replaced or reinstalled targets leave the unverified lists. Matching personal entries may remain listed with no pending changes. `complete=true` covers the current selection only. A partial project write in the default scope reports an outstanding global package. Selecting only the project leaves the packaged command unchanged.

**Manually deleting an unverified legacy target** leaves its record unresolved. Once the project identity is verified, explicitly authorize a desired reinstall of a `missing` entry in its original scope and store with `--replace-mcp` or `--replace-skills` (tools use `replaceMcp` or `replaceSkills`). For reinstalls alone, use `--apply` or `apply=true` directly. No digest is required. In `operations` and `management`, `reinstall=true` means the restored target will be managed. Any supplied digest is still checked. Dangling links, unreadable configurations and present keys with invalid values do not count as missing. If a conflicting target reappears or another replacement in the same batch conflicts, review the whole plan and pass its digest.

`doctor` checks the recorded stores independently. Writes still default to local. A full comparison reports `package_difference=version-only` when runtime content matches and only the `plugin.json` version fingerprint differs. The full comparison still lists the difference. Check the original `--only` selection without widening the scope for a fingerprint. A launcher with `carrier-update` needs separate review of the package's runtime configuration.

Run the check on the original project. Review the name, original store, `target` and `reason` in `pending`. Reasons include `update`, `retire`, a scope change, a missing entry or an unreadable store. Partial sync also shows outstanding differences. With `complete=false`, `applied=true` covers only the listed writes. Removing a declaration grants no right to delete personal entries. Review the originals and dependencies, handle individual removals in the original client if appropriate, then check again.

To replace differing content deliberately, preview with the original scope, store and types and `--replace-mcp` or `--replace-skills`. Check every conflict and confirm with that preview's digest. Only a newly written and verified target can become managed. Avoid changing files to manufacture a conflict.

### Updating an original project MCP entry without a project ID

If the declaration changed and the live target still matches its recorded digest, check the absolute project path and original store. For a local section, run the commands below from the runtime directory. For a project file, substitute `file` for `local` in both calls.

```bash
selection=(--project /path/to/project --client claude --scope project --only mcp --project-store local --replace-mcp)
python3 agent_pack_config.py --output json sync "${selection[@]}"
# Check every target, store and conflict. Set DIGEST to the reviewed plan_digest.
python3 agent_pack_config.py --output json sync "${selection[@]}" --apply --expect-plan "$DIGEST"
```

`upgrade=project-update` uses only the selected project's actual targets. The original global receipt stays unbound. Separate projects, including copied files, can each replace a selected target without reviewing the other project's package. Local sections with the same package slug and service name under different paths still block ambiguous legacy updates. Stop for competing claims, file aliases or a changed recorded target.

Before confirming, check every `management` row. The name, scope, store and destination identify the new target that sync can subsequently update and retire when its declaration is removed. This applies to actual replacements in native sync and reconcile, including MCP tool calls. `keep` and identity verification grant no new rights. Old `project_updates` observations do not confer these rights either. A private backup can help your review but cannot by itself establish who created an entry.

After a replacement, `project_receipts` stores the write evidence separately by project ID. Preview normal maintenance in that same scope and store without the replacement flag. A project-only installation requires no global package. You can still review its original receipt separately with `--verify-legacy`. For project Skill replacements use `--scope project --only skills --replace-skills` in both calls instead of the MCP selection. Check the original in recovery and the installed link or directory. An unchanged relative link already follows the source and stays unmanaged if creation is uncertain.

### First partial update after a full install

Review `operations` in the preview. When declarations change, the runtime checks the installed package fingerprint in temporary storage (for a skills-only install, the uninstalled MCP part must still reproduce the original fingerprint) using the 6.17 export rules. It separately checks project identity, links and live configuration. A fingerprint only checks content consistency. It cannot prove who created the files. Preserve originals and check trusted backups for manual edits, missing files, competing identities or unverifiable partial installations.

- For `upgrade=verified`, keep the original scope. Use `--only skills` to update package content behind managed links or `--only mcp` for servers. Unselected types keep their installed content. Review replacements for unresolved personal entries individually in the corresponding type preview.
- When the global package lacks project identity evidence, neither `--replace` nor the type flags authorize binding. After checking trusted history, preview and confirm with the original selection and `--verify-legacy`. A sole `upgrade-state` action changes only the receipt. With `content_matches=false`, the selected updates still need to run. Omit `--verify-legacy`, preview the desired types again and confirm with the new digest. Never reuse the receipt digest.
- Independent project entries can use the targeted update above without binding a global package. For missing entries in a verified project, [authorize reinstallation separately](#entries-without-evidence-of-creation).

In the default scope, `--replace-mcp` can target verified project entries in local or file storage without binding a global package. A `conflict-project-mcp` in `operations` still requires the reviewed digest. A partial write reports `applied=true` and `complete=false`. To finish the global portion, verify its identity and preview the package update separately with the original selection. For maintenance confined to the project, use `--scope project`.

A project launcher may keep the same command while the runtime configuration in the user package changes. `pending` with `carrier-update` leaves the launcher pending without publishing that package. Check the original project and review the corresponding package sync with MCP selected, then check the project again. A successful check or a completed write gives no evidence that a running session loaded the change.

### Two MCP stores in one project

`--project-store file` selects only the project's `.mcp.json`. `local` selects only its section in the machine configuration. Switching stores leaves the original in place. Preview, update and retire each same-name server separately. Diagnostics also compare recorded project-file entries. Check the source, retained copy and destination before moving or deduplicating entries.

`scopes.project_entries` indexes digests by store and name. `installation` holds the corresponding write evidence. The older `mcps` and `project_hashes` view shows one project location, preferring local when both exist. 6.17 reads this view and drops new evidence on write. Back up the receipt and both stores privately before downgrading and avoid alternating writers.

Before switching writers, stop concurrent changes and save a private matching snapshot of both stores, the receipt, package and links. Verify permissions and local overrides. An independently started older writer can still overwrite this state. If that happens, preserve subsequent edits and compare each location against the backup. Restore the matching set only if no later changes would be lost. Otherwise keep unresolved targets, verify the original scope and review each required replacement again. Never copy machine credentials into a project file.

When different packages use the same user Skill name, explicit replacement changes only the listed link and saves the original in recovery. The original package and other project receipts remain intact. A stale name in the previous receipt cannot retire the new link. Check originals and private backups if claims are duplicated or the previous link ownership is uncertain.
