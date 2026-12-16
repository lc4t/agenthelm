# Project home and offline overview

[简体中文](project-dashboard.md)

Run `agenthelm project` in a directory with a Project Profile. The terminal home and non-interactive output each take one static snapshot. A missing profile returns 4 and leaves the directory untouched. An incompatible entry API returns 3. Demo mode uses built-in examples.

```sh
agenthelm project --no-input
agenthelm project --output json
agenthelm project --demo study --output json
```

Home runs no project commands, Git, clients, network requests or full health checks. Browsing does not initialize a directory, write caches, rebuild the index or delete result numbers or offline pages. Private expansion is never granted on home. Explicit menu actions and subcommands have their own permissions and side effects.

Home shows the project name, type and launcher label only after the current static check verifies the visibility rules and the labels pass redaction. When the ledger is missing, damaged, out of scope or requires Git to verify, home uses a generic title and returns `null` for `launcher`. The launcher may still exist. Submenus reuse the home title. Home makes no extra memory reads or Git calls to recover labels.

Standalone commands, the guide’s `name` and the offline graph title use the same display rules. Only an operation that already verified visibility can show the project name or, for an unnamed project, its directory name. A restricted ID or path in the name gives a generic “project” title. The same fallback applies when a restricted memory or procedure has a malformed header, conflicting declarations or an ambiguous ID. Standalone `tools` and a `fix rebuild-index` preview use the generic title even when a ledger exists. They perform no extra file scans or commands for the title. Use the list number and `project_id` to distinguish directories in the static extension inventory.

If you include private files locally, `find` and `recent` still show results within that scope. Their titles always use public visibility. The guide’s launch command still points to the configured launcher.

## Reading the dashboard

- **Progress** counts readable, explicitly shared records recognized by the default Case tool whose IDs match their directories. `progress.visible = sum(items.values())` includes `closed = done + abandoned`. Progress normally collapses closed groups. Confirmed shared records that cannot be parsed count separately as `invalid`. Restricted or unidentified records are omitted. Compare with `progress --all` under equivalent permissions. When an adapter is configured, review trust before running `progress`, which executes the project interface. Consult the project's own tool for externally managed Case state. Home never runs verification commands.
- **Checks** summarize severity counts and the time of the last `health` in this session. A new process has no such evidence. `checks.update_source` preserves the previous update source and cache time. Current connectivity remains unknown. An empty object with `health_checked=false` means unknown. A separate metadata check uses the [memory startup budget](memory.en.md) with `scope=startup` and status `checked`, `partial`, `not-configured` or `unknown`. Both `startup-incomplete` and `startup-too-large` may apply. Entry quality is outside this check. Home counts project tool declarations and returns `tools.available=null` for unchecked declarations.
- **Files and graph** use the [local indexing choice and default projection](asset-graph.en.md) to validate the existing ledger. `index.file_count` counts visible shared files. `graph.total` counts indexed nodes including restricted placeholders. `visible = total - restricted`. Edges use the default graph. Excluded and forbidden material does not contribute. Files and graph nodes have different units. Stale or damaged data, unclear scope and Git-dependent ignore checks suppress counts. Existing files stay in place without an open action or path. To generate a new redacted offline page use menu g or `agenthelm project graph view`, which can refresh the ledger. Distinguish `empty` and `no_path` from `graph_limit` and `traversal_limit`.
- **Skills and MCP** (Model Context Protocol) use [agent-pack static inventory](../../agent-pack/references/inventory-contract.en.md) for the selected project. Counts represent client declarations. One file can serve multiple clients. Project scope includes relevant local settings. Missing plugins, unreadable stores, absent observations and incompatible interfaces remain unknown. Definition, setting, approval, authorization, connection, tool discovery and session loading are distinct. See menu 9 for details. Home does not probe or disclose entry names, arguments, content, credentials or store paths.

## Schema and compatibility

The JSON envelope keeps `ok`, `attention`, `exit_code`, `command="home"`, `demo` and `data`. Exit 0 means the overview was available. This excerpt shows `data` for a synthetic project.

```json
{
  "schema_version": 1, "mode": "static",
  "items": {"active": 2, "done": 1},
  "progress": {"source": "case", "status": "checked", "visible": 3, "closed": 1, "invalid": 0},
  "health": {}, "health_checked": false,
  "graph": {"outcome": "unknown", "reason": "git-required", "visible": null}
}
```

Existing keys remain available, including `name`, `kind`, `kind_label`, `launcher`, `index`, `items`, `health`, `health_checked`, `tools` and `read_at`. For older unversioned responses, consume only known fields. New scripts should check `data.schema_version`, `mode` (`static` or `demo`) and section status. Keep unknown numbers as `null`. Snapshot, index build, health check and inventory observation times have different meanings.

In real projects, `items_pending=true` means an item adapter is configured and this session has no result yet. Static home never reuses adapter results, even after an explicit progress request. Check `progress.visible` first. When it is `null`, an empty `items` map does not imply zero items.

Python callers may pass an existing authorized single-project, project-scope capability report to `RealProvider.overview(observations=[report])`. The default is empty. The inventory snapshot, project, reference, source and revision must match. Imported client reports remain unverified and separate from independent discovery. Home uses the client capability evidence window of 300 seconds for both sources. Expired or future timestamps, missing fields and incomplete pagination leave tool counts unknown. Zero requires a complete empty list and a matching count. Home never persists reports or reuses probe consent.
