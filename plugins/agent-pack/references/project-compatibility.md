# 项目入口升级与回退

[English](project-compatibility.en.md)

**一起升级 agent-pack 和 project-orchestrator。** 项目启动器、终端命令和客户端缓存可能指向不同副本。先用可信新版的 `agenthelm runtime status --offline` 核对运行来源和 `current`。旧宿主配新项目插件也能显示静态首页，但扩展观测可能缺失，且旧宿主没有下述降级保护。

## 混装时哪些操作可用

新版宿主依次在随附插件、用户运行时和客户端缓存里找兼容的项目入口。项目的 `entry.api` 本身无法证明首页静态或资料隐私策略可用。宿主检查本地接口，不试运行旧首页。

- 找到兼容入口时，菜单、`--no-input`、`--output json` 和经新版宿主启动的 `./menu` 都使用新首页。它不执行项目事项工具。
- 只有可识别的旧入口时，保留 `--help`、`scenarios` 及显式 `progress`、`show`。后两项可执行项目声明的事项命令或读取 Case，**只在信任项目及工具时使用**。它们不依赖资料台账。
- 对旧入口拒绝默认首页、检索、序号操作、打开、复制、引用、图谱、维护及其他未确认兼容的命令。缺失或无法识别时拒绝分派。退出码 3，文本说明如何升级。JSON 返回 `ok=false`、`exit_code=3`、`error.code=runtime-incompatible` 和 `error.next`，不要重试旧首页。

## 从 6.17 迁移脚本

读取 `agenthelm project --no-input --output json` 时先检查退出码、`ok` 和 `command=home`。旧版没有 `data.schema_version`，首页可能已运行适配器，缺失索引也可能显示 0。缺版本或未知版本按未知处理，不能据此推断首页安全。

- 真实静态首页为 `data.schema_version=1`、`data.mode=static`。演示为 `demo`。保留 `data.items` 等旧键，字段含义有变化。
- `items_pending=true` 表示尚未运行适配器。即使 `items={}` 也不能判空。`false` 也不能单独证明已检查。只有 `progress.status=checked` 且 `progress.visible` 为数值 0，才能判定已检查范围内的可见事项为零。`partial` 只统计成功读取的部分。
- `progress.visible`、`index.file_count`、`graph.total`、`tools.available` 等数值为 `null` 或缺失时表示未知。先检查对应状态，再使用数字。空 `health` 和 `health_checked=false` 表示没有检查结果，设置清单不能证明会话已加载。
- 需要原事项列表时，显式运行 `agenthelm project progress --all --output json`，成功后读取 `data.items` 数组，另外检查 `data.invalid`。保留原有退出码，带筛选条件无匹配时可返回 1。

## 回退限制和恢复

新版安装器从同一发行版的 npm 包和离线发布包新建用户运行时，都会排除脚本旁的 `test_*.py`。旧安装器（包括 6.17 的 `runtime update`）从发布包安装新版时仍可能保留这些文件。已有目录按原摘要完整核对。遇到同版本内容冲突，请保留原件，使用与原安装一致的来源，或直接运行可信完整包中的命令。

由执行命令的宿主提供 `agent-pack.runtime-use`。6.17 只要目标已安装就可能切换，即使存在资料状态。第 2 代增加以下保护。切换前先核对命令来源，停用旧写入器，私下备份资料状态与[原生收据和配置](native-interfaces.md)。存在原生收据或无法排除其存在时，也会阻止切回不能安全管理归属的旧版，切换不恢复数据。

新版宿主拒绝通过 `runtime install`、`runtime update` 或 `--use` 启用不兼容的项目入口。`runtime use <版本>` 默认预览，加 `--apply` 时重新检查。对可识别的旧运行时，只有既有安装摘要匹配、命令可执行、默认和当前 XDG 缓存及状态根下的 `agenthelm/assets` 都不存在时才允许显式切换，并在文本和 JSON 的 `warning` 中提示风险。发现目录、链接或状态无法核实时拒绝，运行时命令退出 2，保留 `current`。无需清空缓存来解锁回退。

该检查只覆盖本次环境，无法约束其他用户或环境、独立运行的旧版 `wf.py`、历史命令或指向旧程序的启动器。旧程序可能读取旧序号或重新扫描源目录，忽略新版收录选择，旧首页也可能执行工具。缓存隔离无法禁止重新扫描。只在隔离环境配合合成项目运行旧版，已导出的副本需单独处理。

1. 从可信完整发布包解压至独立目录。用其中的 `python3 <目录>/plugins/agent-pack/runtime/agenthelm.py runtime install` 预览，核对来源和目标后加 `--apply`。同版本内容冲突时保留现场，用完整包内命令直接运行，避免覆盖已安装目录。
2. 若兼容版本已经旁置，用新版命令预览 `runtime use <版本>` 并确认后加 `--apply`。再次核对 `runtime status --offline`。必要时将 `AGENTHELM_BIN` 指向已核实的新版 `bin/agenthelm`，再运行 `./menu --output json`。
3. 如曾运行旧检索，先确认项目和当前权限。按[收录选择](../../project-orchestrator/references/asset-graph.md)预览 `./menu graph build --exclude-private`，确认范围后加 `--apply` 重建。检查结果并重新查找，勿沿用旧序号、旧索引或导出页。重建失败时先纠正报错再重试。
