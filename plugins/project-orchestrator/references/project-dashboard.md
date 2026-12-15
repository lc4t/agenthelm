# 项目首页与离线概览

[English](project-dashboard.en.md)

在有 Project Profile（项目档案）的项目运行 `agenthelm project`。终端首页与非交互输出共用一次静态读取。普通目录保持原状，缺少档案返回 4，入口版本不兼容返回 3。演示用内置数据。

```sh
agenthelm project --no-input
agenthelm project --output json
agenthelm project --demo study --output json
```

首页不运行项目命令、Git、客户端、网络请求或完整健康检查。浏览不会初始化目录、写缓存、重建、删除查找序号或离线页。查看时没有私密展开权限。选择菜单操作或显式子命令后，适用该操作自己的权限和副作用。

首页仅在本次静态检查已核实资料边界时显示通过脱敏检查的项目名称、项目类型和启动器名称。缺库、库损坏、范围变化或需要 Git 核对时，无法识别全部受限编号，首页使用通用标题，`launcher` 为 `null`。这不表示启动器缺失。子菜单沿用首页标题。首页不会为显示名称额外读取记忆或运行 Git。

独立命令、项目指南的 `name` 和离线图标题沿用相同的显示规则。只有当前操作已核实资料边界时，才检查项目名或未命名项目的目录名。名称含受限编号或路径时显示“项目”。受限记忆或流程的文件头损坏、声明冲突或编号无法明确解析时，也会使用通用标题。独立运行 `tools` 或预览 `fix rebuild-index` 时，即使已有台账，也使用通用标题，避免为标题额外读取资料或执行命令。静态扩展清单通过序号和 `project_id` 区分目录。

本机选择收录私密资料后，`find` 和 `recent` 的结果仍按本机范围显示，标题始终按公开范围检查。指南中的启动命令仍指向已配置的启动器。

## 如何解读结果

- **事项**只统计默认 Case 工具识别、编号与目录一致、明确共享且允许读取的记录。`progress.visible = sum(items.values())`，其中 `closed = done + abandoned`。旧进展页默认折叠已关闭组。能确认共享但解析失败的记录单列 `invalid`，其余受限或身份不明的记录不计数。可在相同权限下对照 `progress --all`。项目声明适配器时，先确认信任，再显式运行 `progress`，该命令会执行项目接口。声明外部状态权威或自有 Case 工具时，以项目工具为准，首页不运行验证命令。
- **检查**只摘要同一会话上次 `health` 的等级和时间。重新启动后没有该证据。`checks.update_source` 保留当时的更新来源及缓存时间，当前网络情况未知。`health_checked=false` 时空字典表示未知。记忆另用[启动预算](memory.md)做元数据计量，`scope=startup`，状态为 `checked`、`partial`、`not-configured` 或 `unknown`。留意 `startup-incomplete` 与 `startup-too-large`，两者可能同时出现。不能据此推断条目质量。项目工具仅统计声明，有声明且未核验时 `tools.available=null`。
- **资料和图谱**按[本机收录范围与默认投影](asset-graph.md)核对现有台账。`index.file_count` 仅计可见共享文件。`graph.total` 是已收录图节点总数，含受限占位节点，`visible = total - restricted`，边数按默认图统计。未收录与禁读资料不纳入，文件数与节点数口径不同。过期、损坏、范围不明或需要 Git 核对忽略项时隐藏计数。旧文件留在原处，首页不提供其路径或打开入口。确需重新生成脱敏离线页时，使用菜单 g 或 `agenthelm project graph view`，可能刷新台账。空查询 `empty`、无路径 `no_path` 与超限 `graph_limit`、`traversal_limit` 分开处理。
- **技能与 MCP**（Model Context Protocol，模型上下文协议）复用 [agent-pack 静态清单](../../agent-pack/references/inventory-contract.md)，只选当前项目。计数单位是客户端声明，同一文件被多个客户端消费可有多条记录。项目级清单可包含与本项目相关的本机设置。缺插件、来源不可读、没有观察记录或接口不兼容时保留未知。文件、设置、批准、授权、连接、工具发现、当前会话加载各自独立。更多信息见菜单 9。首页不探测，清单不传出名称、参数、原文、凭据或存储路径。

## 结构与兼容性

原 JSON（JavaScript Object Notation，结构化数据格式）外层保留 `ok`、`attention`、`exit_code`、`command="home"`、`demo` 和 `data`。首页成功返回 0，仅表示概览可读。以下为合成项目的 `data` 节选。

```json
{
  "schema_version": 1, "mode": "static",
  "items": {"active": 2, "done": 1},
  "progress": {"source": "case", "status": "checked", "visible": 3, "closed": 1, "invalid": 0},
  "health": {}, "health_checked": false,
  "graph": {"outcome": "unknown", "reason": "git-required", "visible": null}
}
```

旧键 `name`、`kind`、`kind_label`、`launcher`、`index`、`items`、`health`、`health_checked`、`tools`、`read_at` 继续提供。读取旧版无版本号的响应时只使用已知键。新脚本检查 `data.schema_version`、`mode`（`static` 或 `demo`）和各区状态。未知数值为 `null`，不要补零。读取时间、索引构建时间、上次检查时间和清单观测时间各有含义。

真实项目中，已声明事项适配器且当前会话尚未取得结果时，`items_pending=true`。即使显式读取过进展，静态首页也不复用适配器结果。请先检查 `progress.visible`，值为 `null` 时，空的 `items` 不表示没有事项。

Python 调用 `RealProvider.overview(observations=[report])` 可传入已有授权的单项目、项目作用域能力观测报告，默认空。报告必须匹配当前清单、项目、引用、来源与修订。客户端导入记录（未核实）与独立检测分别保留。沿用能力观测的客户端记录 300 秒窗口，首页对独立记录也采用该上限。过期、未来时间、字段缺失或分页不完整时工具数未知。只有完整列表的长度与计数一致才接受 0。首页不持久化报告、不继承探测授权。
