# nudge：自动采集观点候选与未决事项提示

[English](nudge.en.md) · **简体中文**

`agenthelm nudge` 由三个客户端的 hook 调用，让 opinion 机制在用户不主动提起时也能工作：会话开始注入协议与试行规则，工作中发现长期偏好时提醒 Agent 暂存，按确认模式和频率处理候选，开新会话时按阈值提示久未处理的候选。它只读写 opinion-manager 的收件箱和本机状态，从不写 `OPINION.md`。收件箱与状态流转见 opinion-manager 的 `references/inbox.md`。

## 各客户端的行为

- **Claude Code**：插件随附 `hooks/hooks.json`，安装后自动生效。SessionStart（`startup|resume|clear|compact`）注入协议；UserPromptSubmit 在命中关键词时提醒；Stop 在满足条件时用 `additionalContext` 让 Agent 向用户确认。
- **Codex**：根目录 `plugin.json` 用 `extensions.com.openai.hooks` 显式指向同一份 `hooks/hooks.json`。在 Codex CLI 0.179.0 的隔离安装中，仅放置文件时未列出钩子，显式声明后列出 4 个待信任的钩子。Codex 同时提供 `CLAUDE_PLUGIN_ROOT`。按 Codex 的规则，插件 hook 需要用户在 `/hooks` 中审阅并信任后才会运行。Stop 使用 `decision: "block"` 加 `reason`，原因文本成为下一轮的续写提示。
- **Cursor**：没有 prompt 级注入（`beforeSubmitPrompt` 只能放行或拦截）。运行 `agenthelm nudge install-hooks --client cursor` 预览，加 `--apply` 把 sessionStart 与 stop 写入 `~/.cursor/hooks.json`（`--scope project` 写项目的 `.cursor/hooks.json`；`--remove` 撤销，只删除 agenthelm 写入的条目）。经 `npx` 运行时，hook 命令不会指向 npx 的临时缓存（`…/_npx/<哈希>/…`，缓存被清理后 hook 会失效）：改用已安装的稳定入口，先找 `~/.cursor/plugins/local/agent-pack/runtime/agenthelm.py`，再找 `agenthelm runtime install` 之后的 `<数据目录>/agenthelm/current/plugins/agent-pack/runtime/agenthelm.py`（pnpm dlx、yarn dlx、bunx 的临时目录同样识别）；两处都没有时预览给出警告，`--apply` 拒绝写入并以退出码 2 退出，请先运行 `agenthelm install --client cursor --apply` 或 `agenthelm runtime install --apply`。`--remove` 不受影响。稳定入口的路径刻意不含版本号，选中的入口可能是旧版本（Cursor 插件目录里是旧的 agent-pack，或 `current` 仍指向旧的 `runtimes/<版本>`），生成的 hook 会调用该旧版本的 nudge：安装 hook 前先更新插件（`agenthelm update --client cursor --apply`），或用 `agenthelm runtime use <目标版本> --apply` 切到目标版本，再运行 `install-hooks`。从临时解压目录运行 `nudge install-hooks` 会让 hook 指向该目录；长期使用请先 `agenthelm install --client cursor --apply` 或 `agenthelm runtime install --apply`。Cursor 的 `stop` 提示以“用户消息”的形式出现，默认关闭。社区有 sessionStart 的 `additional_context` 未到达模型的反馈（见 Cursor 论坛），所以协议同时写在 opinion-manager 的 Skill 里，不依赖 hook 也能按需触发。

三个客户端的共同点：hook 永远退出 0，任何异常都静默；只在项目启用了 opinion-manager（Project Profile 的 `opinion.provider` 为 `opinion-manager`，或存在 `.opinion/`、`opinion.lock.json`）时才有输出，其他目录完全无感。

## 触发条件

- **会话开始**：总是注入协议与试行候选全文（上限 6000 字符）；`compact` 后只重新注入。`confirm` 为 `ask` 时，待确认候选数 ≥ `pending_threshold`，或最久一条超过 `stale_days`，且距上次提示超过 `reminder_repeat_hours` 时，另给用户一行可见提示；`confirm` 为 `digest` 或 `quiet` 时没有阈值：待确认候选 ≥ 1 条，且距上次提示超过 `reminder_repeat_hours`，就给一行汇总（兑现「只在会话开始汇总」），并让模型在用户提起时按协议取回全文。
- **用户消息**：消息 ≤1500 字符且包含 `keywords` 中任一词（不区分大小写），每个会话最多提醒 `capture_hints_per_session` 次。关键词只是提高命中率的辅助，语义判断仍由 Agent 做；长消息多为粘贴内容，跳过。
- **回合结束**：`confirm` 为 `ask`，本会话暂存且没展示过的候选存在、`stop_prompt` 允许、未超过 `max_prompts_per_session`、`inbox gate` 放行（同项目 `prompt_cooldown_hours` 小时内最多一次，跨会话；先用 `--peek` 判断，真要发请求时才记账；gate 状态损坏时 hook 静默），且（`on-completion` 时）最后一条回复含 `completion_keywords` 之一。续写回合（`stop_hook_active` 或 Cursor 的 `loop_count`）不再触发。发出请求时把这些候选标记为已展示。仅对用户看过全文且明确采纳的同一候选用 `inbox adopt … --apply --shown`。`needs-confirmation` 时处理阻塞并展示最新完整预览，再次确认后才用 `--apply --confirm`。

## 配置

位置（后者覆盖前者）：内置默认 → Project Profile 的 `opinion.nudge`（随项目同步，团队共享）→ 用户配置 `~/.config/agenthelm/config.json` 的 `nudge`（本人覆盖）。缺省即默认值，不要求在 Profile 里声明。非法值被忽略并在 `agenthelm nudge status` 里报告。

- `enabled`：默认 `true`。
- `language`：提示语言，`auto` / `zh` / `en`，默认 `auto`。见下一节。
- `pending_threshold`：待确认候选 ≥ 此数就提示，默认 `5`。
- `stale_days`：最久一条待确认候选超过此天数就提示，默认 `7`。
- `max_prompts_per_session`：每会话回合结束的确认请求上限，默认 `1`。
- `confirm`：`ask`（默认）/ `digest` / `quiet`。`ask`：任务收尾时询问，受每会话上限与冷却限制；`digest`：对话里不单独询问，只在回复末尾顺带一句，会话开始汇总；`quiet`：只在会话开始汇总。`digest` 与 `quiet` 下 `stop` 不输出。会话开始时按此值调用 `inbox brief --mode`，协议由 opinion-manager 生成，是确认时机的单一来源。
- `prompt_cooldown_hours`：同项目两次确认请求的最短间隔（小时，非负整数，`0` 为不设冷却），默认 `24`；同时传给 `inbox brief --cooldown-hours`（与缺省不同时写进协议里的 `inbox ask`）。
- `capture_hints_per_session`：每会话关键词提醒上限，默认 `3`。
- `trial_expire_days`：试行超过此天数未转正退回待确认，默认 `30`。
- `reminder_repeat_hours`：会话开始的可见提示最短间隔，默认 `24`。
- `stop_prompt`：`off` / `on-completion` / `always`，或按客户端设置，默认 `{"claude": "on-completion", "codex": "on-completion", "cursor": "off"}`。
- `keywords`、`completion_keywords`：字符串数组，替换内置列表。

环境变量 `AGENTHELM_NO_NUDGE=1` 临时关闭全部输出；`AGENTHELM_NUDGE_DEBUG=1` 把 hook 内部异常打印到 stderr。`agenthelm nudge status [--project P]` 显示生效配置、当前汇总、开新会话是否会提示，以及项目有收件箱时的询问节流状态（`inbox gate --peek`：JSON 字段 `ask_gate`，含 `allowed`、`reason`、`last_allowed_at`、`next_allowed_at` 与累计被节流次数 `suppressed`；普通 status 与 hook 的 `--peek` 均只读，不创建锁文件。无法确定状态时，status 在 `warnings` 里说明并省略不可靠的字段）。hook 内部的异常（含 opinion-manager 调用失败）仍然静默、退出码为 0，但会把最近 5 次的摘要（时间、钩子名、异常类型、一行截断消息，不含用户原话）记到用户状态目录的 `agenthelm/hook-errors.json`；`nudge status`（JSON 字段 `last_hook_error`）与 `agenthelm check` 会显示最近一次，`nudge status --clear-errors` 清除。

## 硬限制与已知边界

- **hook 路径有硬限制**：`stop` 默认每会话最多一次（`max_prompts_per_session`），跨会话还受 `prompt_cooldown_hours` 约束，状态在项目的 `.opinion/ask-state.json`。Cursor 的 `stop_prompt` 默认 `off`。
- **模型自判路径无法硬限制**：无 hook 的客户端，或模型自己决定何时询问，只能靠协议措辞（`ask` 协议要求只运行 `inbox ask`，被限制时它返回 `silent` 且不给候选清单；`digest` 经 `inbox ask --digest` 取一行汇总；`quiet` 不含任务完成时询问），不保证。
- **未验证**：Cursor 的 sessionStart 注入、Codex `/hooks` 信任、Claude Stop 的 `additionalContext` 在各版本的表现，均未在真实客户端验证，列入实机验收。

## 提示语言

给用户看的提示和注入给模型的协议使用同一种语言，目前支持中文（`zh`）和英文（`en`）。按这个顺序决定：配置 `nudge.language`（不是 `auto` 时）→ 环境变量 `AGENTHELM_LANG` → 用户配置 `~/.config/agenthelm/config.json` 的 `language`（所有 agenthelm 命令共用）→ 系统 locale（`LC_ALL`、`LC_MESSAGES`、`LANG`）→ 英文。中文 locale 用中文；其他语言的 locale 暂用英文；`C` / `POSIX` / 空值视为未指定，继续看下一个变量，都没有就用英文。用户配置的 `nudge.language` 优先于项目 Profile，所以你可以按自己的语言覆盖团队的设置。

- 解析出的语言会传给 opinion-manager 的 `inbox`（`--lang`），所以协议、隐私提醒、待确认列表与 hook 的提示是同一种语言。协议同时要求 Agent 向用户转告和确认时使用用户正在使用的语言，系统语言与对话语言不一致时由对话语言兜底。
- 候选的标题、规则和用户原话是用户自己的话，从不翻译；关键词列表是数据，默认同时包含中文和英文，可自行增删。
- 新增语言只需在 `runtime/nudge_text.py` 与 opinion-manager 的 `runtime/inbox_text.py` 的 `MESSAGES` 里为每条文案补一个语言；测试要求每个目录里各语言的键与占位符完全一致，英文文案不得含中文，两处的语言解析规则一致。

## 本机状态

会话计数与提示时间保存在 `$XDG_STATE_HOME/agenthelm/nudge.json`（缺省 `~/.local/state`），只含会话编号和时间戳，保留 14 天、最多 200 个会话。候选本身在项目内。

## 验证状态

单元测试覆盖各客户端的输出格式、阈值、限频、关键词、配置合并和 Cursor hooks.json 合并。以下依据官方文档编写，尚未在真实客户端里逐一验证：Codex 对插件 hook 的信任流程与 `systemMessage` 字段；Cursor 的 sessionStart 注入、`~/.cursor/hooks.json` 的实际加载；Claude Code `Stop` 的 `additionalContext` 在各版本的表现。

## 隐私：收件箱含用户原话

候选的证据是用户的原话，保存在项目内的 `.opinion/inbox.json`，可能含敏感信息（客户名、内部系统、人名、业务细节）。启用本功能的项目建议保持私有，至少不要放进公开渠道。若要公开仓库、放进同步盘或共享目录，是否排除 `.opinion/` 由用户决定。

nudge 只提醒，不替用户决定：第一次 `inbox add` 的返回带 `notice`，每个项目第一次开会话时给一行可见提示（已被 Git 忽略则不提醒），`agenthelm nudge status` 随时显示当前状态。它不会修改 `.gitignore`，也不会删除、改写或拒绝保存任何内容。

- **Antigravity（`agy`）**：hooks 随插件交付，根目录的 `hooks.json` 把 `SessionStart` 与 `Stop` 接到 `agenthelm nudge hook --event … --client agy`（命令用相对路径 `./runtime/agenthelm.py`，因为 hook 在插件目录下运行）；没有 `prompt-submit` 事件。`SessionStart` 的输出是 `injectSteps`（只有给模型的文字，没有用户可见的一行），`Stop` 的输出是 `{"decision":"continue","reason":…}`（`Stop` 不接受 `injectSteps`）；项目目录取自载荷的 `workspacePaths`，会话取自 `conversationId`（agy 的 hook 载荷没有 `cwd`）。`stop` 默认关闭，用 `nudge.stop_prompt` 的对象写法逐个客户端开启（`{"agy": "on-completion"}`）。hook 是否触发、`injectSteps` 是否被接受尚未验证。`nudge install-hooks` 不适用。
