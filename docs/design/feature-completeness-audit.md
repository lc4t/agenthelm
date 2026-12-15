# 从 6.17 到 7.0 的功能完整性审计

**6.17 已支持查资料、盘点配置和预览部分变更。** 两个问题决定了后续设计。用户怎样判断某个项目在指定客户端中实际能用哪些工具？用户怎样限制私密资料进入索引，并在收紧规则后阻止旧结果继续流通？原 6.18 计划据此补充项目归属证据、恢复机制和读取边界。部分旧安装需要重新确认，回退条件也有变化，因此改按 7.0 待审方案评估。版本尚未冻结或发布。

审计日为 2026-12-15。基线为 [dev `1b390f85`](https://github.com/lc4t/agenthelm/commit/1b390f85f851a58aef3c3933b23382512e5eb418)，相对 [v6.17.0](https://github.com/lc4t/agenthelm/releases/tag/v6.17.0) 仅增加 [产品精简设计](./r2-convergence.md) 和[审计勘误](./product-simplification-audit.md)，见 [PR #243](https://github.com/lc4t/agenthelm/pull/243)。本文记录基线的问题和判断依据。现行方案、公开议题归类与验收标准见[交付计划](./release-6.18.0.md)。

## 证据怎么读

- **源码证据**说明审计基线上的调用、分支和断言。行号链接固定到该公开基线，静态推测仍需复现。各节的改进目标见[交付与验收计划](./release-6.18.0.md)。
- **隔离验证**使用仓库夹具、内存模拟或演示分派，不涉及真实业务数据或客户端。项目看板仅有历史与调用方证据，没有可据以判断运行效果的演示结果。
- **历史实机记录**只适用于对应版本和平台。仓库外脚本、实际会话加载和新版本实机行为仍需另验。测试文件本身只能说明覆盖意图。

下文的项目档案称 Profile，事项工作目录称 Case，技能称 Skill，模型上下文协议称 MCP（Model Context Protocol）。各节描述的现状均指审计基线，改进建议和当前待审方案另行标明。

## 1. 进入项目和使用菜单

默认启动器 [`./menu` 模板](https://github.com/lc4t/agenthelm/blob/1b390f85f851a58aef3c3933b23382512e5eb418/plugins/agents-init/skills/agents-init/launcher.sh#L11-L93)可改名、略过或通过 `--mode entry` 补装。按指定命令、用户运行时、搜索路径、已装插件查找宿主，均缺失返回 3。以自身目录转发到 `agenthelm project`。输入输出均为交互终端才进菜单，管道、`--no-input` 或 JSON（JavaScript Object Notation，结构化数据格式）取概览。隔离夹具中，显式 `project home` 返回 2，`home` 只是内部分派名。

入口证据见 [project_cli.py 715–859](https://github.com/lc4t/agenthelm/blob/1b390f85f851a58aef3c3933b23382512e5eb418/plugins/project-orchestrator/runtime/project_cli.py#L715-L859)、[菜单定义](https://github.com/lc4t/agenthelm/blob/1b390f85f851a58aef3c3933b23382512e5eb418/plugins/project-orchestrator/runtime/project_menu.py#L16-L37)和[分派](https://github.com/lc4t/agenthelm/blob/1b390f85f851a58aef3c3933b23382512e5eb418/plugins/project-orchestrator/runtime/project_menu.py#L596-L625)。[README](https://github.com/lc4t/agenthelm/blob/1b390f85f851a58aef3c3933b23382512e5eb418/README.md#L58-L74) 已列九项，[Case 参考](https://github.com/lc4t/agenthelm/blob/1b390f85f851a58aef3c3933b23382512e5eb418/plugins/project-orchestrator/references/case-workspaces.md#L101-L109)仍只列前七项。标准作业流程简称 SOP（Standard Operating Procedure）。

| 基线菜单 | 用户遇到的缺口 | 源码依据 |
| --- | --- | --- |
| 1 找资料，可查找并操作 | 月份提示偏差，退出后不能沿用序号，缺纯路径和多层引用 | [project_menu.py 119–163](https://github.com/lc4t/agenthelm/blob/1b390f85f851a58aef3c3933b23382512e5eb418/plugins/project-orchestrator/runtime/project_menu.py#L119-L163) |
| 2 看进展，可接事项工具 | 自管模式无适配器时不可用，折叠状态影响计数 | [project_real.py 180–215](https://github.com/lc4t/agenthelm/blob/1b390f85f851a58aef3c3933b23382512e5eb418/plugins/project-orchestrator/runtime/project_real.py#L180-L215) |
| 3 项目指南，可读 | 默认下一步未完全按本项目可用能力裁剪 | [project_real.py 315–347](https://github.com/lc4t/agenthelm/blob/1b390f85f851a58aef3c3933b23382512e5eb418/plugins/project-orchestrator/runtime/project_real.py#L315-L347) |
| 4 检查项目与环境，有摘要 | 台账报告缺项，截断样例会低报未认领总数 | [project_real.py 412–439](https://github.com/lc4t/agenthelm/blob/1b390f85f851a58aef3c3933b23382512e5eb418/plugins/project-orchestrator/runtime/project_real.py#L412-L439) |
| 5 修复与更新，有预览 | 依赖检查发现，索引健康时也需要主动改收录策略和重建 | [project_menu.py 239–251](https://github.com/lc4t/agenthelm/blob/1b390f85f851a58aef3c3933b23382512e5eb418/plugins/project-orchestrator/runtime/project_menu.py#L239-L251) |
| 6 记录事项，可用性受权威约束 | 错误类型的写权限可能被当成真，流程还有直接写入路径 | [project_write.py 37–55](https://github.com/lc4t/agenthelm/blob/1b390f85f851a58aef3c3933b23382512e5eb418/plugins/project-orchestrator/runtime/project_write.py#L37-L55) |
| 7 项目工具，可确认执行 | 声明损坏显示成未声明，所有依赖缺失仍可显示可用 | [project_write.py 251–351](https://github.com/lc4t/agenthelm/blob/1b390f85f851a58aef3c3933b23382512e5eb418/plugins/project-orchestrator/runtime/project_write.py#L251-L351)、[project_real.py 741–745](https://github.com/lc4t/agenthelm/blob/1b390f85f851a58aef3c3933b23382512e5eb418/plugins/project-orchestrator/runtime/project_real.py#L741-L745) |
| 8 流程，可查看与预检 | 详情访谈键被退出逻辑截获，预检把存在当就绪 | [project_menu.py 51–60](https://github.com/lc4t/agenthelm/blob/1b390f85f851a58aef3c3933b23382512e5eb418/plugins/project-orchestrator/runtime/project_menu.py#L51-L60)、[project_menu.py 443–453](https://github.com/lc4t/agenthelm/blob/1b390f85f851a58aef3c3933b23382512e5eb418/plugins/project-orchestrator/runtime/project_menu.py#L443-L453) |
| 9 技能与 MCP，有清单和写向导 | 首页仍称只读，普通目录进不去，按项目仅看当前及已知存储 | [project_menu.py 494–499](https://github.com/lc4t/agenthelm/blob/1b390f85f851a58aef3c3933b23382512e5eb418/plugins/project-orchestrator/runtime/project_menu.py#L494-L499)、[project_menu.py 700–776](https://github.com/lc4t/agenthelm/blob/1b390f85f851a58aef3c3933b23382512e5eb418/plugins/project-orchestrator/runtime/project_menu.py#L700-L776) |

### 目录、授权与演示

- **无 Profile**。隔离验证中，`project find` 和 `project extensions list` 均返回 4。Assets（交付物台账）接受指定目录，默认根只有 `cases`。顶层 `inventory --project` 可以指定目录。项目首页及能力判断可经 `items()` 启动项目命令，盘点还可能触发客户端探测。普通目录需要独立静态入口，不能靠初始化或执行整个首页来解锁。见 [project_real.py 66–127](https://github.com/lc4t/agenthelm/blob/1b390f85f851a58aef3c3933b23382512e5eb418/plugins/project-orchestrator/runtime/project_real.py#L66-L127)、[agenthelm.py 3293–3302](https://github.com/lc4t/agenthelm/blob/1b390f85f851a58aef3c3933b23382512e5eb418/plugins/agent-pack/runtime/agenthelm.py#L3293-L3302)。
- **旧项目**。有 Profile 缺 `entry` 按接口版本 1，版本过高返回 3。缺 `work.mode` 按 `legacy`，自管事项合法。旧版 blank 夹具中可读指南和能力，进展、记录返回 4。菜单应给出条件和升级、离线路径，保留其他能力。见 [project_base.py 15–109](https://github.com/lc4t/agenthelm/blob/1b390f85f851a58aef3c3933b23382512e5eb418/plugins/project-orchestrator/runtime/project_base.py#L15-L109)。
- **三种工具**。`entry.items` 适配事项读写，`work.case.command` 保护写入权威，仅有后者时 Case 模式读文件、拒绝内置写。`entry.tools` 执行项目程序，菜单确认，命令行界面（CLI，Command-Line Interface）需 `--run --apply`，声明范围不能证明业务写后状态。模拟 `write: "false"` 仍获写能力，未实际写入。写入前应校验布尔类型、可执行权限、依赖和授权，超时标结果未知。见 [声明](https://github.com/lc4t/agenthelm/blob/1b390f85f851a58aef3c3933b23382512e5eb418/plugins/agents-init/skills/agents-init/project.schema.json#L492-L509)、[写入实现](https://github.com/lc4t/agenthelm/blob/1b390f85f851a58aef3c3933b23382512e5eb418/plugins/project-orchestrator/runtime/project_write.py#L179-L351)。
- **流程旁路**。夹具在详情输入 `q` 触发退出，进不了访谈。源码显示，步骤和私有读取确认能直接改 Case，绕过 [case.py 198–200](https://github.com/lc4t/agenthelm/blob/1b390f85f851a58aef3c3933b23382512e5eb418/plugins/project-orchestrator/runtime/case.py#L198-L200) 的保护。空 MCP 配置也能通过已有预检。改进目标是分开访谈与退出，统一写保护和读取授权，预检应核实实际能力。见 [sop.py 703–790](https://github.com/lc4t/agenthelm/blob/1b390f85f851a58aef3c3933b23382512e5eb418/plugins/project-orchestrator/runtime/sop.py#L703-L790)、[1409–1514](https://github.com/lc4t/agenthelm/blob/1b390f85f851a58aef3c3933b23382512e5eb418/plugins/project-orchestrator/runtime/sop.py#L1409-L1514)。
- **演示差异**。隔离验证中，真实解析器把 `2026-10`、`10月` 当普通词，`0901` 和完整日期能解析。演示另按月份和修改时间筛选，缺失引用返回空成功，真实路径可能报索引损坏。四种演示用内置资料，打开、记录多为模拟，SOP 会用临时项目，扩展 `move/dedupe/scope` 连预览都返回 4。帮助应区分演示与真实项目支持的日期格式，标注模拟、不可用和真实副作用。见 [project_demo.py 315–428](https://github.com/lc4t/agenthelm/blob/1b390f85f851a58aef3c3933b23382512e5eb418/plugins/project-orchestrator/runtime/project_demo.py#L315-L428)、[assets.py 332–348](https://github.com/lc4t/agenthelm/blob/1b390f85f851a58aef3c3933b23382512e5eb418/plugins/project-orchestrator/runtime/assets.py#L332-L348)、[project_extensions.py 875–901](https://github.com/lc4t/agenthelm/blob/1b390f85f851a58aef3c3933b23382512e5eb418/plugins/project-orchestrator/runtime/project_extensions.py#L875-L901)。

## 2. 从 WF 查找资料、追引用和巡检

WF 指 [wf.py](../../plugins/project-orchestrator/runtime/wf.py) 人用入口。下表的 `project` 省略 `agenthelm` 前缀，Assets 指 [assets.py 子命令](https://github.com/lc4t/agenthelm/blob/1b390f85f851a58aef3c3933b23382512e5eb418/plugins/project-orchestrator/runtime/assets.py#L1175-L1212)。迁移需同时核对菜单分派、终端渲染、索引与隐私规则。替代路径不足时保留原调用。

| WF 用法 | 基线可走的路径 | 保留或补齐的语义 |
| --- | --- | --- |
| 无参、关键词 | 菜单 1、`project find` | 同一真实引擎，普通目录仍需旧入口 |
| `-o 词` | `project find 词 --open 1` | 打开排名第一组首项 |
| `-f 词` | 同上改 `--reveal 1` | 定位文件，核对平台回退 |
| `-c 词` | 同上改 `--copy 1` | 复制绝对路径，核对无剪贴板 |
| `1`、`o1/f1/c1` | 菜单结果屏同键 | 仅限本屏结果 |
| `o/f/c 1` 再启动 | 重查或给路径 | 缺跨进程上次序号 |
| `p1`、`p 1` | 无纯路径等价入口 | 打印模式附文案，菜单把 p1 当词 |
| `v1`、`v 1` | 菜单 v1、结果 versions | 保留版本顺序和跨进程取项 |
| `r1`、`refs 路径` | 菜单 r1、`project refs` | Project 一层，目录 via 丢失，文本漏波及容器 |
| `r1 2`、`refs 路径 2` | Assets `refs 路径 --depth 2` | 保留入向递归和目录边 |
| `ext:`、`in:` | 菜单 `type:`、`in:`，CLI `--type/--in` | 参数需转写 |
| `kind:` | Assets `find --kind` | Project 缺该筛选，正文查找另有 Assets `--content` |
| `recent` | Assets `recent` | 最近改动，默认 15 组，非访问历史 |
| `cases [词]` | Assets `cases` | 文件、同义词与状态排序，进展可另用项目工具 |
| `check` | Assets `check` | 完整巡检，保留分类与总数 |
| `rebuild` | Assets `rebuild --force`、`project fix rebuild-index --apply` | 强制与按需刷新分开，另保留 Assets `status` |

**排序、平台和状态。** [分组逻辑](https://github.com/lc4t/agenthelm/blob/1b390f85f851a58aef3c3933b23382512e5eb418/plugins/project-orchestrator/runtime/assets.py#L941-L1029)先按匹配、角色与事项状态排组，组内考虑版本号、文件名日期和修改时间。首项未必在全局最后修改。WF 在 macOS 尝试系统操作，其他平台打印路径，Project 在 Linux 也会尝试执行。演示中首项三动作可分派，越界 0 返回 1，`--kind` 和 Project 引用深度参数返回 2。真实桌面动作未确认。

**序号与机器调用。** [WF 缓存](https://github.com/lc4t/agenthelm/blob/1b390f85f851a58aef3c3933b23382512e5eb418/plugins/project-orchestrator/runtime/wf.py#L119-L149)按项目在项目外保存 `wf-last.json`，含标题、路径及版本。隔离夹具显示，文本空搜索保留旧序号，JSON 清空，`recent` 仅文本更新序号。JSON 下三个首项开关只查询，无效 `refs 1` 可能先打印中文错误，污染标准输出。应回归验证空结果、失效序号、跨项目、退出码及可解析输出。策略变化须使旧序号失效。最近访问没有记录、清除或保留期契约，另计新增需求。

**巡检与引用。** [Assets 完整报告](https://github.com/lc4t/agenthelm/blob/1b390f85f851a58aef3c3933b23382512e5eb418/plugins/project-orchestrator/runtime/assets.py#L1065-L1168)含认领、断链分类、重复、上游更新、未跟踪与跳过项。[health](https://github.com/lc4t/agenthelm/blob/1b390f85f851a58aef3c3933b23382512e5eb418/plugins/project-orchestrator/runtime/project_real.py#L412-L439)缺索引时提前返回，有索引时按 `limit=5` 的样例相加，可能低报。用单容器 8 项验证总数仍为 8。另测文件不存在与索引损坏分流，避免误导重建。

**不能先删模块。** [project_cli](https://github.com/lc4t/agenthelm/blob/1b390f85f851a58aef3c3933b23382512e5eb418/plugins/project-orchestrator/runtime/project_cli.py#L16)、[project_extensions](https://github.com/lc4t/agenthelm/blob/1b390f85f851a58aef3c3933b23382512e5eb418/plugins/project-orchestrator/runtime/project_extensions.py#L22)、[project_ext_actions](https://github.com/lc4t/agenthelm/blob/1b390f85f851a58aef3c3933b23382512e5eb418/plugins/project-orchestrator/runtime/project_ext_actions.py#L23) 直接导入 WF 渲染符号。模拟模块缺失，三者及 Menu 导入失败，Assets 可导入。用户运行时仅装 `agenthelm`，无法推定仓库外无人调用 WF。兼容方案先抽取公共模块，核对启动器、[内容清单](https://github.com/lc4t/agenthelm/blob/1b390f85f851a58aef3c3933b23382512e5eb418/plugins/project-orchestrator/content.json#L27)、诊断、Skill、示例、翻译和旧测试，缺模块启动通过后仍保留兼容期。

## 3. 构建台账、检索和导出图谱

**收录私密 Case 本身符合历史人用语义。** [发布记录](https://github.com/lc4t/agenthelm/blob/1b390f85f851a58aef3c3933b23382512e5eb418/CHANGELOG.md#L556)和 [SOP 约定](https://github.com/lc4t/agenthelm/blob/1b390f85f851a58aef3c3933b23382512e5eb418/plugins/project-orchestrator/references/sop.md#L140-L142)说明 6.9 的改动取消敏感度过滤，6.11 升级缓存以覆盖旧索引。[既有测试](https://github.com/lc4t/agenthelm/blob/1b390f85f851a58aef3c3933b23382512e5eb418/plugins/project-orchestrator/tests/test_assets.py#L218-L236)要求本机可检索 private 和 local-only。缺口在于用户缺少按项目选择的入口、禁读路径可能先被读取、旧缓存和新视图可能越权。

### 从根目录到结果的四道检查

1. **能否读取。** [Profile 结构](https://github.com/lc4t/agenthelm/blob/1b390f85f851a58aef3c3933b23382512e5eb418/plugins/agents-init/skills/agents-init/project.schema.json#L430-L565)分别声明扫描根和 `privacy.forbidden_default_reads`，无交叉排斥。[private_paths.py](https://github.com/lc4t/agenthelm/blob/1b390f85f851a58aef3c3933b23382512e5eb418/plugins/project-orchestrator/runtime/private_paths.py#L1-L79)另有约定目录。[扫描与容器读取](https://github.com/lc4t/agenthelm/blob/1b390f85f851a58aef3c3933b23382512e5eb418/plugins/project-orchestrator/runtime/assets.py#L505-L582)先读 CASE.md，未统一套用禁读规则，忽略文件仍可能算哈希，未下载的 Case 也可能先被打开。[引用解析](https://github.com/lc4t/agenthelm/blob/1b390f85f851a58aef3c3933b23382512e5eb418/plugins/project-orchestrator/runtime/assets.py#L634-L746)可查索引外路径、保留断链原文。health 最后才查私有目录。扫描器应在遍历、正文、哈希和解析引用前剪枝，禁读目录和文件零访问，阻断链接、别名和索引外绕行。选择收录 private 也不解除禁读。
2. **是否收录。** [Assets](https://github.com/lc4t/agenthelm/blob/1b390f85f851a58aef3c3933b23382512e5eb418/plugins/project-orchestrator/runtime/assets.py#L505-L532)按目录认身份，缺敏感度时回落 shared。[Case 盘点](https://github.com/lc4t/agenthelm/blob/1b390f85f851a58aef3c3933b23382512e5eb418/plugins/project-orchestrator/runtime/case_workspace.py#L242-L320)将非 shared、身份不符均归 invalid。记忆缺同一敏感度字段。分类时应区分合法私密、未知、冲突及格式错误，不把未知当共享。菜单和非交互构建提供“含私密资料”“不含私密资料”，项目间独立，能查看、更改、重建，刷新复用选择。不含时只在获准根内做必要分类，台账不留私密节点、标题、摘要、路径、派生边和搜索命中。
3. **旧数据还能否使用。** [清单指纹](https://github.com/lc4t/agenthelm/blob/1b390f85f851a58aef3c3933b23382512e5eb418/plugins/project-orchestrator/runtime/assets.py#L419-L427)取根、路径、大小和修改时间。[刷新与打开](https://github.com/lc4t/agenthelm/blob/1b390f85f851a58aef3c3933b23382512e5eb418/plugins/project-orchestrator/runtime/assets.py#L877-L924)未绑定隐私规则，可能误报 fresh，强制重建仍取旧哈希，`--no-refresh` 可沿用旧库并[查正文](https://github.com/lc4t/agenthelm/blob/1b390f85f851a58aef3c3933b23382512e5eb418/plugins/project-orchestrator/runtime/assets.py#L993-L997)。应让规则或选择变化同时废止旧库、全文、序号及受管派生缓存，失败或重启也不得退回越权旧结果。用户已另存的导出无法由工具追回。
4. **谁能看。** 包含时保留本地授权检索。查询、离线导出与概览按调用者及用途过滤，Agent（智能体）查询默认脱敏，只有当次明确授权才可展开已收录的私密元数据。离线导出保持脱敏。查询授权不能补录已排除的数据。防止通过计数、摘要、路径、引用原文、错误或页面内嵌数据泄露。首次未选时保留旧台账范围，已有选择丢失时须重新确认。详见[本机收录选择](../../plugins/project-orchestrator/references/asset-graph.md#本机收录选择)。

### 统一图索引与事项权威

**验收依据。** [#244 第五节](https://github.com/lc4t/agenthelm/issues/244)要求在含 100+ Case、数百篇 Markdown、记忆条目与混合中英文标题的夹具上，**全量建图 < 3 秒**，另验无变更增量检查为 `no-op`。建图和增量检查分别记录环境与耗时。另用 10–15 道真实查询对照人工全库 `grep`，目标文件定位准确率不得降低，且上下文读取字节数须显著下降。本次审计未测量，计量方法见[计划第 7 节](./release-6.18.0.md#7-验收矩阵与量化方法)。

[现有 SQLite 台账](https://github.com/lc4t/agenthelm/blob/1b390f85f851a58aef3c3933b23382512e5eb418/plugins/project-orchestrator/runtime/assets.py#L39-L90)为结构版本 2，按项目在[项目外缓存](https://github.com/lc4t/agenthelm/blob/1b390f85f851a58aef3c3933b23382512e5eb418/plugins/project-orchestrator/runtime/assets.py#L170-L187)。已有搜索、版本、引用和断链。正文编号匹配固定，关系表以源和目标为主键，[建边](https://github.com/lc4t/agenthelm/blob/1b390f85f851a58aef3c3933b23382512e5eb418/plugins/project-orchestrator/runtime/assets.py#L687-L692)只保留第一种关系。[#244](https://github.com/lc4t/agenthelm/issues/244) 的统一节点、可配置编号、确定性图查询和交互式 HTML（HyperText Markup Language，超文本标记语言）属于设计。方案沿用同一引擎，在可见范围内返回有界证据，离线视图只序列化获准数据。外部数据提供器、服务化、时序与语义分析留后。

[#65](https://github.com/lc4t/agenthelm/issues/65) 已有[位置诊断发布记录](../../release/history/6.17.0/changes/65-case-state-health-check.json)和 [health 实现](https://github.com/lc4t/agenthelm/blob/1b390f85f851a58aef3c3933b23382512e5eb418/plugins/project-orchestrator/runtime/project_real.py#L630-L714)，能查越界、忽略、二进制数据库、索引重叠。位置合规不能证明多机内容一致。[PR #210](https://github.com/lc4t/agenthelm/pull/210) 及 [schema](https://github.com/lc4t/agenthelm/blob/1b390f85f851a58aef3c3933b23382512e5eb418/plugins/agents-init/skills/agents-init/project.schema.json#L386-L406) 将 `state.verify` 留作预留，重建指令仅提示。台账、菜单和概览应标注来源和未知状态，验证现有保护，不隐式执行项目工具，也不擅改 inspect 退出码。

## 4. 盘点扩展、确认可用性、按项目操作

[发布记录](https://github.com/lc4t/agenthelm/blob/1b390f85f851a58aef3c3933b23382512e5eb418/CHANGELOG.md#L134-L140)和[清单契约](../../plugins/agent-pack/references/inventory-contract.md)已有原生存储、按范围同步、去重和部分 Claude 迁移。[菜单设计](./skills-mcp-menu.md)与[多项目设计](./mcp-skill-multi-project.md)只说明意图。以下是用户从“看见配置”走到“停用这一份”仍缺的步骤，对应 [#245](https://github.com/lc4t/agenthelm/issues/245)。

### 认清项目和来源

- [项目根枚举](https://github.com/lc4t/agenthelm/blob/1b390f85f851a58aef3c3933b23382512e5eb418/plugins/agent-pack/runtime/agent_pack_config.py#L592-L607)跳过符号链接根，可能误报陈旧。对 Antigravity 双根须识别同一文件，同时保留各客户端读取位置。相同内容的副本与共享物理文件处理不同，跨客户端同名内容漂移仅提示。见 [#237](https://github.com/lc4t/agenthelm/issues/237)、[#239](https://github.com/lc4t/agenthelm/issues/239)。
- [默认包名](https://github.com/lc4t/agenthelm/blob/1b390f85f851a58aef3c3933b23382512e5eb418/plugins/agent-pack/runtime/agent_pack_config.py#L1333-L1338)取目录末段，中文名可能同退化为 `project-capabilities`。[归属状态](https://github.com/lc4t/agenthelm/blob/1b390f85f851a58aef3c3933b23382512e5eb418/plugins/agent-pack/runtime/agent_pack_native_package.py#L121-L122)按包名存储，清单同名取首项，旧[去重决定](https://github.com/lc4t/agenthelm/blob/1b390f85f851a58aef3c3933b23382512e5eb418/plugins/agent-pack/runtime/agent_pack_dedupe.py#L84-L104)主要比较成员引用。换父目录、目标或内容后存在误归属风险。必须将项目、客户端、范围、物理来源和内容变化纳入判断，旧归属不明时阻止自动退役。

### 证实加载和可用性

- [inventory](https://github.com/lc4t/agenthelm/blob/1b390f85f851a58aef3c3933b23382512e5eb418/plugins/agent-pack/runtime/agent_pack_inventory.py#L505-L525)有文件、显式关闭和部分[客户端列表证据](https://github.com/lc4t/agenthelm/blob/1b390f85f851a58aef3c3933b23382512e5eb418/plugins/agent-pack/runtime/agent_pack_inventory.py#L929-L945)，常见 `loaded: unknown`。Codex、Cursor 已能读部分项目 MCP 配置，信任、批准和实际生效仍待验证。[自有 MCP 服务](https://github.com/lc4t/agenthelm/blob/1b390f85f851a58aef3c3933b23382512e5eb418/plugins/agent-pack/runtime/mcp_server.py#L323-L331)只列自身工具，无法代表目标服务器。判断时须区分配置、启用、实载、连接、授权、批准、工具发现及证据时点。独立探测与客户端实见分列，分页失败不能记零。
- [扩展视图](https://github.com/lc4t/agenthelm/blob/1b390f85f851a58aef3c3933b23382512e5eb418/plugins/project-orchestrator/runtime/project_extensions.py#L74-L127)缓存清单，外部变更后缺主动刷新。[配置检查](https://github.com/lc4t/agenthelm/blob/1b390f85f851a58aef3c3933b23382512e5eb418/plugins/agent-pack/runtime/agent_pack_config.py#L2066-L2100)已有条目差异，[宿主提示](https://github.com/lc4t/agenthelm/blob/1b390f85f851a58aef3c3933b23382512e5eb418/plugins/agent-pack/runtime/agenthelm.py#L1560-L1587)仍偏客户端级。显式检查要逐项解释并兼容旧输出，菜单应提供刷新。
- [6.14 迁移说明](https://github.com/lc4t/agenthelm/blob/1b390f85f851a58aef3c3933b23382512e5eb418/MIGRATION.md#L126)和 [PR #138](https://github.com/lc4t/agenthelm/pull/138) 留下 Opinion（观点规则）到 Skill 的有效性检查。[inbox_routes.py](https://github.com/lc4t/agenthelm/blob/1b390f85f851a58aef3c3933b23382512e5eb418/plugins/opinion-manager/runtime/inbox_routes.py#L75-L105)只看规则冲突。应按[路由设计](./opinion-skill-routing.md)复用项目清单，区分当前可用、仅别处可用、缺失和证据不足，在停用前提示影响。无运行证据时不能断言已加载。

### 预览、写入、恢复

[扩展写入层](https://github.com/lc4t/agenthelm/blob/1b390f85f851a58aef3c3933b23382512e5eb418/plugins/project-orchestrator/runtime/project_ext_actions.py#L69-L154)已有预览、确认、计划变动校验与部分读回。菜单对 MCP 的移动和范围操作仍给手工步骤，`scope` 按名字改 Profile，还需同步。它无法单独锁定某客户端的一份同名来源。

[MCP 迁移](https://github.com/lc4t/agenthelm/blob/1b390f85f851a58aef3c3933b23382512e5eb418/plugins/agent-pack/runtime/agent_pack_mcp_move.py#L320-L377)可能在目标最终读回前移除源并写归属。最后检查后仍存在外部修改窗口。恢复失败可能中断其他文件恢复，[外层](https://github.com/lc4t/agenthelm/blob/1b390f85f851a58aef3c3933b23382512e5eb418/plugins/agent-pack/runtime/agent_pack_mcp_move.py#L457-L460)和[去重](https://github.com/lc4t/agenthelm/blob/1b390f85f851a58aef3c3933b23382512e5eb418/plugins/agent-pack/runtime/agent_pack_dedupe.py#L352-L364)可能仍报已回滚。应先补提交前比较、目标验证和逐文件恢复证据，再验 Claude Code 同名项目 A、B 中仅 B 停用与恢复。

[已关闭的 #184](https://github.com/lc4t/agenthelm/issues/184#issuecomment-7313920577) 交付影响面和 MCP 目标判定。[后续设计](./inventory-recommendations.md)中的自动推荐、合并批量写、传输转换及系统化标签仍未交付。[历史实机记录](https://github.com/lc4t/agenthelm/issues/185#issuecomment-7242043092)未复现原误判。本版只继承影响面和预览基础，不能由相似度建议删除。

## 5. 查看 Dashboard 和项目概览

**Dashboard（项目看板）可复用终端概览，尚无独立产品实现。** 可见历史中，旧模板曾问项目产出形式，README 中的 Dashboard 指客户端后台，站点 [index.html](../../index.html) 为发布页。[Case 参考](https://github.com/lc4t/agenthelm/blob/1b390f85f851a58aef3c3933b23382512e5eb418/plugins/project-orchestrator/references/case-workspaces.md#L178)提及项目自有看板。未发现随包看板生成器、专门命令、配置或对应测试。外部项目是否另有实现未确认。

- **现有生产端**。[终端渲染](https://github.com/lc4t/agenthelm/blob/1b390f85f851a58aef3c3933b23382512e5eb418/plugins/project-orchestrator/runtime/project_cli.py#L113-L131)和 [overview](https://github.com/lc4t/agenthelm/blob/1b390f85f851a58aef3c3933b23382512e5eb418/plugins/project-orchestrator/runtime/project_real.py#L111-L127)已有索引、事项和检查数据及 JSON 出口。[inspect](https://github.com/lc4t/agenthelm/blob/1b390f85f851a58aef3c3933b23382512e5eb418/plugins/project-orchestrator/runtime/case_workspace.py#L280-L320)提供文件统计，不能直接混加不同敏感度、权威或折叠口径的总数。
- **派生约定**。[Assets](https://github.com/lc4t/agenthelm/blob/1b390f85f851a58aef3c3933b23382512e5eb418/plugins/project-orchestrator/runtime/assets.py#L694-L702)跳过开头 600 字符内带 `<!-- derived:` 的 Markdown 引用来源。这个标记只阻止反向建边，不能代替授权或隐藏正文。
- **概览设计**。使用版本化 JSON 汇总已授权摘要。默认首页不得触发项目适配器、Git、网络或写入，私密内容默认不展开。无法安全确认的数量显示未知，机器输出为 `null`。离线交互图独立生成，首页仅在能确认视图仍有效时提供入口。显式进展查询和旧消费者兼容性另验。

## 6. 采纳观点和控制启动读取量

**查看候选。** [#213](https://github.com/lc4t/agenthelm/issues/213) 记录 `gate --peek` 创建空锁，与[只读约定](https://github.com/lc4t/agenthelm/blob/1b390f85f851a58aef3c3933b23382512e5eb418/docs/write-commands.md#L23)冲突。[锁实现](https://github.com/lc4t/agenthelm/blob/1b390f85f851a58aef3c3933b23382512e5eb418/plugins/opinion-manager/runtime/inbox.py#L162-L166)、[gate 与 ask](https://github.com/lc4t/agenthelm/blob/1b390f85f851a58aef3c3933b23382512e5eb418/plugins/opinion-manager/runtime/inbox.py#L758-L835)和 [nudge status](https://github.com/lc4t/agenthelm/blob/1b390f85f851a58aef3c3933b23382512e5eb418/plugins/agent-pack/runtime/agent_pack_nudge.py#L559-L563)显示已有目录时可能新建 `.ask.lock`，已有收件箱的 `ask --peek` 还可能创建 `.inbox.lock`。后两个入口的风险来自静态检查，三个入口都要覆盖目录级回归。

**减少打扰与落盘。** 6.17 已有[原子询问](https://github.com/lc4t/agenthelm/pull/224)、[展示后采纳](https://github.com/lc4t/agenthelm/pull/227)和[静默汇总](https://github.com/lc4t/agenthelm/pull/228)。[#118](https://github.com/lc4t/agenthelm/issues/118) 需验证实际连续对话和两处断点。

- [`decide --to formal`](https://github.com/lc4t/agenthelm/blob/1b390f85f851a58aef3c3933b23382512e5eb418/plugins/opinion-manager/runtime/inbox.py#L428-L439) 只改候选状态，返回直接 adopt 的指令，但[采纳校验](https://github.com/lc4t/agenthelm/blob/1b390f85f851a58aef3c3933b23382512e5eb418/plugins/opinion-manager/runtime/inbox.py#L478-L485)拒绝该状态。[参考步骤](https://github.com/lc4t/agenthelm/blob/1b390f85f851a58aef3c3933b23382512e5eb418/plugins/opinion-manager/references/inbox.md#L44)要求先退回 pending。需验证返回的下一步确能执行，并读回生效状态。
- [Skill 描述](https://github.com/lc4t/agenthelm/blob/1b390f85f851a58aef3c3933b23382512e5eb418/plugins/opinion-manager/skills/opinion-manager/SKILL.md#L3)仍说任务完成时确认，[正文](https://github.com/lc4t/agenthelm/blob/1b390f85f851a58aef3c3933b23382512e5eb418/plugins/opinion-manager/skills/opinion-manager/SKILL.md#L62-L64)让 brief 决定时机，但仍先预览再 `--confirm`。[注入协议](https://github.com/lc4t/agenthelm/blob/1b390f85f851a58aef3c3933b23382512e5eb418/plugins/opinion-manager/runtime/inbox_text.py#L56-L57)优先 `--shown`。应统一指引，保留高风险二次确认。现有回退步骤与[一键撤销设计](https://github.com/lc4t/agenthelm/blob/1b390f85f851a58aef3c3933b23382512e5eb418/docs/design/opinion-lightweight.md#L303-L321)分开。

**渐进加载。** [#64](https://github.com/lc4t/agenthelm/issues/64) 的分层与启动体积诊断已进 [6.17 发布记录](https://github.com/lc4t/agenthelm/blob/1b390f85f851a58aef3c3933b23382512e5eb418/CHANGELOG.md#L21-L39)，以发布记录更新[旧设计稿](./progressive-loading.md)的状态。四份 `plugins/*/skills/*/SKILL.md` 按字节复核，项目编排 21,308 + 初始化 16,118 + 观点管理 12,952 + 扩展管理 10,519 = **60,897 字节**。这是源文件合计，不能推断每次会话实读量或 Opinion 超长原因。

[自管记忆发布声明](../../release/history/6.17.0/changes/64-health-project-memory-startup.json)承诺只查启动层。[health](https://github.com/lc4t/agenthelm/blob/1b390f85f851a58aef3c3933b23382512e5eb418/plugins/project-orchestrator/runtime/project_real.py#L458-L519)仍调用完整 [memory check](https://github.com/lc4t/agenthelm/blob/1b390f85f851a58aef3c3933b23382512e5eb418/plugins/project-orchestrator/runtime/memory.py#L408-L450) 再过滤结果，底层可能已读条目和摘要。应拆分长 Skill，守住体积和引用，并用实际访问记录证明只读启动层。

### 审计后新增的两条跟踪议题

审计时的 24 条开放议题保留[原有分类](./release-6.18.0.md)。以下两条跟踪议题在审计后提出，单独记录。

- [#246 Opinion 长正文和预览截断](https://github.com/lc4t/agenthelm/issues/246) 需区分正文实际长度、生成过程和预览截断，核对超长发生的条件。
- [#247 指令来源与加载关系](https://github.com/lc4t/agenthelm/issues/247) 需区分全局和项目指令来源、预期加载顺序与客户端实读证据。

两项留待后续评估，均不在本次交付和验收范围内。#64、#118、#213 的原有范围保持不变。

## 7. 检查、更新与保留旧路径

- **诊断收敛**。[`doctor`](https://github.com/lc4t/agenthelm/blob/1b390f85f851a58aef3c3933b23382512e5eb418/plugins/agent-pack/runtime/agenthelm.py#L3145-L3172) 看安装和钩子（hook），能力体检另查项目配置，菜单维护还[调用宿主函数](https://github.com/lc4t/agenthelm/blob/1b390f85f851a58aef3c3933b23382512e5eb418/plugins/project-orchestrator/runtime/project_maintain.py#L196-L204)。拟将诊断收敛到 `check`，保留 `doctor`、底层函数和 MCP 工具。7.0 方案从首次公开提示起保留两个次版本的迁移期，未确定移除版本。旧命令退出码、机器输出、会话钩子单独对照。
- **固定版本**。[6.17 提示](../../release/history/6.17.0/changes/185-pinned-tag-advice.json)针对 Claude。[Codex 驱动](https://github.com/lc4t/agenthelm/blob/1b390f85f851a58aef3c3933b23382512e5eb418/plugins/agent-pack/runtime/drivers/codex.json#L113-L124)的 `market_pin` 为 false。[#238](https://github.com/lc4t/agenthelm/issues/238) 的旧标签与手动恢复是用户历史反馈。先做来源诊断和读回。移除市场对已装插件的影响仍[待实机确认](https://github.com/lc4t/agenthelm/blob/1b390f85f851a58aef3c3933b23382512e5eb418/release/ACCEPTANCE.md#L70-L77)。
- **内容刷新**。[PR #234](https://github.com/lc4t/agenthelm/pull/234) 记录无锁时 `update --only content` 可能零退出但无动作，语言漂移时可能无更新，`fix update-content` 可建锁或预览整份替换。[基线](https://github.com/lc4t/agenthelm/blob/1b390f85f851a58aef3c3933b23382512e5eb418/plugins/agent-pack/runtime/agenthelm.py#L2608-L2639)与 [精简设计第 5 节](https://github.com/lc4t/agenthelm/blob/1b390f85f851a58aef3c3933b23382512e5eb418/docs/design/r2-convergence.md#L189-L234)要分开看。[#26 关闭记录](https://github.com/lc4t/agenthelm/issues/26#issuecomment-6562794589)有三方合并实现，真实历史包成功保留定制和恢复仍列[待验](https://github.com/lc4t/agenthelm/blob/1b390f85f851a58aef3c3933b23382512e5eb418/docs/release-acceptance.md#L30-L42)。在三方合并和恢复得到验证前，保留两条更新入口。
- **仍在使用**。[离线安装](https://github.com/lc4t/agenthelm/blob/1b390f85f851a58aef3c3933b23382512e5eb418/INSTALL.md#L139)还需 `agenthelm migrate`，`--mode refresh` 仍是跨插件接口。Opinion 旧 compose、migrate、catalog 1.0.0 和 WF 都有兼容用途。[6.14 实机复盘](https://github.com/lc4t/agenthelm/issues/28#issuecomment-7069970033)记录旧夹具迁移，无法证明真实会话按需读取。命令与术语的迁移另行评估。保留合法 legacy、自有工具和旧锁。
- **已退役或停止维护**。[project-runtime 已拆分停发](https://github.com/lc4t/agenthelm/blob/1b390f85f851a58aef3c3933b23382512e5eb418/CHANGELOG.md#L910)，[Gemini](https://github.com/lc4t/agenthelm/blob/1b390f85f851a58aef3c3933b23382512e5eb418/README.md#L32) 停止维护仍可点名，归档目录仍由 [Pages](https://github.com/lc4t/agenthelm/blob/1b390f85f851a58aef3c3933b23382512e5eb418/.github/workflows/pages.yml#L40) 发布。三者处置不同，不能按关键词清理。
- **有意预留**。模板待填区、审计字段、[扩展接口](https://github.com/lc4t/agenthelm/blob/1b390f85f851a58aef3c3933b23382512e5eb418/plugins/project-orchestrator/runtime/project_extensions.py#L875-L889)及[演示清单](https://github.com/lc4t/agenthelm/blob/1b390f85f851a58aef3c3933b23382512e5eb418/plugins/project-orchestrator/runtime/project_extensions_demo.py#L1-L37)各有用途。[Profile](https://github.com/lc4t/agenthelm/blob/1b390f85f851a58aef3c3933b23382512e5eb418/plugins/agents-init/skills/agents-init/project.schema.json#L366-L369)可表达 external-references，[默认 Case](https://github.com/lc4t/agenthelm/blob/1b390f85f851a58aef3c3933b23382512e5eb418/plugins/project-orchestrator/runtime/case.py#L267)仍用 case-local，完整支持范围未确认。无新依据不扩大承诺。

## 8. 测试覆盖和容易误判的结果

下表只说明基线断言及补证方法。发布时还要按[候选验收约定](../../release/ACCEPTANCE.md)区分隔离夹具、真实项目和真实客户端。

| 已有证据 | 仍可能漏掉 | 补充验证 |
| --- | --- | --- |
| [启动器转发](https://github.com/lc4t/agenthelm/blob/1b390f85f851a58aef3c3933b23382512e5eb418/tests/test_project_launcher.py#L62-L166)、[WF 动作](https://github.com/lc4t/agenthelm/blob/1b390f85f851a58aef3c3933b23382512e5eb418/plugins/project-orchestrator/tests/test_wf.py#L58-L88) | 无 WF 导入、真实平台回退、坏序号污染输出 | 分别在有无 WF 模块时走真实入口，核对输出和退出码 |
| [索引测试](https://github.com/lc4t/agenthelm/blob/1b390f85f851a58aef3c3933b23382512e5eb418/plugins/project-orchestrator/tests/test_assets.py#L160-L251)看集合、标记及新增文件 | 先读后过滤、只改规则、同大小同修改时间替换 | 拦截读取并比对索引及导出 |
| [Profile 静态守卫](https://github.com/lc4t/agenthelm/blob/1b390f85f851a58aef3c3933b23382512e5eb418/tests/test_profile_reads_guard.py#L1-L36)限顶层白名单 | 新增 graph 段或动态读取未纳管 | 登记新增键，覆盖动态读取 |
| [记忆输出过滤](https://github.com/lc4t/agenthelm/blob/1b390f85f851a58aef3c3933b23382512e5eb418/plugins/project-orchestrator/tests/test_memory_startup_detail.py#L379-L398) | 已读私有条目但没有展示 | 拦截条目和摘要访问 |
| [迁移失败恢复](https://github.com/lc4t/agenthelm/blob/1b390f85f851a58aef3c3933b23382512e5eb418/plugins/agent-pack/tests/test_relocate_mcp.py#L278-L309) | 恢复本身失败或并发改动被覆盖 | 在写入、读回和恢复各阶段注入故障 |
| [SOP 预检](https://github.com/lc4t/agenthelm/blob/1b390f85f851a58aef3c3933b23382512e5eb418/plugins/project-orchestrator/tests/test_sop.py#L337-L344)、[工具未运行标记](https://github.com/lc4t/agenthelm/blob/1b390f85f851a58aef3c3933b23382512e5eb418/plugins/project-orchestrator/tests/test_project_real.py#L393-L397) | 空配置被判可用，事项命令仍可执行 | 核对预检证据和实际调用记录 |
| [peek 业务文件](https://github.com/lc4t/agenthelm/blob/1b390f85f851a58aef3c3933b23382512e5eb418/plugins/opinion-manager/tests/test_inbox_ask.py#L75-L86)、[formal 提示](https://github.com/lc4t/agenthelm/blob/1b390f85f851a58aef3c3933b23382512e5eb418/plugins/opinion-manager/tests/test_inbox.py#L448-L456) | 目录多锁、下一步被拒 | 比较完整目录并执行提示的下一步 |
| [隔离安装](https://github.com/lc4t/agenthelm/blob/1b390f85f851a58aef3c3933b23382512e5eb418/tests/test_plugin_e2e.py#L46-L91)、[历史 agy 记录](https://github.com/lc4t/agenthelm/issues/185#issuecomment-7242394001) | 安装或 hook 触发不能证明注入、非空 Stop、握手与分页成功 | 按客户端和会话分别记录实际结果 |

**审计边界。** 历史设计中的下线时间、[旧发布验收](https://github.com/lc4t/agenthelm/issues/44)和演示成功都不能作为新版通过证据。没有实机证据的结论保留为未知。
