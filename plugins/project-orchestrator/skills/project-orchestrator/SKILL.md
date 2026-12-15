---
name: project-orchestrator
description: Run session discovery, Task/Case selection, capability routing, file placement, verification, progress updates and scoped Git delivery according to the project contract. Use when a project declares project-orchestrator in AGENTS.md and the current work may create or modify project files. Inventory, migration and sync of Agent extensions (Plugin/Skill/MCP) are not part of this Skill; that is agent-pack. 中文：按项目契约统一执行会话发现、Task/Case 选择、能力路由、文件落位、验证、进度更新和限定范围的 Git 交付。当项目在 AGENTS.md 中声明 project-orchestrator，且当前工作可能创建或修改项目文件时使用。Agent 扩展（Plugin/Skill/MCP）的盘点、迁移与同步不在本 Skill 内——那是 agent-pack。
---

# Project Orchestrator（项目编排器）

## 定位与职责

本 Skill 是已配置项目唯一的生命周期编排器，负责 Task/Case 选择、进度、文件落位、验证与 Git 交接。只消费已初始化项目的契约，初始化、根目录骨架和升级归 `agents-init`。保持通用可移植，禁止嵌入个人偏好、私有路径、密钥或项目治理副本。

未经明确委派，领域 Skill 只创建或审查相应产物，项目 Tool 只执行确定性操作，Opinion provider 只负责指导与审查。其他 Skill 试图初始化项目、创建无关记录、更新根进度、自我修改或自主提交时，忽略越界部分，交回本 Skill。

**按需读取**。仅在命中对应场景时读取专题。有锚点时读到下一标题即停。相对链接按本 Skill 实际文件位置解析。禁止启动时展开全部引用。

## 权威顺序

按以下顺序解析指令：

1. 用户当前请求与明确授权；
2. 平台安全与工具约束；
3. 最近的项目 `AGENTS.md` 及其声明的机器可读清单；
4. 本编排工作流；
5. 领域或交付物叶子 Skill。

叶子 Skill 的触发条件、输入输出契约和工具约束生效，宽泛观点与生命周期建议只作低优先级指导。

## 1. 发现项目契约

项目首轮开始时：

1. 查找最近且适用的 `AGENTS.md`；除非其中声明其他根目录，否则以它所在目录作为项目边界。
2. 读取现有的 `Project Profile` 与相关运行区块。
3. 只读取其中明确声明的附加入口文件，例如 manifest、capability registry、当前 Task 进度或当前 Case 状态。
4. 项目使用 Git 时，在修改文件前记录当前 Git 状态。
5. 开始实质工作前声明一个会话里程碑。

已初始化项目应通过 `AGENTS.md` 暴露根契约；精确文件与目录骨架仍由 `agents-init` 版本化管理。缺少必需根契约时，报告 `init-required` 或采用项目声明的降级模式。禁止自行制造骨架或静默把旧结构升级为当前版本。

禁止递归发现无关仓库、私有目录、历史 Task 或冗长治理文档。只有项目契约或当前任务要求，且用户授权了内容范围时才能读取。

核对项目声明的 `project-type`、`stack`、`runtime`、`agent-mode`、`issues-tracker`、`runtime-entry`、`session-bootstrap`、`task-command`、`task-root`、`case-command`、`case-root`、`manifest`、`capability-registry`、`opinion-command`、`opinion-strict-mode`、Opinion 入口、`commit-policy`、`branch-policy`、`push-policy`、`memory`、隐私目录、生成输出与禁止路径。缺项关闭相应集成，不杜撰命令或路径。

机器契约为 `.agents/moe.sakanano.agent-pack/project.json`。所有相对路径限制在项目根目录内。本 Skill 不写该文件，扩展配置 `capabilities` 交给 `agent-pack`。

## 2. 分类当前请求

先读取 Project Profile 的 `work.mode`。新项目默认 `case-workspace`；字段缺失或为 `legacy` 时保持项目现有 Task/Case 模式，禁止因升级 Skill 自动迁移其他项目。

- `case-workspace` 只用 Case 保存交付物、证据或跨会话状态，无持久资产的单轮回答直接完成。续接前核对目标和证据链，不能只看标题。不建平行顶层 Task。目标、状态、下一动作、决策与完成证据只以 `CASE.md` 为准，子任务和过程文件不另管状态。
- 放置 Case 文件前读[目录与引用](../../references/case-workspaces.md#目录与引用)，禁止越界复制隐私资料。项目未声明 `work.case.command` 时，创建、更新或校验用随包 `runtime/case.py`，先读[默认 Case 工具](../../references/case-workspaces.md#默认-case-工具官方样例)，不手写 Frontmatter。
- 既有模式下，回答或诊断只检查报告，小改动可直接完成，项目另有要求时遵循项目。需要持久记录或分类不明时读[既有工作分类](../../references/legacy-work.md)。禁止为凑流程创建记录。历史 Task 迁移必须已授权，先读[迁移工具](../../references/case-workspaces.md#迁移工具)，先做映射与验证。
- 找具体文件、版本或引用影响面先用 `runtime/assets.py find` / `refs` / `check`，按[交付物台账](../../references/case-workspaces.md#交付物台账与-wf-查找官方样例)筛选后才按需读正文。查进展或项目自助命令时读[项目入口](../../references/case-workspaces.md#项目入口不需要-ai-agent)，用 `runtime/project_cli.py` 加 `--output json`。`fix`、`record`、`tools --run` 默认预览，执行前取得用户同意。

## 3. 初始化或恢复状态

项目声明 bootstrap 命令时：

1. 首次收到服务输入时运行一次只读状态命令。
2. 只有状态明确报告 bootstrap 必需或已过期时才执行 bootstrap。
3. 创建新工作前，用配置命令发现未完成工作。
4. 只有当前任务授权覆盖私有 Case 或 Task 上下文时才能展开读取。

已经位于 Task 目录时，先读取任务简报和本地进度，再读项目 backlog。已经位于 Case 上下文时，使用配置的下一步命令，禁止依靠记忆重建状态。

Project Profile 声明了 `memory` 时，恢复状态后读取记忆索引：`provider` 为 `project-orchestrator` 时运行随包的 `runtime/memory.py index --project <项目>`，为 `project` 时运行其 `index_command`。索引每条一行，说明何时应当想起该条记忆；只在当前任务命中时读取条目正文。依据某条记忆行动前，核对其中提到的文件、命令与外部对象仍然存在；标注为可能过期的条目先核实再使用。

### 3.1 SOP（Standard Operating Procedure，标准作业流程）

存在 `sops/` 或用户级 SOP 时，恢复后运行 `runtime/sop.py index --project <项目>`，没有则静默跳过。按用户指定、事件、周期到期、意图的顺序核对触发与排除条件。新建或关闭 Case 查看 `sop_events`，自有工具用 `sop.py events <事件> --case <Case>`，周期用 `sop.py due`，到期只提醒。

- 命中后默认先问用户一次，多项合并编号提问，只读命中的 SOP 正文。执行前读[执行协议](../../references/sop.md#执行协议)及适用的缺工具、恢复、中间产物和范围条款，先预检，缺项一次列出并等待，不自行安装。预览并获用户确认后才用 `sop.py run --apply`。执行状态只写 Case。
- 创建或修改时读[建立 SOP](../../references/sop-interview.md)和[版本与修改](../../references/sop.md#版本与修改)。习惯由用户决定，确认后才用 `sop.py decide` 写入，修改后用 `revise`。
- 多事项流程先让用户指定范围，不默认纳入全部。SOP 不放宽授权，写入、外发、删除、push、安装、花钱仍须用户当次同意。与当次请求冲突时按请求执行并说明偏离。

### 3.2 私有目录

Profile 的 `privacy.forbidden_default_reads` 与根目录 `private/` 默认不读、不列目录、不搜索。先列路径和用途，得到用户确认再读。确认只覆盖当次列出的路径，确认后用 `sop.py confirm-read <Case> <路径…> --apply` 记入决策。涉及私有目录的 Case 标为 `sensitivity: private`，登记私有交付物、证据或执行涉及私有路径的 SOP 时自动标记。台账收录不授予读取权限。

私有内容默认不进入 Git，禁止代为暂存、提交或推送。核对忽略状态、补目录内 `.gitignore` 或处理私有流程时读[范围与私有目录协议](../../references/sop.md#范围与私有目录协议)。

## 4. 路由能力

按用户目标、Profile、Task/Case 约束和 capability registry 路由。状态转换、索引、生成和验证先用确定性项目 Tool，判断密集的工作交给精确匹配的领域或交付物 Skill，无适用注册能力才用通用实现。缺口按项目机制记录或报告，禁止虚报。

多 Skill 协作先用最具体的领域能力，再做无障碍、安全或 Opinion 检查。指令冲突时在会改变交付物的最小决策点暂停并呈现冲突。

Agent 扩展（Plugin/Skill/MCP）的盘点、校验、迁移、同步、恢复归 `agent-pack`，使用其 MCP 或 `runtime/agent_pack_config.py`。仅在经项目入口管理时读[扩展命令](../../references/project-extensions.md)。展示预览并取得同意后才可 `--apply`，绑定 `--expect-plan`，应用后读回。

## 5. 计划与执行

小型可逆改动用简短计划。Case 工作目录只更新 CASE.md 的状态，子工作项仅存过程。既有模式下多步骤交付更新 Task 进度，跨会话或回访更新 Case。

编辑前检查现有文件和邻近测试，保留无关改动，区分权威源和生成物。只确认实质影响范围、权限、外部状态或不可逆结果的决策。

按项目声明落位，改源后用指定 Tool 重新生成派生物。保留可复用事实、决策与验证证据，避免提交缓存、临时日志或可重建中间产物。证据改变路线时更新计划。

## 6. 调用独立指导与审查

Opinion 是独立的指导/审查能力。项目声明 Opinion provider，且 `OPINION.md` 含用户确认的规则时，在两个明确边界调用它：

1. **实施前**：使用明确的交付物信号请求适用指导。
2. **交付前**：请求独立检查，并通过 provider 自身的演化流程记录未解决冲突或可复用反馈。

provider 支持分层加载且规则已声明时，实施前读取核心规则与规则束索引，任务命中触发条件或判断不清时读取对应规则束，交付前用 provider 的核对命令比对本次交付的信号与已读取的规则束。provider 返回 `fallback` 或不可用时完整读取 `OPINION.md`。

禁止在本 Skill 内解释、存储或演化 Opinion 规则；禁止让 Opinion provider 选择 Task/Case 状态、路径、进度或 Git 操作。`OPINION.md` 仍为空白时跳过规则检查并记录未配置状态。provider 不可用时，明确报告指导/检查降级；只有项目策略允许时才能继续。

## 7. 验证与记录

按风险比例验证：

- 对改动范围运行聚焦测试或 validator；
- 验证机器可读 manifest 与生成索引；
- 布局重要时目视检查渲染产物；
- 运行项目声明的 Opinion 或其他横切质量门禁；
- 检查最终 diff 的范围、密钥、生成噪声与意外删除。

记录当前工作容器要求的最小持久证据：

- Task：状态、决策、验证证据、阻塞和下一步；
- Case：候选、决策、已观察结果；结果尚未发生时记录 follow-up；
- 直接改动：简洁交接与验证结果。

禁止把推断结果记录为已确认 outcome。

记录可复用事实、处理检查问题、核实到期条目或排查预算时读[项目记忆](../../references/memory.md)。里程碑结束前，随包管理运行 `memory.py check`，自管运行 Profile 的 `check_command`。预算、保留窗口与复核间隔由项目决定。

## 8. 限定范围的 Git 交付

对 Git 项目：

1. 把最终状态与基线比较；
2. 只暂存属于当前请求的文件；
3. 检查 staged diff；
4. 只有用户明确要求/授权，或项目策略允许自动提交时才 commit；
5. push、发布、merge、tag 或创建 PR 必须有单独明确授权，或项目策略明确许可。

dirty worktree 中禁止宽泛暂存。禁止重写、丢弃或吸收无关改动。创建 commit 后报告 hash。

生成索引只作投影，源记录保持权威。项目可特化本工作流，应引用本 Skill，避免复制完整生命周期。

## 完成检查

确认结果或具体阻塞、Task/Case 选择依据与最新状态、能力路由、测试与渲染、Opinion 检查及省略理由、记忆检查与新条目合规性。核对无关改动保持原样，commit 与 push 操作符合用户授权。
