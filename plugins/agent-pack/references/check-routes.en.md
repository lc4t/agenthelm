# Installation diagnostics, capability checks and Opinion routes

[中文](check-routes.md)

## Explicit checks

`agenthelm check --project . --client codex --output json` keeps the existing update sources, client selection and cache policy. The additional diagnostics reuse existing results and local project validation without starting clients or services or making network requests. Session hooks, fingerprint output and update previews omit them.

- `diagnostics` contains `ok/issues/legacy/last_hook_error`. Duplicates, version skew and missing plugins set this section's `ok=false`. A disabled update check and the last hook error are advisory. Unreadable legacy information gives `ok=null`.
- When the project Profile declares a `capabilities` object, `capability_doctor` provides project-level `ok/issues/warnings`. A missing PATH command is advisory. Credential references use the existing permission and missing-key checks. Only key names are reported. An absent declaration, unreadable project or failed validation call omits the section. Absence does not establish success.
- Per-client differences remain in `capabilities`. Diagnostics do not change `summary.up_to_date`, `--strict` or clean text output.
- `agenthelm doctor` has been deprecated since 7.0.0. No removal version has been set. Use `agenthelm check` and read `diagnostics` and the top-level `summary` in JSON. The old command keeps its exit codes and text stdout. Text mode adds one notice on stderr.
- In 6.17.0, `doctor` JSON had no `deprecations` field. Starting in 7.0.0, the only addition is the `deprecations` array with the entry `{"id":"agenthelm-doctor","since":"7.0.0","removal":null,"use":"agenthelm check"}`. `since` stays fixed at the first public warning version. A JSON `null` in `removal` means no removal version has been set.
- The old command remains available for two minor versions from the first public warning. Removal can be scheduled separately for a later major release only once migration and compatibility requirements are met. The internal `doctor(env, report)`, `agent_pack_config.py doctor` and MCP tool `agent_pack_doctor` are unaffected.

## Static reference checks

`agenthelm routes check --project ./A --project ./B --client codex --output json` checks Opinion rules from A against static Skill records for A, B and the user. The default is the current directory without a Profile requirement or ancestor search. The comparison covers default clients plus the named client. With no `--client`, any default client may match.

| `routes[].target.status` | Meaning |
| --- | --- |
| `found` | A single identifiable static source in scope |
| `found-other-scope` | Only in other selected projects |
| `found-other-client` | In scope only for other clients |
| `disabled` | Explicitly disabled entry or parent plugin |
| `ambiguous` | Same name from different files |
| `missing` | No match in inspected stores |
| `unknown` | Incomplete read, invalid format or insufficient evidence |

`selected_project_id` identifies the inspection context. User records keep `matches[].project_id` null. Shared files count once by `file_id`, retaining each entry's `ref/source_id/client`. The `enabled` and `plugin_enabled` settings describe individual layers. Files, switches, standalone handshakes and imported records cannot establish session loading. The `loaded` field remains `unknown`.

`summary.warnings` counts conflict groups and target notices. The default exit code is 0. Damaged markers count as errors and return 1 with `--strict`. Invalid project arguments return 2. An older opinion-manager or unreadable rules yield `status=unknown` and a reason. Unrecognized handwritten lines only contribute to `summary.unstructured`. Output excludes rule bodies, Skill descriptions and MCP configuration.

## Read-only impact preview

`agenthelm_routes.route_impacts(manager, snapshot, projects, ref)` accepts the host-resolved opinion-manager directory, the caller's static inventory, explicitly authorized directories and a unique static Skill reference. It returns `snapshot_id/ref/impacts/unknown_projects`. It checks only the snapshot's directories, including shared file aliases. Relevant projects omitted, unreadable or incompletely parsed appear in `unknown_projects`. An empty result says nothing about dependencies outside the snapshot. The caller must revalidate the snapshot and reference before acting. This query never disables or writes anything.
