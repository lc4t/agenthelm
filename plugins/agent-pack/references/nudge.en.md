# nudge: automatic opinion capture and reminders about unconfirmed items

**English** · [简体中文](nudge.md)

`agenthelm nudge` is called by the hooks of all three clients so that the opinion mechanism works even when the user does not bring it up: at session start it injects the protocol and the trial rules; during work it reminds the Agent to stash lasting preferences; it follows the confirmation mode and frequency limits; and when a new session starts it reports candidates that have been waiting too long, according to thresholds. It only reads and writes opinion-manager's inbox and local machine state, and never writes `OPINION.md`. The inbox and its status flow are described in opinion-manager's `references/inbox.en.md`.

## Behavior per client

- **Claude Code**: the plugin ships `hooks/hooks.json`, effective after installation. SessionStart (`startup|resume|clear|compact`) injects the protocol; UserPromptSubmit reminds when a keyword matches; Stop uses `additionalContext` to make the Agent confirm with the user when the conditions are met.
- **Codex**: the root `plugin.json` explicitly selects the same `hooks/hooks.json` through `extensions.com.openai.hooks`. In an isolated Codex CLI 0.179.0 installation, file placement alone exposed no hooks. The explicit declaration exposed four hooks awaiting trust. Codex also provides `CLAUDE_PLUGIN_ROOT`. By Codex's rules a plugin hook runs only after the user reviews and trusts it in `/hooks`. Stop uses `decision: "block"` with a `reason`, and the reason text becomes the next turn's continuation prompt.
- **Cursor**: has no prompt-level injection (`beforeSubmitPrompt` can only allow or block). Run `agenthelm nudge install-hooks --client cursor` to preview and add `--apply` to write sessionStart and stop into `~/.cursor/hooks.json` (`--scope project` writes the project's `.cursor/hooks.json`; `--remove` undoes it and deletes only the entries agenthelm wrote). When run through `npx`, the hook commands never point into npx's temporary cache (`…/_npx/<hash>/…`; the hooks would break once the cache is cleaned). They use an installed stable entry instead: first `~/.cursor/plugins/local/agent-pack/runtime/agenthelm.py`, then `<data dir>/agenthelm/current/plugins/agent-pack/runtime/agenthelm.py` after `agenthelm runtime install` (the temporary folders of pnpm dlx, yarn dlx and bunx are recognised too). If neither exists, the preview warns and `--apply` refuses to write, exiting with code 2; run `agenthelm install --client cursor --apply` or `agenthelm runtime install --apply` first. `--remove` is not affected. The stable entry's path deliberately carries no version, so the entry picked may be an old one (an old agent-pack in the Cursor plugin directory, or `current` still linked to an old `runtimes/<version>`), and the generated hooks then call that old version's nudge: before installing the hooks, update the plugin (`agenthelm update --client cursor --apply`) or switch to the target version with `agenthelm runtime use <target version> --apply`, then run `install-hooks`. Running `nudge install-hooks` from a temporary extraction directory makes the hooks point into that directory; for long-term use, first run `agenthelm install --client cursor --apply` or `agenthelm runtime install --apply`. Cursor's `stop` prompt appears as a "user message", so it is off by default. The community reports cases where sessionStart's `additional_context` does not reach the model (see the Cursor forum), so the protocol is also written in opinion-manager's Skill and can be triggered on demand without the hook.

All three clients share these properties: the hook always exits 0 and stays silent on any error; it produces output only in projects that use opinion-manager (the Project Profile's `opinion.provider` is `opinion-manager`, or `.opinion/` or `opinion.lock.json` exists), so other directories never notice it.

## Triggers

- **Session start**: always injects the protocol and the full text of trial candidates (up to 6000 characters); after `compact` it only re-injects. With `confirm` set to `ask`, when the number of pending candidates reaches `pending_threshold`, or the oldest one is older than `stale_days`, and the last reminder is older than `reminder_repeat_hours`, the user also gets one visible line; with `confirm` set to `digest` or `quiet` there is no threshold: one or more pending candidates and a last reminder older than `reminder_repeat_hours` give a one-line summary (making good on "session-start summary only"), and the model is told to fetch the full text per the protocol when the user brings it up.
- **User message**: the message is at most 1500 characters and contains any word from `keywords` (case-insensitive), at most `capture_hints_per_session` reminders per session. Keywords only raise the hit rate; the semantic judgement stays with the Agent. Long messages are mostly pasted content and are skipped.
- **End of turn**: `confirm` is `ask`, candidates from this session exist that have not been shown yet, `stop_prompt` allows it, `max_prompts_per_session` is not exceeded, `inbox gate` allows it (at most one request per project within `prompt_cooldown_hours`, across sessions; checked with `--peek` first and recorded only when a request is really sent; a damaged gate state keeps the hook silent) and (with `on-completion`) the last reply contains one of `completion_keywords`. Continuation turns (`stop_hook_active`, or Cursor's `loop_count`) never trigger it. The candidates are marked as shown when the request is sent. Use `inbox adopt … --apply --shown` only for the same candidates the user has seen in full and explicitly accepted. For `needs-confirmation`, resolve blocks and show the current full preview. Use `--apply --confirm` only after renewed approval.

## Configuration

Locations (later overrides earlier): built-in defaults → the Project Profile's `opinion.nudge` (synced with the project, shared by the team) → the user config `nudge` in `~/.config/agenthelm/config.json` (a personal override). Defaults apply when nothing is set, and the Profile does not need to declare anything. Invalid values are ignored and reported by `agenthelm nudge status`.

- `enabled`: default `true`.
- `language`: message language, `auto` / `zh` / `en`, default `auto`. See the next section.
- `pending_threshold`: remind when at least this many candidates are pending, default `5`.
- `stale_days`: remind when the oldest pending candidate is older than this, default `7`.
- `max_prompts_per_session`: upper limit of end-of-turn confirmation requests per session, default `1`.
- `confirm`: `ask` (default) / `digest` / `quiet`. `ask`: ask at the end of a task, limited per session and by the cooldown; `digest`: no separate ask in the conversation, one closing sentence in a reply plus the session-start summary; `quiet`: the session-start summary only. Under `digest` and `quiet`, `stop` prints nothing. Session start calls `inbox brief --mode` with this value; the protocol is generated by opinion-manager and is the single source for when to confirm.
- `prompt_cooldown_hours`: minimum interval between two confirmation requests of the same project (hours, non-negative integer, `0` means no cooldown), default `24`; also passed to `inbox brief --cooldown-hours` (written into the protocol's `inbox ask` when it differs from the default).
- `capture_hints_per_session`: upper limit of keyword reminders per session, default `3`.
- `trial_expire_days`: a trial not made formal within this many days returns to pending, default `30`.
- `reminder_repeat_hours`: shortest interval between visible session-start reminders, default `24`.
- `stop_prompt`: `off` / `on-completion` / `always`, or per client, default `{"claude": "on-completion", "codex": "on-completion", "cursor": "off"}`.
- `keywords`, `completion_keywords`: arrays of strings that replace the built-in lists.

The environment variable `AGENTHELM_NO_NUDGE=1` temporarily silences all output; `AGENTHELM_NUDGE_DEBUG=1` prints internal hook exceptions to stderr. `agenthelm nudge status [--project P]` shows the effective configuration, the current summary, whether a new session would remind and, when the project has an inbox, the ask-throttle state (`inbox gate --peek`: the JSON field `ask_gate` with `allowed`, `reason`, `last_allowed_at`, `next_allowed_at` and the count of throttled asks `suppressed`; ordinary status queries and hook peeks are read-only and create no lock files. When the state is uncertain, status reports it in `warnings` and omits unreliable fields).

Use `agenthelm check` to see the latest hook error in `diagnostics.last_hook_error`. The same record appears in `agenthelm nudge status`. Clear the history with `agenthelm nudge status --clear-errors`. Session hooks do not compute these diagnostics.

## Hard limits and known boundaries

- **The hook path has hard limits**: by default `stop` fires at most once per session (`max_prompts_per_session`) and is also bound across sessions by `prompt_cooldown_hours`; the state is the project's `.opinion/ask-state.json`. Cursor's `stop_prompt` stays `off` by default.
- **The model-judged path cannot be hard-limited**: in clients without hooks, or when the model decides by itself when to ask, only the protocol wording applies (the `ask` protocol requires running only `inbox ask`, which returns `silent` without a candidate list when throttled; `digest` gets a one-line summary through `inbox ask --digest`; `quiet` contains no ask at task completion) and nothing is guaranteed.
- **Unverified**: Cursor's sessionStart injection, Codex `/hooks` trust and how Claude Stop's `additionalContext` behaves across versions have not been verified in real clients; they belong in the on-device acceptance checks.

## Message language

The messages shown to the user and the protocol injected into the model use the same language; Chinese (`zh`) and English (`en`) are supported. The language is decided in this order: the config `nudge.language` (when it is not `auto`) → the environment variable `AGENTHELM_LANG` → the `language` key of the user config `~/.config/agenthelm/config.json` (shared by every agenthelm command) → the system locale (`LC_ALL`, `LC_MESSAGES`, `LANG`) → English. A Chinese locale gets Chinese; a locale of any other language gets English for now; `C` / `POSIX` / empty means "not specified", so the next variable is consulted, and English applies when none names a language. The user config's `nudge.language` overrides the Project Profile, so you can override the team's setting with your own language.

- The resolved language is passed on to opinion-manager's `inbox` (`--lang`), so the protocol, the privacy notice, the pending list and the hook messages share one language. The protocol also tells the Agent to relay and confirm in the language the user is using, so the conversation language settles any mismatch with the system language.
- A candidate's title, rule and the user's quote are the user's own words and are never translated. The keyword lists are data; they contain both Chinese and English by default and can be edited.
- To add a language, add one entry per message in `MESSAGES` in `runtime/nudge_text.py` and in opinion-manager's `runtime/inbox_text.py`. The tests require every language in each file to have identical keys and placeholders, English text to contain no Chinese, and both files to resolve languages the same way.

## Local machine state

Session counters and reminder times are stored in `$XDG_STATE_HOME/agenthelm/nudge.json` (default `~/.local/state`). It holds only session ids and timestamps, for 14 days and at most 200 sessions. The candidates themselves live in the project.

## Verification status

Unit tests cover each client's output format, thresholds, rate limits, keywords, config merging and the Cursor hooks.json merge. The following is written from the official documentation and has not yet been verified in real clients: Codex's trust flow for plugin hooks and its `systemMessage` field; Cursor's sessionStart injection and the actual loading of `~/.cursor/hooks.json`; how Claude Code's `Stop` `additionalContext` behaves across versions.

## Privacy: the inbox holds the user's own words

The evidence for a candidate is the user's own words, stored in `.opinion/inbox.json` inside the project; they may contain sensitive information (customer names, internal systems, people's names, business details). Projects that use this feature should stay private, or at least stay out of public channels. If you want to make the repository public or place it in a synced or shared folder, whether to exclude `.opinion/` is the user's decision.

nudge only reminds and never decides for the user: the first `inbox add` returns a `notice`, each project gets one visible line when its first session starts (nothing is shown when Git already ignores the file), and `agenthelm nudge status` shows the current state at any time. It never edits `.gitignore` and never deletes, rewrites or refuses to store anything.

- **Antigravity (`agy`)**: hooks ship inside the plugin; the root `hooks.json` wires `SessionStart` and `Stop` to `agenthelm nudge hook --event … --client agy` (the command uses the relative path `./runtime/agenthelm.py` because hooks run in the plugin directory); there is no `prompt-submit` event. The `SessionStart` output is `injectSteps` (text for the model only, no user-visible line) and the `Stop` output is `{"decision":"continue","reason":…}` (`Stop` does not accept `injectSteps`); the project directory comes from the payload's `workspacePaths` and the conversation from `conversationId` (an agy hook payload has no `cwd`). `stop` is off by default; turn it on per client with the object form of `nudge.stop_prompt` (`{"agy": "on-completion"}`). Whether the hooks fire and whether `injectSteps` is accepted is not verified yet. `nudge install-hooks` does not apply.
