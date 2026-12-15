# 写盘命令盘点：没有默认预览的命令、取舍与建议（#46）

状态：盘点与建议，待维护者决定策略。基线 `dev` 头提交 `f293f69`（6.16.0）。本文不改任何命令的默认行为，不新增标志；策略取舍属于产品判断，由维护者决定，下文「建议」只给依据与替代视角。

关联：[#46](https://github.com/lc4t/agenthelm/issues/46)（正文与 2026-11 的盘点评论）、#44、#24。既有的用户向说明见 [`docs/write-commands.md`](../write-commands.md)，本文是它背后的逐命令核对与取舍。

## 0. 结论

1. **没有默认预览的写命令共 10 个**：`case new`、`case update`（预览是可选的 `--dry-run`）；`opinion inbox` 的 `add / revise / decide / present / expire / gate` 六个动作；`assets rebuild`；`nudge hook`。其余写命令全部默认预览、`--apply` 才写入。
2. **其中会「覆盖或删除」用户内容的只有 `case update`**：它原位改写手写的 `CASE.md`，没有备份（仅可选的 `--expect-sha256 / --expect-updated-at` 防并发）。`inbox revise` 也替换候选字段，但旧值留在候选的 `history` 里，可恢复。`assets rebuild` 与 `nudge hook` 只写可重建的本机缓存与去重状态；`case new` 只创建，目录以独占方式建立，不覆盖已有 Case；`inbox` 其余动作只追加或改状态，不删内容。
3. **未发现会删除用户文件的命令。** 删除只出现在两处：`nudge hook` 裁掉超过保留期的去重记录，`assets rebuild` 替换自己的索引文件。
4. **「直接调用」是有证据的**：`opinion inbox add / decide` 的命令模板由 `nudge_text.py` 在会话开始时注入 Agent 上下文，`nudge hook` 写在三条随包 hook 命令里，`case.py new / update` 写在 `case-workspaces.md` 与 `project-orchestrator` 的 `SKILL.md`。把它们改成默认预览会让这些调用静默变成只预览（退出码 0、没写盘），见 §4。
5. **建议**：保持现状，不改任何默认；把盘点固化成测试守卫（本 PR）；策略上只对 `case update` 讨论是否要求预览，其余不动。依据与替代视角见 §3。
6. **发现一处文档与实测不一致**：`docs/write-commands.md` 写 `inbox gate --peek` 「不创建任何文件」，实测会创建空锁文件 `.opinion/.ask.lock`（见 §2.2 与 §5）。本 PR 不改行为，也不改该文档的既有段落。

## 1. 方法与口径

- **枚举**：`tests/test_i18n_commands.py` 从 `--help` 自动发现五个入口的全部叶子子命令（`agenthelm`、`agent-pack`、`nudge`、`sop.py`、`case.py`、`assets.py`、`memory.py`、`wf.py`、`case_workspace.py`、`opinion_manager.py`、`init_project.py`），共 102 个叶子命令。`opinion inbox` 是单个解析器加 `action` 位置参数，walker 看不到它的动作，所以动作另表登记（§2.2）。
- **分类依据**：每个叶子命令的 `--help` 是否有 `--apply` 或 `--dry-run`（有则登记为预览），再读源码核对写入对象，并对只读命令实际运行、比较运行前后的磁盘摘要。
- **MCP 工具**：`agent_pack_bootstrap / reconcile / transfer / sync` 的 `apply` 默认 `false`，与 CLI 一致，不在无预览清单里（`plugins/agent-pack/runtime/mcp_server.py`）。
- **调用方证据**：对 `plugins/*/skills`、`references`、`templates`、`hooks` 与运行时代码做 `grep`，列出把命令当作「一次调用即写入」写下来的位置（行号为基线）。
- **「覆盖或删除」的定义**：原位改写用户可能手写的文件，且命令自身不保留旧内容；缓存、去重状态、带历史的结构化记录不算。

## 2. 分类表

下表第一列是 `tests/test_i18n_commands.py` 里的登记名（反引号）。测试要求：登记为「写盘但无默认预览」的名字必须在本文某个表格的第一列出现，否则失败。

### 2.1 预览是可选标志的命令

| 命令 | 写入对象与影响 | 预览与调用方证据 |
| --- | --- | --- |
| `case new` | 项目文件：在 Case 根下新建 `CASE-<日期>-<序号>-<slug>/CASE.md`。只创建，目录以 `mkdir` 独占方式建立，序号冲突则顺延，不覆盖已有内容（`case.py` `create`） | 有 `--dry-run`（返回 `status: preview`、`path`、unified `diff`），无 `--apply`。直接调用：`plugins/project-orchestrator/references/case-workspaces.md:54` |
| `case update` | 项目文件：原位改写已有 `CASE.md`（状态、下一步、日志、交付物登记等）。**覆盖类**；无备份，恢复靠版本控制；`--expect-sha256 / --expect-updated-at` 在内容已变时拒绝写入（`plan_update`） | 有 `--dry-run`，无 `--apply`。直接调用：`case-workspaces.md:58`、`project-orchestrator` 的 `SKILL.md:139`；运行时提示 `project_real.py:581` 也建议直接运行 |

### 2.2 没有任何预览标志的命令

| 命令 | 写入对象与影响 | 预览与调用方证据 |
| --- | --- | --- |
| `opinion inbox add` | 项目文件 `.opinion/inbox.json`：追加一条候选，不替换已有候选 | 无预览。直接调用：`opinion-manager` 的 `SKILL.md`（2 处）、`nudge_text.py`（3 个注入模板）、`nudge.md` |
| `opinion inbox revise` | 项目文件 `.opinion/inbox.json`：替换一条候选的字段，**旧值保留在该候选的 `history`**；候选为 `pending` 且从未展示时直接生效，否则需要 `--confirmed` | 无预览。直接调用：`SKILL.md`（1 处） |
| `opinion inbox decide` | 同上文件：改候选状态（试行、暂缓、丢弃等），历史保留；需要 `--confirmed` | 无预览。直接调用：`SKILL.md`（1 处）、`nudge_text.py`（2 个注入模板，带 `--confirmed`） |
| `opinion inbox present` | 同上文件：记录候选已展示及快照 | 无预览。文档与模板里没有直接调用，由协议流程内部使用 |
| `opinion inbox expire` | 同上文件：把超期的试行候选退回 `pending`，不删除 | 无预览。文档与模板里没有直接调用 |
| `opinion inbox ask` | 放行时写项目文件 `.opinion/ask-state.json`（记账）与 `.opinion/inbox.json`（展示快照）；被限制时只累加 `ask-state.json` 里的 `suppressed` 计数；`--peek` 与 `--user-initiated` 不记账（后者仍记展示快照）；与 `gate` 一样会创建空锁文件 `.opinion/.ask.lock` | 无预览。直接调用：协议（`inbox brief` 生成）与 `inbox add` 返回的 `ask_hint` 让 Agent 运行它 |
| `opinion inbox gate` | 项目文件 `.opinion/ask-state.json`（记录一次询问，决定能否再问）；`--peek` 只读，但**实测仍会创建空锁文件 `.opinion/.ask.lock`** | 无预览。直接调用：`nudge.md`（3 处，协议要求 Agent 先运行 `inbox gate`） |
| `agenthelm project graph view` | #244 新增。核对台账并原子替换项目外缓存中的 `graph.html`，不写用户项目 | 无预览。只有 `--open` 请求浏览器打开本次生成的文件。见[离线图](../../plugins/project-orchestrator/references/asset-graph.md#单文件离线图) |
| `assets rebuild` | 用户级缓存 `$XDG_CACHE_HOME/agenthelm/assets`（缺省 `~/.cache`）：重建文件索引并替换旧索引，不写项目；指纹未变时返回 `no-op`；`--force` 强制重建 | 无预览。文档与模板里没有直接调用；`assets.py` 的错误提示会让用户先运行 `rebuild`。`assets` 的查询类命令默认先增量刷新同一缓存，`--no-refresh` 跳过 |
| `nudge hook` | 用户级状态 `$XDG_STATE_HOME/agenthelm/nudge.json`（缺省 `~/.local/state`）：记录本会话的提醒去重；超过保留期的旧会话记录会被裁掉。永远退出 0，只在有话要说时输出 JSON | 无预览，也不应有：它由客户端事件调用，stdin 是 hook 的 JSON。直接调用：`plugins/agent-pack/hooks/hooks.json`（3 条命令） |

### 2.3 名字像写命令、实际不是「无预览写命令」的

| 命令 | 实际行为 | 备注 |
| --- | --- | --- |
| `opinion inbox adopt` | 默认预览（零写入），`--apply --confirm <预览指纹>` 才写 | 登记在动作表的预览一栏 |
| `wf` | 交互式查找器；只把「上一次结果列表」写进本机缓存（`save_last`），从不写项目 | `HELP_ONLY_WRITES` 登记为 `none` |
| `opinion catalog / updates / compare / context` | 只读 | 同上 |
| `opinion compose / profile / publish / lifecycle`、`memory`、`case_workspace`、`init` | 默认预览，`--apply`（部分另需 `--confirm`）才写 | 同上，登记为 `preview` |

## 3. 候选方案与取舍

先量化双方成本，再谈体验。符号：N 为需要改默认的命令数，C 为在文档、模板与注入文本里写成「一次调用即写入」的调用点数（基线 `grep` 计数，不含测试）。

### 方案 A：全部改为默认预览、`--apply` 才写

- **N = 9**（`nudge hook` 做不到：见下）。C ≈ `case` 3 处，`inbox` 动作约 13 处（`SKILL.md` 4、`nudge_text.py` 5、`nudge.md` 4），共 16 处以上。
- **不可达的部分**：`nudge hook` 由客户端按事件调用，无法交互加 `--apply`；改默认等于废掉去重。所以 A 在字面上不可完全实现，必须保留一个例外，「全部」不成立。
- **破坏方式是静默的**：旧调用不带 `--apply` 会以退出码 0 返回预览，Agent 与脚本以为已写入。按 `release/VERSIONING.md`，这是插件 major，需要 `actions` 与 `user_action_required`，并先发一个「警告期」版本。
- **好处**：行为统一，测试表里不再有写盘例外。

### 方案 B：保持现状，只对「覆盖或删除」类命令要求预览

- **N = 1**（`case update`）。C = 3（`case-workspaces.md:58`、`SKILL.md:139`、`project_real.py:581`）。
- 其余命令的写入要么只追加、要么写可重建缓存、要么改状态并保留历史，没有「写错就丢内容」的失败模式。
- **代价**：`case update` 的破坏面仍是插件 major；而它已有 `--dry-run` 与 `--expect-sha256`，约束并发写与预览的需求都已能满足。
- **替代视角**：对 Agent 调用方，默认预览多一次往返，且 Agent 可能照搬上一次的命令而漏掉 `--apply`；对人类用户，误改手写的 `CASE.md` 才是真实风险。这两者权重属于产品判断。

### 方案 C：新增 `--dry-run`，不改默认

- **N = 0 个默认改动；新增标志的命令数 = 7**（`inbox` 六个动作与 `assets rebuild`；`nudge hook` 不适用）。C = 0 个调用点需要改。
- 兼容、可渐进；与 Case 命令 6.12.0 的做法一致。
- **代价**：不统一，「写命令必有预览」仍不成立；每个动作要实现与真实执行相同的校验路径并加零写入测试。

### 建议（依据：上面的 N 与 C；倾向性：我偏向兼容性与可检查性，这是训练数据里常见的「不破坏现有调用方」口径）

1. **不改任何默认。** 方案 A 的静默破坏与 `nudge hook` 例外两点，使它的统一收益低于成本。
2. **以方案 B 的口径作为策略表述**：「覆盖或删除用户内容的写命令应提供预览」。现状下只有 `case update` 落在这个范围，且已有 `--dry-run`，所以**策略已经满足，不需要改代码**；是否进一步把它的默认翻成预览，是维护者的产品判断（成本 N = 1、C = 3，major）。
3. **方案 C 只对 `inbox revise` 值得考虑**，因为它是唯一替换已有内容的 `inbox` 动作；其余动作追加或改状态，增益小。
4. **把例外固化成守卫**（本 PR）：新增会写盘的子命令必须登记；登记为「写盘但无默认预览」的必须在本文有一行。这样「无预览写命令」清单不会再靠人记。

## 4. 若采用建议，各方案需要改什么、破坏谁（只列，不做）

**采用建议（保持现状 + 守卫）**：无命令改动，无调用方受影响。

**若维护者选择把 `case update` 改为默认预览（方案 B 的最小形态）**：

- 命令：`case.py update` 加 `--apply`，省略时返回预览；`case.py new` 是否同改另议（它不覆盖）。
- 受影响调用方：`case-workspaces.md:58`、`project-orchestrator` 的 `SKILL.md:139`（改 `SKILL.md` 受体积预算约束）、`project_real.py:581` 的运行时提示文本，以及依赖 `case.py update` 返回 `status: updated` 的 Agent 与脚本（旧调用会得到 `status: preview` 且未写盘）。
- 发布：插件 `project-orchestrator` major，片段与 `migrations.json` 需 `breaking`、`actions`、`user_action_required`；建议先发警告版本（省略 `--apply` 时仍写入并提示），再切换。

**若选择方案 C 对 `inbox revise`**：只新增 `--dry-run`，不改默认；无破坏。

**若选择方案 A**：改 `case new / update`、`inbox` 六个动作、`assets rebuild`；受影响调用方是 `nudge_text.py` 的 5 个注入模板、`opinion-manager` 的 `SKILL.md` 4 处与 `nudge.md` 4 处、`case-workspaces.md` 2 处、`SKILL.md:139`；`nudge hook` 需保留例外。插件 `opinion-manager`、`project-orchestrator`、`agent-pack` 均为 major。

## 5. 未确认与观察

- **`inbox gate --peek` 创建 `.opinion/.ask.lock`**：在临时项目里先 `inbox add` 再 `inbox gate --peek`，目录里多出一个空文件 `.ask.lock`，`ask-state.json` 未创建。`docs/write-commands.md` 写「`--peek` 只读，不创建任何文件」。未确认这是否有意（锁文件是并发保护）；本 PR 不改行为，只在 `DIRECT_WRITE_ACTIONS` 的理由里如实写出，由维护者决定改文档还是改代码。
- 本盘点只覆盖插件运行时命令；`scripts/` 下的发布工具与 `release/verify/` 不在范围内（`docs/write-commands.md` 同口径）。
- 「未发现会删除用户文件的命令」基于对写入点的读码与上述动作测试，不是对每个命令的穷举差分；`init_project.py` 的接管与刷新模式与 `agenthelm fix` 等有备份与回滚，已默认预览，本文未逐行复核其备份语义。
- 调用点计数来自基线 `grep`，不含用户自己的脚本与项目私有模板，实际破坏面可能更大。

## 6. 与测试守卫的关系

`tests/test_i18n_commands.py`：

- `HELP_ONLY_WRITES`：每个「仅帮助」命令声明写盘行为（`none` 或 `preview`）与说明，并与它的 `--help` 对账；直接写盘的命令必须移到 `DIRECT_WRITE`。
- `DIRECT_WRITE_ACTIONS`、`INBOX_READ_ONLY_ACTIONS`、`INBOX_PREVIEW_ACTIONS`：`opinion inbox` 的每个 `action` 必须登记，新增动作会失败；只读动作被实际运行并比较磁盘摘要。
- `OPT_IN_PREVIEW`：只有 `--dry-run` 没有 `--apply` 的命令必须登记。
- 本文的盘点行：`DIRECT_WRITE`、`DIRECT_WRITE_ACTIONS`、`OPT_IN_PREVIEW` 的每个登记名必须在本文表格第一列出现。
- `GuardTests`：对以上每条守卫构造违规输入，断言它会失败。

术语：Preview（预览）、Dry-run（演练，只验证与展示、不写入）、Hook（钩子，客户端在事件发生时调用的命令）、Case（事项，project-orchestrator 的工作单元）、Fingerprint（指纹，预览结果的摘要，用来确认「所批准的就是所执行的」）。
