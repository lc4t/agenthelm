"""agenthelm nudge：在 Claude Code、Codex、Cursor 的 hook 里自动采集观点候选、注入试行规则并提示未决事项。

``nudge hook`` 由客户端的 hook 调用（stdin 为 hook 的 JSON），永远退出 0、只在有话要说时输出一段 JSON：

* ``session-start``：向模型注入候选采集协议与项目内试行的候选；未决候选超过阈值或久未处理时附一行用户可见提示。
* ``prompt-submit``（Claude Code、Codex）：用户消息命中长期偏好关键词时，提醒模型把它暂存为候选。
* ``stop``：任务看起来已完成且本次会话暂存了还没展示过的候选时，让模型一次性请用户裁决。

候选保存在项目的 ``.opinion/inbox.json``（由 opinion-manager 的 ``inbox`` 维护）；本模块只读取汇总，
按「待确认项提供者」契约聚合各来源，不写规则。阈值写在 Project Profile 的 ``opinion.nudge`` 或用户配置
``~/.config/agenthelm/config.json`` 的 ``nudge``（用户配置优先）。``nudge status`` 显示生效配置与当前汇总，
``nudge install-hooks --client cursor`` 预览或写入 Cursor 的 hooks.json。
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shlex
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import agent_pack_clients as client_registry
from nudge_text import LANGUAGES, resolve_language, session_flag, text as say

ENV_DISABLE = "AGENTHELM_NO_NUDGE"
ENV_DEBUG = "AGENTHELM_NUDGE_DEBUG"
CLIENTS = client_registry.default_ids()
HOOK_CLIENTS = client_registry.hook_client_ids()  # the clients a hook command can name with --client: default set, then the rest
EVENTS = client_registry.HOOK_EVENTS
STOP_MODES = client_registry.STOP_MODES
CONFIRM_MODES = ("ask", "digest", "quiet")
OURS = re.compile(r"agenthelm\.py['\"]?\s+nudge\s+hook")
SUBPROCESS_TIMEOUT = 5
MAX_PROMPT_CHARS = 1500
SESSION_RETENTION_SECONDS = 14 * 24 * 3600
SESSION_LIMIT = 200

DEFAULT_KEYWORDS = [
    "以后都", "以后要", "以后不要", "以后别", "今后", "从现在起", "从现在开始", "每次都", "总是", "永远", "别再", "不要再",
    "不要总是", "必须", "一定要", "务必", "记住", "记一下", "下次", "我希望你", "我不喜欢", "我喜欢你",
    "always", "never", "from now on", "going forward", "remember to", "don't ever", "stop doing", "next time",
]
DEFAULT_COMPLETION = [
    "完成", "搞定", "已提交", "已推送", "已创建", "已实现", "已修复", "已合并", "总结",
    "done", "completed", "finished", "all set", "merged", "pushed", "implemented", "fixed",
]
DEFAULTS: dict[str, Any] = {
    "enabled": True,
    "language": "auto",
    "pending_threshold": 5,
    "stale_days": 7,
    "max_prompts_per_session": 1,
    "confirm": "ask",
    "prompt_cooldown_hours": 24,
    "capture_hints_per_session": 3,
    "trial_expire_days": 30,
    "reminder_repeat_hours": 24,
    "stop_prompt": client_registry.stop_prompt_defaults(),
    "keywords": DEFAULT_KEYWORDS,
    "completion_keywords": DEFAULT_COMPLETION,
}


# ---------------------------------------------------------------- configuration

def _words(value: Any, fallback: list[str]) -> list[str]:
    if isinstance(value, list) and value and all(isinstance(item, str) and item.strip() for item in value):
        return [item.strip().lower() for item in value]
    return [item.lower() for item in fallback]


def merge_config(*layers: Any) -> tuple[dict[str, Any], list[str]]:
    """内置默认 ← 项目 Profile ← 用户配置；非法值忽略并报告，不让会话失败。"""
    config = {key: (dict(value) if isinstance(value, dict) else value) for key, value in DEFAULTS.items()}
    problems: list[tuple[str, dict]] = []
    for index, layer in enumerate(layers):
        label = ("label_profile", "label_user")[index]
        if layer is None:
            continue
        if not isinstance(layer, dict):
            problems.append(("warn_object", {"label": label}))
            continue
        for key, value in layer.items():
            if key not in DEFAULTS:
                problems.append(("warn_unknown", {"label": label, "key": key}))
            elif key == "enabled":
                if isinstance(value, bool):
                    config[key] = value
                else:
                    problems.append(("warn_bool", {"label": label, "key": key}))
            elif key == "language":
                if value in ("auto", *LANGUAGES):
                    config[key] = value
                else:
                    problems.append(("warn_language", {"label": label}))
            elif key == "stop_prompt":
                modes = {client: value for client in CLIENTS} if isinstance(value, str) else value
                if isinstance(modes, dict) and all(client in HOOK_CLIENTS and mode in STOP_MODES for client, mode in modes.items()):
                    config[key] = {**config[key], **modes}
                else:
                    problems.append(("warn_stop", {"label": label, "modes": "/".join(STOP_MODES)}))
            elif key == "confirm":
                if value in CONFIRM_MODES:
                    config[key] = value
                else:
                    problems.append(("warn_confirm", {"label": label, "modes": "/".join(CONFIRM_MODES)}))
            elif key == "prompt_cooldown_hours":
                if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
                    config[key] = value
                else:
                    problems.append(("warn_cooldown", {"label": label}))
            elif key in ("keywords", "completion_keywords"):
                parsed = _words(value, [])
                if parsed:
                    config[key] = parsed
                else:
                    problems.append(("warn_words", {"label": label, "key": key}))
            elif isinstance(value, int) and not isinstance(value, bool) and value >= 1:
                config[key] = value
            else:
                problems.append(("warn_int", {"label": label, "key": key}))
    config["keywords"] = _words(config["keywords"], DEFAULT_KEYWORDS)
    config["completion_keywords"] = _words(config["completion_keywords"], DEFAULT_COMPLETION)
    config["lang"] = resolve_language(config["language"])
    warnings = [say(key, config["lang"], **{**fields, **({"label": say(fields["label"], config["lang"])} if "label" in fields else {})})
                for key, fields in problems]
    return config, warnings


def project_profile(host: Any, root: Path) -> dict:
    try:
        data = host.read_json(root / host.PROFILE_FILE)
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def load_config(host: Any, env: Any, root: Path | None) -> tuple[dict[str, Any], list[str]]:
    profile_layer = None
    if root is not None:
        opinion = project_profile(host, root).get("opinion")
        profile_layer = opinion.get("nudge") if isinstance(opinion, dict) else None
    try:
        user = host.read_json(env.config_file)
        user_layer = user.get("nudge") if isinstance(user, dict) else None
    except (OSError, ValueError):
        user_layer = None
    return merge_config(profile_layer, user_layer)


# ---------------------------------------------------------------- project and manager discovery

def find_project(host: Any, start: Path | None) -> Path | None:
    """从 start 向上找启用了 opinion-manager 的项目根；与 Opinion 无关的目录不产生任何输出。"""
    if start is None:
        return None
    base = start.expanduser().resolve()
    for path in [base, *base.parents]:
        if (path / host.PROFILE_FILE).is_file():
            opinion = project_profile(host, path).get("opinion")
            provider = opinion.get("provider") if isinstance(opinion, dict) else None
            enabled = provider == "opinion-manager" or (path / ".opinion").is_dir() or (path / "opinion.lock.json").is_file()
            return path if enabled else None
        if (path / ".opinion").is_dir() or (path / "opinion.lock.json").is_file():
            return path
    return None


def payload_directory(payload: dict, client: str, environment: dict) -> Path | None:
    """The project directory a hook call names: the keys every client is read for, then the ones the client's driver declares
    (``hooks.payload.project_dir``; a list of paths gives its first entry), so a declared key never changes what another
    client's payload resolves to."""
    roots = payload.get("workspace_roots")
    candidate = (roots[0] if isinstance(roots, list) and roots else None) or payload.get("cwd") \
        or environment.get("CURSOR_PROJECT_DIR") or environment.get("CLAUDE_PROJECT_DIR")
    for key in client_registry.hook_payload_keys(client, "project_dir") if not candidate else ():
        value = payload.get(key)
        candidate = (value[0] if isinstance(value, list) and value else value) or candidate
    return Path(candidate) if isinstance(candidate, str) and candidate else None


def payload_session(payload: dict, client: str, *keys: str) -> str:
    """The session id of a hook call: the first of ``keys`` (the ones each event has always read) that is set, then the keys the
    client's driver declares (``hooks.payload.session``)."""
    for key in (*keys, *client_registry.hook_payload_keys(client, "session")):
        if payload.get(key):
            return str(payload[key])
    return ""


def detect_client(requested: str, payload: dict, environment: dict) -> str:
    """The client a hook call comes from. Hook commands written now carry ``--client``; payload sniffing is kept only for
    installs that predate that (their command has no ``--client``) and reads each driver's ``hooks.legacy_sniff``."""
    if requested != "auto":
        return requested
    fallback = ""
    for client, sniff in client_registry.sniff_order():
        if sniff.get("fallback"):
            fallback = client
        elif any(key in payload for key in sniff.get("payload_keys", [])) or any(environment.get(name) for name in sniff.get("env", [])):
            return client
    return fallback


def find_manager(host: Any, env: Any) -> Path | None:
    installed = host.installed_plugins(env, {"opinion-manager"})
    found = host.locate_companion("opinion-manager", installed)
    return found / "runtime" / "opinion_manager.py" if found is not None else None


MANAGER_FAILURES: list[str] = []  # opinion-manager calls that failed during this hook run (summaries, no user text)


def _manager_failed(arguments: tuple[str, ...], reason: str) -> None:
    words = [word for word in arguments[:2] if re.fullmatch(r"[a-z][a-z-]*", word)]
    MANAGER_FAILURES.append(f"opinion-manager {' '.join(words)}: {reason}")


def run_manager(manager: Path, *arguments: str, lang: str | None = None) -> Any:
    command = [*arguments, "--lang", lang] if lang else list(arguments)
    try:
        completed = subprocess.run([sys.executable, str(manager), *command], capture_output=True, text=True,
                                   check=False, timeout=SUBPROCESS_TIMEOUT)
    except (OSError, subprocess.SubprocessError) as exc:
        _manager_failed(arguments, type(exc).__name__)
        return None
    if completed.returncode != 0:
        _manager_failed(arguments, f"exit {completed.returncode}")
        return None
    if "markdown" in arguments:
        return completed.stdout
    try:
        result = json.loads(completed.stdout)
    except ValueError:
        _manager_failed(arguments, "invalid JSON output")
        return None
    return result if isinstance(result, dict) and result.get("ok") else None


# ---------------------------------------------------------------- pending-item providers

def opinion_provider(manager: Path | None, root: Path, session: str, lang: str) -> dict | None:
    """待确认项提供者契约：返回 {source, items[{id, source, title, status, age_days, hint_command…}],
    counts, oldest_pending_days, last_action_at, session_unpresented}。其他来源（如 SOP 待办）按同一结构接入。"""
    if manager is None or not (root / ".opinion" / "inbox.json").is_file():
        return None
    arguments = ["inbox", "pending", "--project", str(root)] + (["--session", session] if session else [])
    return run_manager(manager, *arguments, lang=lang)


PROVIDERS = (opinion_provider,)


def collect(manager: Path | None, root: Path, session: str, lang: str) -> dict:
    summaries = [result for provider in PROVIDERS if (result := provider(manager, root, session, lang))]
    waiting = [item for summary in summaries for item in summary["items"] if item["status"] == "pending"]
    return {"summaries": summaries, "pending": len(waiting),
            "trial": sum(1 for summary in summaries for item in summary["items"] if item["status"] == "trial"),
            "oldest_days": max((item["age_days"] for item in waiting), default=0.0),
            "hint": next((item["hint_command"] for item in waiting), None),
            "session_unpresented": [identity for summary in summaries for identity in summary.get("session_unpresented", [])]}


QUIET_MODES = ("digest", "quiet")


def reminder_text(summary: dict, config: dict) -> str | None:
    count, oldest, lang = summary["pending"], summary["oldest_days"], config["lang"]
    if count and config["confirm"] in QUIET_MODES:
        return say("reminder_quiet", lang, count=count)  # digest / quiet promise a session-start summary: no threshold
    if not count or not (count >= config["pending_threshold"] or oldest >= config["stale_days"]):
        return None
    return say("reminder", lang, count=count,
               age=say("reminder_age", lang, days=int(oldest)) if oldest >= 1 else "",
               trial=say("reminder_trial", lang, trial=summary["trial"]) if summary["trial"] else "")


# ---------------------------------------------------------------- machine-local state

def state_file(env: Any) -> Path:
    return env.state_dir / "agenthelm" / "nudge.json"


def load_state(host: Any, env: Any) -> dict:
    try:
        data = host.read_json(state_file(env))
        if isinstance(data, dict) and isinstance(data.get("sessions"), dict):
            data.setdefault("reminders", {})
            data.setdefault("exposure_noted", {})
            return data
    except (OSError, ValueError):
        pass
    return {"sessions": {}, "reminders": {}, "exposure_noted": {}}


def save_state(host: Any, env: Any, state: dict) -> None:
    moment = time.time()
    sessions = {key: value for key, value in state["sessions"].items() if moment - value.get("at", 0) < SESSION_RETENTION_SECONDS}
    if len(sessions) > SESSION_LIMIT:
        sessions = dict(sorted(sessions.items(), key=lambda item: item[1].get("at", 0))[-SESSION_LIMIT:])
    state["sessions"] = sessions
    try:
        host.write_json_atomic(state_file(env), state)
    except OSError:
        pass


def session_record(state: dict, session: str) -> dict:
    record = state["sessions"].setdefault(session or "unknown", {"capture_hints": 0, "stop_prompts": 0})
    record["at"] = time.time()
    return record


# ---------------------------------------------------------------- output adapters

# One adapter per output format, named after the format. Each takes the client's native event name, the text for the model
# (context) and the one line for the user (system), and returns the JSON object to print or None. A driver picks the adapter of
# each event in ``hooks.output``; no adapter looks at which client it serves.

def _hook_specific_output(native: str, context: str | None, system: str | None) -> dict | None:
    output: dict[str, Any] = {}
    if system:
        output["systemMessage"] = system
    if context:
        output["hookSpecificOutput"] = {"hookEventName": native, "additionalContext": context}
    return output


def _additional_context(native: str, context: str | None, system: str | None) -> dict | None:
    return {"additional_context": context} if context else None


def _followup_message(native: str, context: str | None, system: str | None) -> dict | None:
    return {"followup_message": context} if context else None


def _decision_block(native: str, context: str | None, system: str | None) -> dict | None:
    return {"decision": "block", "reason": context} if context else None


def _decision_continue(native: str, context: str | None, system: str | None) -> dict | None:
    """``{"decision": "continue", "reason": text}``: the documented Antigravity ``Stop`` output (the reason is injected as a system
    message and the agent carries on; any other decision lets it stop). Whether it is accepted at run time is not verified."""
    return {"decision": "continue", "reason": context} if context else None


def _inject_steps(native: str, context: str | None, system: str | None) -> dict | None:
    """``{"injectSteps": [{"systemMessage": {"systemMessage": text}}]}`` (the documented Antigravity ``SessionStart`` output; the
    nesting differs from the plain ``systemMessage`` string the ``PreInvocation`` description uses, and which is accepted at run
    time is not verified). Only the model-facing text is sent: the format has no user-visible line. ``Stop`` does not take it
    (see ``_decision_continue``)."""
    return {"injectSteps": [{"systemMessage": {"systemMessage": context}}]} if context else None


ADAPTERS = {"hookSpecificOutput": _hook_specific_output, "additional_context": _additional_context,
            "followup_message": _followup_message, "decision_block": _decision_block, "injectSteps": _inject_steps,
            "decision_continue": _decision_continue}


def render(client: str, event: str, *, context: str | None = None, system: str | None = None,
           follow_up: bool = False) -> dict | None:
    """The client's hook output for ``event``. context is text for the model, system is one line for the user."""
    if not context and not system:
        return None
    adapter = client_registry.hook_output(client, event)
    native = client_registry.hook_event_name(client, event)
    if adapter is None or native is None:
        return None  # the client has no such hook (declared under unsupported)
    return ADAPTERS[adapter](native, context, system)


# ---------------------------------------------------------------- events

def session_start(host: Any, env: Any, payload: dict, client: str, root: Path, config: dict) -> dict | None:
    manager = find_manager(host, env)
    if manager is None:
        return None
    session = payload_session(payload, client, "session_id", "conversation_id")
    source = str(payload.get("source") or "startup")
    if (root / ".opinion" / "inbox.json").is_file():
        run_manager(manager, "inbox", "expire", "--project", str(root), "--days", str(config["trial_expire_days"]), lang=config["lang"])
    brief = run_manager(manager, "inbox", "brief", "--project", str(root), *(["--session", session] if session else []),
                        "--mode", config["confirm"], "--cooldown-hours", str(config["prompt_cooldown_hours"]),
                        "--max-per-session", str(config["max_prompts_per_session"]), lang=config["lang"])
    context = brief["text"] if brief else None
    if source == "compact":
        return render(client, "session-start", context=context)
    summary = collect(manager, root, session, config["lang"])
    text = reminder_text(summary, config)
    state = load_state(host, env)
    shown: list[str] = []
    if text:
        previous = state["reminders"].get(str(root), {})
        if time.time() - previous.get("at", 0) >= config["reminder_repeat_hours"] * 3600:
            state["reminders"][str(root)] = {"at": time.time()}
            shown.append(text)
            context = (context or "") + say("reminder_hint_quiet" if config["confirm"] in QUIET_MODES else "reminder_hint", config["lang"], text=text)
    notice = exposure_notice(manager, root, state, config["lang"])
    if notice:
        shown.append(notice)
        if not client_registry.hook_flag(client, "shows_system_message"):
            context = (context or "") + say("relay", config["lang"], notice=notice)
    if shown:
        save_state(host, env, state)
    return render(client, "session-start", context=context, system="\n".join(shown) or None)


def exposure_notice(manager: Path, root: Path, state: dict, lang: str) -> str | None:
    """收件箱含用户原话：每个项目只在第一次提醒一次是否会随仓库或同步盘被他人看到。只告知，不替用户决定，不改任何文件。"""
    if not (root / ".opinion" / "inbox.json").is_file() or str(root) in state["exposure_noted"]:
        return None
    result = run_manager(manager, "inbox", "exposure", "--project", str(root), lang=lang)
    if not result or not result.get("needs_notice"):
        return None
    state["exposure_noted"][str(root)] = {"at": time.time(), "git": result["git"]}
    return "[Opinion] " + result["message"]


def prompt_submit(host: Any, env: Any, payload: dict, client: str, root: Path, config: dict) -> dict | None:
    prompt = payload.get("prompt")
    if not client_registry.hook_event_name(client, "prompt-submit") or not isinstance(prompt, str) or not prompt.strip() or len(prompt) > MAX_PROMPT_CHARS:
        return None
    lowered = prompt.lower()
    hits = [word for word in config["keywords"] if word in lowered]
    if not hits:
        return None
    session = payload_session(payload, client, "session_id")
    state = load_state(host, env)
    record = session_record(state, session)
    if record["capture_hints"] >= config["capture_hints_per_session"]:
        return None
    record["capture_hints"] += 1
    save_state(host, env, state)
    manager = find_manager(host, env)
    lang = config["lang"]
    command = say("add_command", lang, manager=manager, root=root, lang=lang,
                  session=session_flag(session)) if manager else say("add_command_fallback", lang)
    context = say("prompt_hint", lang, hits=say("sep", lang).join(hits[:3]), command=command)
    return render(client, "prompt-submit", context=context)


def stop(host: Any, env: Any, payload: dict, client: str, root: Path, config: dict) -> dict | None:
    mode = config["stop_prompt"].get(client, "off")
    if mode == "off" or config["confirm"] != "ask" or payload.get("stop_hook_active") or payload.get("loop_count"):
        return None
    if client_registry.hook_flag(client, "stop_status_gated") and payload.get("status") not in (None, "completed"):
        return None
    session = payload_session(payload, client, "session_id", "conversation_id")
    inbox = root / ".opinion" / "inbox.json"
    if not session or not inbox.is_file():
        return None
    with inbox.open(encoding="utf-8", errors="replace") as source:
        initial = os.fstat(source.fileno())
        content = source.read()
    if session not in content:
        return None
    state = load_state(host, env)
    record = session_record(state, session)
    if record["stop_prompts"] >= config["max_prompts_per_session"]:
        return None
    message = str(payload.get("last_assistant_message") or "").lower()
    if mode == "on-completion" and not client_registry.hook_flag(client, "stop_status_gated") and not any(word in message for word in config["completion_keywords"]):
        return None
    manager = find_manager(host, env)
    if manager is None:
        return None
    summary = collect(manager, root, session, config["lang"])
    identifiers = summary["session_unpresented"]
    if not identifiers:
        return None
    gate = ["inbox", "gate", "--project", str(root), "--session", session, "--cooldown-hours", str(config["prompt_cooldown_hours"]),
            "--max-per-session", str(config["max_prompts_per_session"])]
    peek = run_manager(manager, *gate, "--peek", lang=config["lang"])
    if not peek or peek.get("allowed") is not True:
        return None  # 冷却中；gate 状态损坏时 run_manager 返回 None，同样保持静默
    listing = run_manager(manager, "inbox", "list", "--project", str(root), "--session", session, "--unpresented",
                          "--status", "pending", "--output", "markdown", lang=config["lang"])
    if not listing or not os.path.samestat(initial, inbox.stat()):
        return None  # pending and the listing must refer to the same atomic replacement
    recorded = run_manager(manager, *gate, lang=config["lang"])  # 真要发请求才记账
    if not recorded or recorded.get("allowed") is not True:
        return None
    shown = run_manager(manager, "inbox", "present", *identifiers, "--project", str(root), lang=config["lang"])
    if not shown or shown.get("marked") != identifiers:
        return None
    # A revision between list and present must not authorize different text via --shown.
    listed = json.loads(content)["candidates"]
    for candidate in shown["candidates"]:
        original = listed[candidate["id"]]
        if any((candidate.get(key) or "") != (original.get(key) or "") for key in
               ("status", "title", "text", "scopes", "trigger", "purpose", "exclude", "relation", "quotes", "route", "tags")):
            return None
    record["stop_prompts"] += 1
    save_state(host, env, state)
    context = say("stop_request", config["lang"], count=len(identifiers), manager=manager, root=root, lang=config["lang"], listing=listing)
    return render(client, "stop", context=context)


HANDLERS = {"session-start": session_start, "prompt-submit": prompt_submit, "stop": stop}


def read_payload() -> dict:
    if sys.stdin is None or sys.stdin.isatty():
        return {}
    try:
        data = json.loads(sys.stdin.read() or "{}")
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def run_hook(args: argparse.Namespace, host: Any, payload: dict | None = None) -> dict | None:
    """hook 入口：任何异常都吞掉，保证不影响客户端会话；最近一次错误的摘要（不含用户原话）记到用户状态目录，供 nudge status / doctor 查看。"""
    del MANAGER_FAILURES[:]
    env = None
    try:
        env = host.current_env(args.home)
        if env.get(ENV_DISABLE) not in (None, "0", "false"):
            return None
        payload = read_payload() if payload is None else payload
        client = detect_client(args.client, payload, dict(os.environ))
        root = find_project(host, payload_directory(payload, client, dict(os.environ)))
        if root is None:
            return None
        config, _ = load_config(host, env, root)
        if not config["enabled"]:
            return None
        output = HANDLERS[args.event](host, env, payload, client, root, config)
        if MANAGER_FAILURES:
            _record(host, env, args.event, MANAGER_FAILURES[0])
        return output
    except Exception as exc:  # noqa: BLE001 - a nudge must never break a session
        _record(host, env, args.event, exc, home=args.home)
        if os.environ.get(ENV_DEBUG):
            import traceback
            traceback.print_exc(file=sys.stderr)
        return None


def _record(host: Any, env: Any, event: str, error: Any, home: Path | None = None) -> None:
    try:
        if env is None:
            env = host.current_env(home)
        host.record_hook_error(env, f"nudge {event}", error)
    except Exception:  # noqa: BLE001 - recording is best effort and silent
        pass


# ---------------------------------------------------------------- status and hook installation

def status(args: argparse.Namespace, host: Any) -> dict:
    env = host.current_env(args.home)
    root = find_project(host, args.project or Path.cwd())
    config, warnings = load_config(host, env, root)
    cleared = host.clear_hook_errors(env) if getattr(args, "clear_errors", False) else False
    result: dict[str, Any] = {"ok": True, "project": str(root) if root else None, "config": config, "warnings": warnings,
                              "disabled_by_environment": env.get(ENV_DISABLE) not in (None, "0", "false"),
                              "last_hook_error": host.last_hook_error(env), "hook_errors_cleared": cleared}
    if root is None:
        result["note"] = say("note_no_project", config["lang"])
        return result
    manager = find_manager(host, env)
    result["opinion_manager"] = str(manager) if manager else None

    # pending, exposure and gate run in different processes. A replacement during
    # the query invalidates the combined result, even when each read succeeded.
    def snapshot():
        versions = []
        for name in ("inbox.json", "ask-state.json"):
            try:
                entry = (root / ".opinion" / name).lstat()
            except FileNotFoundError:
                versions.append(None)
            else:
                versions.append((entry.st_dev, entry.st_ino, entry.st_mtime_ns, entry.st_ctime_ns))
        return versions

    try:
        before = snapshot()
        summary = collect(manager, root, "", config["lang"])
        if before[0] is not None:
            if not manager or not summary["summaries"]:
                warnings.append(say("status_inbox_unknown", config["lang"]))
                return result
            exposure = run_manager(manager, "inbox", "exposure", "--project", str(root), lang=config["lang"])
            gate = run_manager(manager, "inbox", "gate", "--peek", "--project", str(root), "--cooldown-hours", str(config["prompt_cooldown_hours"]),
                               "--max-per-session", str(config["max_prompts_per_session"]), lang=config["lang"])
        if before != snapshot():
            warnings.append(say("status_inbox_unknown", config["lang"]))
            return result
    except OSError:
        warnings.append(say("status_inbox_unknown", config["lang"]))
        return result
    result["summary"] = {key: summary[key] for key in ("pending", "trial", "oldest_days")}
    if before[0] is not None:
        result["exposure"] = exposure
        if gate:
            result["ask_gate"] = {key: gate.get(key) for key in ("allowed", "reason", "last_allowed_at", "next_allowed_at")}
            result["ask_gate"]["suppressed"] = (gate.get("suppressed") or {}).get("count", 0)
        else:
            warnings.append(say("status_gate_unknown", config["lang"]))
    result["reminder"] = reminder_text(summary, config)
    return result


FLAT_FORMAT = "flat-event-commands"  # a hook file that maps native event names to lists of {command, timeout}
FLAT_CLIENTS = client_registry.ids_with_hook_config(FLAT_FORMAT)


def flat_commands(client: str, runtime: Path) -> dict[str, dict]:
    # POSIX 用 shlex.quote（路径含 $、反引号、双引号时双引号不够）；Windows 的 cmd 不认单引号，保留双引号
    quoted = shlex.quote(str(runtime)) if os.name == "posix" else f'"{runtime}"'
    base = f"python3 {quoted} nudge hook --client {client} --event"
    return {client_registry.hook_event_name(client, event): {"command": f"{base} {event}", "timeout": 10}
            for event in EVENTS if client_registry.hook_event_name(client, event)}


# ---------------------------------------------------------------- a stable runtime path for the hook command

# Directory names that package runners use for a throw-away copy of a package; the cache can be emptied at any time.
#   npm / npx: <npm cache>/_npx/<hash>/node_modules/...   (cache: ~/.npm on macOS and Linux, %LocalAppData%\npm-cache on Windows;
#              the ``_npx`` folder name is the same everywhere, and npm_config_cache only moves its parent)
#   pnpm dlx:  <pnpm cache>/dlx/<hash>/...                (a path that also has a pnpm component)
#   yarn dlx:  <tmp>/xfs-<hash>/dlx-<pid>/...
#   bunx:      <tmp>/bunx-<uid>-<package>@<version>/...
# Only npm's layout is confirmed on a real machine (macOS, issue #81); the others come from the tools' documented behaviour
# and are not run here.
EPHEMERAL_PARTS = ("_npx",)
BUNX_PART = re.compile(r"^bunx-\d+-")


def is_ephemeral_runtime(path: Any) -> bool:
    """True when ``path`` lies in a package runner's disposable cache. A pure function of the path text: POSIX and Windows
    separators and letter case are both accepted, so the same answer comes out on every platform."""
    parts = [part.lower() for part in re.split(r"[\\/]+", str(path)) if part]
    if any(part in EPHEMERAL_PARTS for part in parts):
        return True
    if any(BUNX_PART.match(part) for part in parts):
        return True
    if any(part.startswith("dlx-") for part in parts) and any(part.startswith("xfs-") for part in parts):
        return True
    return "dlx" in parts and any("pnpm" in part for part in parts)


def running_runtime() -> Path:
    """The agenthelm.py next to this module (the one that is running)."""
    return Path(__file__).resolve().with_name("agenthelm.py")


def stable_runtime(env: Any, running: Path) -> tuple[Path | None, dict]:
    """The agenthelm.py a hook command should call: this file when it is not in a disposable cache, otherwise an installed
    copy (Cursor's plugin directory, then the ``runtime install`` data directory); None when there is none."""
    if not is_ephemeral_runtime(running):
        return running, {"source": "running-file", "ephemeral": None, "searched": []}
    candidates = [("cursor-plugin", env.home / ".cursor" / "plugins" / "local" / "agent-pack" / "runtime" / "agenthelm.py")]
    try:
        import agenthelm_runtime  # noqa: PLC0415 - shipped next to this file
        candidates.append(("runtime-current", agenthelm_runtime.current_link(env) / "plugins" / "agent-pack" / "runtime" / "agenthelm.py"))
    except Exception:  # noqa: BLE001 - the data directory is optional
        pass
    for source, path in candidates:
        if path.is_file() and not is_ephemeral_runtime(path):
            return path, {"source": source, "ephemeral": str(running), "searched": [str(item) for _, item in candidates]}
    return None, {"source": None, "ephemeral": str(running), "searched": [str(item) for _, item in candidates]}


def merged_flat_hooks(client: str, existing: dict, runtime: Path, remove: bool) -> dict:
    data = json.loads(json.dumps(existing)) if existing else {}
    data.setdefault("version", 1)
    hooks = data.setdefault("hooks", {})
    wanted = flat_commands(client, runtime)
    for event in list(hooks):
        kept = [entry for entry in hooks[event] if not (isinstance(entry, dict) and OURS.search(str(entry.get("command", ""))))]
        if kept:
            hooks[event] = kept
        else:
            del hooks[event]
    if not remove:
        for event, entry in wanted.items():
            hooks.setdefault(event, []).append(entry)
    return data


def install_hooks(args: argparse.Namespace, host: Any) -> dict:
    env = host.current_env(args.home)
    lang = load_config(host, env, None)[0]["lang"]
    location = client_registry.hooks(args.client)["config"]
    if args.scope == "project":
        project = (args.project or Path.cwd()).expanduser().resolve()
        target = project / location["project"].removeprefix("<project>/")
    else:
        target = env.home / location["user"].removeprefix("~/")
    try:
        existing = host.read_json(target) if target.is_file() else {}
    except ValueError as exc:
        raise host.CheckError(say("err_hooks_json", lang, target=target, error=exc)) from exc
    if not isinstance(existing, dict):
        raise host.CheckError(say("err_hooks_root", lang, target=target))
    running = running_runtime()
    runtime, where = (running, {"source": "running-file", "ephemeral": None, "searched": []}) if args.remove else stable_runtime(env, running)
    if runtime is None:  # nothing stable to point the hooks at: writing would leave hooks that break when the cache is cleaned
        searched = ", ".join(where["searched"])
        message = say("err_unstable_runtime", lang, runtime=where["ephemeral"], searched=searched)
        if args.apply:
            raise host.CheckError(message)
        return {"ok": True, "applied": False, "target": str(target), "changed": False, "remove": False, "blocked": message,
                "runtime": where, "hooks": existing.get("hooks", {}), "note": say("note_cursor", lang), "lang": lang}
    merged = merged_flat_hooks(args.client, existing, runtime, args.remove)
    changed = merged != existing
    result = {"ok": True, "applied": False, "target": str(target), "changed": changed, "remove": args.remove,
              "runtime": {**where, "path": str(runtime)}, "hooks": merged.get("hooks", {})}
    if args.apply and changed:
        if target.is_file():
            backup = target.with_name(target.name + ".agenthelm-bak")
            if not backup.exists():  # the first original only: it is never refreshed
                try:
                    backup.write_text(target.read_text(encoding="utf-8"), encoding="utf-8")
                except (OSError, ValueError) as exc:
                    raise host.CheckError(say("err_backup", lang, target=target, backup=backup, error=exc)) from exc
                result["backup"] = str(backup)
        host.write_json_atomic(target, merged)
        result["applied"] = True
    result["note"] = say("note_cursor", lang)
    result["lang"] = lang
    return result


def parser() -> argparse.ArgumentParser:
    result = argparse.ArgumentParser(prog="agenthelm nudge", description="agenthelm nudge: collect opinion candidates from client hooks and remind about unconfirmed items")
    sub = result.add_subparsers(dest="action", required=True)
    hook = sub.add_parser("hook", help="called by a client hook: the hook JSON arrives on stdin, always exits 0")
    hook.add_argument("--event", choices=EVENTS, required=True)
    hook.add_argument("--client", choices=("auto", *HOOK_CLIENTS), default="auto")
    hook.add_argument("--home", type=Path, help=argparse.SUPPRESS)
    state = sub.add_parser("status", help="show the effective config, the current pending summary and whether a new session would remind")
    state.add_argument("--project", type=Path)
    state.add_argument("--clear-errors", action="store_true", help="clear the recorded last hook error")
    state.add_argument("--output", choices=("text", "json"), default="text")
    state.add_argument("--home", type=Path, help=argparse.SUPPRESS)
    install = sub.add_parser("install-hooks", help="write the nudge hooks into Cursor's hooks.json (preview by default)")
    install.add_argument("--client", choices=FLAT_CLIENTS, default=FLAT_CLIENTS[0])
    install.add_argument("--scope", choices=("user", "project"), default="user")
    install.add_argument("--project", type=Path)
    install.add_argument("--remove", action="store_true", help="remove the entries agenthelm wrote")
    install.add_argument("--apply", action="store_true")
    install.add_argument("--output", choices=("text", "json"), default="text")
    install.add_argument("--home", type=Path, help=argparse.SUPPRESS)
    return result


def main(argv: list[str], host: Any) -> int:
    args = parser().parse_args(argv)
    if args.action == "hook":
        output = run_hook(args, host)
        if output is not None:
            print(json.dumps(output, ensure_ascii=False))
        return 0
    try:
        result = status(args, host) if args.action == "status" else install_hooks(args, host)
    except host.CheckError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    if args.output == "json":
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    if args.action == "status":
        config = result["config"]
        lang = config["lang"]
        if result["disabled_by_environment"]:
            state = say("status_env_off", lang)
        else:
            state = say("status_on", lang) if config["enabled"] else say("status_off", lang)
        lines = [say("status_project", lang, project=result["project"] or say("status_no_project", lang)),
                 say("status_switch", lang, state=state),
                 say("status_thresholds", lang, pending=config["pending_threshold"], stale=config["stale_days"],
                     prompts=config["max_prompts_per_session"], expire=config["trial_expire_days"],
                     stop=config["stop_prompt"], language=f"{config['language']} ({lang})"),
                 say("status_confirm", lang, mode=config["confirm"], hours=config["prompt_cooldown_hours"])]
        if result.get("summary"):
            summary = result["summary"]
            lines.append(say("status_current", lang, pending=summary["pending"], trial=summary["trial"], days=int(summary["oldest_days"])))
            lines.append(result["reminder"] or say("status_quiet_modes" if config["confirm"] in QUIET_MODES else "status_quiet", lang))
        if result.get("ask_gate"):
            gate = result["ask_gate"]
            lines.append(say("status_gate", lang, state=say("status_gate_ok", lang) if gate["allowed"] else say("status_gate_wait", lang, next=gate["next_allowed_at"] or "-"),
                             last=gate["last_allowed_at"] or "-", suppressed=gate["suppressed"]))
        if result.get("exposure"):
            lines.append(say("status_exposure", lang, message=result["exposure"]["message"]))
        lines += [say("status_warning", lang, item=item) for item in result["warnings"]]
        if result["hook_errors_cleared"]:
            lines.append(say("status_errors_cleared", lang))
        failure = result["last_hook_error"]
        if failure:
            lines.append(say("status_hook_error", lang, line=host.hook_error_line(failure), count=failure["count"]))
        if result.get("note"):
            lines.append(result["note"])
        print("\n".join(lines))
    else:
        lang = result["lang"]
        if result.get("blocked"):
            print(say("install_line", lang, verb=say("install_blocked", lang), target=result["target"]))
            print(result["blocked"])
            return 0
        verb = say("install_written" if result["applied"] else ("install_unchanged" if not result["changed"] else "install_preview"), lang)
        print(say("install_line", lang, verb=verb, target=result["target"]))
        if result["runtime"].get("ephemeral"):
            print(say("note_runtime_replaced", lang, ephemeral=result["runtime"]["ephemeral"], stable=result["runtime"]["path"]))
        print(json.dumps(result["hooks"], ensure_ascii=False, indent=2))
        print(result["note"])
    return 0
