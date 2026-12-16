# 项目入口的技能与 MCP 管理

[English](project-extensions.en.md)

用户通过项目菜单管理扩展时，交给 `agent-pack`。先核对当前入口的命令与授权范围。

菜单第 9 屏「技能与 MCP」对应 `agenthelm project extensions list|dups|show|check|move|dedupe|scope`。

- `list`、`dups`、`show`、`check` 只读，只给事实和阈值。不打分、不排序、不建议删除，证据为 `unknown` 时不下结论。MCP 只显示名字、作用域与指纹，不显示参数值。
- `move`、`dedupe` 转发到 `agenthelm relocate` / `agenthelm dedupe` 并原样展示预览。
- `scope --effective project|user` 预览 Profile 的 `skill_scope` / `mcp_scope` 变更。先备份，只写声明并读回。条目在之后 `sync` / `reconcile` 预览并应用时才移动。

写入向导默认预览。展示预览并取得用户同意前零写入，`--apply` 必须带预览的 `--expect-plan`，应用后读回。命令清单与契约见独立插件 `agent-pack` 的 `skills/agent-pack/SKILL.md` 与 `references/inventory-contract.md`。

扩展配置由 `agent-pack` 读取。Profile 的 `capabilities` 声明可移植 Plugin 根目录、外部 Plugin 目录、独立 Skill 根目录、可移植或原生 MCP 来源、客户端策略、本地凭据环境文件与导入目标。整机恢复用其 `doctor` / `bootstrap`。

Claude local 级 MCP 条目是否弹批准、Desktop 是否加载某条目、同步盘符号链接行为均**未确认**，由真机验证。

## 普通目录和多项目

直接运行 `agenthelm project extensions static --project /A/app --also /B/app` 或 `./menu extensions static`。可重复 `--also`。无需初始化，不运行项目命令。非终端、`--no-input` 或 `--output json` 只列离线快照。普通目录也支持 `extensions list`。已有项目从第 9 屏按 m 进入，原有 1–6 及命令行向导保留。

- 以参数顺序和项目 ID 确认同名目录。a 添加目录，s2 切到第二个项目，r 重读手改。刷新时按项目 ID 保持选择。目录链接改指后若原项目消失，重新选择目录。按条目序号看客户端、作用域、逻辑能力、来源、物理文件、检查时间和逐项状态。文件存在不能证明当前会话加载、连接、批准或授权。
- MCP（Model Context Protocol，模型上下文协议）可用 i 导入与当前选择绑定的单行脱敏 JSON，证据仍未核验。p 先在本机核对可信程序或公开 HTTPS 地址及目标摘要，yes 后仅握手、发现并展开工具。c 可对照两者。仅完整空列表计 0，部分结果和未知均无确切总数。外部程序可能有副作用。离线参数禁止启动与联网。需登录时手工打开客户端 /mcp 或 MCP 设置，批准后刷新重查。脚本继续用 `agenthelm inventory --prepare-probe` 和 `--expect-target`。
- 仅 Claude Code 原生项目条目可按 d 停用、u 恢复。核对项目 ID、设置、共享文件和 Skill 路由，再输入 yes。范围不明、旧归属、摘要改变或缺恢复记录时停止，核对 `agenthelm inventory --static --project 目录` 与客户端设置，勿按名称推断。写后读回本机设置，重启或新会话复核。partial 时按 unrestored 逐项核对。此入口不写全局、插件、Codex 或 Cursor。

## 插件检查与更新

项目检查显示只读安装诊断、能力声明问题和已确认的市场固定提示。更新后逐项核对客户端、步骤状态、版本变化和重新检查的安装版本。部分成功、版本未变或缺少读回证据时，先核对对应市场和手动操作提示，再决定是否重试。旧副本单独迁移。
