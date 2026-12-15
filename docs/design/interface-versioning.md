# 插件接口版本与依赖范围检查

**升级前要核对谁提供接口、哪些模块实际使用它，以及旧调用方需要做什么。** 6.18 原计划以扩展功能为主。核对 6.17 的安装记录和旧调用后，发现原生冲突替换、历史归属判断和显式回退都可能改变既有操作。7.0 待审方案将三项行为分别登记为第 2 代接口。套件版本由发布计划推导，尚未冻结或发布。

[产品精简设计](./r2-convergence.md)提出了插件升主版本的前置检查。下文给出本次接口边界、检查方法和升级对照。等级和发布规则以[版本与发布门禁](../../release/VERSIONING.md#原生同步和运行时切换接口)为准。命令弃用有独立条件，例如 `agenthelm doctor` 仍可用，移除版本未定。

## 1. 提供方与实际调用方

三项接口均由 `agent-pack` 提供。原生同步仅适用于驱动声明 `native-package` 的路径，本次对应 Claude Code。MCP（Model Context Protocol，模型上下文协议）工具与命令行复用原生操作，传输协议单独演进。

| 接口 | 提供模块 | 影响范围 |
| --- | --- | --- |
| `agent-pack.native-sync` | [agent_pack_native_package.py](../../plugins/agent-pack/runtime/agent_pack_native_package.py) | 同步、协调、计划确认和部分完成 |
| `agent-pack.native-state` | 同一原生包模块 | 收据解释、授权证据、迁移和写回 |
| `agent-pack.runtime-use` | [agenthelm_runtime.py](../../plugins/agent-pack/runtime/agenthelm_runtime.py) | 执行 `runtime use` 的宿主如何预览和切换 |

[模块职责和运行入口](../../plugins/agent-pack/runtime/agent_pack_interfaces.py#L20-L41)独立列出必需的消费声明。按「模块、接口、用途」计数，本次共有 **3 + 4 × 2 + 2 = 13 项**。

- **调用 `call`。** [agent_pack_config.py](../../plugins/agent-pack/runtime/agent_pack_config.py) 和 [mcp_server.py](../../plugins/agent-pack/runtime/mcp_server.py) 各要求第 2 代原生同步。[agenthelm.py](../../plugins/agent-pack/runtime/agenthelm.py) 要求第 2 代运行时切换。
- **读写 `read` 和 `write`。** 原生包、[迁移与去重](../../plugins/agent-pack/runtime/agent_pack_mcp_move.py)、[旧记录升级](../../plugins/agent-pack/runtime/agent_pack_native_upgrade.py)和[归属记录](../../plugins/agent-pack/runtime/agent_pack_native_ownership.py)四个模块各要求第 2 代读、写能力。核查范围包括 `publish` 写回，不能只看预览入口。
- **只读 `read`。** [盘点](../../plugins/agent-pack/runtime/agent_pack_inventory.py)和[范围影响提示](../../plugins/agent-pack/runtime/agent_pack_sync_scope.py)只使用两代都能解释的状态，接受第 1 至 2 代。未知归属不能作为写入依据。

项目菜单修改声明并提示同步，项目级 `control` 有独立授权。市场伴随安装、读取插件版本或导入通用工具本身都不足以证明调用了上述接口。其他插件按各自实际变化评估。

## 2. 静态声明与执行时核对

提供模块以 `INTERFACE_PROVIDES` 声明接口全名与代号。每项消费以 `INTERFACE_REQUIRES` 声明全名、用途、最低和最高代号。例如原生包同时提供两个接口，又需读写归属。

```python
INTERFACE_PROVIDES = (("agent-pack.native-sync", 2), ("agent-pack.native-state", 2))
INTERFACE_REQUIRES = (("agent-pack.native-state", "read", 2, 2),
                      ("agent-pack.native-state", "write", 2, 2))
```

提供代号必须落在消费范围内，含两个端点。接口名前缀与插件名一致，每项接口只有一个提供方，同一模块不能重复声明相同用途。代号须为正整数，拒绝布尔值、范围倒置、未知接口、缺项和越界。

1. **检查分发内容。** 在可信检出中运行 `python3 -I scripts/release_interfaces.py <目录>`。[检查器](../../scripts/release_interfaces.py#L34)静态解析顶层字面量，不导入目标代码。分别核对解压归档、[npm 运行时](../../packages/cli/scripts/sync-runtime.mjs)、已安装运行时和单独的 agent-pack。目标无需附带 Git 历史或发布工具。声明一致仍须核验来源和行为。
2. **检查实际执行路径。** 旧模块可能与新宿主混装。按实际加载的模块和入口核对能力，预览和应用都须检查。缺乏依据时拒绝相关调用，独立只读盘点能给出的结果仍可查看。不试运行旧入口来猜测能力。
3. **区分收据格式、接口代号和发行版本。** `STATE_SCHEMA` 只表示磁盘格式。6.17 与本方案均为 1。能解析收据仍需核对项目、存储、目标和授权。接口代号描述调用语义，插件版本由变更片段聚合，两者独立。

## 3. 首次登记和后续发布

[历史迁移](../../release/history/legacy/migrations.json#L505-L525)已有同一插件主版本内的 `breaking` 记录，不能只看旧版本号推断语义。发布工具仅对已核实的 [v6.17.0](https://github.com/lc4t/agenthelm/releases/tag/v6.17.0) 正式基线映射三项第 1 代接口。运行时缺少声明的任意安装不能借用历史映射。后续已登记的正式基线直接读取声明，候选版不移动正式基线。

- [功能门禁](../../scripts/release_workflow.py#L156)相对开发基线核对新增片段及受影响范围，同时从上一个正式版本比对本批接口。升代集合和提供插件 major 片段的 `contracts` 须逐项一致。不得重复申报、降代、遗漏或移除已登记接口。新增接口从第 1 代开始。
- [补充动作](../../release/VERSIONING.md#同一升代的补充动作)保留独立 major 片段和空 `contracts`，通过 `supplement.contract` 与 `generation` 引用同批同插件的一次真实升代。每项升代最多补充一次。本次原生同步的主登记为 `245-legacy-entry-authority.json`，冲突确认为 `245-native-conflict-confirmation.json`。`clarifies` 逐字引用 `245-preview-confirmation-contract.json` 中的双语旧摘要，生成说明保留原文并标注已修订。
- 每项不兼容变更须列出自身的 `actions` 和 `user_action_required`，明确操作及在哪个会话生效。按实际影响填写 `touches` 和 `default_for_existing`。仅调高插件或套件版本无法替代申报。迁移汇总保留原格式。
- [生成计划](../../scripts/release_workflow.py#L229)与[发布复核](../../scripts/release_workflow.py#L439)分别检查最终等级和动作。候选读取待发布片段，正式版读取本次归档，按 `source_files` 重新核验来源。历史片段保持原样。

## 4. 从 6.17 升级的验收对照

**操作提示。** 用旧宿主的 `check --refresh` 文本、JSON 和项目更新预览核对 `summary` 与 `actions`。旧 `update --apply` 不强制阅读操作清单。按插件比较本机版本和 `migrations_window.floor`。本机落后且严格低于该边界、又取不到完整历史时，须提示缺口，窗口外摘要最多 80 字符。边界上和窗口内仍可能有不兼容步骤，不能仅凭不兼容标记断定历史缺失。

**身份与单项授权。** 按[原生同步升级说明](../../plugins/agent-pack/references/native-interfaces.md)停用旧写入器、保留原位置和权限，使用原范围、类型和存储预览。需要且能够核实旧项目时，在命令行单独预览 `--verify-legacy`，审阅后加 `--apply --expect-plan <本次摘要>`。补录不授予接管或退役个人条目的权限。保留无法核实的原件。故障恢复须逐项报告未恢复内容。

**冲突替换。** [原生操作规则](../../plugins/agent-pack/references/control.md)同时适用于 `sync`、`reconcile` 和 `agent_pack_sync`、`agent_pack_reconcile`。

1. 先保留原替换选项，省略 `--apply` 或设 `apply=false`，审阅 `operations` 和 `management` 中的对象、范围、存储、目标及后续管理权限。
2. 实际替换冲突时，保留替换授权并回传本次 `plan_digest`。命令行用 `--expect-plan`，工具用 `expectPlan`。已预览的脚本只增加传参，原来直接替换的脚本需先增加一次预览。摘要不能代替授权，不能自动重新取摘要或去掉摘要重试。
3. 同批有真实冲突而缺确认时，整批拒绝写入。源、目标或范围变化后重新审阅。工具拒绝未声明的 `expect_plan` 和 `plan_digest` 参数。新装、保持原样、受管更新以及仅带替换选项却无实际冲突的操作不增加确认步骤。确实缺失且原位置重装已获授权时，仍需排除同批其他冲突。
4. 逐项读回存储和归属。`pending` 非空、`ownership_conflict` 或 `complete=false` 表明仍有未完项。退出 0、`ok=true`、`applied=true` 或工具的 `isError=false` 均无法单独证明全包完成。

**混装与回退。** 以[项目入口兼容说明](../../plugins/agent-pack/references/project-compatibility.md)为准。新宿主只找到可识别的旧项目插件时，保留帮助、场景及显式 `progress`、`show`，拒绝旧首页和资料操作，退出 3。首页统计未知时保留 `null`，脚本应检查 `items_pending` 和对应状态。

显式 `runtime use` 在预览和应用时核查安装完整性、目标能力和本机状态。旧目标不能满足保护要求时，存在资料状态或原生收据，或无法排除这些状态，均须拒绝切换并保留 `current`。核查限本次有效主目录和约定的缓存、状态根。其他自定义主目录需另行核对。独立旧进程仍可能重扫源文件或覆盖新归属。切换程序不能恢复历史状态。
