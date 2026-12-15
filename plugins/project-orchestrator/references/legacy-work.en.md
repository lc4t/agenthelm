# Classifying work in legacy Task/Case projects

[简体中文](legacy-work.md) · English translation pending human review.

Use this guide only to choose a work container when `work.mode` is absent or set to `legacy`. Keep the project's commands and directories.

Before writing, classify the request.

- **Answer or diagnosis** — Inspect and report. Create records or change files only on request.
- **Small change** — Edit directly if one session suffices and the project does not require a Task.
- **Task** — A bounded delivery that needs a workspace, artifacts, decisions or its own progress record.
- **Case** — A continuing service lead, open investigation, external wait, follow-up or outcome tracking.
- **Task + Case** — Only when an ongoing Case coordinates work in a specific Task workspace.

In Case workspace mode, continue the Case. Match the goal, evidence and deliverables. Title similarity alone is insufficient.

Unless the project requires it, greetings, confirmations, simple questions, command corrections and one-off edits to a single file do not need a Task. Never create a Case just to satisfy a metric or process.

## Project entry and write authority

Profiles without entry use API 1. Check `./menu capabilities`. Legacy projects without an adapter retain the guide and search. Built-in item writes are unavailable. Explicit progress, details or recording can run the item adapter. At home `items_pending=true` means the adapter has not been queried. Only a boolean `entry.items.write=true` enables writes through it. A project-owned Case tool retains write authority. Built-in SOPs (standard operating procedures) cannot bypass either owner to create a run, change a step or record private read confirmation.

In SOP details press i for interview, c for preflight and q to quit. A matching Skill or MCP name still needs verification. Invalid declarations return `tools-invalid`. An undeclared tool returns `not-found`. Menu confirmation or `tools NAME --run --apply` authorizes that program only. Write scope is declared, and timeouts require manual verification. Demo opens, records and tools are simulated. SOPs run in a temporary project.
