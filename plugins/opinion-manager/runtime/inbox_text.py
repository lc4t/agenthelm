"""收件箱面向用户和模型的文案（中文、英文）与语言选择。

语言按这个顺序决定：命令行 ``--lang`` → 环境变量 ``AGENTHELM_LANG`` → 系统 locale（``LC_ALL``、``LC_MESSAGES``、
``LANG``）→ 英文。``auto``、空值和 C/POSIX 视为未指定；中文 locale 用中文，其他语言的 locale 暂用英文。
候选内容本身（标题、规则、用户原话）是用户的话，从不翻译；文件里的字段名与历史记录使用与语言无关的编码。
"""

from __future__ import annotations

import re
import shlex
from typing import Any


LANGUAGES = ("zh", "en")


from i18n_opinion import DEFAULT_LANGUAGE, normalize, resolve_language  # noqa: E402,F401


MESSAGES: dict[str, dict[str, str]] = {
    "protocol": {
        "zh": """[Opinion 协议 · agenthelm]
1. 实施前读取项目 OPINION.md（如有）并按其要求工作；下列「试行」候选同样要遵循，交付时说明是否适用。
2. 用户在对话里表达长期偏好、纠正或规则（如“以后都…”“不要再…”“必须…”“记住…”）时，先静默暂存为候选，不打断当前工作：
   python3 {runtime} inbox add --project {project} --title "<标题>" --text "<完整规则>" --scope "<适用范围>" --trigger "<何时适用>" --purpose "<为什么>" --quote "<用户原话>"{session} --lang {lang}
   暂存时就填好 trigger 与 purpose（缺失仅警告，展示与裁决时按「不完整」处理；可选 --exclude 写不适用情形）；不得写「所有」之类占位词，确需全局须用户明确要求并带 --quote。一次性的任务要求、项目事实和命令不是候选。暂存不需要确认，也不会改变任何规则。
3. {confirm}
4. 未经用户确认，不得把候选写入 OPINION.md，也不得把一次出现当作确认。
5. inbox add 的结果带 notice（首次暂存时出现）时，用一句话如实转告用户。收件箱保存用户原话，可能含敏感信息；
   是否公开仓库、是否排除 .opinion/ 由用户决定，不要自行修改 .gitignore、删除或改写内容。
6. 向用户转告和确认时，使用用户正在使用的语言。""",
        "en": """[Opinion protocol · agenthelm]
1. Before working, read the project's OPINION.md (if any) and follow it. The "trial" candidates listed below apply too; say in your delivery whether they applied.
2. When the user states a lasting preference, a correction of your behavior or a rule during the conversation (e.g. "from now on...", "never again...", "must...", "remember..."), stash it as a candidate silently, without interrupting the current work:
   python3 {runtime} inbox add --project {project} --title "<title>" --text "<the full rule>" --scope "<where it applies>" --trigger "<when it applies>" --purpose "<why>" --quote "<the user's own words>"{session} --lang {lang}
   Fill trigger and purpose at stash time (missing ones only warn, and the candidate is shown as incomplete when deciding; optional --exclude states when it does not apply); no placeholders like "all"; global only when the user explicitly asked, with --quote. One-off task requirements, project facts and commands are not candidates. Stashing needs no confirmation and changes no rule.
3. {confirm}
4. Never write a candidate into OPINION.md without the user's confirmation, and never treat a single occurrence as confirmation.
5. When the result of inbox add carries a notice (shown on the first stash), pass it on to the user in one sentence, as written. The inbox stores the user's own words, which may contain sensitive information; whether to make the repository public or to exclude .opinion/ is the user's decision. Do not edit .gitignore, delete or rewrite anything yourself.
6. Relay and confirm in the language the user is using.""",
    },
    "protocol_ask": {
        "zh": "确认（ask）：下文 inbox 命令的 python3 前缀与 --project 同第 2 条，只换子命令与参数。本会话暂存了候选、任务完成或即将完成、要向用户确认前，只运行 inbox ask{session}{gate_options}：返回 status 为 silent 就不问，继续工作；返回候选清单时，用编号列表请用户裁决：正式采纳 / 项目内试行 / 暂缓 / 丢弃（展示快照已由该命令记录，不必再运行 present）。用户之后更新需求本身不触发确认。\n   {handle}",
        "en": "Confirmation (ask): the inbox commands below use the same python3 prefix and --project as the one in item 2, with only the subcommand and arguments changed. When you stashed candidates in this session, the task is done or nearly done and you are about to confirm with the user, run only inbox ask{session}{gate_options}: if the status is silent, do not ask and keep working; when it returns the candidate list, ask as a numbered list: adopt as formal / trial in this project / hold / discard (the command already records the shown snapshot, so there is no need to run present). The user later updating a requirement is not itself a reason to confirm.\n   {handle}",
    },
    "protocol_digest": {
        "zh": "确认（digest）：下文 inbox 命令的 python3 前缀与 --project 同第 2 条，只换子命令与参数。对话里不单独询问。本会话暂存了候选时，在任务回复末尾顺带一句前，先运行 inbox ask{session}{gate_options} --digest：返回 silent 就不说；否则原样附上返回的 line。用户想处理时，运行 inbox ask --user-initiated{session} 取回全文，用编号列表展示。其余由会话开始的汇总提示。\n   {handle}",
        "en": "Confirmation (digest): the inbox commands below use the same python3 prefix and --project as the one in item 2, with only the subcommand and arguments changed. Do not interrupt the conversation with a separate ask. When you stashed candidates in this session, before adding one closing sentence to a task reply, run inbox ask{session}{gate_options} --digest: if the status is silent, say nothing; otherwise append the returned line as it is. When the user wants to handle them, run inbox ask --user-initiated{session} to fetch the full text and show it as a numbered list. The rest is covered by the summary at session start.\n   {handle}",
    },
    "protocol_quiet": {
        "zh": "确认（quiet）：下文 inbox 命令的 python3 前缀与 --project 同第 2 条，只换子命令与参数。不要在对话里主动提起候选，只由会话开始的汇总提示。用户主动询问或要求处理时，运行 inbox ask --user-initiated{session} 取回全文，用编号列表展示。\n   {handle}",
        "en": "Confirmation (quiet): the inbox commands below use the same python3 prefix and --project as the one in item 2, with only the subcommand and arguments changed. Do not bring candidates up in the conversation; the summary at session start covers them. When the user asks about them or wants to handle them, run inbox ask --user-initiated{session} to fetch the full text and show it as a numbered list.\n   {handle}",
    },
    "protocol_handle": {
        "zh": "用户明确表态后，试行 / 暂缓 / 丢弃用 inbox decide <编号…> --to trial|held|rejected --confirmed\n   仅对已展示全文且用户明确采纳的同一候选，跳过 decide，运行 inbox adopt <编号…> --apply --shown --lang {lang}。工具核对快照、冲突、阻塞与纯追加。成功读回后告知 diff、上一版 previous_profile 与回退方式 rollback。needs-confirmation 表示未写入，说明 reasons，处理阻塞后展示完整 preview，用户再次确认才用 inbox adopt <编号…> --apply --confirm <preview.confirmation_sha256>。只有 adopt --apply 成功才写入 OPINION.md。",
        "en": "After an explicit decision on trial, hold or discard, run inbox decide <ids...> --to trial|held|rejected --confirmed\n   Only for the same candidates shown in full and explicitly accepted by the user, skip decide and run inbox adopt <ids...> --apply --shown --lang {lang}. The tool checks snapshots, conflicts, blocks and pure append. After successful read-back, report diff, previous_profile and rollback. For needs-confirmation nothing was written. Explain reasons, resolve blocks and show the full preview. Only after renewed approval run inbox adopt <ids...> --apply --confirm <preview.confirmation_sha256>. Only a successful adopt --apply writes OPINION.md.",
    },
    "exposure_ask_state": {
        "zh": "询问节流状态 .opinion/ask-state.json（只含时间戳与会话 ID，不含候选内容）同样在 .opinion/ 下：",
        "en": "The ask-throttle state .opinion/ask-state.json (timestamps and session ids only, no candidate content) is also under .opinion/:"},
    "exposure_notice": {
        "zh": "收件箱会把你的原话保存在 .opinion/inbox.json，其中可能含敏感信息。启用本功能的项目建议保持私有；"
              "若要公开仓库或让他人看到，是否排除 .opinion/ 及其中内容由你决定。本工具不会替你决定，也不会修改 .gitignore。",
        "en": "The inbox stores your own words in .opinion/inbox.json, which may contain sensitive information. "
              "Projects that use this feature should stay private; if you want to make the repository public or visible to others, "
              "whether to exclude .opinion/ and its contents is your decision. This tool will not decide for you and never edits .gitignore.",
    },
    "gap": {"zh": "", "en": " "},
    "state_ignored": {"zh": "当前已被 Git 忽略。", "en": "It is currently ignored by Git."},
    "state_tracked": {"zh": "当前已被 Git 跟踪，提交和推送会包含它。", "en": "It is currently tracked by Git, so commits and pushes include it."},
    "state_not-ignored": {"zh": "当前未被 Git 忽略，提交时会被包含。", "en": "It is currently not ignored by Git, so commits will include it."},
    "state_no-git": {"zh": "当前目录不是 Git 仓库；放在同步盘或共享目录里同样会被他人看到。",
                     "en": "This directory is not a Git repository; in a synced or shared folder it is just as visible to others."},
    "state_unknown": {"zh": "无法判断 Git 状态。", "en": "The Git state could not be determined."},
    "sep": {"zh": "、", "en": ", "},
    "label_title": {"zh": "标题", "en": "Title"},
    "label_text": {"zh": "规则正文", "en": "Rule text"},
    "label_quote": {"zh": "用户原话", "en": "User's words"},
    "label_scope": {"zh": "适用范围", "en": "Scope"},
    "label_trigger": {"zh": "触发条件", "en": "Trigger"},
    "label_purpose": {"zh": "目的", "en": "Purpose"},
    "label_exclude": {"zh": "不适用情形", "en": "Exclusion"},
    "label_relation": {"zh": "关系备注", "en": "Relation note"},
    "err_placeholder": {"zh": "{label}不能是占位词（{value}）：请写具体的条件；确需全局时用标准全局值并附 --quote",
                        "en": "{label} must not be a placeholder ({value}): write a concrete condition; if it really is global, use the standard global value and add --quote"},
    "err_global_quote": {"zh": "全局声明（触发条件为「全部场景，用户要求全局」）必须同时带非空 --quote（用户原话）",
                         "en": "A global declaration (trigger \"All scenarios; the user asked for this to apply globally\") needs a non-empty --quote with the user's own words"},
    "err_missing_fields": {"zh": "缺少必填项：{fields}", "en": "Missing required fields: {fields}"},
    "warn_missing_fields": {"zh": "已暂存，但缺少：{fields}。候选会按「不完整」展示；请补全（inbox add 时带 --trigger / --purpose）后再请用户裁决。",
                            "en": "Stashed, but missing: {fields}. The candidate will be shown as incomplete; fill them in (--trigger / --purpose on inbox add) before asking the user to decide."},
    "global_mark": {"zh": " [全局（请用户确认）]", "en": " [Global (ask the user to confirm)]"},
    "list_trigger": {"zh": "   - 条件：{value}{mark}", "en": "   - Trigger: {value}{mark}"},
    "list_purpose": {"zh": "   - 目的：{value}{mark}", "en": "   - Purpose: {value}{mark}"},
    "list_exclude": {"zh": "   - 不适用：{value}{mark}", "en": "   - Not for: {value}{mark}"},
    "list_relation": {"zh": "   - 关系备注：{value}{mark}", "en": "   - Relation note: {value}{mark}"},
    "list_incomplete": {"zh": "   - 不完整：缺少{fields}", "en": "   - Incomplete: missing {fields}"},
    "kind_same_text": {"zh": "正文相同", "en": "same text"},
    "kind_text_overlap": {"zh": "正文相近", "en": "similar text"},
    "kind_condition_overlap": {"zh": "条件相近", "en": "similar condition"},
    "relations_note": {"zh": "机械比对，仅供参考", "en": "Mechanical comparison, for reference only"},
    "list_relations": {"zh": "   - 可能相关（{kind}，机械比对，仅供参考）：{ref}：{evidence}",
                       "en": "   - Possibly related ({kind}; mechanical comparison, for reference only): {ref}: {evidence}"},
    "err_revise_one": {"zh": "revise 需要且只能有一个候选编号", "en": "revise needs exactly one candidate id"},
    "err_revise_nothing": {"zh": "revise 至少要改一项：--title / --text / --scope / --trigger / --purpose / --exclude / --relation / --quote",
                           "en": "revise must change something: --title / --text / --scope / --trigger / --purpose / --exclude / --relation / --quote"},
    "err_revise_confirm": {"zh": "候选状态为 {status}（或已展示给用户）：修订需要用户确认，先向用户展示修订后的全文，同意后加 --confirmed",
                           "en": "The candidate is {status} (or was already shown to the user): revising it needs the user's confirmation; show the user the revised text first and add --confirmed once they agree"},
    "err_revise_collision": {"zh": "修订后的标题与正文和候选 {id} 重复；请改为合并到该候选，或区分两者",
                             "en": "The revised title and text duplicate candidate {id}; merge into that candidate or tell them apart"},
    "warn_revise_formal": {"zh": "候选已是 formal：OPINION.md 不会随之改变；已写入的规则请按 Profile 更新流程预览并确认。",
                           "en": "The candidate is formal: OPINION.md does not change with it; to edit a written rule, preview and confirm a Profile update."},
    "check_next": {"zh": "逐条给出建议的条件与目的：候选用 revise_command 补全（尚未展示时无需确认，已展示需 --confirmed）；OPINION.md 里的行走现有的 adopt 完整预览流程，由用户一次批量确认后写入，本命令不写任何文件。「未结构化」的行只作报告，不要擅自改写。",
                   "en": "Propose a suggested trigger and purpose for each item: fix candidates with revise_command (no confirmation while not yet shown, --confirmed once shown); lines in OPINION.md go through the existing full adopt preview flow, confirmed by the user in one batch; this command writes no file. Lines marked unstructured are only reported; do not rewrite them on your own."},
    "check_clean": {"zh": "没有缺少条件或目的的候选，OPINION.md 里也没有需要补全的行。", "en": "No candidate lacks a trigger or purpose, and no line in OPINION.md needs completing."},
    "err_cooldown": {"zh": "--cooldown-hours 不能为负数", "en": "--cooldown-hours must not be negative"},
    "err_max_per_session": {"zh": "--max-per-session 必须是正整数", "en": "--max-per-session must be a positive integer"},
    "ask_silent_cooldown": {"zh": "距上次询问不足冷却时间：本次不要询问，继续工作。", "en": "Still within the cooldown since the last ask: do not ask this time, keep working."},
    "ask_silent_session_limit": {"zh": "本会话已询问到上限：本次不要询问，继续工作。", "en": "This session has reached its ask limit: do not ask this time, keep working."},
    "ask_silent_nothing": {"zh": "没有可询问的待确认候选：本次不要询问，继续工作。", "en": "There are no pending candidates to ask about: do not ask this time, keep working."},
    "ask_ok": {"zh": "可以询问：用编号列表向用户展示 candidates，请其裁决（采纳 / 试行 / 暂缓 / 丢弃）；展示快照已记录。", "en": "An ask is allowed: show candidates to the user as a numbered list and let them decide (adopt / trial / hold / discard); the shown snapshot is recorded."},
    "ask_peek_ok": {"zh": "可以询问（只读，未记账、未记录展示）。", "en": "An ask is allowed (read-only: nothing counted, nothing recorded as shown)."},
    "ask_digest_ok": {"zh": "可以说一句：原样附上 line；候选全文尚未展示。", "en": "You may say one sentence: append line as it is; the candidate text has not been shown yet."},
    "ask_digest_line": {"zh": "[Opinion] 有 {count} 条候选等你确认，尚未生效。想处理时说“看候选”。", "en": "[Opinion] {count} candidate(s) are waiting for your confirmation and are not in effect yet. Say \"show candidates\" when you want to handle them."},
    "ask_hint": {
        "zh": "已暂存，现在不要询问。遵循 inbox brief 的模式和频率。仅 ask 模式需要确认时运行 python3 {runtime} inbox ask --project {project}{session}，返回 silent 就不提。",
        "en": "Stashed. Do not ask now. Follow the mode and limits in inbox brief. Only in ask mode, when needed, run python3 {runtime} inbox ask --project {project}{session}. If the result is silent, say nothing.",
    },
    "err_ask_initiated": {"zh": "--user-initiated 不能与 --digest 或 --peek 同用", "en": "--user-initiated cannot be combined with --digest or --peek"},
    "gate_ok": {"zh": "可以询问。", "en": "An ask is allowed."},
    "gate_cooldown": {"zh": "距上次询问不足冷却时间：本次不要询问。", "en": "Still within the cooldown since the last ask: do not ask this time."},
    "gate_session_limit": {"zh": "本会话已询问到上限：本次不要询问。", "en": "This session has reached its ask limit: do not ask this time."},
    "brief_trigger": {"zh": "条件：{value}", "en": "when: {value}"},
    "brief_purpose": {"zh": "目的：{value}", "en": "purpose: {value}"},
    "brief_exclude": {"zh": "不适用：{value}", "en": "not for: {value}"},
    "brief_join": {"zh": "；", "en": "; "},
    "err_symlink": {"zh": "拒绝使用符号链接：{path}", "en": "Refusing to use a symbolic link: {path}"},
    "err_format": {"zh": "收件箱格式不正确：{path}", "en": "The inbox file is malformed: {path}"},
    "err_empty": {"zh": "{label}不能为空", "en": "{label} must not be empty"},
    "err_too_long": {"zh": "{label}超过 {limit} 个字符；请拆成多条候选或精简",
                     "en": "{label} is longer than {limit} characters; split it into several candidates or shorten it"},
    "err_scope": {"zh": "候选需要至少一个 --scope（适用范围）", "en": "A candidate needs at least one --scope"},
    "err_confirm": {"zh": "状态变化需要用户明确表态：先向用户展示候选全文，用户确认后加 --confirmed",
                    "en": "A status change needs the user's explicit decision: show the user the full candidate first, then add --confirmed once they agree"},
    "err_to": {"zh": "--to 必须是 {choices} 之一", "en": "--to must be one of: {choices}"},
    "err_missing": {"zh": "没有这个候选：{id}", "en": "No such candidate: {id}"},
    "err_days": {"zh": "--days 必须是正整数", "en": "--days must be a positive integer"},
    "err_status": {"zh": "未知状态：{status}", "en": "Unknown status: {status}"},
    "err_project": {"zh": "项目目录不存在：{path}", "en": "Project directory does not exist: {path}"},
    "err_ids": {"zh": "需要至少一个候选编号", "en": "At least one candidate id is required"},
    "err_need_to": {"zh": "decide 需要 --to", "en": "decide needs --to"},
    "err_need_days": {"zh": "expire 需要 --days", "en": "expire needs --days"},
    "formal_reminder": {
        "zh": "此操作只记批准。若候选尚未写入 OPINION.md，后续会话不会加载它。",
        "en": "This only records approval. If the candidate is not in OPINION.md yet, later sessions will not load it.",
    },
    "formal_next": {
        "zh": "仅当候选尚未写入 OPINION.md 且用户明确同意退回待确认时，依次退回和预览。写入前另请用户确认完整预览。\n{reopen}\n{command}",
        "en": "Only for candidates still absent from OPINION.md and with explicit approval to reopen, return them to pending and preview in order. Obtain separate approval of the full preview before writing.\n{reopen}\n{command}",
    },
    "adopt_blocked": {"zh": "先处理 blocked 中的问题，再重新预览并确认。", "en": "Resolve the block, then preview again and ask for confirmation."},
    "err_ask_busy": {"zh": "询问状态正在更新，暂时无法判断，请重试。", "en": "Ask state is changing. Cannot determine eligibility. Retry later."},
    "adopt_next": {
        "zh": "展示完整 content 与差异，用户确认后运行\n{command}",
        "en": "Show the full content and changes. Run only after confirmation\n{command}",
    },
    "adopt_done": {"zh": "已写入 OPINION.md 并读回核对；{count} 条候选已生效。", "en": "Written to OPINION.md and read back; {count} candidate(s) now in effect."},
    "adopt_shown_done": {"zh": "已一步写入 OPINION.md 并读回核对；{count} 条候选已生效。上一个 Profile 版本是 {previous}；回退方式见 rollback（先用 compose 预览，用户确认后写入，再把候选退回 pending）。",
                         "en": "Written to OPINION.md in one step and read back; {count} candidate(s) now in effect. The previous Profile version is {previous}; see rollback for how to go back (preview with compose, write after the user confirms, then move the candidates back to pending)."},
    "adopt_shown_needs": {"zh": "没有写入：{reasons}。先处理阻塞并展示最新完整预览，用户确认后再用 --apply --confirm 写入。",
                          "en": "Nothing was written: {reasons}. Resolve any block, show the current full preview and use --apply --confirm only after approval."},
    "adopt_shown_blocked": {"zh": "预览被阻塞（如已有人工内容需先审阅）", "en": "the preview is blocked (for example, existing manual content must be reviewed first)"},
    "adopt_shown_conflicts": {"zh": "与现有规则有冲突", "en": "it conflicts with existing rules"},
    "adopt_shown_shown_mismatch": {"zh": "候选未展示、试行已过期或展示后有修订", "en": "a candidate was never shown, its trial expired or its text changed after display"},
    "adopt_shown_not_pure_append": {"zh": "结果不是对现有 OPINION.md 的纯追加（含首次采纳）", "en": "the result is not a pure append to the existing OPINION.md (a first adoption included)"},
    "adopt_shown_global_or_route": {"zh": "候选带全局声明或路由，需要用户看完整结果", "en": "a candidate carries a global declaration or a route, so the user must see the full result"},
    "err_adopt_shown_args": {"zh": "--shown 必须与 --apply 同用，且不能带 --confirm", "en": "--shown must be used with --apply and cannot be combined with --confirm"},
    "err_adopt_formal": {"zh": "候选已是 formal：{ids}（已批准或已写入）；若尚未写入 OPINION.md，先用 decide --to pending --confirmed 退回再采纳",
                         "en": "Already formal: {ids} (approved or already written). If it is not in OPINION.md yet, move it back with decide --to pending --confirmed, then adopt"},
    "err_adopt_confirm": {"zh": "写入需要先预览并让用户确认：去掉 --apply 预览，用户确认后加 --apply --confirm <confirmation_sha256>",
                          "en": "Writing needs a preview the user has confirmed: preview without --apply, then add --apply --confirm <confirmation_sha256> once they agree"},
    "err_adopt_stale": {"zh": "预览之后内容已变化（候选、Profile 或 OPINION.md），未写入；请重新预览。当前指纹：{fingerprint}",
                        "en": "The content changed since the preview (candidates, Profile or OPINION.md); nothing was written. Preview again. Current fingerprint: {fingerprint}"},
    "err_adopt_unresolved": {"zh": "Profile 升级存在未确认的冲突：{ids}", "en": "The Profile upgrade has unresolved conflicts: {ids}"},
    "err_adopt_readback": {"zh": "写入后读回的 OPINION.md 与预览不一致，已回滚", "en": "The OPINION.md read back differs from the preview; rolled back"},
    "list_empty": {"zh": "没有符合条件的候选。", "en": "No matching candidates."},
    "list_rule": {"zh": "   - 规则：{text}", "en": "   - Rule: {text}"},
    "list_scope": {"zh": "   - 适用：{scopes}", "en": "   - Applies to: {scopes}"},
    "list_quote": {"zh": "   - 用户原话：{quote}", "en": "   - User's words: {quote}"},
    "err_route_need_skill": {"zh": "--route-when / --route-final / --route-on 需要 --route-skill（revise 时候选已有路由则可省略）",
                             "en": "--route-when / --route-final / --route-on need --route-skill (on revise it may be omitted when the candidate already has a route)"},
    "err_route_skill": {"zh": "--route-skill 必须是 skill 名称：小写字母、数字、连字符，不超过 64 字符（不接受 plugin:skill）：{value}",
                        "en": "--route-skill must be a skill name: lowercase letters, digits and hyphens, at most 64 characters (plugin:skill is not accepted): {value}"},
    "err_route_when": {"zh": "--route-when 必须是 before、after、instead 之一：{value}", "en": "--route-when must be one of before, after, instead: {value}"},
    "err_route_final": {"zh": "--route-final 只能与 after 合用（不给 --route-when 时默认 after）", "en": "--route-final only goes with after (without --route-when it defaults to after)"},
    "err_route_on": {"zh": "--route-on 必须是短标签：小写字母、数字、连字符，1 到 32 字符：{value}", "en": "--route-on must be a short tag: lowercase letters, digits and hyphens, 1 to 32 characters: {value}"},
    "warn_route_long": {"zh": "路由规则行 {bytes} 字节，超过 {limit} 字节的预算（只警告）：请精简标题、正文或条件。",
                        "en": "The route rule line is {bytes} bytes, over the {limit}-byte budget (warning only): shorten the title, text or trigger."},
    "route_text": {"zh": "skill {skill}（{extras}）", "en": "skill {skill} ({extras})"},
    "route_when_before": {"zh": "开始前", "en": "before"},
    "route_when_after": {"zh": "完成后", "en": "after"},
    "route_when_instead": {"zh": "取代默认做法", "en": "instead"},
    "route_final": {"zh": "收尾", "en": "final"},
    "route_on": {"zh": "标签 {on}", "en": "tag {on}"},
    "brief_join_short": {"zh": "，", "en": ", "},
    "list_route": {"zh": "   - 路由：{value}", "en": "   - Route: {value}"},
    "brief_route": {"zh": "路由：{value}", "en": "route: {value}"},
    "routes_check_note": {"zh": "机械检查，仅供参考", "en": "Mechanical check, for reference only"},
    "routes_empty": {"zh": "没有路由规则。", "en": "No route rules."},
    "routes_no_tag": {"zh": "无标签", "en": "no tag"},
    "routes_line": {"zh": "- {ref} {title}：{route}，{bytes} 字节", "en": "- {ref} {title}: {route}, {bytes} bytes"},
    "routes_line_unstructured": {"zh": "- {ref} 未结构化（本工具认不出的格式，只作报告）：{text}", "en": "- {ref} unstructured (a format this tool does not recognize; reported only): {text}"},
    "routes_check_line": {"zh": "- 提示（{note}）：{detail}", "en": "- Notice ({note}): {detail}"},
    "routes_unchecked": {"zh": "本命令不检查：{items}（用 agenthelm routes check 核对 Skill 引用）", "en": "Not checked by this command: {items} (use agenthelm routes check to verify Skill references)"},
    "routes_check_same_tag_different_skill": {"zh": "标签 {on} 下，同一时机（{when}）路由到不同 skill：{skills}", "en": "Under tag {on}, the same timing ({when}) routes to different skills: {skills}"},
    "routes_check_duplicate_route": {"zh": "重复路由：skill {skill}、标签 {on}、时机 {when} 共 {count} 条", "en": "Duplicate route: skill {skill}, tag {on}, timing {when}, {count} rules"},
    "routes_check_multiple_final": {"zh": "项目里有 {count} 条收尾（--route-final）路由，通常只应有一条", "en": "The project has {count} final (--route-final) routes; normally there should be only one"},
    "routes_check_too_many_routes": {"zh": "共 {count} 条路由，超过 {limit} 条的预算", "en": "{count} routes in total, over the budget of {limit}"},
    "routes_check_line_too_long": {"zh": "单条 {bytes} 字节，超过 {limit} 字节的预算", "en": "A single rule is {bytes} bytes, over the budget of {limit}"},
    "err_route_clear_exclusive": {"zh": "--route-clear 不能与其他 --route-* 参数同时使用", "en": "--route-clear cannot be combined with the other --route-* options"},
    "err_tag_none": {"zh": "当前项目没有标签词表（Profile 需要 schema 2.2 的 loading.tags 声明），不能使用 --tag",
                     "en": "This project has no tag vocabulary (the Profile needs a schema 2.2 loading.tags declaration), so --tag cannot be used"},
    "err_tag_unknown": {"zh": "未知标签：{value}；有效标签：{valid}", "en": "Unknown tag: {value}; valid tags: {valid}"},
    "err_tag_clear_exclusive": {"zh": "--tag-clear 不能与 --tag 同时使用", "en": "--tag-clear cannot be combined with --tag"},
    "list_tags": {"zh": "   - 标签：{value}", "en": "   - Tags: {value}"},
    "err_routes_action": {"zh": "routes 只支持 list", "en": "routes only supports list"},
    "brief_trial_header": {
        "zh": "\n[试行候选 · 用户已同意在本项目试用，尚未正式；按其工作并在交付时说明是否适用]",
        "en": "\n[Trial candidates · the user agreed to try these in this project; not formal yet. Follow them and say in your delivery whether they applied]"},
    "brief_trial_entry": {"zh": "- {id} {title}：{text}（适用：{scopes}）", "en": "- {id} {title}: {text} (applies to: {scopes})"},
    "brief_trial_more": {"zh": "- …另有 {count} 条试行候选未展示：运行 inbox list --status trial 查看",
                         "en": "- ...{count} more trial candidates not shown: run inbox list --status trial"},
    "brief_pending_quiet": {"zh": "\n[待确认候选 {count} 条，尚未生效；不要在对话里单独询问，由会话开始的汇总提示]",
                            "en": "\n[{count} candidates await confirmation and are not in effect yet; do not ask about them separately in the conversation]"},
    "brief_pending": {"zh": "\n[待确认候选 {count} 条，尚未生效；任务结束前可向用户集中确认]",
                      "en": "\n[{count} candidates await confirmation and are not in effect yet; ask the user to decide them together before the task ends]"},
}

PLACEHOLDER = re.compile(r"\{(\w+)\}")


# protocol 里的 {runtime} {project} 会被模型原样当作命令行执行，代入的路径必须经 shell 引用（POSIX）。
COMMAND_MESSAGES = {"ask_hint", "protocol", "protocol_ask", "protocol_digest", "protocol_quiet", "protocol_handle"}
PATH_FIELDS = ("runtime", "project")


def session_flag(session: str) -> str:
    """命令行里的 `` --session <id>``（会话 ID 同样经 shlex.quote）；没有会话 ID 时为空。"""
    return f" --session {shlex.quote(str(session))}" if session else ""


def text(message_id: str, language: str, /, **fields: Any) -> str:
    if message_id in COMMAND_MESSAGES:
        fields = {key: shlex.quote(str(value)) if key in PATH_FIELDS else value for key, value in fields.items()}
    return MESSAGES[message_id][language].format(**fields)


def protocol(language: str, *, runtime: Any, project: Any, lang: str, session: str = "", mode: str = "ask",
             cooldown: float = 24, limit: int = 1) -> str:
    """注入协议：公共部分加按确认模式（ask / digest / quiet）生成的第 3 条。session 是会话 ID（空串表示未知）。"""
    flag = session_flag(session)
    handle = text("protocol_handle", language, runtime=runtime, project=project, lang=lang)
    options = (f" --cooldown-hours {cooldown:g}" if cooldown != 24 else "") + (f" --max-per-session {limit}" if limit != 1 else "")
    confirm = text(f"protocol_{mode}", language, runtime=runtime, project=project, lang=lang, session=flag,
                   gate_options=options, handle=handle)
    return text("protocol", language, runtime=runtime, project=project, lang=lang, session=flag, confirm=confirm)
