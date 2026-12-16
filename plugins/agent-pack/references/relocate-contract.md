# `agenthelm relocate` 契约（schema_version 1）

English: [relocate-contract.en.md](relocate-contract.en.md) · [项目开关](control.md)

```
agenthelm relocate <ref> --to <客户端>:<作用域> [--mode copy|link] [--project 目录] [--allow-widen] [--keep-source]
                   [--confirm-project-content] [--output json|text] [--lang zh|en|auto]
                   [--apply --expect-plan <plan_digest>]
```

处理 Skill 与 MCP（见下），Skill 的 `<ref>` 取 `agenthelm inventory` 的 `skills[].ref`（`skill:<名>@<客户端>:<作用域>`，主存储之外带 `#agents`）。**默认预览，零写入**；`--apply` 必须同时带预览给出的 `--expect-plan`，重新计算的 `plan_digest` 与之不同就拒绝（退出码 1，不写任何文件）。退出码：0 成功或预览无阻止项；1 有阻止项、指纹不一致或写入失败；2 参数错误。只支持 macOS 与 Linux。

## 目标存储

`claude:user` → `~/.claude/skills`；`claude:project` → `<项目>/.claude/skills`；`codex:user` → `~/.agents/skills`；`codex:project` 与 `cursor:project` → `<项目>/.agents/skills`；`cursor:user` → `~/.cursor/skills`。源已在目标客户端原生读取的存储里时，`plan.status` 为 `native`，零写入。

## 规则

- **绝不覆盖**：目标已有同名条目 → `blocked: target-exists-identical|target-exists-different`，不改名、不合并。
- **复制与链接**：跨作用域（家目录 ↔ 项目）一律复制（`--mode link` 被 `link-cross-scope` 阻止）。同一作用域内 `--mode link` 建相对符号链接，并隐含保留源。路径含 iCloud / Dropbox / OneDrive 等同步盘目录名（启发式）时降级为复制，`warnings` 含 `sync-folder-demoted`，最后一步 `promise` 为 `cannot-promise`。
- **源的处置**：默认校验通过后归档源到 `~/.agent-pack/recovery/<时间戳>-relocate-<名>/skills/<名>`（归档是移动，不是删除；目录布局与 `reconcile --retire-skill` 的恢复目录相同：`<时间戳>-<标签>/skills/<名>`，测试断言两者一致）；`--keep-source` 复制并保留源。结果给出 `recovery_dir` 与手工恢复的单行 `mv` 步骤，迁移使用手工恢复。
- **写入顺序与回滚**：恢复目录（0700）→ 同目录临时名复制 → 读回校验（逐文件相对路径与内容摘要，`SKILL.md` 摘要与源一致）→ 重命名到位 → 归档源。失败后仅清理本次创建且未被外部修改的目标，尝试移回归档源，保留恢复目录。目录内指向目录外的符号链接 → `source-has-external-symlink`。
- **放宽**（项目级 → 用户级）需要 `--allow-widen`，`direction: "widen"`，文本预览在终端里标红。
- **进入项目仓库**（用户级 → 项目级）：`confirmations` 列出「将进入项目目录，可能被提交到版本库」，`--apply` 还必须带 `--confirm-project-content`；许可证与是否含私有内容由使用者判断，工具不判断。
- 证据不是 `file` 的源（目录损坏、`SKILL.md` 过大）只读：`source-not-file-evidence`。其他种类：`unsupported-kind`。

## MCP 条目（`mcp:<名>@claude:<user|local|project>`）

`<ref>` 取 `mcps[].ref`；`--to claude:user|local|project`（`project` 即项目 `.mcp.json`）。同一套外壳（预览、`plan_digest`、`--expect-plan`、`blocked`、`promise`）；写入复用 Claude sync 的 local 与 `.mcp.json` 读写助手，实现在 `agent_pack_mcp_move.py`。`plan.kind` 为 `mcp`，`source.managed` 表示 agent-pack 的 state 是否记录了归属，`plan.manual[]` 在未受管时给手工命令。

- **只复制，绝不覆盖**：目标同名条目 → `target-exists-identical|different`（比整条条目的哈希，只说相同或不同，不显示值）。`--mode link` → `link-unsupported`。
- **方向**：`user` 比 `local`/`project` 宽；放宽（→ `user`）需 `--allow-widen`，预览标红；`local` ↔ `project` 为 `same`。目标为 `project` 时 `--apply` 还须 `--confirm-project-content`（条目会进入版本库）。
- **进入 `.mcp.json` 的限制**：含内联密钥值 → `inline-secret-in-project-file`（改成 `${VAR}` 引用后再迁，工具不改写条目）；含本机路径 → `machine-specific-in-project-file`。客户端 `project_write_supported` 为假 → `project-write-unsupported`；跨客户端 → `cross-client-unsupported`。
- **源的处置**要求项目 ID、包名、作用域和条目摘要唯一匹配。旧记录、竞争归属和过期记录不能授权移除。未受管条目保留并给出手工命令。受管迁移先备份原配置和归属，写入并读回目标，再移除源、更新归属。同文件的不同段也分步校验。恢复目录权限 0700，备份和退役片段 `mcp/<名>@<作用域>.json` 权限 0600。
- 恢复：迁移使用手工恢复；结果的 `restore[]` 给手工放回片段或整份还原备份的步骤（后者会丢掉之后对该文件的其他改动）。
- 输出、`relocate.json` 与计划里只有名字、作用域、路径与 16 位条目摘要，没有 env 值、headers 或令牌；配置备份和片段可能包含凭据，请仅在本机受保护位置保管。
- 项目 Profile 的 `mcp_scope` 与目标作用域不一致时 `warnings` 含 `declaration-differs`（下次 sync 会按声明处理）。

## 影响面（`plan.impact`）

Skill 与 MCP 的预览都新增键 `impact`：源（`retire_source` 为真时被归档）与目标（新增的副本）一起计算，目标存储被多个客户端共读时每个读者各有一行（`gained`）。`--keep-source` 时没有被归档的条目，只有 `gained` 与 `other-machines-lose-it`；`native`（零写入）与被阻止的计划没有 `impact`。项目级迁到用户级时 `scope_notes` 含 `other-machines-lose-it`，警告 `impact-other-machines` 提示「若该条目随项目仓库同步，其他机器上的该项目不再带有它」，工具不检查它是否已提交。其余键、取值与警告码与 `agenthelm dedupe` 契约的「影响面」一节相同（该节是字段说明的权威来源）。`plan_digest` 含 `impact`，与界面语言无关；`status` 不因影响面改变。

## JSON

`{schema_version, command: "relocate", mode: "preview"|"apply", plan, applied}`。`plan`：`ref`、`kind`、`source`、`target`、`mode`、`retire_source`、`direction`（`narrow|same|widen`）、`status`（`ready|blocked|native`）、`steps[{id,action,promise,...}]`、`blocked[{code,message,...}]`、`warnings[{code,message}]`、`confirmations[{id,text,flag}]`、`recovery_base`、`plan_digest`、`next.apply`。`promise`：`certain`（文件级事实）、`best-effort`（需重启客户端或重新进入项目才能确认出现）、`cannot-promise`（工具只保证文件改动，不保证客户端行为）。`plan_digest` 与界面语言无关（不含 `message` / `text`）。`applied.status`：`applied|rolled-back|partial|refused|native`。键只追加；输出不含文件内容，只有名字、路径（`~` 与 `<project>` 缩写）与摘要。

## 写入保护

Skill 归档前请检查 `plan.routes[]` 中所选项目的 Opinion 引用。归档时使用移动前的快照复核路由，无法确认时阻止退役。

预览绑定路径、内容、权限和恢复位置。生成来源和不安全的链接需手工核实。恢复目录必须在项目外，Skill 归档需在同一文件系统内移动。失败后逐项尝试回退，出现 `partial` 时核对 `restored`、`unrestored` 和 `recovery_dir`。请保留外部改动，确认后续修改后再考虑整份还原。

项目内 Skill 存储的父目录可以是指向项目内真实目录的链接。预览绑定链接与实际位置，归档和恢复核对该实际目录的身份及内容。越界或中途改指时停止操作。

显式选择非默认驱动的 Skill 时，路由检查同时读取该驱动和默认驱动的静态存储。预览请核对 `routes` 中命中的规则。无法读取规则、归属记录冲突或路径越界时禁止归档。
