# Recording project memory and checking the startup budget

[简体中文](memory.md) · English translation pending human review.

Follow the project's conventions when recording reusable facts.

- Give each fact one authoritative home. Leave pointers elsewhere. Keep ongoing work in a Task or Case and send preferences to the Opinion provider's candidate workflow.
- Omit facts readily available from files or version history, completed work logs and details useful only in this conversation.
- Keep client-specific runtime facts in client memory and project facts in the repository.
- Preview `memory.py create` before writing. Use `description` to state when to recall the entry. Use `retire` for obsolete entries or facts promoted to rules.

Before closing a milestone, run `memory.py check` for bundled memory or the Profile's `check_command` for project-managed memory. Address structural problems and broken sources first. Confirm due entries before updating them with `verify`. The project sets size limits, retention windows and review intervals.

## Startup size

Read this section only when investigating a budget. A project's `memory.policy` file might contain the following.

```json
{"startup_bundle":{"files":["AGENTS.md","AGENT.RULES.md"],"max_bytes":70000}}
```

Replace the example limit with the project's own value. Run `python3 runtime/memory.py check --project <project> --output text`. Omit `--output text` for JSON.

- Bundled memory checks entries, the index and the summary. The generated index counts toward startup. For project-managed memory, the memory item in `health` uses `check --startup-only`. The bundled `check` automatically selects this scope for the same provider. Both measure only listed files. Neither invokes project commands nor generates an index. The project checks its own entries.
- The latter report has `scope=startup`. No budget or file list gives `not-configured`. A completed measurement gives `checked`. Count each path once and missing files as zero. Explicitly listed project summaries contribute only their sizes. Skip project-owned memory directories, forbidden paths, symlinks, multiply linked files and undownloaded placeholders. If listed, these make the total a lower bound with status `partial`. A content read failure keeps the known size and marks that file.
- Only an overrun triggers the breakdown by file and section and a search for duplicate passages in permitted parts of `docs/`, `.agent-doc/` and `cases/`. Check the source before moving text. Leave the trigger and a one-line pointer in place. The tool never changes limits, archives material or rewrites files.
- Missing or invalid declared policy files cause a direct check to exit with code 2. Other health checks continue. Projects managing their own memory without a policy skip this budget check. A declared policy can live inside the store. The tool reads that configuration without listing the directory.
