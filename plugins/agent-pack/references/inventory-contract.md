# `agenthelm inventory` 输出契约（schema_version 1）

English: [inventory-contract.en.md](inventory-contract.en.md)

只读命令，回答「各客户端现在能看到哪些 Skill 与 MCP、装在哪个存储与作用域、哪些重复、哪些来源可识别」。输出供人阅读，也供后续写入命令与菜单界面读取，所以 JSON 是契约：**键只追加，不删除、不改含义**；破坏性变化必须升 `schema_version`。

## 跨项目静态清单

```sh
agenthelm inventory --static --project A/app --client codex --type mcp --output json
agenthelm inventory --project A/app --project B/app --client claude --client codex --client cursor --output json
```

`--static` 或重复 `--project` 选择独立的 `mode: static` 契约。可省略目录使用当前目录，同一路径的别名只列一次。目录按输入顺序列在 `projects[]`，不存在或非目录时报参数序号并退出 2。普通目录无需 Profile，不向上搜索，不读取项目适配器或执行钩子。即使指定 `--client all` 也不探测、不联网、不写入。文件损坏或链接不可读时带项目和来源记入 `unknown[]`，继续其余来源。单目录且省略 `--static` 时使用下文的旧接口。

### 项目来源与证据

以下路径相对选中的项目根。2026-12-15 核对厂商文档，未验证运行中的客户端。Skill 指直接子目录中的 `SKILL.md`，MCP（Model Context Protocol，模型上下文协议）按对应服务表读取。

- Claude Code 的 [Skill](https://code.claude.com/docs/en/skills) 在 `.claude/skills/`。[MCP](https://code.claude.com/docs/en/mcp) 读取 `.mcp.json` 的 `mcpServers`，交互批准选择未知。另按驱动读取 `~/.claude.json#projects` 中与规范目录精确匹配的 `local` 项，其他结构不猜测。
- Codex 的 [Skill](https://learn.chatgpt.com/docs/build-skills) 在 `.agents/skills/`。这里只查选定根，客户端还可能读取祖先目录。[MCP](https://learn.chatgpt.com/docs/extend/mcp?surface=cli) 读取 `.codex/config.toml` 的 `mcp_servers`，项目是否受信任未知。
- Cursor 的 [Skill](https://cursor.com/docs/context/skills) 在 `.cursor/skills/`、`.agents/skills/`，另列 `.claude/skills/`、`.codex/skills/` 兼容入口。[MCP](https://cursor.com/docs/context/mcp) 读取 `.cursor/mcp.json` 的 `mcpServers`。两个官方入口现重定向到 Agents Window 文档，具体 Cursor 版本是否采用这些路径及同名优先级均未确认。
- `source_kind` 区分 `native`、驱动声明的 `compat` 和 `plugin`。插件只列用户包目录和已有市场读取器可识别、位于 HOME 下且有 `plugin.json` 的候选包，读取其 `skills/` 与 `mcp.json`。未验证启用情况、动态注册及独有插件格式。Skill 版本优先取顶层 frontmatter 的 `version`，其次取包版本，缺失为 `null`。
- `evidence: file` 仅表明有文件证据。加载状态 `loaded` 恒为 `unknown`，`enabled` 仅在驱动识别到明确停用时为 `false`。不推断连接、授权或工具数量。默认省略绝对路径、链接目标、命令、参数、URL、环境和请求头。显式 `--include-description` 会附上最多 1,536 字符的原文。

### 静态引用与重读

`agent_pack_static_inventory.observe_projects(home, projects, clients=None, types="all", scope="all")` 每次重读，返回 `schema_version: 1`、`mode: static`。先按 `mode` 分流，静态结果不能直接交给旧写入命令。

- `agent_pack_config.project_id(path)` 取规范绝对目录的文件系统字节做 SHA-256，前 32 个十六进制字符加前缀 `p-`。同名目录和中文目录独立，搬家后重新选择。`label` 只用于显示。`user` 每个入口只列一次，`project_id: null`，`project_ids` 列出本次选中的潜在影响项目。`project`、`local` 绑定一个项目。
- `skills[]`、`mcps[]` 中 `logical_id` 按类型和逻辑名分组。Skill 的 `logical_name` 优先取 frontmatter，`name` 保留目录名。`source_id` 区分项目、文件入口和本地分区。`ref` 进一步绑定类型、客户端、作用域和配置键或目录名。`file_id` 按设备和 inode（文件节点号）判断同一物理文件，仅用于本次观察。`shared_sources[]` 给出关联引用和影响范围，不代表同一配置键或可删除。
- 用新结果调用 `resolve_ref(report, ref, project_id=..., revision=..., snapshot_id=...)`。后三项可选。`revision` 绑定物理文件、已解析的 MCP 条目或 Skill 文本摘要和来源记录，`snapshot_id` 还覆盖筛选、项目、其他条目及诊断。任一校验失效须重新判断。摘要不覆盖 Skill 附件，不可充当写事务的文件锁。
- 原生入口可带 `legacy_ref`。多项目中的旧项目或本地引用须指定项目。缺失、歧义或过期抛出 `ValueError`，从不选择首项。`ownership.status` 为 `unknown|legacy|ambiguous|recorded`。旧同步记录没有项目身份时保留为线索，多份声明不定归属，单份显式项目身份也只代表记录声明。旧包名、目录末段、同名及同文件均不授予管理权。
- `skill_hints[]` 比较用户级跨端同名项的内容、独立副本及链接差异。`mcp_hints[]` 比较同名条目的目标，`target_relation` 取 `same|different|unknown`。跨项目的相同相对脚本或二进制路径缺少启动上下文时记为 `launch-context-unknown`。只读提示保留所有独立入口，不合并。文件相同的 agy 用户入口在旧清单中也移到 `shared_sources[]`。

### 状态与证据边界

静态清单增加 UTC（协调世界时）`checked_at` 和每行的 `status`。各维度含 `state/evidence/reason/next`，有设置依据时另给 `source`。区分定义 `configured`、条目开关 `enabled`、实际加载 `loaded`、连接 `connected`、项目批准 `approved`、身份授权 `authorized`、客户端工具发现 `tools`。插件另列 `plugin_enabled`。状态通常为 `yes|no|unknown`。空定义、无明确键、作用域不明时相应项保持未知。文件和设置无法证明本次会话可用。快照增加这些状态的摘要，检查时间不参与摘要。升级后请重取快照。

2026-12-15 核对的官方资料为滚动文档，除下述明确版本外，具体客户端构建号和实机结果均未确认。

- [Codex 配置参考](https://learn.chatgpt.com/docs/config-file/config-reference)明确了 `mcp_servers.<id>.enabled` 和 `plugins."插件名@市场名".enabled`。前者只标明当前配置层，后者只读用户 `~/.codex/config.toml` 的显式布尔值，要求清单能识别出 `plugins/cache/<市场>/<插件>/<版本>` 且清单名吻合。普通包、缺市场名、仅有默认开关时未知。受信项目覆盖、托管策略、插件内单服开关和有效合并值未核验。
- [Claude Code 项目批准与工作区信任](https://code.claude.com/docs/en/mcp#project-server-approvals-and-workspace-trust)记载 v2.1.207 前后本地设置的信任规则有变化。仅为项目 `.mcp.json` 读取默认用户 `~/.claude/settings.json`、项目 `.claude/settings.json` 和 `.claude/settings.local.json`。任一层 `disabledMcpjsonServers` 明确拒绝优先。用户层 `enabledMcpjsonServers` 或 `enableAllProjectMcpServers: true` 只证明显式允许设置。仅项目或本地允许仍为 `workspace-trust-unknown`，不运行 Git 判断跟踪状态。交互选择落盘键、托管层、配置目录重定向及 `local` 服务器是否需批准均不猜测。v2.1.221 起部分客户端可展示缓存的工具数，不能据此认定在线。
- [Cursor 的 MCP 文档](https://cursor.com/docs/context/mcp)现重定向，保留文件证据。具体版本的开关、授权和会话接口留候选版实机核验。

### 单入口独立检测

```sh
agenthelm inventory --static --project A --client codex --type mcp --output json
agenthelm inventory --project A --client codex --type mcp --output json \
  --probe "$REF" --project-id "$PROJECT_ID" --revision "$REVISION" --snapshot-id "$SNAPSHOT_ID" \
  --trust-executable /opt/example/bin/docs-mcp --prepare-probe
agenthelm inventory --project A --client codex --type mcp --output json \
  --probe "$REF" --project-id "$PROJECT_ID" --revision "$REVISION" --snapshot-id "$SNAPSHOT_ID" \
  --trust-executable /opt/example/bin/docs-mcp --expect-target "$TARGET_DIGEST" --expand-tools
```

从首条结果取目标行的 `ref/revision`、目标项目的 `project_id` 和顶层 `snapshot_id`。第二条复用全部目录和筛选条件，去掉 `--static`。核实可执行文件后手工指定绝对路径。每次手动刷新都重新读取，执行后复核快照。只接受一个原生 MCP 静态引用，拒绝旧引用、归属冲突、旧记录未标项目、配置软链、重复键、过期快照及 `--include-description`。用户级入口仍属全局，结果保留 `project_id: null` 和 `project_ids`，另用 `selected_project_id` 表示观察上下文。显式拒绝、停用或客户端待批准时跳过启动。独立授权不改变客户端批准。

**授权顺序**　静态选择 → 离线预览 → 人工核对原配置和目标 → 显式授权 → 复核快照和执行内容 → 只读发现 → 再验快照。

从第二条的 `mode: probe-preview` 取 `target_digest`。即使无参数也须核对后用第三条命令确认。摘要绑定项目、引用、版本、快照及完整目标。请勿自动串接预览和执行，也勿把服务返回文本当作命令。配置或程序变化后须重新核对。预览只给出程序 SHA-256 和参数个数，完整参数请在原配置核查。

- 本地 stdio（标准输入输出）仅支持 macOS/Linux 项目目录外、规范绝对路径精确匹配的独立 ELF 或 Mach-O 程序，或首行以绝对路径指定当前 Python 3 加 `-I` 的隔离脚本。文件上限 256 MiB。摘要覆盖文件内容、解释器和参数，启动前复核私有副本。仅接受不重复的 `--stdio`、`--read-only`、`--quiet`、`--no-color`、`--transport stdio`、`--log-level error|warn|warning|info`，后两项也可用等号。拒绝位置参数、脚本参数、环境注入、启动目录和常用解释器、包启动器。临时 HOME 和工作目录，固定系统 PATH，不经 shell。**程序仍以当前用户权限运行**。动态库和依赖未锁定，依赖原安装目录的程序可能无法启动。
- 远程检测将预览和执行两处的路径选项换成 `--trust-https https://docs.example/mcp`，须与原生 URL 精确相同。仅接受公开、无密钥的 HTTPS 域名和简单路径，默认 443 端口。显式确认后才解析 IPv4，遇到非公网地址拒绝，同次请求固定地址并按原主机验证证书。不接受凭据、请求头配置、查询串、重定向、代理、登录或旧 SSE 端点。
- 按 [Streamable HTTP（可流式传输的 HTTP）](https://modelcontextprotocol.io/specification/2025-11-25/basic/transports) 向同一目标 POST，读取 JSON 或 SSE（Server-Sent Events，服务器发送事件）响应。会话标识只在本次内存中使用。不中途换目标、续传或重启过期会话。[HTTP 授权状态](https://modelcontextprotocol.io/specification/2025-11-25/basic/authorization) 401 和 403 分别记为独立检测的 `required` 和 `denied`，客户端授权保持独立。按 `manual_review` 到所选项目的客户端核查。
- MCP 仅实现 [2025-11-25 初始化](https://modelcontextprotocol.io/specification/2025-11-25/basic/lifecycle)、[stdio 换行分帧](https://modelcontextprotocol.io/specification/2025-11-25/basic/transports) 和 [工具分页](https://modelcontextprotocol.io/specification/2025-11-25/server/tools)。依次发送 `initialize`、`notifications/initialized` 和 `tools/list`，仅把 `nextCursor` 当作下一页数据。不调用工具、不响应服务端请求、不登录。总通信限时 5 秒，最多 1 MiB、32 页、1,024 个工具、32 条通知。服务端错误文本不作为授权依据。
- `mode: probe` 中 `independent` 和 `client_tools` 分别给出来源、连接、工具、数量和原因。仅 `complete` 给整数，完整空列表为 0。超时、协议不符、无工具能力、非法响应等为 `unknown`，有有效页后失败为 `partial`，两者 `count: null`。游标循环、重复工具和超限停止。仅显示通过检查的工具名，其他为 `null`。默认 `description: null`。显式 `--expand-tools` 才显示最多 256 字符的中英文普通说明，先检查全文。含控制字符、密钥线索、路径、疑似指令、非普通文本或超过 4,096 字符时隐藏，`description_reason` 说明原因。筛查有误判与漏判，`untrusted: true` 标记的数据只供展示。退出码 0 表示预览成功、检测完整或成功导入记录，1 表示请求的独立检测未完成，2 表示输入或身份校验失败。退出码不表示会话已就绪。

### 客户端记录与下游接口

可单独使用 `--client-evidence` 替代 `--trust-executable`，也可并用。由操作者或受信适配器通过标准输入提供一份规范化记录（2 秒内结束，最多 1 MiB）。以下占位值须替换为同一快照的标识和最近 300 秒内的带时区时间。记录仅标为 `client-report`，无法验证提供者身份。勿直接传入原始命令输出或凭据。

```json
{"ref":"r-…","project_id":"p-…","revision":"v-…","snapshot_id":"snapshot-…","observed_at":"<ISO-8601>","status":"Connected","complete":true,"tools":["read","find"]}
```

也可从**已有** [Claude Agent SDK（软件开发工具包）TypeScript 会话](https://code.claude.com/docs/en/agent-sdk/typescript#mcpserverstatus) 读取 `mcpServerStatus()`。官方 `source` 需要 v0.3.274 及以上。由会话宿主筛出唯一匹配项，去掉 `config`、错误和无关字段，保留相同四个身份字段和时间戳，将上例的 `status/complete/tools` 换成以下字段。

```json
{"mcpServerStatus":[{"name":"docs","source":"project","status":"connected","tools":[{"name":"find","description":"Find documents."}]}]}
```

核对 `name/source` 和可选 `scope`。仅 `connected` 且有 `tools` 数组才计数，缺失为未知。`pending` 不推断为待批准。所有外部记录均带 `verified: false` 和 `provenance: unverified-import`，仅说明导入时的报告，不能证明会话实况或用于授权、写入。独立检测的结果也不能替代客户端证据。

- 只在确认来源和范围后输入。状态词取自 [Claude Code Server status（服务器状态）](https://code.claude.com/docs/en/mcp#server-status)，支持 `Connected`、`Failed to connect`、`Needs authentication`、`Pending approval`、`Rejected`、`Disabled for this project` 和 `unknown`。需授权时由用户在该客户端完成后重查。完整列表才传 `tools` 和 `complete: true`，数量未知时两者省略。`comparison` 区分 `same|tools-differ|count-differs|connection-differs|authorization-differs|unknown`。对比仅说明工具名、连接或授权提示的差异。
- 不自动执行可能批量连接的客户端命令。手工在 Claude Code 的 `/mcp` 或针对已核验单项的 `claude mcp get <name>` 查看。Codex 可通过[已有 App Server 的 `mcpServerStatus/list`](https://learn.chatgpt.com/docs/app-server)指定 `threadId` 和 `serverName` 复核，Cursor 在对应项目的 MCP 面板核验。无法区分同名来源时保留未知。上述路径、缓存、策略、真实授权与版本差异留 RC（Release Candidate，候选版）核验。
- 诊断模块调用 `agent_pack_capability_state.readiness(report, row)` 或 `readiness(probe_result)` 取建议级证据。`agenthelm inventory --probe` 和项目菜单的独立检测入口都使用所选静态清单的筛选条件和标识调用 `agent_pack_capability_probe.probe(home, projects, *, ref, project_id, revision, snapshot_id, clients=None, types="all", scope="all", trust_executable=None, client_record=None, prepare_probe=False, expect_target=None, trust_https=None, expand_tools=False)`。主动探测前须核对目标摘要并单独授权。项目菜单按 `ref` 和项目检查具体来源、时间及所需状态。仅有文件、同名、开关、独立握手或导入记录均不证明当前会话已加载。缺证据时保留未知并提示用户核验。

## 旧单项目接口

```
agenthelm inventory [--output json|text] [--client claude|codex|cursor|agy|gemini|claude-desktop|all]… [--type skills|mcp|all]
                    [--scope project|user|all] [--project 目录] [--include-description] [--lang zh|en|auto]
```

- 默认读 claude、codex、cursor、agy、全部类型与作用域；`--project` 缺省为当前目录。`--scope project` 同时包含 Claude 的 `local` 级。
- 默认不执行客户端命令，显式点名的可选探测见下文。退出码 0；参数错误 2。文件缺失视为没有该存储；文件存在但损坏则写入 `unknown[]`，不崩溃。
- `--output text` 随界面语言（`AGENTHELM_LANG` 或 `--lang`）；JSON 的键与取值（含原因代码）固定为英文标识。
- 默认不输出 description 文本；`--include-description` 才在 `frontmatter.description` 给出（截断到 1,536 个字符）。
- 路径用 `~`（家目录）与 `<project>`（项目根）缩写；符号链接目标位于这两处之外时保持绝对路径。

## 证据等级 `evidence`

`file`（读文件得到）、`setting`（读设置键得到）、`cli`（问客户端命令行得到）、`unknown`（官方文档没有给出判定手段，或文件损坏）。**旧单项目条目只产生 `file` 与 `unknown`**，`setting`、`cli` 为后续版本保留。证据为 `unknown` 的条目不参与任何「生效」结论；契约里没有「可删除」类字段，处置建议由后续命令在证据充分时另行给出。

## 顶层

`schema_version`、`generated_by`、`project`、`clients`、`filters{type,scope}`、`skills[]`、`mcps[]`、`summary.per_client`、`duplicates{skills[],mcps[]}`、`overlap_hints[]`、`unknown[]`。

## Skill 条目

`ref`、`name`、`client`、`scope`（`user|project`）、`store`、`path`、`frontmatter{name[,description]}|null`、`description_bytes`、`description_chars`、`when_to_use_chars`、`when_to_use_bytes`（frontmatter 的 `when_to_use`，没有则 0）、`skill_md_bytes`、`skill_md_lines`、`dir_bytes`、`file_count`（技能目录内文件总字节数与个数，目录内符号链接只计不跟随；超过 20000 个文件时为 `null` 并带 `dir-too-large`）、`content_sha256`（SKILL.md 全文）、`name_matches_dir`（frontmatter 无 name 时为 `null`）、`frontmatter_ok`（有 name 与 description）、`is_symlink`、`link_target_kind`（`relative|absolute|outside-home|null`，`absolute` 指家目录内的绝对路径）、`symlink{is_symlink,target}`、`origin`、`version`、`stale`、`loaded`、`precedence`、`shadowed_by`、`evidence`、`issues[]`。

- `origin`：`{kind, detail}` 为第一版键；结构化形式 `{type, id, version, latest_known, evidence}`：`type` 为 `plugin`（可识别的 agenthelm 插件）、`marketplace`（位于客户端市场缓存目录的插件）、`git`（符号链接目标位于某个 git 仓库内）、`unknown`；`latest_known` 是本机各客户端插件目录里找到的同名插件最高版本，**不联网**，找不到为 `"unknown"`。没有 `manual` 值：无法区分「手工放置」与「来源不明」，一律 `unknown`。`kind`：`agenthelm-plugin`（解析符号链接后位于 `plugin.json` 声明为 agenthelm 仓库的插件内）、`state-record`（Claude 的同步状态记录 `~/.claude/agent-pack/state/*.json` 登记了它）、`unknown`。
- `stale` 只对 `agenthelm-plugin` 给 `true|false`：版本低于本机各客户端插件目录里找到的同名插件最高版本为 `true`；`false` 只表示本机没有更新的副本，不代表云端最新。其余一律 `"unknown"`，不猜。
- `loaded`：本版本恒为 `"unknown"`（要判定须读 `skillOverrides`、`[[skills.config]]` 等设置键，本版不读，证据等级为 `setting`，保留）。`precedence`：`unique`（无同名）、`winner`、`shadowed`、`both-load`、`unknown`；`shadowed_by{store,rule,evidence,source_url}` 只在官方文档明确优先级且本条目落败时给出。
- `issues[]`：`broken-symlink`、`frontmatter-missing`、`description-missing`、`name-mismatch`、`skill-md-too-large`、`dir-too-large`。
- 读取的存储：Claude `~/.claude/skills`、`<project>/.claude/skills`；Codex `~/.codex/skills`、`~/.agents/skills`、`<project>/.agents/skills`；Cursor `~/.cursor/skills`、`~/.agents/skills`、`<project>/.cursor/skills`、`<project>/.agents/skills`。以点开头的条目（如 `.system`）跳过。未覆盖：企业/管理员级目录、从子目录向上逐级扫描、Cursor 对 `.claude/skills` 的兼容加载。

## MCP 条目

`ref`、`name`、`client`、`scope`（`user|local|project`）、`store`、`transport`（`stdio|http|sse|unknown`）、`command`、`args[]`、`url`、`url_host`（仅远程，只有主机名，不含端口与 query）、`env_names[]`（`env` 的键名）、`env_var_names[]`（涉及的环境变量名：`env` 键名加 `${VAR}` 引用，仅名字）、`header_names[]`、`has_inline_secret`（布尔：是否存在内联的凭据值；不给键名、不给值）、`fingerprint`、`fingerprint_fields[]`（参与指纹的字段名：`["command","args"]` 或 `["url"]`）、`origin`、`loaded`（`"unknown"`，文件自己关闭的条目为 `"no"`）、`precedence`、`shadowed_by`、`evidence`、`notes[]`。

- **绝不输出 `env` 值、`headers` 值、令牌**：只给键名（`env_names`、`header_names`）。`args` 与 `url` 里疑似凭据的值替换为 `<redacted>`，URL 的用户信息与查询值同理；`${VAR:-默认值}` 只保留 `${VAR}`。
- `fingerprint`：对**已脱敏**的 `command+args` 或 `url` 取 SHA-256，用于判重，不含 `env` 与 `headers`。
- 读取的存储：Claude `~/.claude.json`（用户级 `mcpServers`）、`~/.claude.json` 内 `projects[<项目绝对路径>].mcpServers`（local 级，按官方文档示例的结构读取，结构不符记 `unknown`）、`<project>/.mcp.json`；Codex `~/.codex/config.toml`（`mcp_servers`）、`<project>/.codex/config.toml`（带 `notes: ["codex-project-requires-trust"]`，信任记录读不到）；Cursor `~/.cursor/mcp.json`、`<project>/.cursor/mcp.json`。

## 条目引用 `ref` 与版本兼容约定

- `ref` = `<kind>:<name>@<客户端>:<作用域>`，`kind` 为 `skill` 或 `mcp`，例如 `skill:pdf-notes@claude:user`、`mcp:github@claude:local`。同一客户端与作用域下，Skill 位于「主存储」之外的条目加后缀 `#agents`（主存储：Claude `~/.claude/skills` 与 `<project>/.claude/skills`；Codex `~/.codex/skills` 与 `<project>/.agents/skills`；Cursor `~/.cursor/skills` 与 `<project>/.cursor/skills`；其余即 `~/.agents/skills`、Cursor 的 `<project>/.agents/skills`），同一客户端有多个次级存储时旧引用可能重名，跨项目请使用静态引用。
- 兼容约定：**新增键不升 `schema_version`**；删除键、改变键含义或取值集合的收窄才升主版本。消费方遇到不认识的 `schema_version` 应降级为「不可用」，不要猜测字段含义；遇到不认识的新键应忽略。

## 汇总与重复

- `summary.per_client.<客户端>`：`skill_count`、`description_bytes_total`（每个条目的 description 字节数之和，不含 name，不含客户端的截断或格式化）、`description_bytes_distinct_files`（指向同一文件的只算一次）、`mcp_count`。
- `duplicates.skills[]`：同一客户端内同名且位于不同存储。`relation`：`same-file`（解析后是同一文件）、`identical`（SKILL.md 内容相同）、`different`、`unknown`。跨客户端不算重复。
- `duplicates.mcps[]`：`kind: same-name`（同客户端同名跨存储，`relation` 按指纹）与 `kind: same-fingerprint`（同指纹不同名）。
- `effective`：「哪一份生效」，只在官方文档给出优先级时有 `store`，否则 `store: null` 并给 `rule` 与 `evidence: unknown`。
  - Claude Skill：企业 > 个人 > 项目（用户级胜出；企业级未读）。出处 <https://code.claude.com/docs/en/skills>（「Resolve skills that share a name」，2026-11-18 读取）。
  - Claude MCP：local > project > user，整条目取用不合并字段。出处 <https://code.claude.com/docs/en/mcp>（「Scope hierarchy and precedence」，2026-11-18 读取）。项目级 `.mcp.json` 需要逐项目批准而批准状态本版不读，所以只有 local 胜出时给结论，其余为 `project-approval-unknown`。
  - Codex Skill：同名不合并，两份都出现在选择器，`rule: both-load`。出处 <https://learn.chatgpt.com/docs/build-skills>（2026-11-18 读取）。
  - Codex MCP：官方页面（<https://learn.chatgpt.com/docs/extend/mcp?surface=cli>，2026-11-18 读取）只说项目级仅对受信任项目生效，没有给同名优先级，记 `project-trust-unknown`。
  - Cursor：同名优先级文档未说明（设计文档 #82 §2.3，**本次未重读，未确认**），记 `precedence-undocumented`。
- `overlap_hints[]`：不同名、同客户端、description 的词元集合 Jaccard 相似度 ≥ 0.8（每边至少 5 个词元；英文按单词，中文按相邻二字）。`hint_only: true`，只是机械提示，不声称语义相同。

## 目标判定（MCP，#184）

指纹只是已脱敏参数的摘要，同指纹的两条可能启动不同的服务：长于 64 字符的路径参数与形似令牌的服务标识被脱敏为 `<redacted>`，`env` 值与 Codex 的 `cwd` 不进指纹。**指纹与分组 id 不变**（`ext-decisions.json` 按组 id 记录决定）；本节的比较在进程内用原值完成，输出只有类别名、序号与可展示的标签，不含任何原值。`schema_version` 保持 1，键只追加。

- **每个有指纹的 MCP 条目新增**（无指纹为 `null`）：
  - `target`：`{kind, label, basis[]}`。`kind` 取 `remote`（URL）、`package`（`npx`、`bunx`、`uvx`、`pipx run`、`pnpm dlx`、`yarn dlx`、`npm exec` 启动的包，标识为规范化包名加版本规格）、`script`（解释器的第一个位置参数或 `-m` 模块）、`binary`（其他命令）、`opaque`（选项布局无法可靠解析，如 `docker run`、`python -c`、表外的带值选项；一律不猜）。`label` 只含可展示内容：remote 为 `host + path`（无查询），形似令牌的值显示为 `<redacted>`。`basis[]` 记目标取自哪里（`command`、`args[i]`、`url`）。
  - `target_class`：`t-<指纹前 8 位>.<序号>`。同一份输出内取值相同即目标等价（目标、其余参数、`env` 非密钥值、`cwd`、URL 的路径与查询都相同）；序号按条目的既有排序依次分配，只在本份输出内有意义，不跨运行比较，不入决定文件。
- **比较的字段**：目标；其余 `args`（`${VAR:-默认}` 规范化为 `${VAR}`，顺序敏感）；`env` 的非密钥值（键名命中密钥规则或值是强密钥形状的位置不比较）；`cwd`；URL（scheme 与 host 大小写、默认端口、末尾斜杠不算差异，路径、查询、非默认端口算差异）。`headers` 不参与。**凭据位置**（强密钥形状的参数、紧随密钥名选项的值、密钥名键的 `env` 值、URL 的用户信息与凭据形状的查询值）整体掩码，只比较它们是否相同。
- **关系** `target_relation`：`same`；`different`（`differs_in[]` 取 `target|args|env|cwd|url`）；`unknown`（`reasons[]` 取 `opaque-launcher`、`credential-differs`、`unreadable`）。含 `opaque` 条目时只有 `env`、`cwd`、`url` 的差异算 `different`，其余为 `unknown`。
- **`duplicates.mcps[]`**：`same-fingerprint` 与 `same-name` 的组各加 `target_relation`。`same-fingerprint` 组只有 `same` 留在这里，`different` 与 `unknown` 移入 `mcp_hints[]`；`same-name` 组不移动，`relation` 取值不变。
- **`mcp_hints[]`**（顶层，仅非空时出现，是最后一个键）：`{kind, id, client, names[], stores[], fingerprint, target_relation, differs_in[], reasons[], refs[]}`。`kind` 取 `same-fingerprint-different-target` 或 `same-fingerprint-target-unconfirmed`；`id` 与该组作为重复组时相同（`g-` 加 `mcp|客户端|指纹` 的 SHA-256 前 10 位）。它不是重复，不进重复计数；`--output text` 增加一节「MCP 提示（不算重复）」。
- **有意的输出差异**：同指纹但目标不同或无法确认的条目不再成组；`mcps[]` 条目多 `target` 与 `target_class`；顶层可能多 `mcp_hints`。没有这种碰撞的输入，输出去掉新键后与 6.15.0 逐字节相同。
- **局限**：启动器选项表（`agent_pack_mcp_target.py` 里的数据表）覆盖不全，表外形式记 `opaque` 或 `binary`，向「降级为提示」方向失败，不向「误判为重复」方向失败；OAuth、`mcp-remote` 等传输形态不在本节处理（`mcp-remote` 只识别为 `package`）。

## 已知取舍与局限

- 旧单项目输出不计 Cursor 兼容路径，静态清单另列为 `compat`。
- **指纹基于脱敏后的参数**：`fingerprint` 取的是已替换为 `<redacted>` 的 `command+args` 或 `url`，所以仅在被脱敏的位置上取值不同（例如 `args` 里两个不同的密钥值，或 URL 查询里不同的 token）的两条会得到同一个指纹，被判为「内容相同」。这是为了让摘要不泄露凭据而接受的取舍；`has_inline_secret` 可提示该条目含内联凭据，判重结论对这类条目只作提示。

## `unknown[]`

`{store, client, reason}`。`reason`：`invalid-json`、`invalid-toml`、`unreadable`、`too-large`、`unexpected-structure`、`claude-local-structure-unrecognized`。

## Claude Desktop（`claude-desktop`，只读）

`--client claude-desktop` 读取 Claude Desktop 应用的 `claude_desktop_config.json`，作为**独立目标**，不并入 `claude`（独立 CLI 不读该文件）。**不在默认客户端集合内**：须点名 `--client claude-desktop` 或用 `--client all`；默认输出与此前一致。

- 位置（官方文档，<https://modelcontextprotocol.io/docs/develop/connect-local-servers>，2026-11-18 读取）：macOS `~/Library/Application Support/Claude/claude_desktop_config.json`，Linux `~/.config/Claude/claude_desktop_config.json`；Windows 为 `%APPDATA%\Claude\claude_desktop_config.json`，本命令不解析，只在 `unknown[]` 记 `platform-unsupported`。
- 条目：`client: claude-desktop`、`scope: user`、`store: "desktop-config"`（符号名；真实路径在顶层 `desktop.path`），字段同 MCP 条目；顶层追加 `desktop{path, exists, parse_ok}`（仅选择了 `claude-desktop` 时出现；`parse_ok` 在文件不存在时为 `null`）。`unknown[]` 里该文件的 `store` 同为 `desktop-config`。没有 Skill 目录，也没有项目级，所以 `--type skills`、`--scope project` 下为空。文件里含 `${...}` 的条目带 `notes: ["variable-expansion-unconfirmed"]`（官方文档没有说明该文件是否展开变量）。
- 文件不存在记 `unknown` 的 `not-found`；损坏记 `invalid-json`、`unexpected-structure`。
- `doctor --client claude-desktop` 只读、只给观测与警告，永不产生 `issues`，不改变 `ok` 与退出码。
- `doctor --client claude`：项目受管的 MCP 若在 `claude_desktop_config.json` 里也有同名条目，`clients.claude.shadowed_by[]` 追加一条建议级提示（键只在有发现时出现）：`{name, by, store, applies_to: "desktop-local-code-tab", cli_affected: false, severity: "advisory", evidence: "file", precedence_confirmed: false, source_url}`，并写入 `warnings`。该提示仅涉及 Desktop 本地 Code 标签；独立 CLI 不受影响。**优先级未确认**：设计文档 #82（2026-11-11 读取）引用过「同名时 Code 标签使用 `claude_desktop_config.json` 的定义」，2026-11-18 重读 <https://code.claude.com/docs/en/desktop#mcp-servers-from-the-claude-desktop-chat-app> 时该页只写「Desktop 把该文件的服务器与 `~/.claude.json`、`.mcp.json` 里的一起加载进本地 Code 标签」，没有同名优先级，所以 `precedence_confirmed` 为 `false`，措辞为「可能改用」。

## 平台

支持 macOS 与 Linux 的路径解析；Windows 路径只在文档说明，本命令不解析。

## `cli` 键（只在点名运行客户端命令时出现）

`--client agy`（或 `all` 且程序存在）时，顶层追加 `cli`：`{<客户端>: {evidence, ok, reason, plugins[]}}`。`evidence` 为 `cli`（客户端自己的 `plugin list --json` 读成功）或 `unknown`（读取失败，`reason` 是 `not-found`、`timeout`、`unreadable`、`nonzero-exit`、`too-large`、`unexpected-format` 之一，不构成证据）。`plugins[]` 的键：`name`、`enabled`、`version`、`path`、`skills[]`、`mcp_servers[]`、`hooks[]`（后三者是名字）。默认的 `inventory` 不运行任何客户端命令，也没有这个键。

### 用户级服务与所选项目

Claude 原生用户级 MCP 保留一条全局记录，`project_id` 为空。`project_enabled` 按观察项目 ID 记录[项目停用设置](https://code.claude.com/docs/en/mcp#disable-a-server-without-removing-it)。所选项目明确停用时，预览和执行均拒绝启动或连接。未发现停用只表示未知，不能证明已启用、批准或加载。设置改变后重新取快照。

握手成功后，工具分页仍可能返回 401。双方均要求授权时，保留授权要求，工具总数和对比结果为未知。仅一侧有完整清单、另一侧报告需要授权或拒绝访问时，才提示授权差异。

导入普通客户端记录时，只有 `Connected` 且 `complete=true` 才接受工具清单。要求登录、已停用或连接失败时夹带的清单会在探测前被拒绝。SDK 状态中未连接的缓存工具不计入当前总数。
