# Asset ledger, graph indexing and offline queries

[中文](asset-graph.md)

## Local collection choice

Run `./menu graph` or `agenthelm project graph`, or press `g` at home. Choose 1, then 1 to include private material or 2 to exclude it. Type yes to save and rebuild even a healthy ledger. Enter cancels. Direct entry skips item tools. The selection screen reads only the local preference, which is saved before rebuilding. Recheck it after failure. Without a terminal, graph prints the current choice.

- Confirmation stays bound to the previewed project. If the profile disappears, a directory or link changes target or the collection choice changes, the menu stops and preserves the ledger, page and numbers. Reopen and preview again. A directly authorized rebuild still invalidates verified stale outputs.
- From home choose 5 then `1` for an index preview, or Enter to cancel. Type `check` for full checks and other repairs. These may run project tools, contact the network or refresh caches. Search again after this process rejects a damaged preference, even if it was restored or removed. A read-only check writes no revocation marker and cannot revoke a batch in another process that never observed the rejection.
- 2–6 query the graph and may refresh within the current scope. Prefix the number with + to reveal indexed private metadata once. 7 exports redacted HTML. 8 exports again and opens that file. Queries leave search numbers alone.
- Preview with `./menu graph build --exclude-private`. Add `--apply` to save and rebuild. Use `--index-private` to include private material. Existing refresh and unspecified defaults remain unchanged.
- Find files accepts `p 1` and `r1 --depth 2`. Real searches match dates in filenames or titles (2026-10-01 or 1001). Only the demo also matches modification times and months. Recent uses modification times. Searches do not record visits.
- The search menu and `wf` bind numbers to the displayed batch. After another search (even with identical results), a rebuild or a file change, search again before using `o/f/c/p/v/r`. New commands can still share the latest valid numbers.

Run the following in the plugin directory.

```sh
python3 runtime/assets.py --project "$project" status --output json
python3 runtime/assets.py --project "$project" rebuild --exclude-private
python3 runtime/assets.py --project "$project" rebuild --index-private
```

The two rebuild options are mutually exclusive. The second rebuild changes the choice from exclusion to inclusion. Use `assets.rebuild(project, private_mode="exclude")` or `"include"` in Python. Omitting the option keeps the choice, even with `force=True` or `--force`.

- The preference lives in `$XDG_STATE_HOME/agenthelm/assets/<hash>.json` (default base `~/.local/state`). The key is the first 16 hex characters of the SHA-256 digest of the resolved project path. The choice is saved atomically before scanning and survives a failed rebuild or cache removal. Choose again if the state is corrupt or an explicit index has lost its preference.
- Unselected projects retain legacy local search scope. Exclusion collects shared material only. Inclusion permits restricted records in the local ledger. After either explicit choice, the graph can also use built-in `memory.root/MEM-*.md` and project `sop.root/*/SOP.md` headers (defaults `memory` and `sops`). These additions do not expand WF or Find. Project-owned memory stores and declared case state indexes stay excluded.
- All modes prune `privacy.forbidden_default_reads`, top-level `private/`, symlinks, multiply linked files and offline placeholders. If a case record is forbidden, the entire case is skipped. Invalid deny lists stop indexing. The project configuration is required to identify these boundaries.
- Missing, malformed, conflicting and local-only classifications are restricted. Documents inherit their case classification. Ordinary files in extra roots default to shared and can restrict access in their headers. Exclusion reads up to 64 KiB of classification header and skips private case subtrees. Inspect `status.classification` for counts.
- Project configuration, memory policy and local collection preferences reject duplicate JSON keys, even with identical values. Merge deny lists and correct the configuration first. An explicit choice and rebuild can replace a damaged preference. Editing that file invalidates search numbers. Home skips graph reads when memory summary paths are uncertain.
- Before a choice, only records already within the original roots are classified. Memory and SOP roots may coincide or overlap asset roots. Missing sensitivity hides a record by default. A shared declaration cannot override a private parent Case. Local ledger searches retain their original scope. Shared metadata and references filter restricted record paths, names and IDs found in classification headers, even when IDs differ from filenames. Exclusion uses these IDs for filtering without storing them. Home omits graph counts when classification is uncertain.
- Redaction recognizes restricted IDs next to Chinese text. An extra ASCII letter, digit, underscore or hyphen marks a different ID. Paths quoting a restricted ID have hidden node details in the default graph and are omitted in exclusion mode.
- Two Cases or asset directories can each have a `docs/report.md`. The graph identifies each document by its full source path within this project. A private namesake leaves the shared document’s ID, title and ownership edge intact. Read restrictions and protected identifiers still apply.
- References in prose, summaries, tags and aliases still pass through the text filter. A link that uniquely identifies a registered shared file can keep its edge while ambiguous evidence text stays hidden. Ledgers built under the previous rules appear stale. Read-only checks leave old files in place. Refresh the ledger, repeat the search and export the offline page again.
- Enumeration skips files and directories with a case-insensitive `.icloud` suffix or the system dataless flag. Their references stay out of broken links. Refresh indexes built under the previous rules, then search and export the offline page again.
- Local `find --content` searches bodies. Graph search only matches metadata. Inclusion can store plaintext private metadata in SQLite. Never share the database directly with an agent or page.

## Graph snapshots and caching

The new ledger is rebuilt from source on demand. No v2 results are imported. See [upgrades and rollbacks](wf-compatibility.en.md#upgrades-and-rollbacks) before changing scope or downgrading.

Static home, scope previews, a standalone `fix rebuild-index` preview and cancellation never clean caches or run external programs. Status and `--no-refresh` reject stale graphs without deleting files. A confirmed rebuild or export that fails during configuration parsing attempts to invalidate this project's managed page and result numbers. If the directory, lock or ledger ownership cannot be verified, files stay in place. Correct the configuration and cache permissions, rebuild and export again before viewing.

Rebuilds, numbered searches and exports share ownership checks. The tool creates a missing private directory. Existing directories require owner-only permissions (`0700` for directories and `0600` for files). Checks cover the lock, schema, project path and derived files before updates. New caches bind file identities and checksums to the project, directory, lock and ledger. Earlier v3 numbers must match the project root, Profile, original database and ledger rows. Different projects can produce identical pages. If an old page lacks an ownership marker, the tool preserves the directory and its files without opening the page or marking it as owned. Empty searches leave no numbers file. Old empty lists, unrelated namesakes, damaged or unknown databases, links and unsafe permissions can block automatic refresh. Unverified files and existing permissions stay untouched.

For `state-unsafe`, stop concurrent use, check the cache root, project digest and ownership. Once safe, move the whole project cache directory to a separate private location. Keep backups and source files intact. Confirm the scope, rebuild, search and export again. Leave files of uncertain ownership in place. Locks coordinate cooperating writers. File checks can detect replacements or edits but a race remains between the final check and each filesystem operation. Pause synchronization while resolving conflicts.

```python
import assets

project = assets.Project(root)  # pathlib.Path
snapshot = assets.graph_snapshot(project)
hits = assets.graph_snapshot(project, terms=["quarterly", "review"], kind="document",
                             sensitivity="shared", time_field="updated_at", since="2026-01-01")
```

The snapshot provides `nodes`, `edges`, `visibility`, `private_mode`, `fingerprint`, `cache_key` and `search_backend`. Filtered snapshots keep only edges between matching endpoints. The default view exposes only an opaque ID, kind, status and sensitivity for restricted nodes. Edges touching them omit raw evidence. Hidden metadata never matches keywords or dates.

Exact filters include kind, status and sensitivity. Date filters accept observed_at, recorded_at, verified_at, review_after or updated_at (default), with inclusive bounds. A date-only end covers that day. Unzoned timestamps use UTC. SQLite FTS5 indexes IDs, titles, structured summaries, tags, aliases and Chinese bigrams. Single characters, punctuation and systems without FTS5 use substring matching. SQLite v3 retains legacy tables and adds graph_nodes, graph_edges and fts_nodes. Node prefixes are case, container, doc, mem, sop and topic. A configured `work.case.id_pattern` matches whole known record IDs only.

The fingerprint covers policy, choice, parser rules, project and inventory. A fresh index returns no-op. Even `refresh=False` checks freshness. Only legacy local search can tolerate newly added files under an otherwise unchanged policy. Use the full default snapshot for a managed offline page, check the fresh visibility-specific cache key and page format, and store it at `project.state_dir() / assets.GRAPH_EXPORT_NAME`. Rebuilds invalidate the page and shared WF result numbers. Never cache an authorized view as the default. Exported copies and open browser tabs cannot be recalled.

## Five offline queries

Run in the project or pass `--project <directory>`. Without a profile the ledger defaults apply. Graph commands check the entry API and refresh only the external cache. They never launch project item lists, tools or external services. Use `--no-refresh` to require an existing fresh snapshot. Graph queries do not set policy or assign result numbers. Repeat a local search if a policy, file or index change invalidates the numbers.

```sh
agenthelm project graph overview --output json
agenthelm project graph search quarterly --kind document --status active --sensitivity shared --updated-after 2026-01-01 --limit 10
agenthelm project graph neighbors case:REQ-1 mem:MEM-b --depth 2 --direction out --relations contains,supported_by
agenthelm project graph lineage mem:MEM-b --output json
agenthelm project graph path case:REQ-1 sop:check --output json
```

Add `--compact` to any of these five queries to reduce repetition. Search retains titles. A document ID already contains its source path after `doc:`. Walks number nodes within one response and retain edge direction, evidence type, inference markers and verification times. Use full IDs for follow-up queries. Overview shows totals only. Omit the flag for hubs, raw evidence and depth. Truncation warnings still apply. JSON output is unchanged.

Use overview and search to discover real IDs. The Project JSON envelope contains the result under `data`, including operation, visibility, private_mode, cache_key, search_backend, outcome and truncated. Omit `--output json` for text.

- **overview** reports kind counts, visible case statuses, hubs by distinct neighbor count, due and conflicting memories and a broken link count from visible sources. It does not infer hidden container subtypes. Review times use UTC. Each sample list has at most five entries within an approximately 4 KiB overview.
- **search** requires words or filters. Terms intersect and [synonyms](asset-synonyms.example.json) are alternatives. Filter by kind (container, document, memory, sop, topic), status, sensitivity (shared or private) and inclusive updated_after. Ranking uses document roles, status and direct title or ID matches, then ID. Default limit 10.
- **neighbors** accepts 1 to 16 seeds and depth 1 to 3 (default 1). It returns up to 30 nodes by default, including seeds. Both neighbors and path accept `--direction both|in|out` (default both) and comma-separated or repeated `--relations`. Parallel edges preserve orientation, relation, evidence kind, origin and inference flags. Shared edges suppress raw evidence containing fragments or sensitive paths.
- **lineage** follows outgoing supported_by, supersedes and conflicts_with recursively, preserving visible verification dates and cycles. Each node is expanded once.
- **path** uses breadth-first search and returns one shortest route by hops. Nodes follow traversal order. Edges keep their original orientation. A node reaches itself in zero hops. Path and lineage default to 100 nodes.

Outside overview, `--limit` is 1 to 100. Responses have a 128 KiB budget and at most 200 evidence edges. Limits are 10,000 candidate nodes, 50,000 edges, 4,096 visited path nodes and 20,000 adjacency inspections. Truncated lists set `truncated=true` and a path may be a prefix. A graph_limit or traversal_limit outcome leaves reachability undetermined. These outcomes, empty searches (empty) and confirmed misses (no_path) exit 1. Unknown and unavailable IDs also exit 1 with error.code=not-found. Invalid arguments, incompatible entry APIs and unavailable indexes exit 2, 3 and 4 respectively.

## Python API and consent

```python
import graph_query as graph

summary = graph.overview(project)
hits = graph.search(project, "quarterly", kind="document", limit=10)
near = graph.neighbors(project, ["case:REQ-1"], depth=2, direction="out", relations=["contains"])
history = graph.lineage(project, "mem:MEM-b")
route = graph.path(project, "case:REQ-1", "sop:check")
```

For text already authorized and loaded locally, group matches by source. Here `text` is one approved document and `label` is its display-safe name. Pass all literal search terms at once. Each matching line is returned in full once with its original line number. For link checks, supply approved paths or explicit IDs as additional literal alternatives on the same line. Omitting `references` matches terms alone. An empty list returns nothing. Check ambiguous names and relative links against the original. Graph queries never open source bodies for this step. This helper neither opens files nor grants access or redacts text. Verify sharing permissions before sending results to a model.

```python
print(label)
for number, line in graph.matching_lines(text, ["sources", "related"], references=["MEM-0021", "docs/plan.md"]):
    print(f"{number}:{line}")
```

Each function takes an `assets.Project`, defaults to `refresh=True` and `include_private=False`, returns the CLI data dictionary and raises `assets.AssetError` on errors. Restricted titles and summaries display as `[redacted:private]`. Find opaque IDs using `search --sensitivity private`. Only pass `--include-private` or `include_private=True` with one-time user consent. The opaque ID remains usable for that authorized call. Consent never restores excluded or forbidden material. Use the full default snapshot for pages. The cache key alone does not identify a query, the current review time or authorization.

## Single-file offline graph

Run from the project or pass `--project <directory>` after `project`. The first command only writes the file and reports the result. The second also asks the system browser to open this local file.

```sh
agenthelm project graph view --output json
agenthelm project graph view --open --redact-private
```

- The managed file is `$XDG_CACHE_HOME/agenthelm/assets/v3-<project digest>/graph.html`. The cache base defaults to `~/.cache` and must be outside the project and Git worktrees. The indexing choice stays in its separate state directory. The bundled template uses Canvas and needs no network, server or extra packages. Regenerate with `AGENTHELM_LANG=en` or `zh` to change language.
- `--redact-private` makes the default explicit. Only the complete default snapshot is accepted. There is no `--include-private`, `--limit` or custom output location. Every export checks policy and fingerprint, regenerates the page, replaces it atomically and rechecks the snapshot and file contents. Private nodes carry only an opaque ID, kind and sensitivity. Hiding them also removes their edges from the canvas and details. Exclusion omits both nodes and edges from the file. All raw evidence is omitted. Protect the file since users may put sensitive information in public fields.
- Header and type totals follow the privacy switch. Hiding private nodes removes their placeholders and associated edges from the counts. Broken links count shared sources only. Reviews are due as of generation time. **Matched** counts nodes before folding. **On canvas** counts nodes in the map and list after folding. Expanding a container reveals more nodes without changing the match count. Zoom, pan and pagination leave counts unchanged.
- **Neighbors on canvas** determines node size and the number on the right of each list row. **All neighbors** in the details also includes filtered and folded nodes within the current privacy scope. Multiple edges to one neighbor count once. Relationship labels describe the direction relative to the selected node, the identification method and the evidence. Known values follow the interface language. Custom status and subtype text stays literal.
- Case status includes owned documents. Closed includes done and abandoned. The slider uses the calendar date in `updated_at` and drops undated nodes once a start date is set. Local search requires all substrings to match public metadata. Details retain incoming and outgoing links beyond the current filters. Selecting a linked node restores the filters needed to show it.
- Above 1,500 nodes the initial view folds documents under containers. Select a container to expand or search across folded documents. Switch between clusters and force layout, drag nodes or the background, and zoom with the wheel or buttons. Focus the canvas and use arrows to select, Enter to inspect and Escape to deselect. Use tabs on narrow screens. Copy valid project-relative paths into a trusted local editor. Select the path manually if clipboard access is denied. The page never opens project files or follows embedded links.
- Python callers use `graph_view.export(project, open_browser=False, redact_private=True)`. The returned dictionary matches CLI `data` with `operation=view`, `path`, `cache_key`, `visibility=default`, `private_mode`, `generated_at`, `node_count`, `edge_count`, `broken_count`, `due_count`, `redacted_count`, `aggregated`, `truncated=false`, `opened` and `outcome`. Success including an empty graph exits 0. A launch failure exits 1 with `outcome=open_failed` and the new file remains usable. `opened=true` means the system accepted the request. Usage errors, incompatible entry APIs and export failures exit 2, 3 and 4 respectively. On `assets.AssetError` never fall back to opening an older file.
