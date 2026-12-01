# opinion 减负：确认频率、静默模式与一步采纳（设计，#118）

状态：设计稿，待维护者审阅。基线 `dev` 头提交 `f293f69`（6.16.0 已发布）。本文只描述现状核实、数据模型、命令形态、协议文案草稿、测试与拆分，不含产品代码，不改任何 `SKILL.md`、运行时、版本、变更片段或发布载体。
议题：[#118](https://github.com/lc4t/agenthelm/issues/118)。关联：#119（skill 导入，设计稿 [`opinion-skill-import.md`](./opinion-skill-import.md)，其 §6 依赖本文）、#74（候选一步采纳，已关闭）、#100（已关闭）、[`opinion-skill-routing.md`](./opinion-skill-routing.md)、[`opinion-progressive-loading.md`](./opinion-progressive-loading.md)。契约文件：`plugins/opinion-manager/references/inbox.md`、`plugins/agent-pack/references/nudge.md`（各有 `.en.md`）。

## 0. 结论摘要

1. **#118 写于 6.13.1-rc.1，其「期望」的大半已在 6.14.0 落地。** 6.14.0 发布说明记载：`inbox brief` 增加 ask / digest / quiet 三种确认模式，`nudge` 增加 `confirm` 与 `prompt_cooldown_hours`，stop 前先问 `inbox gate`（跨会话、同项目默认 24 小时最多一次）；收件箱记录展示快照，`adopt` 预览返回 `shown_matches` 与 `added_lines`（`release/history/6.14.0/plan.json`）。现状的逐条对照见 §1.2。
2. **仍然成立的缺口有四个**（§1.3，其中 G2、G3 已在 6.16.0 源码上复现）：
   - **G1 模型自判路径没有硬限制。** `gate` 只在 hook 的 stop 路径由代码调用；模型路径靠协议文字要求「先运行 gate」。Cursor 的 `stop_prompt` 默认 `off`，其确认全部走模型路径，且 sessionStart 注入是否到达模型**未确认**。
   - **G2 `quiet` 的承诺没有兑现。** 协议写「由会话开始的汇总提示」，但汇总有阈值（待确认 ≥ 5 或最久 ≥ 7 天）。复现：`confirm=quiet`、2 条待确认时，第二次开会话没有任何用户可见的汇总，用户无从得知有候选。
   - **G3 免二次确认的判断在模型手里。** `shown_matches` 为真时「可直接 `--apply`」是协议文字；`adopt --apply` 只核对预览指纹，不核对是否展示过。写入结果没有差异、没有撤销入口（`inbox.md` 自述「没有一步撤销命令」）。
   - **G4 `SKILL.md` 的 `description` 仍含「at task completion to confirm new candidates」**（`SKILL.md:3`），它每个会话都作为元数据加载，本周期不能改（体积预算）。
3. **设计（拆成 5 条可独立排期的实现，§6）：**
   - **L1 `inbox ask`**：把「gate → list → present」合成一个原子命令，被限制时返回 `status: "silent"` 与「不要提」的结论；`inbox add` 的返回带一行 `ask_hint`，使没有 hook 注入的客户端也能在工具输出里读到规则；`gate` 对「未来时间戳」设上限。**不改 `SKILL.md`**，文字只在 `inbox_text.py` 的协议与工具返回里。
   - **L2 静默兑现**：`quiet` / `digest` 下，待确认数 ≥ 1 即在会话开始给一行可见汇总（沿用 `reminder_repeat_hours` 限频）；`nudge status` 显示 gate 状态。
   - **L3 工具侧一步采纳**：`adopt --apply --shown`，由工具核对展示快照、无阻塞、无冲突、纯追加；成功输出差异与撤销信息，条件不满足则不写入、返回预览。
   - **L4 `inbox revert`**：采纳的撤销命令（预览 + 指纹确认）。
   - **L5 `SKILL.md` 文字收敛**：待 #64 的随包内容瘦身腾出体积后再做。
4. **与「用户确认的是完整结果」原则的张力有解，但有边界**（§4）：当采纳的结果是「现有 `OPINION.md` 加上恰好那几行」（纯追加）时，用户已看过的候选文本就是完整差异，工具可以机械验证这一点；首次写入、有人工内容、有冲突、非纯追加时仍须展示完整结果并确认。
5. **步数**（§5）：以「用户必须回复的次数」计，6.13.0 为 3，6.14.0 起常见路径为 1（模型自觉前提下）；L1 + L3 后常见路径为 1 且由工具保证；与 #119 合并后，导入加采纳共 **1 次逐条表态**（外加启动导入的那句话），首次采纳或遇冲突时为 2。
6. **需要维护者拍板**的取舍见 §7（D-L1…D-L8），未核实清单见 §8。

**这个领域的标准流程**：提示类功能的通用做法是「采集（低成本、不打断）→ 节流（频率上限放在代码里，不放在提示词里）→ 集中呈现 → 用户表态 → 生效 → 可撤销」；关键环节是把「是否打扰」的决定从模型的自觉移到工具的状态，把「是否确认」的重心从事前询问移到事后可撤销。**当前行业内「好」的判据与来源**：Aza Raskin 在 A List Apart 的文章主张「该给撤销的地方不要用警告」，因为用户会条件反射地点确认（[Never Use a Warning When You Mean Undo](https://alistapart.com/article/neveruseawarning)，2026-12-01 经搜索结果摘要读取，未全文核对）；Claude Code 文档规定 Stop hook 在已因 stop hook 续写时带 `stop_hook_active`，hook 应据此提前退出（[Hooks reference](https://code.claude.com/docs/en/hooks)，2026-12-01 经搜索结果摘要读取）。二者是设计取向与厂商文档，不是对本仓库的强制要求；本文把「事后可撤销」只用于**纯追加**的采纳，不扩展到其他写入。

---

## 1. 前提与已读到的事实

读取对象均为 `dev@f293f69`。标注：**已读到**（读到源码或文档原文）、**已复现**（在临时项目里运行 6.16.0 源码得到）、**未确认**（没有读到或只能在真实客户端里验证）。

### 1.1 现状（逐项）

**触发与频率（agent-pack `nudge`）**

- **已读到** `stop`（`agent_pack_nudge.py:446`）按顺序判断，任一不满足即静默：`stop_prompt` 为 `off`；`confirm` 不是 `ask`；`stop_hook_active` 或 `loop_count`（续写回合）；状态门控客户端（Cursor）的 `status` 不是 `completed`；本会话 id 不在 `.opinion/inbox.json` 文本里；本会话 `stop_prompts` ≥ `max_prompts_per_session`（默认 1）；`on-completion` 且最后回复不含 `completion_keywords`；本会话没有未展示的候选；`inbox gate --peek` 不放行。全部通过后才 `gate` 记账、`present` 标记展示并注入请求（`:472-485`）。
- **已读到** 默认值（`:52-69`）：`confirm=ask`、`prompt_cooldown_hours=24`、`max_prompts_per_session=1`、`pending_threshold=5`、`stale_days=7`、`reminder_repeat_hours=24`。`stop_prompt` 的客户端默认来自驱动：Claude `on-completion`（`drivers/claude.json:176`）、Codex `on-completion`（`codex.json:151`）、Cursor `off`（`cursor.json:138`，并带 `stop_status_gated: true`，`:139`）、agy 与 Gemini `off`。
- **已读到** 会话开始（`session_start`，`:378`）：先 `inbox brief --mode <confirm> --cooldown-hours … --max-per-session …` 得到协议文本并注入；可见的一行汇总由 `reminder_text`（`:273`）决定，仅当待确认数 ≥ `pending_threshold` 或最久 ≥ `stale_days` 且距上次提示 ≥ `reminder_repeat_hours` 时才有。
- **已读到** 机器本地状态 `nudge.json`（`load_state`/`save_state`，`:288`、`:300`）只存会话计数与提示时间戳，保留 14 天、至多 200 个会话。

**节流状态（opinion-manager `inbox gate`）**

- **已读到** `gate`（`inbox.py:618`）：同项目 `cooldown` 小时内最多放行一次，同会话最多 `max-per-session` 次；状态在项目的 `.opinion/ask-state.json`（`ASK_STATE`，`:35`），结构 `{schema_version: 1, last_allowed_at, sessions: {<会话>: {count, last_at}}}`，保留最近 50 个会话（`MAX_ASK_SESSIONS`，`:36`）；读改写持有 `.opinion/.ask.lock` 的 `flock`（`:636`）；状态文件格式不对时报错而不是放行；`--peek` 只读。
- **已读到** 时间戳是 UTC 秒级（`stamp`/`parse_stamp`，`:70`、`:74`）；冷却判断 `elapsed < cooldown`，`elapsed` 不取下限，所以 `last_allowed_at` 晚于当前时间时一直判为冷却，直到时钟追上。
- **已复现** 临时项目里 `gate --session s1` 放行并记账，`--session s9 --peek` 返回 `cooldown`，`next_allowed_at` 为 24 小时后，`ask-state.json` 如上述结构。

**协议与 `SKILL.md`**

- **已读到** 确认时机的单一来源是 `inbox brief` 生成的协议（`inbox_text.py:43` `protocol_ask`、`:47` `protocol_digest`、`:51` `protocol_quiet`、`:55` `protocol_handle`）。`ask` 要求「本会话暂存了候选、任务完成或即将完成、要向用户确认前，先运行 `inbox gate`；`allowed` 为 `false` 则不问」，并写明「用户之后更新需求本身不触发确认」。`digest` 只在回复末尾顺带一句，「每会话至多一次」，**没有要求先问 `gate`**；`quiet` 不主动提起。
- **已读到** `SKILL.md` 现状：`description` 含「at task completion to confirm new candidates, and when unconfirmed candidates have piled up」（`SKILL.md:3`）；「确认」一条已改为指向 inbox brief 的协议（`:62`）；「采纳并写入」一条写明 `shown_matches` 为真且无 `blocked`、无冲突时可直接 `--apply --confirm`（`:63`）。#118 引用的「任务完成或即将完成时……一次性交给用户」「每个会话集中确认一次」两句已不在 `SKILL.md`，只在注入的协议里。
- **已读到** 暂存条（`SKILL.md:61`）要求用 `inbox add`，命令里没有 `--session`；协议第 2 条的命令带 `{session}`（`inbox_text.py:22` 起）。

**采纳（`inbox adopt`）**

- **已读到** 预览（`inbox.py:523` 起，无 `--apply`）零写入，返回 `content`（将成为 `OPINION.md` 全文）、`blocked`、`confirmation_sha256`、`added_lines`、`shown`、`shown_matches`（`:532-541`）。`shown_matches` = 每个候选都有展示快照且与此刻渲染行一致、无 `blocked`、无冲突（`shown_match`，`:596`）。
- **已读到** 写入（`:543` 起）持锁重算计划，指纹不等则拒绝（`:547`，`err_adopt_stale`）；`blocked` 非空则拒绝（`:549`）；依次写 Profile、`OPINION.md`、锁，`verify` 读回，最后才把候选置为 `formal`；任何失败恢复三个文件（`restore`，`:455`）。**不检查 `shown_matches`**。返回里没有差异、没有 `added_lines`、没有上一版 Profile 的位置。候选 `history` 只记 `adopted:<profile_id>`（`:570`）。
- **已复现** 临时项目：未 `present` 时预览 `shown_matches=false`；`present` 后为 `true`；`--apply --confirm` 写入成功，返回体只有 `ok/status/ids/changed/profile/path/verified/writes_stable_rules/message`。第二次采纳只在自定义段追加一行，`OPINION.md` 其余内容不变。
- **已复现** 回退可行：用 `compose --profile .opinion/profiles/private.my-opinion/versions/1.0.0.json` 预览再 `--apply --confirm`，`verify` 通过，且 `opinion_sha256` 与第一次采纳后的值**逐字节相同**；但被撤下的候选仍是 `formal`，`inbox list` 显示它「formal」而 `OPINION.md` 里已没有（需手动 `decide --to pending --confirmed`）。
- **已复现** 项目里已有人工写的 `OPINION.md` 且没有锁时，预览 `blocked` 为「必须先审阅并以 `--replace` 替换」，`shown_matches=false`。即首次写入遇到人工内容总是需要用户裁决。
- **已读到** 测试覆盖：`plugins/opinion-manager/tests/test_inbox_shown_gate.py` 覆盖 `present` 前后 `shown_matches`、候选被修订后 `shown_matches` 变回 `false`、再 `present` 又变回 `true`（`:36-65`）、`blocked` 预览从不报匹配（`:72`）；`plugins/agent-pack/tests/test_nudge_confirm.py:82-87` 断言 `ask` 协议含 `inbox gate`、`digest` / `quiet` 不含。

**与 #119 设计稿的接口**

- **已读到** `opinion-skill-import.md` §6：导入产生的候选在展示时即 `present`，用户一次表态；若 #118 落地为一步采纳，`adopt` 直接写入并读回，输出差异与撤销方式；需要裁决的情形「与现有规则冲突、`compose` 被阻塞、规则含义变化」与 #118 保留项相同。

### 1.2 #118 的「现状」「推断」「期望」逐条核对

发布依据：`release/history/6.14.0/changes/118-confirm-frequency.json`（opinion-manager、agent-pack 均 `minor`，`default_for_existing: advisory`）与 `118-opinion-shown-gate.json`；O 组字段见 `120-opinion-fields.json`。下列每条期望另标 **已发布 / 部分 / 未做**。

- **现状 1（hook 路径）**：**已读到**，与 §1.1 一致；Cursor 默认 `off` 属实。
- **现状 2（Skill 协议要求任务完成时一次性确认）**：**已读到，但已过时**。6.16.0 的 `SKILL.md` 不再含该两句，改由注入的协议承载；`description` 里仍有「at task completion」（`SKILL.md:3`）。
- **推断「Cursor 上是 Agent 按协议自己判断任务完成」**，拆成四句：
  1. 「Cursor 默认关了 stop hook」——**已读到**。
  2. 「协议要求在任务完成或即将完成时才问」——**已读到**（`inbox_text.py:44`）。
  3. 「聊天里没有明确的 session 结束事件，每次追加需求后上一个小任务在 Agent 看来都完成」——**未确认**。代码与文档只能说明协议用词依赖模型判断；模型是否每轮都认为「完成」只能在真实 Cursor 会话里观察。
  4. 「同一会话内只确认一次，只靠模型自觉」——**已读到**（模型路径）；hook 路径有硬限制（`:458`、`gate`）。
  - **补充的可验证机制（本文新增，仍属推断）**：若 Cursor 的 sessionStart 注入没有到达模型（`nudge.md` 记载社区有此反馈，**未确认**），模型看不到协议，也就看不到「先运行 gate」，只剩 `SKILL.md`（`:62` 要求「无 hook 时运行 `inbox brief`」，是否运行取决于模型）与 `description` 里的「at task completion」。这条机制能解释「`stop` 默认关闭仍频繁确认」，但同样只能实机验证。
- **期望 1.1「确认改为接近会话末尾或顺嘴一句」**（**已发布**，默认未改）：`digest` 模式已存在（6.14.0），默认仍是 `ask`。
- **期望 1.2「硬频率限制，放在工具侧」**（**部分**）：hook 路径已有（`gate`，24 小时、每会话 1 次）；模型路径没有，见 G1。
- **期望 1.3「用户后续更新需求本身不应触发确认」**（**部分**，仅文字）：已写入协议文字（`inbox_text.py:44`）；是否被遵守属模型行为，**未确认**。
- **期望 1.4「静默选项」**（**部分**）：`quiet` 已存在，但会话开始汇总有阈值，见 G2。
- **期望 2「采纳一步写入、读回、输出差异、给撤销方式；保留冲突、阻塞、含义变化的确认」**（**部分**：写入与读回已有，差异与撤销未做）：一步写入的判断已写入协议（`inbox_text.py:56`），但在模型手里；读回已有；**差异与撤销方式没有**，见 G3。
- **期望 3「评估整体重量」**（**未做**）：见 §5。

### 1.3 缺口清单

- **G1 模型路径无硬限制。** `gate` 是个只记账的命令，调用与否由模型决定；`digest` 协议连「先问 gate」都没有。
- **G2 `quiet`/`digest` 在阈值以下对用户不可见。**
  - **已复现**：`confirm=quiet`、2 条 `pending`（年龄 < 7 天）时，会话开始的输出里 `systemMessage` 只有每项目一次的隐私提示；第二次开会话 `systemMessage` 消失，用户看不到任何候选信息。模型侧得到「`[2 candidates await confirmation…; do not ask about them separately]`」，但用户从不被告知。`nudge status` 的 `reminder` 为空，与 `status_quiet`（「按当前阈值，开新会话不会提示」）一致，所以这是**设计如此的阈值行为与 `quiet` 文案的冲突**，不是 bug。
- **G3 采纳的免确认由模型判断，写入后无差异与撤销。**
- **G4 `description` 的触发描述不可改（本周期）。**
- **（观察，非缺口）** hook 的 stop 路径要求本会话 id 出现在 `inbox.json` 文本里（`:453-454`）；`SKILL.md:61` 的暂存命令不带 `--session`，只靠 Skill 暂存的候选不会被 stop hook 识别为「本会话的」。影响待实机确认。

---

## 2. 工具侧硬限制：放在哪一层（问题 2）

### 2.1 三种放置位置的比较

- **A. hook 状态（`nudge.json`，用户级）**：机器本地、按会话计数。**排除**：① 模型路径通过 `inbox` 命令询问，`opinion-manager` 不依赖 `agent-pack`（可单独安装），读不到 agent-pack 的用户状态目录；② 限制的单位是「项目」，`nudge.json` 以会话为键，要再加一层项目键，等于重写 `gate`；③ 无 hook 的客户端永远不会写它。
- **B. `nudge status` 可见的状态**：`nudge status` 是**展示层**，不是存储层。**采用其可见性**：让 `nudge status` 调 `inbox gate --peek` 读出并展示（L2），状态本体不动。
- **C. `inbox` 自己的时间戳（现状 `.opinion/ask-state.json`）**：hook 路径与模型路径都经 `inbox` 命令到达；按项目组织；与 `inbox.json` 同属项目私有目录。**采用，保持不变。**

结论：**权威状态保留在 `ask-state.json`；新增的是「让模型路径也必须经过它」与「状态可见」**，而不是新建一份状态。

### 2.2 数据结构（只追加，`schema_version` 保持 1）

现状 `{schema_version, last_allowed_at, sessions{id:{count,last_at}}}`。追加两个可选键，旧运行时读到未知键应忽略（**未确认**：旧 `gate` 对未知键的行为需实测；设计要求实现时加测试 T-L1-5）：

```json
{"schema_version": 1, "last_allowed_at": "2026-12-01T16:49:52Z",
 "suppressed": {"count": 3, "last_at": "2026-12-01T20:01:10Z", "reasons": {"cooldown": 2, "session_limit": 1}},
 "sessions": {"s1": {"count": 1, "last_at": "2026-12-01T16:49:52Z"}}}
```

- `suppressed` 记录「被节流掉了几次」。目的是给维护者**度量打扰**：目前没有任何数据能回答「一个项目一天被问了几次、被挡了几次」。只增不影响放行判断。
- 不存候选内容、会话内容或用户原话。

### 2.3 并发与时钟

- **并发**：同机多会话由 `.ask.lock` 的 `flock` 串行（`inbox.py:636`、`:660`）；状态用临时文件加 `os.replace` 原子写（`write_json`，`:135`）。hook 路径是「`--peek` → 列表 → 真记账」两次调用（`nudge.py:472-480`），两次之间另一会话可能抢先记账；代码在真记账不放行时静默（`:480`），后果是安全方向（少问），无需改。**L1 的 `inbox ask` 把三步放在同一把锁里**，消除模型路径的同类间隙。
- **锁的顺序**：`ask` 先取 `.ask.lock`，再取 `.inbox.lock`（`Locked`，`:150`）。现有代码没有任何地方嵌套两把锁，所以不产生环；实现时在文档里写明顺序，并加一个并发测试（T-L1-4）。
- **同步盘与多机**：`flock` 在网络文件系统或同步盘上不可靠（**未确认**，未读到实现所依赖文件系统的文档）。`.opinion/` 若被 Git 跟踪，`ask-state.json` 会随提交在机器之间流动并产生合并冲突，且冷却会跨机器生效。**未确认**有多少用户提交 `.opinion/`；设计不改 `.gitignore`（沿用 `nudge.md` 的边界），只在 `inbox exposure` 的提示里把 `ask-state.json` 与 `inbox.json` 并列报告（L1，约 5 行）。
- **时钟**：`last_allowed_at` 在未来（时钟回拨、跨机同步）时，现有实现一直判冷却，**阻塞时长不设上限**。设计：比较时取 `min(last_allowed_at, now)`，最坏阻塞为一个冷却期，方向上仍是「少问」，不引入新的放行风险。夏令时无关（UTC）。不引入单调时钟：进程每次短命，无法跨调用保存。

### 2.4 不增加 `SKILL.md` 文字也能生效的三条通道

按「到达模型的确定性」从高到低：

1. **hook 代码**（确定）：stop 路径已硬限制；L2 让会话开始的可见汇总由代码保证。
2. **工具返回值**（模型必然读到，因为它要调用命令）：
   - `inbox ask` 被限制时返回 `status: "silent"`、`allowed: false`、一句「本次不要询问，继续工作」，并且**不返回候选清单**——模型拿不到可展示的内容，比「提示它别问」更可靠。
   - `inbox add` 的返回增加 `ask_hint`（一行）：「已暂存，不要现在询问；收尾时若确需确认，只运行 `inbox ask …`，返回 silent 则不提」。`SKILL.md:61` 的暂存条会让模型调用 `inbox add`，所以这条通道在**没有任何 hook 注入的客户端**（包括 Cursor sessionStart 注入失败时）也能到达模型。代价：每次暂存多一句，约 80 字节。
3. **注入的协议文字**（hook 或 `inbox brief` 到达；已存在）：`protocol_ask`/`protocol_digest` 改为「要问就只运行 `inbox ask`」，不再列「先 gate、再 list、再 present」三步。

**局限（如实写明）**：通道 2、3 影响的是模型的行为概率，不是强制。`description` 里的「at task completion」（G4）仍在，只能在 L5 解决。通道 2 的实际效果**未确认**，需要实机对比（§8 第 1 条）。

---

## 3. 「静默」模式与 `stop_prompt` 的关系（问题 3）

### 3.1 两个旋钮的分工（现状，已读到）

- `confirm`（`ask` / `digest` / `quiet`）：**协议层**。决定模型被告知的确认方式；`stop` hook 仅在 `ask` 时才工作（`nudge.py:447`）。
- `stop_prompt`（`off` / `on-completion` / `always`，按客户端）：**hook 层**。只决定 Stop 事件上是否由代码发起询问。
- 有效组合：
  - `ask` + `stop_prompt≠off`：hook 与模型都可能问，二者共用 `gate`，合计受 24 小时 / 每会话 1 次限制。
  - `ask` + `off`（Cursor 默认）：只剩模型路径。
  - `digest` / `quiet`：不论 `stop_prompt`，hook 都不问。

### 3.2 `quiet` 兑现「只在开新会话时一行汇总」

- 改动：`confirm` 为 `digest` 或 `quiet` 时，会话开始的可见汇总**去掉阈值**（待确认 ≥ 1 即给一行），仍受 `reminder_repeat_hours`（默认 24）限频；`ask` 模式保持现有阈值行为。
- 文案草稿（中英对照）：
  - zh：`[Opinion] 有 {count} 条候选等你确认，尚未生效。想处理时说“看候选”。`
  - en：`[Opinion] {count} candidate(s) are waiting for your confirmation and are not in effect yet. Say "show candidates" when you want to handle them.`
- 与 `status_quiet` 对应：`nudge status` 在 `digest` / `quiet` 下改为「有待确认项时开新会话会提示一行」，并显示 `ask_gate`（来自 `inbox gate --peek`：`allowed`、`next_allowed_at`、`suppressed.count`）。

### 3.3 `digest` 加入节流

`protocol_digest` 目前没有 `gate`。设计：`digest` 的「回复末尾一句」也经 `inbox ask --digest`（返回一行文案而不是完整清单，同样记账、同样可能 `silent`）。这样三种模式共用同一个频率上限，`confirm` 只决定「问的形态」。

### 3.4 默认值是否改变（决策项）

默认仍为 `ask`。理由与替代见 D-L1。

---

## 4. 采纳简化：「采纳」是否等于确认（问题 4）

### 4.1 张力的准确表述

- **原则**（`SKILL.md`「一次内容确认，分别核验指纹」第 4 步）：用户确认的是**完整结果**（完整 `OPINION.md`、差异、拟保存文件），不是某个片段。
- **#118 的主张**：用户已看过候选文本并说「采纳」，不应再看一遍完整结果。
- **化解点**：对**纯追加**的采纳，「完整结果 = 现有 `OPINION.md` + 恰好那几行」。候选文本（含条件、目的、不适用）就是完整差异；工具可以**机械验证**这一点，而不是让模型主观判断。验证不成立时，原则原样适用。

### 4.2 `pure_append` 的机械定义

由 `adopt` 预览计算，布尔值，规则：

1. 锁存在（项目已有受管 `OPINION.md`），且 `blocked` 为空、`conflicts` 为空；
2. 逐行比较当前 `OPINION.md` 与预览 `content`：新增的行集合**恰等于** `added_lines`，没有删除、没有修改；
3. 元数据区（`opinion-manager:metadata` 注释里的 `profile` 版本与 `sha256`）可以变化，因为它们是 Profile 版本号的确定性结果；
4. 没有候选带全局声明（`is_global`）或路由（`route`）——这两类对行为的影响面大，保留确认（D-L5）。

**已复现**：第二次采纳只追加一行，第一次采纳（无锁）是整份新文件，因此第一次**不是**纯追加。这与 `inbox.md` 的做法一致：首次写入整份文件，用户应该看到完整结果。

### 4.3 一步采纳的条件（全部满足才免确认）

- `shown_matches` 为真（候选已向用户展示且之后未被修订；已有，`inbox.py:596`）；
- `pure_append` 为真；
- 本次用户的采纳表态来自对话（工具无法验证，见 4.6）。

任一不满足：`--apply --shown` **不写入**，返回完整预览与原因 `reasons: [...]`，由模型展示后走现有 `--apply --confirm`。

### 4.4 命令与输出

- `inbox adopt <编号…> --apply --shown [--recovery-dir …]`：工具内部先算预览、核对三项条件，通过则写入并读回；成功输出：

```json
{"ok": true, "status": "written", "ids": ["cand-…"], "profile": "private.my-opinion@1.0.1",
 "previous_profile": {"id": "private.my-opinion@1.0.0", "path": ".opinion/profiles/…/1.0.0.json"},
 "added_lines": ["- **少用感叹号**（适用：…）：…"],
 "diff": "--- OPINION.md\n+++ OPINION.md\n@@ …",
 "pure_append": true, "undo": "python3 … inbox revert cand-… --project …",
 "verified": {…}, "message": "已写入并读回；撤销：…"}
```

- `diff` 是 `difflib.unified_diff`（当前 `OPINION.md` → 新内容），超过 4000 字符时截断并标 `diff_truncated`。纯追加时它等于 `added_lines`，所以截断不会发生在常见情形。
- 候选 `history` 的 `adopted:<profile_id>` 增加 `previous` 字段（旧 Profile 标识，首次为 `null`），供撤销使用。
- **条件不满足时的返回**：`{"ok": true, "status": "needs-confirmation", "reasons": ["shown_mismatch"|"not_pure_append"|"blocked"|"conflicts"|"global_or_route"], "preview": {…同现有预览…}}`，退出码 0，零写入。

### 4.5 撤销方式（L4）

- **本周期可做（L3 内，零新命令）**：返回体里给出 `previous_profile` 与可复制的两步回退命令（`compose --profile <旧版本>` 预览 → `--apply --confirm`）。**已复现**该回退可行并逐字节还原，但会留下「候选仍是 `formal`」的不一致，所以文案里要带上 `decide … --to pending --confirmed`。这对用户是 3 条命令，只能算「有办法撤销」，不算好撤销。
- **`inbox revert <编号…> [--apply --confirm SHA256]`（L4，minor）**：预览显示将被移除的行与还原后的 `OPINION.md`；`--apply` 用 `previous` 还原 Profile、`OPINION.md`、锁，`verify` 读回，候选退回 `pending`（`history` 记 `reverted`）。拒绝条件：`OPINION.md` 在采纳之后被人手改过（与采纳时写入的摘要不等）；有后续采纳依赖该 Profile 版本；首次采纳的撤销需要删除三个文件，须在预览里明说并要求指纹确认。

### 4.6 工具无法验证的部分（如实写明）

「用户说了采纳」这件事只存在于对话里，工具看不到。`--shown` 是**模型对「用户已明确表态」的声明**，工具只核对其余机械条件。这与现状（模型读协议后自行 `--apply --confirm`）相比，**没有放宽**，反而把「展示过、纯追加、无冲突」三项从文字变成校验。若模型在用户没有表态时擅自加 `--shown`，工具拦不住；这一风险现状同样存在，且写入可撤销（L4）、可从 `history` 追溯。

### 4.7 备选与排除理由

- **A1 保持现状（每次预览加确认）**：排除。#74 已指出重复追问，#118 再次反馈。
- **A2 只靠协议放行（6.14.0 现状）**：保留为过渡，不作终态。判定在模型手里，`apply` 不核对，无差异与撤销。
- **A3 工具层 `--shown`（推荐）**：见上。
- **A4 候选 `pending` 直接写入，不等用户表态**：排除，违反「未经用户确认不写入 `OPINION.md`」。
- **A5 先 `trial` 再自动转正**：不是替代，`trial` 已存在（试行 30 天未转正会退回）；它解决「是否有效」而非「是否确认」。
- **A6 去掉指纹保护**：排除。#74 建议第 4 条明确保留指纹与读回。
- **A7 采纳后不给撤销，只靠版本目录**：排除。「写后审」成立的前提是撤销便宜，否则等于把确认从事前挪到事后而没有保护。

### 4.8 保留确认的情形（机械触发，不依赖模型判断）

- `blocked` 非空（含已有人工内容必须 `--replace`）；
- `conflicts` 非空；
- 非纯追加（含首次写入、Profile 升级）；
- 候选带全局声明或路由（D-L5）；
- `shown_matches` 为假（含候选在展示后被修订，即「规则含义变化」的机械近似：修订会改变渲染行摘要）；
- 候选 `relations` 含 `same_text` 或 `text_overlap` 指向 `OPINION.md` 现有行时，**只提示不阻断**（与 `inbox.md` 一致，机械提示永不阻断）。

「含义变化」的语义判断（如用户说「采纳，但改成……」）不可机械化：模型须先 `revise`，`revise` 使摘要对不上，下一步自然落回「重新 `present`、重新表态」。**已读到**该行为被 `test_inbox_shown_gate.py:58-64` 覆盖。

---

## 5. 步数与整体重量（#118 期望 3、问题 5）

计数口径：**用户必须回复或操作的次数**（工具之间、模型与工具之间的调用不算）。

- **6.13.0（#118 记录）**：暂存（0，静默）→ 集中确认（1）→ 预览确认（2）→ 写入后查看（0）= 2 次表态，加上被打扰的「每轮询问」。issue 称 3 个可感知步骤，含暂存阶段的感知。
- **6.16.0 常见路径（协议放行，依赖模型自觉）**：暂存（0）→ 询问（受 `gate` 限制，hook 路径硬、模型路径软）→ 用户表态（1）→ 写入（0）= **1**。
- **L1 + L3 之后常见路径**：暂存（0）→ `inbox ask`（工具决定问不问）→ 用户表态（1）→ `adopt --apply --shown`（0）= **1**，且「问不问」「免不免确认」由工具保证。
- **例外路径**：首次采纳（无锁）、有冲突或阻塞、非纯追加、全局或路由候选：表态（1）+ 看完整结果后确认（2）= **2**。
- **三个用户可感知步骤是否都必要**：暂存无需用户参与，不算步骤；集中表态必要（这是「用户确认」的最小形态）；预览确认只在 §4.8 的情形必要。结论：**常见路径应只剩一次表态**。

### 5.1 与 #119 合并后的总步数

按 `opinion-skill-import.md` §6 的流程，叠加 L1、L3：

1. 用户：「导入这个 skill 里我认可的部分」（启动与授权，不是确认）。
2. Agent：`skill-slice`（只读）→ 起草候选 → `inbox import --apply`（工具内部预览，无用户步骤）→ 同一回复里集中展示快照并 `present`。
3. 用户：**一次表态**（「采纳 1、3；试行 2；丢弃其余」）。
4. Agent：对「采纳」的候选 `adopt --apply --shown`；成功输出差异与撤销信息。

- **总计：1 次逐条表态**（外加启动导入的那句话）。例外路径 +1（首次采纳、冲突、阻塞、全局或路由、权限类条目被标出时）。
- **导入特有的收紧**：第三方 skill 的文字属不可信输入。展示快照里权限类条目（设计稿 §6「权限类条目在快照里单独标出」）一律保留确认，即使 `shown_matches` 为真；`source_drift`（来源文件在暂存后变化）只提示，不阻断（沿用设计稿）。该条与 D-L5 一并决定。
- **导入的候选与 `nudge` 的关系**：导入候选在展示时已 `present`，`gate` 会把这次展示记为一次放行，之后 24 小时内 stop 路径不会为它们再问。需要在 `inbox import` 的实现里调用同一个 `ask` 记账（或显式声明「用户主动发起，不计入 gate」，见 D-L7）。

---

## 6. 拆分为可独立排期的实现（问题 6）

等级栏按 `release/VERSIONING.md`（小能力可归 patch；minor 是值得发布说明的新能力）。**预计改动量为估算**，未实测。

### L1 `inbox ask`、`add` 的 `ask_hint`、`gate` 时钟上限

- **范围**：opinion-manager。
- **文件**：`plugins/opinion-manager/runtime/inbox.py`（新增 `ask`，约 +70 行；`gate` 取 `min(last, now)`，约 +3 行；`add` 返回 `ask_hint`，约 +6 行；`exposure` 并列报告 `ask-state.json`，约 +8 行）、`inbox_text.py`（`protocol_ask`/`protocol_digest` 改写，新增 `ask_*`、`ask_hint` 键，约 +14 条，中英对齐）、`references/inbox.md` 与 `inbox.en.md`（成对更新）。
- **测试**：新增 `plugins/opinion-manager/tests/test_inbox_ask.py`（约 150 行）：T-L1-1 放行时返回清单并记账、`present` 快照；T-L1-2 冷却与会话上限返回 `silent` 且不含清单；T-L1-3 `--peek` 零写入；T-L1-4 两个进程并发只放行一次；T-L1-5 旧 `gate` 读带 `suppressed` 键的状态不报错；T-L1-6 `last_allowed_at` 在未来时阻塞不超过一个冷却期；T-L1-7 `add` 返回 `ask_hint`、中英键与占位符一致。同时调整 `plugins/agent-pack/tests/test_nudge_confirm.py:82-87` 对协议文本的断言。
- **`default_for_existing`**：`on`（协议文字随升级即时生效；`ask` 下问的次数只会不变或更少）。
- **对既有项目的影响**：旧协议里的「`inbox gate` → `list` → `present`」三步仍可用（命令不删）；新增 `ask-state.json` 可选键；`.opinion/` 若被提交，状态文件多两个键。
- **patch 级**：可以（新增子命令属「小能力」，由维护者裁决，D-L8）。不改 `SKILL.md`：可以（`SKILL.md:62` 已指向协议）。
- **改动量**：约 +110 行运行时与文案、+150 行测试。

### L2 静默兑现与 `nudge status` 显示 gate

- **范围**：agent-pack。
- **文件**：`plugins/agent-pack/runtime/agent_pack_nudge.py`（`reminder_text` 与 `session_start` 按 `confirm` 取阈值，约 +12 行；`status` 增加 `ask_gate`，约 +10 行）、`nudge_text.py`（新增 `reminder_quiet`、`status_*` 键，中英对齐）、`references/nudge.md` 与 `nudge.en.md`（成对更新「触发条件」「硬限制」两节）。
- **测试**：扩展 `plugins/agent-pack/tests/test_nudge_confirm.py`：`quiet`/`digest` 下 1 条待确认即有可见一行；`ask` 下阈值不变；`reminder_repeat_hours` 限频；`status` 含 `ask_gate`。
- **`default_for_existing`**：`on`（兑现文档已写的行为）；使用 `quiet` / `digest` 的既有项目每 24 小时多一行可见提示。
- **patch 级**：可以。不改 `SKILL.md`：可以。
- **改动量**：约 +40 行运行时与文案、+60 行测试。独立于 L1。

### L3 `adopt --apply --shown`、差异与回退信息

- **范围**：opinion-manager。
- **文件**：`inbox.py`（`pure_append` 计算、`--shown` 分支、返回 `diff`/`previous_profile`/`added_lines`，约 +80 行；`adopt` 的 `history` 记 `previous`，约 +4 行）、`inbox_text.py`（`protocol_handle` 改为「说采纳→先 `adopt --apply --shown`，返回 `needs-confirmation` 才展示预览」，新增 `reasons` 文案，约 +10 条）、`references/inbox.md`/`inbox.en.md`。
- **测试**：扩展 `test_inbox_shown_gate.py`（约 +140 行）：纯追加成功且 `diff` 等于 `added_lines`；首次采纳返回 `needs-confirmation[not_pure_append]` 且零写入；展示后被修订；`blocked`（人工 `OPINION.md`）；`conflicts`；全局与路由候选；多条候选全成或全不改；写入失败恢复三个文件；返回里 `previous_profile` 正确。
- **`default_for_existing`**：`on`。语义上**不比 6.14.0 的协议放行更宽**（首次、非纯追加、全局、路由反而回到确认），因此既有项目的确认次数只会持平或增加极少数例外；见 D-L5。
- **patch 级**：倾向可以，理由是用户可感知的确认语义没有放宽；`release/VERSIONING.md` 把「改变确认语义」之类判断交给门禁与维护者，**未确认**门禁对此是否有机械规则，D-L8 请维护者裁决。不改 `SKILL.md`：可以。
- **改动量**：约 +100 行运行时与文案、+140 行测试。
- **依赖**：无硬依赖；与 L1 同改 `inbox.py` 与 `inbox_text.py`，建议先 L1 后 L3，或同一人顺序合入以避免冲突。

### L4 `inbox revert`

- **范围**：opinion-manager。
- **文件**：`inbox.py`（`revert` 预览与 `--apply`，约 +130 行，复用 `adopt_plan` 与 `restore`）、`inbox_text.py`、两份 `inbox` 文档。
- **测试**：新增 `test_inbox_revert.py`（约 160 行）：还原后 `opinion_sha256` 与采纳前逐字节相同（**已复现**可行）；采纳后被手改则拒绝；首次采纳的撤销（三个文件被删，须指纹确认）；候选退回 `pending` 且 `history` 记 `reverted`；写入失败恢复。
- **`default_for_existing`**：`off`（新命令，不被任何既有流程调用；L3 的输出才会提示它）。
- **patch 级**：**否**，倾向 minor（新增用户可感知的写入类命令与新状态流转）。
- **依赖**：L3（`history.previous`）。可在 L3 之后单独排期。
- **改动量**：约 +130 行、+160 行测试。

### L5 `SKILL.md` 文字收敛

- **范围**：opinion-manager（`SKILL.md`）。
- **内容**：`description` 去掉或改写「at task completion to confirm new candidates」（G4）；`采纳并写入` 一条改为指向 `adopt --apply --shown`；`确认` 一条保持指向协议。
- **文件**：`plugins/opinion-manager/skills/opinion-manager/SKILL.md`（净减少字节）、`tests` 中对 `SKILL.md` 文字的断言（**未确认**具体有哪些，实施时全文搜索）。
- **`default_for_existing`**：`on`。
- **patch 级**：可以；但**必须等 #64 的随包内容瘦身（任务说明称 I4）确定 `SKILL.md` 的拆分方式后再做**，避免两个 PR 同改一个文件。本周期不改（体积预算）。
- **改动量**：约 −400 字节、测试微调。
- **说明**：L1–L4 都不依赖 L5；L5 影响的是模型是否「每轮都认为任务完成」这一最软的环节（G4），其收益**未确认**，建议在 L1、L2 实机验证后再决定做不做。

### 6.1 下一个小版本能做哪些（不改 `SKILL.md` 的前提下）

- **可以做**：L1、L2、L3（均为 patch 候选）。
- **可以做但建议另排**：L4（minor）。
- **必须等**：L5（等 #64 瘦身）。
- **建议顺序**：L2（最独立、风险最低）→ L1 → L3 → L4 → L5。L1 与 L3 改同一批文件，不要并行。

### 6.2 与其他进行中工作的冲突点

- 本文只新增 `docs/design/opinion-lightweight.md`。实现时，L1、L3、L4 与 #119 的 I-S2、I-S3（`inbox import`、协议文字）同改 `inbox.py` 与 `inbox_text.py`，应先合 L1、L3，再让 #119 基于其上设计快照与采纳（与 `opinion-skill-import.md` §8 对 I-S3 的依赖一致）。

---

## 7. 决策项（需要维护者拍板）

「我擅长」：读源码核实、机械规则与数据结构、用例设计、文案草稿。「需要你来定」：产品取向、风险偏好、等级裁决。本文的倾向可能受训练数据里常见的「确认疲劳 / 事后撤销」设计叙事影响；每项都列了替代视角。

- **D-L1 默认确认模式是否从 `ask` 改为 `digest`。**
  - 倾向：本周期**不改默认**。理由：hook 路径已被 24 小时与每会话 1 次限制，#118 的「每轮询问」只能发生在模型路径，先用 L1、L2 把模型路径纳入节流，再看数据（`suppressed.count`）。
  - 替代：默认 `digest`（回复末尾一句）。排除理由：改变既有项目的体验，且当前没有任何关于「一天被问几次」的数据可以支撑。
  - 属于产品取向与风险偏好，**需要你来定**。
- **D-L2 `quiet` / `digest` 是否在 ≥ 1 条时就显示会话开始汇总。**
  - 倾向：是（L2）。理由：兑现 `quiet` 文案；每 24 小时至多一行。
  - 替代：保持阈值，把 `quiet` 文案改成「阈值以上才提示」。排除理由：用户从此看不到少量候选，与「候选由用户裁决」的前提冲突。
- **D-L3 工具层 `--shown` 是否取代协议放行。**
  - 倾向：是；`protocol_handle` 只描述 `--shown`。
  - 替代：保留协议放行并行存在。排除理由：两套规则会漂移，且协议放行不校验纯追加。
- **D-L4 采纳后撤销的最低形态。**
  - 倾向：L3 先给回退命令文字，L4 再给 `inbox revert`。
  - 替代：L4 与 L3 同批。排除理由：L4 是 minor，会拖慢 L3 的 patch 窗口。
- **D-L5 哪些候选始终保留确认。**
  - 倾向：全局声明、带路由、导入的权限类条目，以及非纯追加。
  - 替代：只保留非纯追加。排除理由：全局与路由对行为的影响面大，且工具**无法验证全局声明是谁提出的**（`inbox.md` 自述）。
  - 属风险偏好，**需要你来定**。
- **D-L6 `ask-state.json` 的位置。**
  - 倾向：保持项目内。
  - 替代：移到用户状态目录并以项目路径哈希为键。排除理由：`opinion-manager` 单独安装时读不到 agent-pack 的状态目录约定；需要在两个插件里重复同一套路径解析。
  - 开放问题：`.opinion/` 被提交时的多机行为（§2.3），**未确认**用户做法。
- **D-L7 用户主动发起的导入或查看是否计入 `gate`。**
  - 倾向：不计入（用户主动要求展示不是「打扰」），`inbox ask` 增加 `--user-initiated` 只做展示快照、不记账。
  - 替代：一律计入。排除理由：会让用户刚导入完，当天后续真正需要的询问被挡住。
- **D-L8 L1、L3 是否定为 patch。**
  - 倾向：L1、L3 patch；L4 minor。
  - 先例：6.14.0 的两个 #118 片段均为 `minor`、`default_for_existing: advisory`。本文把 L1、L3 估为 patch、`on` 的依据是它们不放宽任何既有确认，但与先例不同，请据此裁决 L1–L3 的等级与默认值。
  - 替代：L3 定为 minor（确认语义变化）。理由：issue 范围段写明「若改变确认语义，可能涉及 minor 以上」。我读到的是该变化不比 6.14.0 放宽，但**等级裁决需要你来定**。
- **D-L9 是否收集打扰度量。**
  - 倾向：只记 `suppressed` 计数，不记候选内容，随 `nudge status` 展示。
  - 替代：不记。排除理由：没有度量就无法判断 D-L1，且 #118 的反馈本身来自个人体感。

---

## 8. 未核实清单

只列没有读到源码或官方文档、或只能在真实客户端验证的内容。

1. Cursor 上频繁确认的成因：每轮都被模型视为「任务完成」是否属实；sessionStart 的 `additional_context` 是否到达模型；`description` 里的「at task completion」对触发的影响。需要在真实 Cursor 里对比 L1 前后的询问次数。
2. Claude Code 的 Stop hook 在每次回复结束时触发（本文依据官方文档的搜索结果摘要，未全文读取）；Codex `/hooks` 信任流程；agy 的 hook 是否触发。`nudge.md`「验证状态」一节已列同类项。
3. Cursor 的 stop `status` 在聊天场景每轮是否都是 `completed`（若是，开启 `stop_prompt` 后每轮都满足状态门控，只剩 `gate` 限制）。
4. `flock` 在网络盘、同步盘与 Windows 上的行为；`.opinion/` 被 Git 提交的比例及合并冲突情形。
5. 旧版 `gate` 读到带 `suppressed` 键的状态文件是否报错（需实测，已列 T-L1-5）。
6. 门禁（`check-changes`）对「确认语义变化」是否有机械判断规则；等级以维护者裁决为准。
7. 测试中对 `SKILL.md` 具体文字的断言清单（L5 实施时全文搜索确认）。
8. `inbox import` 的最终命令名与字段（`opinion-skill-import.md` 同样标记为未定）；#119 的设计中「权限类条目」的判定规则尚未定稿。
9. #64 的随包内容瘦身中「I4」所指子项：读到的 issue 正文没有该编号，按任务说明引用。
10. Aza Raskin 文章只读到搜索摘要，论点未全文核对。
11. `SKILL.md:61` 的暂存命令不带 `--session` 对 stop 路径识别「本会话候选」的实际影响（§1.3 观察）。
12. `ask_hint` 一行提示对模型实际行为的影响：无法单元测试，需实机评审。

---

## 9. 术语对照表

- **opinion**：用户与 Agent 之间的行为规则及其候选 / 采纳流程。
- **候选（candidate）**：收件箱里待裁决的规则草稿。
- **收件箱（inbox）**：`.opinion/inbox.json`，保存候选与用户原话。
- **gate（询问节流）**：只记账的频率检查，状态在 `.opinion/ask-state.json`。
- **冷却（cooldown）**：同项目两次询问的最短间隔，默认 24 小时。
- **展示快照（shown snapshot）**：候选被展示时记录的渲染行摘要，用于核对其后是否被修订。
- **`shown_matches`**：预览里的布尔值，表示全部候选的展示快照与此刻渲染行一致且无阻塞、无冲突。
- **纯追加（pure append）**：采纳结果相对现有 `OPINION.md` 只多出候选对应的行。
- **指纹（confirmation fingerprint，`confirmation_sha256`）**：预览内容的哈希，写入时用于确认预览与写入一致。
- **hook（钩子）**：客户端在会话开始、用户提交、回合结束等事件上调用的命令。
- **Stop hook**：回合结束事件的 hook；`stop_hook_active` 表示已因该 hook 续写。
- **nudge**：agent-pack 中通过 hook 采集候选与提示未决事项的机制。
- **sessionStart 注入**：会话开始时 hook 向模型注入协议文字。
- **静默（quiet）/ 摘要（digest）/ 询问（ask）**：三种确认模式。
- **回退 / 撤销（revert）**：把采纳写入的结果还原到采纳前。
- **`default_for_existing`**：变更片段字段，声明对既有项目默认开启、仅提示或关闭。
