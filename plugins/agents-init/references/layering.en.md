# Progressive disclosure: which layer holds what

**English** · [简体中文](layering.md)

> The English text has not been reviewed by a native speaker.

Progressive disclosure splits project files by *when they are read*: the resident layer is read every session, the triggered layer only when a scenario matches, and the verify-on-demand layer only to check a conclusion. The goal is a minimal resident layer whose details stay findable. This page states the convention only; budget numbers belong to each project, and the tools merely give evidence and hints.

## The three layers

- **Resident**: read at the start of every session. Identity, hard boundaries (privacy, authorization), pointers and indexes only, under a byte budget. Typical files: `AGENTS.md`, `AGENT.RULES.md`, the memory index, the fixed sections of `.agent-doc/chat-summary.md`.
- **Triggered**: read only when a scenario matches, one scenario per file, with the trigger condition at the top. Typical: SOPs (Standard Operating Procedures), runbooks, topic rules, subsystem notes.
- **Verify-on-demand**: history, evidence, archives and raw material, read only to check a specific conclusion. Resident text must not tell the Agent to read them every time.

## Which layer holds what

- Identity, one-line positioning, hard boundaries, authorization rules: resident (`AGENTS.md` / `AGENT.RULES.md`).
- Command lists, test and build entry points: resident, one line each; multi-step runbooks go to the triggered layer, with one pointer line and the trigger in `AGENTS.md`.
- Subsystem details, module conventions: triggered, one file per subsystem under `docs/`; `AGENTS.md` keeps only "read Y before changing subsystem X".
- Where credentials live and how to use them: triggered, at a path inside `privacy.forbidden_default_reads`; `AGENTS.md` carries no credential values, only "credential notes are in Z, ask the user before reading".
- Migration and upgrade notes: triggered (read when upgrading).
- Decision history, session logs, check evidence: verify-on-demand (`.agent-doc/`, a Case's decisions and work log, `archive/`).
- Concrete numbers, dates, version numbers: keep them in their single authoritative place (Profile, config, Case); the resident layer points to it instead of repeating it.

Rule of thumb: **after reading this line, would the Agent behave differently in a session that matches no scenario? If not, move it to the triggered or verify-on-demand layer and leave one pointer line behind.**

## Writing a pointer

- One line saying where to read and when, for example "read `docs/billing.md` before changing the billing subsystem".
- Each kind of information has one authoritative place; everywhere else keeps a pointer, not a copy.
- Keep the pointer where the text used to be, so the resident layer still records that the topic exists.

## Budget and checking

- The startup byte budget lives in the project's policy file (`startup_bundle.max_bytes` and `startup_bundle.files`). The number belongs to the project; the `agents-init` template sets no default.
- `memory.py check` in `project-orchestrator` reads that policy file and reports `startup-too-large` when the total is exceeded.
- When the budget is exceeded, the problem carries a `detail`: the bytes and share of each startup file (and of the generated memory index), the largest sections (split at `#` and `##` headings; a `#` inside a fenced code block is not a heading; sizes are UTF-8 bytes and the sections of a file add up to its size), and candidates to move out. `memory.py check --output text` prints the same as text, and the memory item of `health` shows only the largest section and the next step.
- A candidate is offered only with clear evidence: the section is at least 1,024 bytes, is not under `Project Profile`, `Session entry`, `Responsibilities`, `Privacy convention`, `Project-specific entry points` or inside a managed region, does not mention a private path, and has at least 3 consecutive lines (each at least 20 bytes) that appear verbatim in another Markdown file under `docs/`, `.agent-doc/` or `cases/`. The scan never reads private paths and is limited to 256 KiB per file, 200 files and 2 seconds; when a limit is hit the result says `scan_truncated`. A large section without such evidence is only listed by size under "largest sections" and left to a person to judge.
- These outputs only hint: no file is modified, and the budget number stays with the project.
- The template follows this convention itself: a freshly rendered `AGENTS.md` has pointer-style sections only, and a test in this repository limits its size and the line count of each section.

## Not the same as Opinion's "layered loading"

"Layered loading" in OPINION.md (`opinion.loading_mode`, owned by opinion-manager) is about reading **rules** on demand. The three layers here are about the **size of project files**. The two do not affect each other and share no configuration.
