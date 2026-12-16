# 版本与发布

功能分支从 `dev` 建立，PR 指向 `dev`。每个分支只增加独立命名的变更片段；各插件、内容包和套件的最终版本由发布命令统一计算。`main` 只承载已完成产物发布并经维护者确认的版本。

## 变更片段

`release/changes/<issue>-<slug>.json` 的例子：

```json
{
  "schema": 1,
  "summary": {"zh": "改善错误提示。", "en": "Improve error messages."},
  "changes": [{
    "scope": "agent-pack",
    "level": "patch",
    "actions": [],
    "user_action_required": [],
    "touches": [],
    "default_for_existing": "on",
    "template_changes": [],
    "contracts": []
  }],
  "suite": null
}
```

`scope` 为插件名或 `suite`（安装器、站点和发布工具）。`summary` 允许字符串或完整的 `zh`/`en` 对。等级为 `patch`、`minor`、`major`。插件 major 表示不兼容并需要用户动作，必须填写 `actions` 与 `user_action_required`；minor 是值得发布说明的新能力，patch 是兼容修复或小改进。与严格 SemVer 的差异是小能力可归 patch；下游 npm `^` 范围仍承诺不含破坏性变更。

声明沿用 `declaration: 2`：`actions` 是操作列表；`user_action_required` 为 `{"what":"操作", "session":"current|new"}` 的列表；`touches` 为用户项目路径或 Profile 字段；`default_for_existing` 为 `off|advisory|on`；`template_changes` 为 `{"path":"AGENTS.md", "class":"semantic|cosmetic"}` 的列表。语义模板变化作用于既有项目时必须有用户动作。路径应匹配内容包的来源路径或 `materializes` 路径，不能用无关路径占位。`contracts` 登记本次不兼容接口名，非空时必须声明 major；本轮登记 `agent-pack.native-sync`、`agent-pack.native-state` 和 `agent-pack.runtime-use`，见下文。

发布按每个插件全部片段的最高等级升一次；套件取最高等级，也可用片段 `suite` 调高。新增插件强制套件至少 minor，移除插件强制 major。内容包由匹配的 `template_changes` 独立计算：semantic 升 minor，cosmetic 升 patch，没有变化保持。新插件与新内容包从 `1.0.0` 起；功能分支添加的元数据版本为临时占位，发布器会覆盖。未变化插件保持版本。

## 原生同步和运行时切换接口

在提供模块顶层以 `INTERFACE_PROVIDES` 登记「全名、代号」，调用模块用 `INTERFACE_REQUIRES` 分别登记「全名、call/read/write、最低代号、最高代号」。两端都包含在范围内，代号为正整数。收据的 `STATE_SCHEMA` 描述磁盘格式，插件发行版由片段聚合得出，两者都不参与接口代号比较。具体调用点见 [接口版本与依赖范围设计](../docs/design/interface-versioning.md)。安装器伴随依赖与原生调用分开核对。

`agent-pack.runtime-use` 单独约束公开的 `runtime use`。命令行分派 `agenthelm.py:run_runtime` 调用同包 `agenthelm_runtime.py:main`，由 `use` 预览或切换。代号指执行命令的宿主。v6.17.0 认可已安装目标后可切换，第 2 代在预览和应用时核查兼容性与本地状态，见[回退限制和恢复](../plugins/agent-pack/references/project-compatibility.md#回退限制和恢复)。目标版本、项目首页和原生状态的契约各自判断。

用可信检出中的 `python3 -I scripts/release_interfaces.py <目录>` 静态核验解压目录、npm 的 runtime、已安装的运行时目录或独立 agent-pack 插件。无需目标的 Git 历史和发布目录。缺模块、缺声明、重复、未知或越界返回非零。检查器不导入目标代码，也不能证明实现行为或来源可信。改变确认、部分完成或归属语义时重放旧调用和收据，逐项审查调用方。

- 功能门禁核对新增片段，同时从正式基线核对整批契约。仅已核实的 v6.17.0 正式提交在发布比较中映射为三项第 1 代。已登记的正式基线直接读声明。安装副本不补默认值。首次接入前，单有消费要求不能发布。
- 在同一集成范围提交提供代号、消费范围、受影响的回归和对应提供方 major 片段。升代集合与 `contracts` 逐项一致。不得把同一接口报两次、删除或降级，也不能只靠调高插件等级补报。兼容片段的名单保持为空。单独调高套件等级不改变接口。
- 候选重读待发片段，正式版重读本轮归档，重算计划并核对已绑定源码和迁移。旧宿主显示 `summary` 和 `actions`。把适用条件和最重要的升级提示放在不兼容摘要开头，窗口外只剩最多 80 字符。对每个 major 明列操作和 `user_action_required` 中的 `what`、`session`，不能借用同批兼容片段的操作。迁移汇总继续沿用原格式。

### 同一升代的补充动作

一个接口在同一批次只由提供方的一个 major 片段用 `contracts` 登记。若该升代另有必须单列的破坏性动作，提供方可新增 major 片段，保留 `contracts: []`，在同一条 `changes` 记录里填写 `supplement`。补充必须自带 `actions` 和明确 `what`、`session` 的 `user_action_required`。仅有补充无法升代。

- `contract` 填主登记中的接口全名，`generation` 填本次实际提供的整数代号。相对正式基线必须发生真实升代。允许主登记已在功能起点中，禁止借用历史、其他插件或另一代的登记。每个接口本批最多补充一次。
- `lead` 是该插件本批的升级提示，多个补充须一致。用单行中文概括所有主要风险，最多 79 字符，为窗口外的省略号留一位。完整说明仍保留所有摘要和动作。旧宿主只从 `actions` 读取操作，关键参数和适用条件要放在这里。
- 可选的 `clarifies` 逐字引用同一插件本批早期片段的 `summary`（`zh` 和 `en`）。只能匹配唯一一条没有动作、用户操作、触及路径或模板变化的 patch。生成的迁移说明与变更日志会标明早期措辞已被补充修订，保留原文和原片段。

例如 `agent-pack.native-sync` 第 2 代仅对真实冲突替换新增摘要确认。已预览的脚本保留原授权，提交时多传 `--expect-plan` 或 `expectPlan`。原先直接替换的脚本多做一次预览。常规受管更新不加步骤，旧记录的 `--verify-legacy` 核实和摘要要求不变。

**Additional actions for an interface upgrade.** Register the upgrade once in the provider’s own major fragment. A separate major with empty `contracts` may reference that registration via `supplement.contract` and the actual new `supplement.generation`. Give it its own actions and required user steps. Each interface allows one such reference within the same release. Use the same single-line `lead` of at most 79 characters across supplements to cover all major risks. An optional `clarifies` quotes one earlier bilingual summary from an action-free patch in the same scope. Generated notes retain that text with its revised status. The migration format stays unchanged.

For native sync generation 2, keep replacement permission and pass the reviewed digest with `--expect-plan` or `expectPlan` for actual conflicts. Direct replacements need one extra preview. Routine managed updates and existing `--verify-legacy` checks are unchanged.

## 两道门禁

- 功能 PR：`python3 scripts/release_meta.py check-changes --base origin/dev`。发布内容须有本次新增且合法的对应 scope 片段；既有版本、摘要与派生文件保持基线值。历史记录、已有片段不可改。测试与 CI 配置本身不要求插件升版。
- 发布提交：`python3 scripts/release_meta.py check-release --since vX.Y.Z [--tag vA.B.C]`。检查派生文件、摘要、迁移声明、CHANGELOG、生成计划及 tag 一致。正式与候选共用门禁。

CI 由 `scripts/ci_gate.py` 读取 GitHub 原始事件：普通 PR 取 `merge-base(base.sha, head.sha)`，在临时 worktree 检查真实 PR head，避免将上游新增内容或合成 merge 的内容算给该 PR；`release/v<套件版本>` 向 `dev` 的 PR 使用发布门禁，普通功能分支不能向 `main` 提 PR，发布 head 还必须包含当前 `main` base，使推进可快进。`dev` 的普通 push 检查事件里的完整 `before → after`，不以 `HEAD` 自比；包含候选计划或正式归档计划变化的发布准备 push 使用发布门禁。普通 `dev` / 功能 push 的缺失或全零基线明确失败，需要提供可审查的初始集成基线。首次创建 `release/*` 分支可接受全零 `before`，因其校验完整发布状态；缺失/未知的提交 SHA 仍拒绝。`release/*` 与 `main` push 也运行严格发布门禁。

CI 的各套件和升级矩阵在 Python 设置成功且任务未取消时分别运行；前一个门禁或测试失败仍收集后续结果，任务最终仍为失败，不使用 `continue-on-error`。

功能 PR 的模板内容可与冻结的旧摘要不同；应在临时副本里运行发布生成后验证发布门禁。不要把该验证产生的发布载体提交进功能 PR。普通测试仍检查清单版本与文件内容的一致性；修改模板的分支应使用发布预演副本运行完整测试。

## 唯一基线与载体

基线是最后一个正式 tag 的 BOM（历史 `latest.json` 的插件/内容包版本加 `index.json` 的套件版本）；RC 不移动基线。工具默认选最高正式 SemVer tag，并确认它已进入当前历史。兼容过去 `dev → main` 的同树合并 tag：tag 的同树父提交在当前历史中也可使用；其他未集成的正式 tag 会提示先把 `main` 合回 `dev`。当前只支持一个发布队列：正式 tag 在发布分支上出现后，到完成 npm 批准、推进 `main` 并合回 `dev` 之前，新的 `dev` 发布计划会被未集成基线阻止。此时应完成当前发布；不要并行开启下一次发布或创建占用正式版本号的试验 tag。可用 `--base` 显式选择已审查的正式基线。

纯函数 `release_model.plan` 的输入只有基线、全部片段、当前组件清单、日期和可选调高记录；排序、最高等级合并及输出均确定。重复预演或 RC 重新生成不会累加版本。计划的 `source_files` 绑定当前 Git 跟踪及非忽略文件的 SHA-256、执行位和软链目标，覆盖实际源码和二进制资产。版本清单中仅规范化由发布器写入的版本、日期、内容摘要字段；站点仅规范化 Release 版本和更新日期；派生市场/版本清单、迁移汇总、CHANGELOG、候选计划、变更片段与发布历史排除，避免自引用。发布门禁会拒绝生成计划之后的源码变化；只重算版本不能更新这份绑定。修改发布源码后必须重新审查并生成发布计划。日期可用 `--date YYYY-MM-DD` 固定。发布者可传 `--overrides file.json`（如 `{"agent-pack":{"level":"minor","reason":"影响面扩大"}}`），只可调高，原因保存在发布计划里。

载体注册表由 `release_workflow.version_fields` 与 `release_files` 实现：

| 事实 | 生成载体 |
| --- | --- |
| 插件版本 | 各 `plugin.json`、`.codex-plugin/plugin.json`、Skill `skill.json`、`index.json.skills`、市场清单、`latest.json` |
| 内容包版本与摘要 | 各 `content.json`、`latest.json` |
| 套件版本与日期 | `index.json.plugin.version` / `site.updated_at`、CLI `package.json`、站点 Release 徽标与页脚 |
| 初始化器版本 | 运行时读取自身插件 `plugin.json`，不再复制常量 |
| 迁移汇总 | `release/history/**/migrations.json` 加候选计划的迁移条目，生成 `release/migrations.json` 与 `latest.json.migrations` |
| 发布说明 | 当前计划生成的 CHANGELOG 标记段；正式发布计划与片段归档在 `release/history/<套件版本>/` |

既有手写迁移一次性原样导入 `release/history/legacy/migrations.json`。汇总不是第二个可编辑来源。`latest.json` 只对最近 2 个套件版本携带迁移全文（窗口），全量历史仍在 `release/migrations.json`（Pages 同发布，内容不变）。规则：

- **窗口**：`release/history/<X.Y.Z>/` 目录里版本最高的 2 个；`legacy` 与更早的目录整体在窗口外。待发布的 `release/candidate.json` 算最新的一个窗口版本，因此候选只占 1 个已归档版本的位置（重复生成候选结果相同；候选转正式归档后窗口不变）。窗口只读 `release/history/` 与候选文件，不读 git tag，解压的 tarball 里结果相同。
- **降级**：窗口外条目只留 `plugin/from/to/change_kind/breaking/date`；其中 `breaking` 条目另留不超过 80 字符的 `summary` 并清空 `actions`。不删除任何条目，不兼容条目数不减。老版本客户端因此仍显示“不兼容”与一句话，只是不再列出操作清单。
- **`migrations_window`**：`{"schema": 1, "floor": {插件: 版本}, "full": "release/migrations.json"}`。`floor[插件]` 是该插件窗口外条目的最大 `to`：当前版本低于它的客户端（agent-pack 6.15.0 起）按需取全文，取不到时明确提示并按可能不兼容处理；没有窗口外条目的插件没有 `floor`。
- **门禁**：`since_problems`、`migration_problems`、`check-release` 仍读全量；`release_meta.py` 比对 `latest.json` 与窗口化生成物，手改 `migrations` 或 `migrations_window` 会报 `latest.json: migrations differ …`。功能 PR 不改 `latest.json`，它在候选生成时随发布提交更新。
- **手工恢复**：`latest.json` 被改坏或需要核对时运行 `python3 scripts/release_meta.py --write` 重新生成（`release/migrations.json` 同步重写，二者都不是可编辑来源）；要读完整历史直接看 `release/migrations.json`。扩大窗口只需调大 `release_workflow.WINDOW_VERSIONS`（不小于版本目录数时 `floor` 为空，所有条目带全文），这是套件变更，需要片段并经候选生成。

## 候选发布

1. 先提交所有功能片段，工作区和暂存区必须干净。运行 `python3 scripts/release_meta.py release plan --explain`，审查所有版本和声明。
2. 在 `dev` 上运行 `python3 scripts/release_meta.py release --candidate --apply`，只生成一个本地发布提交。失败会恢复本次修改；不自动 tag、不自动 push。候选保留原片段，可继续叠加修复片段并重新生成。
3. 审查并推送提交后，由维护者打 `v<套件版本>-rc.N` 并推送。工作流生成 GitHub pre-release 与 npm `next` 暂存。按候选验收表实机验证。

## 正式发布：先产物，后推进 main

1. 在 `dev` 运行 `release plan --explain`，从 `dev` 切出 `release/v<计划套件版本>`。确认 `main` 可快进到该分支（必要时先把 `main` 合回 `dev`）。
2. 运行 `python3 scripts/release_meta.py release --apply`。工具写完全部载体、生成迁移与发布段、把片段归档并从待发布目录移除，再校验门禁，最后产生一个本地发布提交。审查 diff 与测试，不自动 tag 或 push。
3. 维护者推送发布分支并在顶端打 `v<套件版本>`。`release.yml` 必须确认 tag 与该分支顶端相同，且 `main` 是其祖先；运行测试/发布门禁，生成 tarball 与 SHA-256 `release.json`，创建 GitHub Release，并暂存 npm。此时 `main` 未变化。
4. 维护者在 npmjs.com 用 2FA 批准暂存版本，确认 GitHub Release 与 npm 均可用。
5. 维护者将 `main` **快进**到已验证 tag：`git push origin v<套件版本>:main`（不得强推）；该 push 触发 Pages，此时 Release 已可附加到 `latest.json`。维护者须配置 GitHub 分支保护，禁止普通功能 PR 改 `main`；本工具不修改仓库权限或规则。
6. 把 `main` 合回 `dev`，保证正式基线已集成。

**promote 干跑工作流**：`.github/workflows/promote.yml`（仅 `workflow_dispatch`，输入 `tag`）在第 5 步之前可选运行，只读检查并输出结果，不推送、不打 tag、不分派其他工作流。检查项：tag 为正式 `vX.Y.Z` 且等于套件版本；tag 提交等于 `origin/release/vX.Y.Z` 顶端；`main` 可快进（已相等则报告空操作）；该提交上 `tests.yml` 的 `release/*` push 运行成功；GitHub Release 存在且 `release.json` 的提交一致；npm 已有该版本。任一项失败则作业失败并给出实际值与期望值。检查逻辑在 `scripts/promote_check.py`。工作流文件进入 `main` 后才能分派。通过后真正的 promote 仍是手动 `git push origin v<套件版本>:main`，步骤本身不变。设计见 `docs/design/release-hardening.md`。

发布失败且尚未推进 `main`：客户端不变；修复并使用下一个 patch 版本，已推送 tag 不移动、不删除。推进后出错：向前发布修复并按需要 `npm deprecate`，不强推 `main`。npm 的人工批准尚未完成时，发布停在产物已暂存的状态，不推进 `main`。热修复从 `main` 创建 `release/vX.Y.Z`，沿用片段和同一流程，之后合回 `dev`；目前只支持一个正式主线。

## 工具失效时

所有生成文件均为普通 JSON / Markdown。可依据片段手工改载体和历史记录，再运行兼容的 `python3 scripts/release_meta.py --write` 与 `check-release` 验证；不要绕过同一个发布门禁。正式发布需有可审查的 `release/history/<版本>/plan.json`。首次三次正式发布后复盘手改载体数、耗时和发布 diff；未达到零手改或维护成本过大时，应简化实现。登记接口与迁移窗口按本文独立校验，其他接口需按实际依赖另行设计。

自动化验证在临时 Git 仓库演练多个片段并行、确定性版本、候选重复生成、正式归档与失败回滚。真实 GitHub Release/npm 暂存/2FA/Pages/保护规则需维护者在实际发布时验收，本 PR 不执行这些外部动作。
