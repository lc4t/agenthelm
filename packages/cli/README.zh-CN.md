# @sakanano-moe/agenthelm

[English](https://github.com/lc4t/agenthelm/blob/main/packages/cli/README.md) · **简体中文**

[agenthelm](https://github.com/lc4t/agenthelm) 的命令行。agenthelm 是跨 Agent 的项目管理插件集，适用于 Claude Code、Codex 与 Cursor，包含四个插件：agents-init（项目契约）、project-orchestrator（项目生命周期）、agent-pack（Plugin / Skill / MCP 管理）和 opinion-manager（Agent 行为规则）。

> 命令行界面默认英文，可切到中文（`AGENTHELM_LANG=zh`，或 `agenthelm config language zh --apply`）；两种语言设置的区别见根 [README](https://github.com/lc4t/agenthelm#readme)。

- **安装、检查与更新插件**：经各客户端自己的市场完成。写操作默认只预览，加 `--apply` 才执行。
- **用户级运行时**：一次 `npx @sakanano-moe/agenthelm runtime install --apply`，之后项目启动器打开菜单不联网、不经过 npx，也不需要 AI 客户端。
- **不需要 AI Agent 的项目菜单**：`agenthelm project` 或项目根目录的 `./menu`，用来找资料、看进展、读项目指南、检查与维护、记录事项，全程不调用模型。

需要 Python 3.11+（使用 npx 时另需 Node.js 18+）。只在 macOS 与 Linux 上验证过。离线时，从 GitHub Releases 下载发布包，解压后运行 `python3 <解压目录>/plugins/agent-pack/runtime/agenthelm.py runtime install --apply`。完整中文说明见仓库的 [README](https://github.com/lc4t/agenthelm#readme) 与 [INSTALL.md](https://github.com/lc4t/agenthelm/blob/main/INSTALL.md)。

## 常用命令

```bash
npx @sakanano-moe/agenthelm install                   # 预览：安装插件到检测到的客户端
npx @sakanano-moe/agenthelm install --apply
npx @sakanano-moe/agenthelm runtime install --apply   # 只需一次：用户级运行时
npx @sakanano-moe/agenthelm project --demo study      # 用虚构项目体验项目菜单
./menu                                                # 在已初始化的项目里打开菜单
./menu find 笔记 2026-10                               # 不进菜单：直接查；--output json 给脚本用
npx @sakanano-moe/agenthelm check                     # 只读：插件、项目模板与 Opinion 是否落后
npx @sakanano-moe/agenthelm update --apply            # 更新（先不加 --apply 预览）
agenthelm runtime status --offline                   # 核对命令来源与当前版本
agenthelm runtime use <版本>                          # 预览切换到已安装的版本
agenthelm runtime install --apply --use             # 候选版（-rc.N）默认只装在旁边、不成为 current；加 --use 才切换
```

静态首页不运行项目事项工具。`items_pending=true` 表示尚未执行，计数为 `null` 表示未知。信任项目和工具后，可运行 `./menu progress --all` 查看事项。

**切回旧版前**，停下仍能写入的旧脚本和 MCP 服务。用可信新版执行上面的状态检查和切换预览。核对兼容性后才给 `runtime use` 加 `--apply`。检查只覆盖本次环境的资料状态和当前进程有效主目录下的原生归属记录。用过 `--home` 或工具的 `home` 参数时，另行核对每个主目录。

若目标无法安全处理本机资料索引、查询序号或 Claude 原生归属记录，或无法排除风险，切换退出 2，保留 `current`。请保留所有记录并选择兼容版本。切换程序不恢复数据。独立旧程序仍可切换、重扫源文件或覆盖记录。

**Claude Code 原生同步脚本。** `sync` 和 `reconcile` 仅在实际替换冲突项时新增摘要要求。已核实的受管更新照常执行。没有冲突时，即使带 `--replace`、`--replace-mcp` 或 `--replace-skills` 也不新增摘要要求。

1. 保持原项目、范围、类型、存储和替换选项，去掉 `--apply` 预览，逐项核对目标和改动。
2. 确认后加 `--apply --expect-plan <摘要>`，传入已审预览的 `plan_digest`。MCP 工具先预览，核对后用 `apply=true` 和 `expectPlan` 传入同一摘要。计划变化后重新预览并核对，勿自动重取摘要。

用 `--verify-legacy` 补录旧安装身份时，仍须在命令行单独预览并用该次核对过的摘要确认。补录不授权替换。

解包后可查阅 `project-compatibility.md` 和 `native-interfaces.md`。npm 包内的目录为 `runtime/plugins/agent-pack/references/`，离线归档根目录下为 `plugins/agent-pack/references/`。

退出码：0 成功；1 没有结果或有必须处理的项；2 用法错误或运行时切换被拒绝；3 运行时缺失或不兼容；4 能力不可用；5 写入冲突；6 执行失败。

许可证：MIT
