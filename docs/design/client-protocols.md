# 客户端协议声明 schema v2（#134 Phase 2、3）

状态：设计稿，待维护者审阅。基线：`v6.14.0`（`fdcb701`）。本文只描述数据模型、边界、迁移批次和测试策略，不改任何运行时代码、版本、变更片段或发布载体。前置设计：[client-drivers.md](./client-drivers.md)（Phase 1，注册表与 `agenthelm clients`）。

## 0. 结论摘要

1. **原则：按协议识别客户端，不按产品名新增支线。** 新增客户端等于新增一份声明（数据）加一份夹具；格式与分发类型的差异由**按格式、按分发类型命名**的适配器吸收，适配器代码里不出现客户端 id。
2. **built-in 驱动改为数据文件**：`plugins/agent-pack/runtime/drivers/<id>.json`，注册表模块只做加载与校验。这使「新增客户端只加声明与夹具」可以按字面检验（§7）。
3. **schema v2 增加六个协议维度**（§4）：检测探针与证据、分发步骤、内容协议（清单加伴随文件）、存储（技能、MCP、hooks、上下文）、MCP 格式适配、hook 协议（事件映射加输出格式）；另有生命周期与「不支持项」。
4. **本版接入 Antigravity CLI（`agy`）与 Gemini CLI 作为验证**；官方文档称 Gemini CLI 已被 Antigravity CLI 取代，声明标 `lifecycle: deprecated`（含义为「不再维护」：不再新增功能与修复，现有功能保持，并提示迁移到 `agy`），支持范围收窄（§6）。两者都不进默认客户端集合。
5. **一次清零**：既有三个客户端的按名字分支全部迁到协议维度，守卫的白名单目标为 0，唯一例外是 `launcher.sh`（内容包来源文件，改动会触发模板变化，见 §9.3）。迁移分五批、同一批文件不并行（§8）。
6. **Phase 3**：运行时查找已经是 XDG 优先（`launcher.sh`），缺口在三处：客户端私有缓存的硬编码、hook 与 MCP 命令经客户端注入变量启动、同级插件查找散在多处。本版统一为一个解析函数（§9）。
7. **已实机核对**（agy 1.5.14、Gemini CLI 0.70.0，macOS，2026-11-22）：agy 插件落点、`plugin list --json`、`validate` 的行为、`hooks.json` 与 `mcp_config.json` 的识别条件、Gemini 的技能与扩展落点；**仍未验证**项集中列在 §12。

---

## 1. 前提与已决策事项

维护者原则不变：客户端是无穷的，核心安装流程不为某个客户端新增分支。本周期的决策记录如下，均来自统筹会话与维护者的往返：

- **守卫定义（D-K1）**：新增客户端等于声明加夹具，加上引用已有的格式适配器与分发类型。需要新格式或新分发类型时，允许新增按格式命名的适配器，但该 PR 里不得出现客户端 id 字面量。
- **一次清零（D-K2）**：既有三家的名字分支全部迁到协议维度，不用棘轮渐进。
- **launcher 例外（D-K3）**：`launcher.sh` 的第 4 级降级（客户端私有缓存）不改，守卫为这一个文件登记带理由的例外。本项在设计评审时可以推翻（代价见 §9.3）。
- **默认集合（D-K4，6.16.0 修订）**：原决定是 `agy` 与 `gemini` 的 `default_set` 都为 false。维护者在 6.16.0 周期决定 **`agy` 进入默认集合**（`gemini` 仍不在，须 `--client gemini` 或 `--client all`）；变更与行为见 §15.3。
- **支持范围（D-K5）**：见 §6。`sync` 写用户级技能与 MCP、agents-init 的 `agent_cli`、`nudge install-hooks` 对新客户端明确标「不支持」，不静默忽略。agy 的 MCP 与 Codex、Cursor 同等支持：`sync` 生成含 `mcp.json` 与 `mcp_config.json` 的可移植包，再由 `agy plugin install <目录>` 安装（§4.6）；用户级配置文件的落点与格式已实测（§2.2），项目级不支持（与 Codex、Cursor 相同）。
- **Gemini 安装的信任交互（D-K6）**：预览只打印命令；`--apply` 运行 `gemini extensions install` 时把终端交给用户，工具不代答信任提示，也不向其标准输入写入应答。
- **Windows（D-K7）**：沿用 `packages/cli/README.md` 的口径，运行时与启动器仅在 macOS 与 Linux 上验证；本版不改变这一范围（#82 的 D14 仍待拍板）。

## 2. 资料与证据等级

证据来源标记：**实测**（作者在实机上运行命令得到，agy 1.5.14、Gemini CLI 0.70.0）、**官方文档**（读取日期 2026-11-21 至 22）、**未验证**。「实测」只来自三轮只读探测与隔离 HOME 里的安装演练，真实用户目录前后快照差异为 0。

### 2.1 Agent Plugins 1.0.0

来源：[规范](https://agent-plugins.org/specification)，状态 Published。

- `plugin.json` 只要求 `$schema` 与 `name`；技能在 `skills/<名>/SKILL.md`；MCP 在 `mcp.json`，每个服务器必须有 `type`（`stdio`、`streamable-http`、`sse`）。
- **hooks 不是 v1 的可移植组件**，由客户端用反向域名扩展目录自行定义；1.1.0 草案写「adds portable hooks」（草案正文本文未读）。
- 规范不定义安装位置，也不定义市场或 git 分发。
- `mcp.json` 只展开 `${PLUGIN_ROOT}` 与 `${PLUGIN_DATA}`，不展开宿主环境变量；`url` 与请求头里不展开任何占位符。

### 2.2 Antigravity CLI（`agy`）

| 事项 | 事实 | 证据 |
| --- | --- | --- |
| 可执行文件与版本 | 单文件可执行，`agy --version` 输出 `1.5.14`；帮助文本写 stderr | 实测 |
| 顶层子命令 | `acp agent agents changelog help install mcp mic-serve models plugin remote-control update`；没有 `skills`、`hooks`、`version`、`extensions` | 实测 |
| `agy plugin` | `list [--json]`、`import [gemini\|claude]`、`install <目标>`、`uninstall`、`enable`、`disable`、`validate [目标] [--strict] [--json]`、`link <市场> <目标>`；没有 `update` | 实测 |
| `agy mcp` | `add [flags] <name> <commandOrUrl> [args...]`（`-H/--header "Key: Value"` 可重复、`-e/--env KEY=value` 可重复、`-t/--type stdio\|http` 默认 stdio；flag 必须写在 `<name>` 之前，http 与 https 地址自动识别，命令或参数以 `-` 开头时用 `--`）、`remove`、`enable`、`disable`（均取 `<name>`）、`list`（无参数，表格 `NAME TYPE STATUS COMMAND/URL`，写 stdout）。官方文档称没有该命令，与实测不一致，以实测为准。写入全局 `~/.gemini/config/mcp_config.json`；`disable` 在同一文件里把条目的 `disabled` 改为 `true`，不产生其他状态文件；`remove` 删除条目 | 实测（隔离 HOME，真实 HOME 前后差异 0） |
| 插件落点（用户） | `~/.gemini/config/plugins/<name>/`；`~/.gemini/antigravity-cli/plugins/` 不存在 | 实测，官方文档一致 |
| 插件落点（项目） | `.agents/plugins/` | 官方文档，**未验证** |
| 安装方式 | `agy plugin install <目录>` 原样复制目录并写 `~/.gemini/config/import_manifest.json`（`imports[]`：`name`、`source`、`importedAt`、`components`）；市场形式只文档化了 `antigravity-plugins-official`，GitHub 地址形式未试 | 目录形式实测 |
| 状态 | `enable`、`disable` 把状态写入 `~/.gemini/config/config.json` 的 `plugins.<name>.enabled`（只记录被切换过的插件）；`uninstall` 删除插件目录与清单条目 | 实测 |
| `plugin list --json` | 键 `name enabled version path skills[]`，有则 `mcpServers[]`（服务器名）、`hooks[]`（分组名）、`agents[]`、`rules[]`；经 agy 安装或导入的多一个 `source`（`antigravity` 或 `gemini-cli`）。可作为 `cli` 级证据 | 实测 |
| 清单 | `plugin.json`；识别 Agent Plugins 1.0.0 的 `$schema`（`validate` 报 `agentPluginsSpec:true`）；`displayName`、`logo`、`suggestedPrompts` 等为 agy 自有键 | 实测 |
| MCP（插件内） | 只有根目录 `mcp_config.json` 被 `install` 计入；Agent Plugins 的 `mcp.json` 仅在 `enable-agent-plugins-spec` 开关开启时使用，`validate` 对它只给 note，`install` 与 `list` 不计入（开关的存放位置**未找到**，本机状态推断为关） | 实测，开关状态为推断 |
| MCP 文件格式 | 全局与插件内同一格式 `mcpServers.<名>`：stdio 条目键 `command`、`args`（有参数时）、`env`（对象）、`disabled`（`agy mcp` 写入的全局文件里出现）；http 条目键 `serverUrl`（不写 `type`，不是 `url`）、`disabled`；`--env 'K=${K}'` 的字面量**原样保存、不展开**；`add` 后条目按名字排序。全局文件在实测机上起初是 0 字节空文件，首次 `add` 在其上写入 | 实测；启动 MCP 时是否展开 `${VAR}`、`disabled: true` 是否真的不启动**未验证** |
| hooks | 只读取插件**根目录**的 `hooks.json`；`hooks/hooks.json` 被 `validate` 警告「never loaded」。格式 `<分组名> → <事件名> → [{type, command}]`，另有嵌套形式 `PreToolUse[]{matcher, hooks[]{command,timeout,type}}` | 实测（识别与警告），事件是否触发**未验证** |
| hook 事件名 | `SessionStart PreInvocation PostInvocation PreToolUse PostToolUse Stop`；注入上下文用 `injectSteps` | 官方文档（真实 `hooks.json` 里见到 `PreInvocation`、`Stop`） |
| 技能目录（用户） | 文档列出 `~/.gemini/skills/` 与 `~/.gemini/antigravity-cli/skills/` 两个候选；实测机上两者都不存在，技能只见于插件内 `skills/` | **未确定** |
| 技能目录（项目） | `.agents/skills/` | 官方文档，**未验证** |
| 配置目录覆盖 | 把 `HOME` 指向别的目录即可整体重定位（隔离 HOME 里 `install` 落在其下） | 实测 |

**probe-v4 补充（2026-11-22，agy 1.5.14，macOS arm64，隔离 HOME；批 E 据此写入随包静态文件）**。「实测」是命令输出，「推断」是由输出推出的结论，不是直接观察：

| 事项 | 事实 | 证据 |
| --- | --- | --- |
| 根目录 `hooks.json`，agy 自有格式 | `{ "<分组名>": { "<事件名>": [ {type, command, timeout} ] } }`：`validate` 接受；`install` 复制；`list --json` 的 `hooks[]` 列出分组名 | 实测 |
| 根目录 `hooks.json`，Claude 格式（顶层键 `hooks`） | `validate` 报 3 个 error、退出码 1；而 `install` 与 `list` 又把顶层键 `hooks` 当作分组名接受。两个命令互相矛盾，**不使用** | 实测 |
| 官方文档的 hook 载荷与输出（读取日期 2026-11-23，未实测） | 载荷键为 `conversationId`、`workspacePaths` 等，没有 `cwd`；`Stop` 输出 `{"decision":"continue","reason":…}`，不接受 `injectSteps`；见 §4.7 | 官方文档 |
| `list --json` 的 `hooks[]` | 只列分组名，不列事件，所以两个事件（`SessionStart`、`Stop`）是否都被收录只能间接推断 | 实测；收录情况为推断 |
| hook 命令的运行位置 | `validate` 的提示写明 hook 命令在插件目录下运行、旧版本不设置 `${PLUGIN_ROOT}`，所以随包命令用相对路径 `./runtime/agenthelm.py`；`${PLUGIN_ROOT}` 在 1.5.14 上是否展开**未观察到** | 实测（提示文字），展开行为未验证 |
| `mcp_config.json`（根目录） | 是 agy 会安装的 MCP 文件；`mcp.json` 不会被安装（`validate` 说明：`mcp.json` 仅在 `enable-agent-plugins-spec` 开启时使用，`mcp_config.json` 仅在关闭时使用，本机应是关闭，开关值未直接观察到） | 实测；开关状态为推断 |
| `mcp_config.json` 里的 `type` | 产生 warning 并被忽略，随包文件因此去掉 `type`（该建议在去掉之后未再验证一次） | 实测（warning），去掉后的效果未验证 |
| 三个文件共存 | 根目录 `hooks.json`、子目录 `hooks/hooks.json`、根目录 `mcp_config.json` 互不干扰；子目录 `hooks/hooks.json` 被报告为「never loaded」，保留给 Claude 与 Codex | 实测 |
| 安装后的文件 | 根目录两个文件被原样复制（只比对了字节数，没有逐字节比对） | 实测（字节数） |

### 2.3 Gemini CLI

注意：[官方文档](https://geminicli.com/docs/extensions/reference/)每页顶部写明 Gemini CLI 已于 2026-06-18 被 Antigravity CLI 取代。

| 事项 | 事实 | 证据 |
| --- | --- | --- |
| 可执行文件与版本 | `gemini --version` 输出 `0.70.0` | 实测 |
| 顶层子命令 | `mcp extensions skills hooks gemma models`；`hooks` 只有 `migrate`（从 Claude Code 迁移） | 实测 |
| 清单 | 只认 `gemini-extension.json`；对 Agent Plugins 夹具报 `Configuration file not found at …/gemini-extension.json` | 实测 |
| 分发 | `gemini extensions install <目录或 GitHub 地址> [--ref --auto-update --pre-release --consent --skip-settings]`；**必须由用户在终端确认文件夹信任**，标准输入为空时中止；确认后落在 `~/.gemini/extensions/<name>/`，并生成 `extension-enablement.json` 与 `~/.gemini/extension_integrity.json`（签名与哈希），所以不能由 agenthelm 直接写扩展目录 | 实测 |
| 技能 | `gemini skills link <技能目录> --scope user\|workspace` 建绝对路径符号链接：用户 `~/.gemini/skills/<名>`，工作区 `<cwd>/.gemini/skills/<名>`；文档另列 `~/.agents/skills/` 与 `.agents/skills/` 别名（未观察） | 链接实测，别名官方文档 |
| 信任 | 未信任的工作区跳过项目级技能与 hooks（stderr 提示） | 实测 |
| `extensions list -o json` | 输出在 stderr；键 `name version path contextFiles[] installMetadata{} mcpServers{} isActive id resolvedSettings[] skills[] agents[]` | 实测 |
| hooks | 配置在 `settings.json` 的 `hooks` 对象，扩展内在 `hooks/hooks.json`；事件 `SessionStart SessionEnd BeforeTool AfterTool BeforeAgent AfterAgent BeforeModel AfterModel BeforeToolSelection Notification PreCompress`；`SessionStart` 输出 `hookSpecificOutput.additionalContext`；stdin 字段 `session_id transcript_path cwd hook_event_name timestamp` | 官方文档 |
| MCP | 在 `settings.json` 的 `mcpServers`，键 `command url httpUrl args env cwd headers trust …`；`$VAR` 展开只在 `env` 对象里有文字依据 | 官方文档，**未验证** |

**批 E-gemini 已实现**（`drivers/gemini.json`，夹具 `tests/fixtures/clients/gemini/`；全部用桩 `gemini` 验证，**没有在真实 Gemini CLI 上运行**，验收环境若没有 Gemini 则为未验证）：

- 声明：`lifecycle: deprecated`，`default_set: false`，`detect` 为可执行文件 `gemini` 与目录 `~/.gemini`（不声明 `detect.cli`：`extensions list -o json` 在 stderr 的行为已实测，但本版没有 inventory 用它）；`distribution.source: bundle-dir`、`interactive: trust-prompt`、`installed_state: extensions-dir`；`steps.install = extensions install {source_dir}`、`steps.uninstall = extensions uninstall {plugin}`（没有 `update`：对本地目录安装，`extensions update` 的行为未验证）；`stores.skills`：用户 `~/.gemini/skills` 与项目 `<project>/.gemini/skills`（`observed`，`write_target`）、`~/.agents/skills` 与 `<project>/.agents/skills`（`documented`）；`stores.mcp` 为空（`settings.json` 的 `mcpServers` 只有官方文档依据，不读取）；`hooks` 只映射 `session-start`，`prompt-submit`、`stop` 与 `sync-skills`、`sync-mcp`、`agents-init-agent-cli` 写入 `unsupported`；`capabilities.project_trust_required: true`；`content.context: unsupported`。`unsupported[].feature` 词表新增 `sync-skills`、`sync-mcp`、`agents-init-agent-cli`（对应 §6 矩阵里 `sync` 写技能、`sync` 写 MCP、agents-init 的 `agent_cli`）；除 `hook-event:*` 之外，这些条目目前只是声明：`sync` 与 agents-init 的 `--client` 选项不含 Gemini，没有命令会遇到它们。
- **`gemini-extension.json` 本版不随包提供**（`content.companions[].shipped: false`）。依据：Gemini 只认这个清单（§2.3 实测），但随包提供要决定插件版本载体（它要和 `plugin.json` 同步）、是否同时带 `hooks/hooks.json`（Gemini 的变量名与 Claude 不同）与 `skills/` 在 Gemini 里的加载行为，这些没有实测依据，按「不能确定的不做」处理。后果：不带 `--source` 的 `install --client gemini` 在预览里 `blocked`（`blocker: companion-not-shipped`），不下载、不运行命令；带 `--source` 时运行前检查声明的伴随文件是否真的在插件目录里，缺失就报失败。待后续发布随包提供该文件，把 `shipped` 改为 `true` 即可（`shipped: true` 的伴随文件由守卫检查确实存在）。
- `interactive: trust-prompt` 的运行时行为：预览的步骤带 `interactive: trust-prompt` 与说明（会向你索取确认、工具不代答）；`--apply` 时命令的标准输入是用户终端（不捕获，不写入，不传 `--consent`），标准输出送到标准错误（`--output json` 的标准输出保持可解析），标准输入不是终端时**不启动命令**（步骤失败，说明需要交互式终端）。结果以读回的已装版本为准；命令非零退出按失败处理。**未确认**：用户拒绝确认时 Gemini 的退出码与输出、`extensions uninstall` 是否也要确认。
- `update` = 先 `uninstall` 再 `install`（同一步骤，读回的「之前」是卸载前的版本）；在确认处拒绝时插件处于未安装状态，预览与文档都写明。这是 D-K10（agy）同类的取舍，对 Gemini 是**未验证**的。
- `extensions-dir` 读取器：读 `<config_dir>/extensions/<插件>/<manifest>` 的 `version`（manifest 取自声明里 `role: manifest` 的伴随文件），符号链接记为开发安装（`dev: symlink`），只读，不写、不校验签名。
- `deprecated` 的行为：`agenthelm clients` 的 JSON 里只有 Gemini 多一个 `lifecycle: deprecated` 字段（其他条目的输出逐字节不变），文本行末标「不再维护」；`--client` 对 `install`、`update`、`check`、`migrate` 接受 `gemini` 与 `all`（`all` 展开为所有可安装客户端，含已弃用的）；不带 `--client` 时 Gemini 不进入任何集合（即使 `~/.gemini` 存在）；点名使用时 `install` 与 `update` 在该客户端的第一个步骤带一条「不再维护」说明（每个客户端每次运行一次；Gemini 的说明含迁移建议 `agenthelm install --client agy` 与官方的 `agy plugin import gemini`，后者对 agenthelm 自身扩展的效果未确认）。§4.1 原只写「在 `clients` 里显示，不改变其他行为」，弃用说明与 `all` 的展开是本批的解释，待维护者确认。
- 既有客户端的输出：在固定夹具上对 `install`、`update`、`check`、`clients`、`sync`、`doctor`、`inventory`、`dedupe`、`relocate`、`migrate`、`nudge` 的文本与 JSON（中英文）改前改后逐字节比较，差异只有 Gemini 一行或一项：`clients` 多一条；`inventory --client all` 多出 Gemini 对共享目录 `~/.agents/skills` 的条目与摘要行；各命令 `--help` 的 `--client` 取值列表多出 `gemini`（`install`、`update`、`check` 等还多出 `all`）。

### 2.4 一个会影响设计的对照

- Gemini 的 hook 输入字段与 Claude 的几乎相同，**按载荷嗅探客户端会误判**（现有 `agent_pack_nudge.detect_client` 靠载荷字段区分 Cursor、Codex、Claude）。设计结论：hook 命令一律显式带 `--client <id>`，嗅探只保留给已有安装。
- 同一命令输出可能写在 stdout 或 stderr（agy 帮助、Gemini `extensions list -o json`），`cli` 探针要声明读取哪个流。

---

## 3. 现状盘点：按名字分支的位置

下列位置按协议维度分类，是「一次清零」的迁移清单。行号为 `v6.14.0`。

- **存储表重复四份**：`agent_pack_clients.py`（注册表）、`agent_pack_inventory.py:48-77`、`agent_pack_relocate.py:32-34`、`agent_pack_config.py:611-613`；Phase 1 只用测试对账。→ 单一来源（§4.5）。
- **枚举仍是字面量**：`agent_pack_config.py:2167-2208` 的 `--client` 选项共四处，`mcp_server.py` 的 `enum` 共四处。→ 读注册表。
- **已装插件状态读取**：`agenthelm.py:312-380`，三种布局（Claude 缓存目录、Codex 缓存目录、Cursor 目录解包）。→ 分发类型的 `installed_state` 读取器，由声明选择（§4.3）。
- **安装与更新命令**：`agenthelm.py:1230-1232`、`1888-1903`、`1943-2003`；Claude 与 Codex 用不同的动词（`plugin install` 与 `plugin add`），Cursor 用目录解包。→ 声明里的步骤模板（§4.3）。
- **每客户端文案**：`agenthelm.py:493-495`、`2130-2132` 的恢复提示与「版本没变」解释。→ 声明里的文案键，文案本身保留在 `locale`。
- **能力差异**：`agenthelm.py:568`、`2084`、`2471`（只对 Claude、Codex 做 legacy 清理与更新）、`632`（Cursor 重装会重写所有插件）、`704-705`（Claude 的市场固定）。→ 能力标志（§4.8）。
- **优先级规则**：`agent_pack_inventory.py:758-801`（Claude 的 local > project > user，Codex 同名都加载，其余未文档化）。→ 声明里的 `precedence` 条目与出处（§4.5）。
- **Codex 的 TOML 写入与残留清理**：`agent_pack_config.py:1300-1384`、`1636-1789`。→ `toml` MCP 格式适配器与分发类型的 `cleanup` 步骤。
- **Cursor 的 `headers` 限制**：`agent_pack_config.py:1143`。→ MCP 适配器的 `remote_headers` 能力。
- **nudge**：`agent_pack_nudge.py:62`（停止提示的默认值）、`188-191`（载荷嗅探）、`305-405`（各客户端输出格式与事件差异）。→ hook 协议（§4.7）。
- **整模块按客户端命名**：`agent_pack_claude.py`、`agent_pack_codex_mcp.py`、`agent_pack_mcp_write.py`（只写 Claude）、`agent_pack_scope.py`。→ 重命名为按格式或按分发类型的模块（§8）。

---

## 4. schema v2

一份声明是一个 JSON 文件，built-in 在 `runtime/drivers/`，用户级声明沿用 `~/.config/agenthelm/clients.d/`（只校验，见 §4.9）。下面按协议问题组织字段。字段名为设计建议，评审可调。

### 4.1 顶层

- `schema_version`：2。读取 `schema_version: 1` 的声明时按 v1 子集处理，不报错。
- `id`、`display`：同 v1。
- `lifecycle`：`active`（默认）或 `deprecated`；`deprecated` 表示厂商已取代该客户端、agenthelm 不再维护它（不再新增功能与修复，现有行为不变）；在 `agenthelm clients` 里显示，并在点名使用时提示迁移。
- `order`（可选，6.16.0）：0 到 999 的整数。注册表排序是 `(not default_set, order, id)`：默认集合在前，同组内声明了 `order` 的驱动按它排，没有声明的排在全部已声明者之后再按 id。`claude`、`codex`、`cursor`、`agy` 依次为 10、20、30、40，其余驱动不声明。只为让既有三家的次序与升级前一致（`agy` 字母序在 `claude` 之前）；代码里不出现客户端 id，只有内置驱动可以声明（用户级声明按既有规则不接受未列出的键）。
- `capabilities`：布尔标志，见 §4.8。
- `unsupported`：`[{feature, reason}]`，`feature` 取 §6 矩阵里的功能名。**写出「不支持」比静默忽略好**：对应命令遇到它时给出这条理由。

### 4.2 检测

- `detect.executables`、`detect.dirs`：同 v1（只查找，不运行）。
- `detect.cli`（可选）：`{argv, stream, parse}`。`argv` 是固定的只读命令（如 `["plugin","list","--json"]`），`stream` 为 `stdout` 或 `stderr`，`parse` 为 `json` 或 `text`。用于取得 `cli` 级证据；**检测本身不运行它**，只有 inventory 与 doctor 在用户已请求时运行（6.16.0 修订见下一条与 §15.3）。
  - **批 B 已实现**：`agent_pack_clients.probe_problem` 校验声明（`argv` 为 1–16 个只含字母、数字与 `. _ : = @ / + -` 的参数，可执行文件取自 `detect.executables`，因此声明 `cli` 必须同时声明 `executables`）；`agent_pack_probe.run_probe(probe, executable, runner, timeout)` 是纯函数运行器，子进程函数由参数注入。默认运行器用列表形式、不经 shell、标准输入为空、有超时，只读不写。失败原因取 `invalid-probe`、`not-found`、`timeout`、`unreadable`、`nonzero-exit`、`too-large`（输出超过 1 MiB）、`unexpected-format`；失败的探针不构成任何证据。非零退出码按失败处理（假设：本版没有已知客户端在成功时返回非零，**未验证**）。用户级声明里的 `detect.cli` 与 `precedence` 一律拒绝。
  - **批 E 已接线**：`agy` 是第一个声明 `detect.cli` 的驱动。**检测（`clients`、检测默认集合）仍然不运行它。** 运行它的只有用户已点名该客户端的命令：`inventory --client agy`（或 `all`，且程序存在）把结果放进报告的 `cli` 键（每个客户端 `{evidence, ok, reason, plugins[]}`，`plugins[]` 含 `name enabled version path skills mcp_servers hooks`；程序不存在时不写 `cli`，没有噪音；读取失败时 `evidence: unknown`，不构成证据）；`agent-pack doctor --client agy` 写入 `clients.agy.cli`，并给出只读的提示（插件被停用、已装的 agent-pack 缺 `hooks.json` 或 `mcp_config.json`、`enable-agent-plugins-spec` 状态「未知」）；`check`、`install`、`update` 通过 `installed_state: cli-list-json` 的读取器运行同一条命令。提示都是 advisory，不改 `ok` 与退出码。
- 证据等级沿用 inventory 的 `file / setting / cli / unknown`。agy 的插件清单用 `cli` 证据（`plugin list --json`），文件读取作为 `file` 证据对照。

### 4.3 分发

`distribution.type` 仍为 `marketplace-cli`、`directory-dropin`、`none`，新增字段描述步骤：

- `steps`：`add_source`、`install`、`update`、`uninstall`、`verify`，每步是 argv 模板，占位符限 `{cli} {plugin} {marketplace} {source_dir} {version}`。
  - Claude：`add_source = plugin marketplace add {slug}`、`install = plugin install {plugin}@{marketplace}`；Codex：`install = plugin add {plugin}@{marketplace}`；agy：没有 `add_source`，`install = plugin install {source_dir}`（取目录形式，GitHub 与市场形式未验证），`uninstall = plugin uninstall {plugin}`。
  - 「没有这一步」用缺省表示，不用空串。
- `interactive`：`none` 或 `trust-prompt`。`trust-prompt` 表示命令会向用户索取确认（Gemini 的文件夹信任），`--apply` 时继承用户终端，**工具不应答**（D-K6）。
- `source`：`marketplace`（客户端自行取源）或 `bundle-dir`（由 agenthelm 把运行时里的插件目录交给命令，agy 与 Gemini 属此类）。
- `installed_state`：已装插件状态的读取器，取值 `cache-dir-versioned`（Claude、Codex）、`dropin-dir`（Cursor）、`cli-list-json`（agy）、`extensions-dir`（Gemini，目录带签名，**只读**）。
- `reinstall_rewrites_all`：见 §4.8。

**用户级声明里的 `steps` 一律拒绝**（沿用 Phase 1 的 D-R1：让用户文件决定运行什么命令，是任意命令执行面）。built-in 的 `steps` 是随包数据，经测试与代码审查。

**批 C 已实现**（`agent_pack_clients.py` 校验，`agenthelm.py` 读取；与上文的差异如下，均为落地时的必要调整）：

- `distribution` 在 built-in 里是对象 `{type, ...}`；v1 的写法（只写类型名的字符串）仍被接受，等价于 `{type}`，用户声明只能用字符串。`agenthelm clients` 的输出不变（仍报告类型名与原有三个能力标志）。
- 每步是以 `{cli}` 开头的 argv 模板，参数只含 `[A-Za-z0-9._:=@/+-]` 与占位符；步骤缺省不写、不用空列表。`marketplace-cli` 必须有 `install`，且需要 `detect.executables`（`{cli}` 指它）。
- **占位符补 `{slug}`**：Claude 与 Codex 的 `add_source` 需要市场来源（`owner/repo`、镜像或本地路径），而 `{marketplace}` 是市场名 `agenthelm`，两者不同。§4.3 的示例本来就写了 `{slug}`，占位符清单漏列。
- **步骤名补 `update_source`**：Claude 的更新是「先刷新市场、再逐个插件更新」（`update_source` 加 `update`），Codex 一条 `plugin marketplace upgrade` 同时升级市场与已装插件（只有 `update_source`）。只声明 `update_source` 时，该命令的读回验证覆盖所有落后的插件。
- **`installed_state` 取值按布局命名**：Claude 读 `installed_plugins.json` 里的安装记录（`records-json`），不是缓存目录；Codex 读 `plugins/cache/<市场>/<插件>/<版本>/`（`cache-dir-versioned`）；Cursor 读 `plugins/local/<插件>/`（`dropin-dir`）。§4.3 原把 Claude 与 Codex 都归入 `cache-dir-versioned`，与 Claude 的实际布局不符。`cli-list-json` 随 agy 在批 E 加入；`extensions-dir` 已随 Gemini 加入（§2.3）。
- 新增字段：`config_dir`（读取器读的客户端目录，可由环境变量覆盖）、`owned_dirs`（旧安装路径归属判断用的目录）、`cli_locations`（命令不在 PATH 时的查找位置）、`scope_flag`（更新时指定安装范围的选项名）、`messages`（文案槽到文案键的映射；文案本身在运行时与 `locale`，声明不带文字）。
- 能力标志 `legacy_cleanup`、`marketplace_update`、`reinstall_rewrites_all`、`market_pin` 落在 `capabilities`，built-in 可选、缺省为假；`reinstall_rewrites_all` 只放能力标志，不在 `distribution` 重复。
- `interactive: trust-prompt` 与 `source` 取值已校验；`trust-prompt` 的运行时行为（继承终端）随 Gemini 在批 E 实现，批 C 没有声明它的驱动。**批 E-gemini 已实现**，见 §2.3。

### 4.4 内容协议

- `content.manifest`：清单协议 id，取值 `agent-plugins-1.0`、`claude-plugin`、`codex-plugin`、`cursor-plugin`、`gemini-extension`、`antigravity-plugin`。一个客户端可识别多种（agy 识别 `antigravity-plugin` 与 `agent-plugins-1.0`）。
- `content.companions`：该客户端要求出现在插件根目录的伴随文件，`[{path, role, required_when}]`。agy：`mcp_config.json`（`role: mcp`，`required_when: agent-plugins-spec-off`，实测开关疑似关，故按「总是需要」处理）、`hooks.json`（`role: hooks`）。Gemini：`gemini-extension.json`（`role: manifest`）。
- 伴随文件有两种来源。**agent-pack 自己的插件目录**里是随包的静态数据文件（不依赖运行时状态，§10）。**`sync` 生成的可移植包**里，`mcp_config.json` 由 MCP 格式适配器与 `mcp.json` 在同一个函数里从同一组条目生成，两份不会漂移；`hooks.json` 只出现在 agent-pack 自己的目录。一致性由测试保证（§7.4）。
- `content.skills`：`agent-skills`（`SKILL.md`）；`content.context`：上下文文件协议，`agents-md`（原生）、`pointer-file`（需要指针文件）、`unsupported`。本版 agy 与 Gemini 均按 `unsupported` 处理 agents-init 的入口（§6）。

**批 E 已实现（`content`、伴随文件与 `plugin-install`）**：

- `content` 是内置驱动的可选顶层块（用户声明一律拒绝）：`manifest`（清单协议列表）、`companions[]`（`{path, role, required_when}`，`role` 取 `manifest`、`mcp`、`hooks`）、`skills`（`agent-skills`）、`context`（`agents-md`、`pointer-file`、`unsupported`）。`content.companions` 描述**随包**的伴随文件：agent-pack 自己的插件目录里必须真实存在（守卫三检查），`doctor` 读它来报告已装插件是否带着这些文件。
- **`sync.write` 新增 `plugin-install`**：包构建在 agent-pack 自己的暂存目录（`sync.package_dir`，agy 为 `~/.agent-pack/packages/agy/<包名>`），再由客户端自己的命令装进它的存储，命令取自 `distribution.steps`（`install` 含 `{source_dir}`、`uninstall`、`disable`）。`sync.companions` 在这种写入里只要 `mcp`（客户端读自己的 `plugin.json`，不生成第二份清单）。预览只构建与比对，不运行 `install`；`--apply` 才运行客户端命令。包有变化而客户端已装时先 `uninstall` 再 `install`，原先被停用的包重装后再 `disable`；安装失败时恢复上一份暂存包并尝试重装它。
- **步骤名 `disable`**：没有更新命令的客户端，`update` 是「逐个落后的插件先卸载再重装」，与 Gemini 共用同一个实现（`agenthelm.bundle_dir_step`，`source: bundle-dir` 的客户端各一步：先 `uninstall` 再 `install`）。驱动若声明了 `disable` 步骤，重装前读回的 `enabled` 为假的插件重装后再执行 `disable`（D-K10 的「按读回的 enabled 恢复」）；预览在步骤说明里写明启用状态会丢失并恢复，以及中途失败时插件可能处于未安装状态。
- **`installed_state: cli-list-json`**：读取器运行驱动 `detect.cli` 声明的只读命令（`plugin list --json`），键 `name enabled version path` 构成已装状态（`cli` 级证据）。**只对本次用 `--client` 点名的客户端运行**：默认的 `check`、`install`、`update` 不启动它的程序（这个客户端也不在默认集合里）；命令失败或输出读不懂时读作「未安装」，不据此下结论。
- 驱动名单的另一个入口 `AGENTHELM_DRIVERS_DIR`（§7.3）需要同时设置 `AGENTHELM_TEST_DRIVERS=1` 才生效，只补充、不替换内置驱动，由同一套校验加载。

### 4.5 存储与优先级

沿用 v1 的 `stores`，扩展：

- `stores.skills[]`、`stores.mcp[]`、`stores.hooks[]`、`stores.context[]`：每项 `{scope, path, format, status}`，`status` 取 `observed`、`documented`、`undetermined`。**`undetermined` 的存储不被写入，也不参与 `inventory` 的结论**，只在 `agenthelm clients` 里显示。
- `format`：`dir`、`json`、`toml`，另加 `json-hooks`（hook 配置）。
- `precedence[]`：`{kind, rule, evidence, source_url}`，把 `agent_pack_inventory.py:758-801` 的规则搬进声明；`rule` 取 `local-over-project-over-user`、`personal-over-project`、`both-load`、`precedence-undocumented`、`unknown`。
  - **批 B 已实现**：`kind` 取 `skills` 或 `mcp`；条目按声明顺序求值，第一条适用的生效，没有适用的条目即 `unknown`（`store` 为空）。可选的 `when: {scopes, match}` 写条件：同名分组的作用域集合等于（`exact`）或包含（`includes`）所列作用域；可选的 `winner` 指出哪个作用域的存储是生效的那一份（取分组里该作用域的第一个存储，要求有 `when`，且 `winner` 属于 `when.scopes`）。不带 `when` 的条目总是适用，其后不得再有同一 `kind` 的条目。
  - `rule` 的取值在上述五个之外增加两个，因为既有输出已经使用它们：`project-approval-unknown`（Claude 的 MCP 在没有 local 条目时，项目级条目是否已批准未读取）与 `project-trust-unknown`（Codex 的 MCP，项目是否受信任未读取）；二者都是 `unknown` 的细分，`evidence` 为 `unknown`。官方文档链接作为 `source_url` 放在声明里，代码里不再有 `DOC_*` 常量。
  - 求值器是 `agent_pack_inventory._effective`，不含客户端 id；`_skill_effective` 与 `_mcp_effective` 保留为薄包装。
- 存储表的**唯一来源**是声明；inventory、relocate、config 读同一份，测试不再对账三份表。
- **读取属性（批 B 已实现）**：`stores.mcp[]` 的 `json` 与 `toml` 存储必须带 `root_key`（`mcpServers`、`mcp_servers`），其余存储不得带。路径带 `#节名` 表示服务器按项目存放在同一文件内：`data[节名][<项目绝对路径>][root_key]`（Claude 的 local 作用域 `~/.claude.json#projects`），节的形状不符时报 `unknown`，不猜；该约定只适用于 `json` MCP 存储。`managed_by: "agent-pack-state"` 表示该存储里的条目可由 agent-pack 的同步状态记录认出来源（Claude 用户级 Skill 与 MCP）；`trust_required: true` 表示客户端只在受信任的项目里读取该存储，输出带 `codex-project-requires-trust` 注记（Codex 项目级 MCP）。三者都是存储属性，不是能力标志：能力标志会出现在 `agenthelm clients` 的输出里，加它们会改变既有输出。`inventory` 的跨存储判断、`doctor` 读取原生 MCP、Desktop 的路径解析（声明为 `<per-platform>/…` 的存储走平台表，`DESKTOP` 常量由此派生）都读这些声明。读取侧不再有按客户端名字的分支。
- **写入目标标记（批 A 已实现）**：`stores.skills[]` 的条目可带 `write_target: true`，表示 `relocate` 把技能写到这个存储；同一客户端同一作用域至多一项，其余条目只供读取。取这个形状的证据：现有 `relocate` 的目标表与 inventory 的读取集合确实不同（Codex 用户级 `relocate` 写 `~/.agents/skills`，inventory 读 `~/.codex/skills` 与 `~/.agents/skills`；Cursor 项目级写 `.agents/skills`），写入目标总是读取集合里的一项，所以用条目上的布尔标记，不另建一张表。按声明顺序的第一项仍是该作用域的「主存储」（inventory 的引用里，其余存储带 `#agents` 后缀；config 的用户级技能根目录也取它），不需要另加标记。`stores[].status` 缺省表示尚未归类（v1 的既有条目），不等同于 `observed`；批 A 的内置条目不写 `status`。`lifecycle` 缺省为 `active`。
- 共享存储：同一路径可出现在多个驱动里（`~/.agents/skills` 同时是 Codex、Cursor、Gemini 的存储），inventory 去重时按真实路径合并。**批 B 核实的行为**：条目与重复分组都按客户端计，共享路径对每个声明它的客户端各扫描一次，不跨客户端合并；同一客户端的两个存储指向同一真实路径时（符号链接或共享目录本身）关系为 `same-file`，不产生优先级结论；摘要里的 `description_bytes_distinct_files` 对同一真实文件只计一次。以上由合成的第三个客户端的测试覆盖，代码无需改动。

### 4.6 MCP 格式适配

适配器按**格式**命名，选项由声明提供：

- `mcp.adapter`：`json-mcpServers`（Claude、Cursor、agy、Gemini 的 `settings.json`）、`toml-mcp_servers`（Codex）。
- `mcp.options`：`root_key`、`remote_url_key`（`url`、`serverUrl`、`httpUrl`）、`remote_headers`、`env_interpolation`（`none`、`plugin-root-only`、`declared-variables`、`shell-env`）、`type_field_required`。agy 的 `remote_url_key` 为 `serverUrl`，`env_interpolation` 为 `declared-variables`（官方文档，未验证）。
- `mcp.scopes`：声明到存储的映射（沿用 #82 的 `mcp_scope` 语义）。
- 适配器必须容忍**空文件**（agy 全局 `mcp_config.json` 起初为 0 字节）：空文件按空对象处理，写入时不把它判为损坏。**批 E 已实现写入侧**（`agent_pack_mcp_json.read_config`）：0 字节的 JSON 配置按 `{}` 合并写入；对既有客户端，这改变的只有「0 字节文件」这一个输入：改动前 `sync --client claude` 遇到 0 字节的 `~/.claude.json` 报 `invalid JSON <路径>: Expecting value: line 1 column 1 (char 0)`，改动后写出含 `mcpServers` 的对象；只含空白的文件、数组、符号链接仍然拒绝。TOML 的写入适配器本来就把空文本读作空表，由测试固定。**批 B 已实现读取侧**：`agent_pack_store_read` 按格式命名读取适配器（`json`、`toml`），0 字节文件读作空对象；只含空白的文件仍是损坏。改动前 0 字节的 JSON 配置报 `invalid-json`（inventory 里是「无法判定」，`doctor --client claude-desktop` 里是 `desktop-config` 警告），空 TOML 本来就读作空表。写入侧留待后续批次。**批 D2 核实**：写入侧的 JSON 读取（`agent_pack_config._read_json`）对 0 字节文件仍报损坏，保持不变（本批要求既有输出逐字节不变）；空 TOML 本来就读作空表，`toml` 适配器的写入对 0 字节的 `config.toml` 正常工作。写入侧的空 JSON 容忍留待后续批次，由 `agent_pack_mcp_json` 的单元测试固定当前行为。
- `mcp.write`：`sync` 写入的方式，取 `package`（生成可移植包，由分发步骤安装）或 `user-file`（直接改用户级配置文件）。Claude、Codex、Cursor 沿用现有实现，本文不改。**agy 取 `package`**：生成含 `mcp.json` 与 `mcp_config.json` 的包，再 `plugin install <目录>`；不直接写全局 `mcp_config.json`，也不用 `agy mcp add`（`--env` 的值会出现在进程参数里，flag 顺序有约束）。全局文件只用于 `inventory` 读取（文件证据；`disabled: true` 的条目记为未加载）；`agy mcp list` 是否会启动服务器未知，`doctor` 默认不运行它。

**批 D2 已实现（`sync` 写入侧读声明）**：内置驱动新增两个可选顶层块，用户级声明一律拒绝（沿用 D-R1，`validate_declaration` 的字段白名单不含它们，补了反例测试）。

- `sync`：`write` 取 `native-package`（Skill 链接加用户文件条目加归属记录，目前只有 Claude 声明）或 `plugin-dir`（一个包目录，Codex、Cursor）；`package_dir` 是包（或安装记录）的父目录。`plugin-dir` 另可带：`companions`（`manifest` 清单相对路径；可选 `mcp` 伴随 MCP 文件、`remote_mcp` 远程条目拆出的文件、`placeholder_prefix` 占位符前缀、`type_names` 类型改名表）、`marketplace`（`path`、`source_dir`：个人市场文件与条目的相对源目录）、`cleanup`（`cache_dir`、`config_file`：退役时只列出不编辑的残留位置）。这三块把 Codex 的 `.codex-plugin/plugin.json`、`.mcp.json` 投影、`codex-remote-mcp.json`、个人市场条目与残留清理从代码搬进数据。
- `mcp`：`adapter`（`json` 或 `toml`，必须等于第一个用户级 MCP 存储的格式，根键名取自该存储的 `root_key`，不重复声明）、`write`（`package` 或 `user-file`）、`native_remote`（远程服务器不进包而写入用户文件，Codex）、`manual_remove`（手工移除命令的 argv 模板，只含 `{scope}`、`{name}`，仅供显示，从不执行）、`options`。
- `mcp.options`：`remote_url_key`（默认 `url`）、`remote_headers`（`inline` 默认、`split-env`、`none`）、`env_interpolation`（`none`、`plugin-root-only`、`declared-variables`、`shell-env`，默认 `shell-env`）、`type_field_required`（默认真）、`type_names`（类型改名表）、`header_fields`（`split-env` 时的 `plain`、`env`、`bearer` 字段名）。设计稿原清单之外新增 `type_names` 与 `header_fields`：Claude 把 `streamable-http` 写成 `http`，Codex 把请求头拆成三个字段，二者原先写死在代码里。`env_interpolation` 现在只有 `declared-variables` 改变写出的内容（引用 `${NAME}` 写成 `${env:NAME}`，Cursor），其余三个取值保持引用原样，值本身记录客户端展开什么；`none` 的 `remote_headers` 拒绝带请求头的远程条目。
- 适配器按格式命名：`agent_pack_mcp_json.py`（`json`：条目形状、包内 `mcp.json` 的请求头、伴随文件投影、根键读写助手）与 `agent_pack_mcp_toml.py`（`toml`：命名表的保留式替换、请求头拆分字段、所有权记录）；二者与它们的函数名都不含客户端 id。`native-package` 写入（`agent_pack_native_package.py`）仍实现 Claude 的那一种文件布局（`~/.claude/…` 下的链接、状态与数据目录），布局常量没有进声明；第二个声明 `native-package` 的客户端需要先把这些路径抽成声明。
- 能力标志新增 `user_mcp_write`、`project_skill_write`、`user_skill_write`（built-in 可选，缺省为假）。
- **批 E 新增 `mcp.options.disabled_key`**（默认无）：客户端在配置文件里用这个键标记「已关闭」的服务器（agy 为 `disabled`）。`inventory` 读到该键为真时把条目的 `loaded` 记为 `"no"`（其余条目仍是 `"unknown"`，契约见 `references/inventory-contract.md`）；远程服务器的地址键也改读 `remote_url_key`（agy 为 `serverUrl`），既有客户端的值是 `url`，输出不变。agy 的 `mcp.write` 取 `package`：`sync` 生成含 `mcp.json` 与 `mcp_config.json` 的包，`mcp_config.json` 去掉 `type`、远程地址改写成 `serverUrl`、`${NAME}` 引用改写成 `${env:NAME}`（`declared-variables`，文档依据、未验证），`${PLUGIN_ROOT}` 保留。

### 4.7 hook 协议

- `hooks.events`：规范事件到客户端原生事件名的映射。规范事件取现有的 `session-start`、`prompt-submit`、`stop`：

  | 规范事件 | claude | codex | cursor | agy | gemini |
  | --- | --- | --- | --- | --- | --- |
  | `session-start` | `SessionStart` | `SessionStart` | `sessionStart` | `SessionStart` | `SessionStart` |
  | `prompt-submit` | `UserPromptSubmit` | `UserPromptSubmit` | 沿用现状 | **不支持**（未验证） | **不支持**（未验证） |
  | `stop` | `Stop` | `Stop` | 沿用现状 | `Stop` | **不支持**（未验证） |

  agy 的 `PreInvocation` 与 Gemini 的 `BeforeAgent`、`AfterAgent` 与规范事件的对应关系没有验证，不猜，标 `unsupported`，需要时由后续议题补充。Claude、Codex、Cursor 的既有映射以现有代码为准，本文不改。
- `hooks.config`：`{location, format, root_file}`。agy：插件根目录的 `hooks.json`，格式 `group-event-handlers`；Gemini：扩展内 `hooks/hooks.json`；Claude：`hooks/hooks.json`。
- `hooks.output`：输出格式适配器名。现有三种保持不变（`hookSpecificOutput` 系、Cursor 的 `additional_context` 系、Codex 的 `decision: block`），**新增 `injectSteps`**（agy：`{"injectSteps":[{"systemMessage":{"systemMessage":"…"}}]}`，来自官方文档，**输出是否被接受未验证**）。Gemini 的 `SessionStart` 与 Claude 同为 `hookSpecificOutput.additionalContext`，复用现有适配器。
- 载荷：hook 命令一律带 `--client <id>`；`detect_client` 的嗅探只保留给已有安装（§2.4）。
- **批 D1 的落地写法**（以代码为准）：
  - `hooks.events`：规范事件到原生事件名；某个规范事件要么在 `events` 里，要么在顶层 `unsupported` 里（`feature` 写 `hook-event:<规范事件>`，`reason` 写原因），二者恰有其一，校验强制。Cursor 的 `prompt-submit` 因此写在 `unsupported`。
  - `hooks.output`：按**规范事件**选适配器（Codex 的 `stop` 用 `decision_block`，其余用 `hookSpecificOutput`），键集必须恰为 `events` 的键。适配器按输出格式命名：`hookSpecificOutput`、`additional_context`、`followup_message`、`decision_block`、`injectSteps`；`injectSteps` 只发给模型的文字（该格式没有用户可见的一行），目前没有内置驱动使用，输出是否被 agy 接受未验证。
  - 其余声明：`hooks.stop_prompt`（停止提示默认值）、`hooks.shows_system_message`（客户端自己显示 `systemMessage`；不显示的客户端，用户提示改经模型转述）、`hooks.stop_status_gated`（停止事件的载荷带 `status`，且不做完成关键词判断）、`hooks.config`（`group-event-handlers` 随插件、`flat-event-commands` 由 `nudge install-hooks` 写入，后者带 `user` 与 `project` 位置）、`hooks.legacy_sniff`（旧安装的载荷嗅探依据，只给没有 `--client` 的旧命令用）。
  - **共用的 `hooks/hooks.json` 无法带 `--client`**：Claude 与 Codex 读同一个文件，文件里只有 `${CLAUDE_PLUGIN_ROOT}` 一个路径变量，没有可以表达客户端 id 的变量，不为此拆分文件，所以这两个客户端的随包命令仍靠嗅探（`legacy_sniff`）。`nudge install-hooks` 新写出的命令一律带 `--client`。
  - 用户级声明含 `hooks`（任意层级）整份拒绝，与 `steps` 同理：用户文件不得决定 hook 运行什么、输出什么。

- **批 E 的落地写法**：
  - **功能名统一**：`unsupported[].feature` 一律取 §6 矩阵的功能名，hook 事件保留 `hook-event:<规范事件>` 的写法（批 D1 已在代码与 Cursor 的声明里使用，改动面最小）；其余功能名为 `relocate`、`dedupe`、`sync-skills-project`、`sync-mcp-project`、`agents-init-agent-cli`、`nudge-install-hooks`（`agent_pack_clients.UNSUPPORTED_FEATURES`，与 §6 的第一列由守卫三对账；与 Gemini 批对齐成同一套：`sync-skills`、`sync-mcp` 指整个 `sync` 写入不支持，`sync-skills-project`、`sync-mcp-project` 只指项目级）。`hook-event:*` 以外的 `unsupported` 不要求有 `hooks` 声明。
  - agy 的 `hooks` 声明：`session-start` → `SessionStart`（输出适配器 `injectSteps`）、`stop` → `Stop`（输出适配器 **`decision_continue`**）；`prompt-submit` 在 `unsupported`；`stop_prompt` 为 `off`（不在默认集合里，用户在 `nudge.stop_prompt` 里用对象写法逐个客户端开启：`{"agy": "always"}`；字符串写法仍只覆盖默认客户端）。`nudge hook --client` 的取值是「有 `hooks` 声明的可安装客户端」（`hook_client_ids()`）。载荷里项目目录的字段名（agy 的 hook 输入）**未观察到**：目录取自载荷的 `cwd`，没有时 hook 静默不输出（§12）。
  - 随包的根目录 `hooks.json` 命令是 `python3 ./runtime/agenthelm.py nudge hook --event <事件> --client agy`（相对路径的依据见 §2.2 probe-v4）。

- **agy 的 hook 载荷与 Stop 输出（rc.1 前修正，依据官方文档 https://antigravity.google/docs/hooks，读取日期 2026-11-23）**：
  - 所有 hook 的 stdin 载荷公共键是 `conversationId`、`workspacePaths`（挂载的工作区绝对路径数组）、`transcriptPath`、`artifactDirectoryPath`、`modelName`、`lastUserInput`；`Stop` 另有 `executionNum`、`terminationReason`、`fullyIdle`。**没有 `cwd`，也没有 `session_id`、`conversation_id`、`workspace_roots`。**
  - 声明里新增 `hooks.payload`：`{project_dir: [...], session: [...]}`（各 1-4 个键名），agy 为 `workspacePaths` 与 `conversationId`。**为什么放进声明而不是写进代码的通用键表**：载荷键是客户端协议事实，按「新增客户端只加声明」的原则属于数据；代码里写死 `workspacePaths` 等于给下一个客户端的键名留一个口子，也会让既有三个客户端的载荷被多读一个键。读取顺序固定：先是既有的通用来源（`workspace_roots`、`cwd`、`CURSOR_PROJECT_DIR`、`CLAUDE_PROJECT_DIR`；会话为各事件原有的 `session_id`、`conversation_id`），声明的键放在它们之后且只对声明它的客户端生效，所以既有客户端的行为逐字节不变（`payload_directory` 与 `payload_session`）。路径数组取第一个字符串。
  - **`Stop` 不接受 `injectSteps`**：文档里 `Stop` 的输出是 `{"decision":"continue","reason":"…"}`（`reason` 作为系统消息注入并让代理继续，其他 `decision` 值表示允许停止）。新增输出适配器 `decision_continue`，agy 的 `hooks.output.stop` 改用它；此前写成 `injectSteps` 是错的（因 `stop_prompt` 默认 `off` 没有触发）。
  - **未决**：`SessionStart` 示例的嵌套是 `{"injectSteps":[{"systemMessage":{"systemMessage":"…"}}]}`，`PreInvocation` 的描述却写成 `systemMessage` 字符串，运行时哪种被接受留给 rc 阶段的模型会话冒烟（§12 第 4 项）；文档没有写 hook 命令的工作目录与 `PLUGIN_ROOT` 环境变量，随包的 `./runtime/agenthelm.py` 保持不变。

### 4.8 能力标志

沿用 `default_set`、`read_only`、`project_mcp_write`，新增：

- `user_mcp_write`、`project_skill_write`、`user_skill_write`：是否支持对应的 `sync` 写入。
- `plugin_hooks`、`plugin_mcp`：随插件交付 hooks 与 MCP 的能力。
- `reinstall_rewrites_all`：重装会重写所有插件（Cursor，对应 `agenthelm.py:632`）。
- `market_pin`：支持市场固定（Claude，对应 `704-705`）。
- `legacy_cleanup`、`marketplace_update`：对应 `568`、`2084`、`2471` 里按名字取的集合。
- `project_trust_required`：项目级内容在未信任的工作区不加载（Gemini）。
- 后续新增标志只追加，不改既有语义。

### 4.9 用户级声明

保持 Phase 1 的行为：只校验，非法的警告并忽略，合法的标「已声明，本版未支持安装」，不执行任何内容，不进入 `--client` 可用集合。v2 的新字段在用户声明里同样只作数据校验，`steps` 与任何形如命令的字段整份拒绝。

---

## 5. 各客户端声明概览

只列与既有驱动的差异和两个新驱动；既有驱动的存储与能力以 `agent_pack_clients.py` 为准，迁移为数据文件时逐字节保持。

- **claude / codex / cursor / claude-desktop**：字段由现有代码与 Phase 1 注册表直接导出，不新增行为。
- **agy**：`lifecycle: active`；`detect.executables: [agy]`，`detect.dirs: [~/.gemini/config]`，`detect.cli: plugin list --json`（stdout，json）；`distribution`：`marketplace-cli`，`source: bundle-dir`，`install = plugin install {source_dir}`，`installed_state: cli-list-json`；`content.manifest: [antigravity-plugin, agent-plugins-1.0]`，`companions: [mcp_config.json, hooks.json]`；`stores.skills.user: undetermined`，`stores.skills.project: .agents/skills（documented）`；`stores.mcp.user: ~/.gemini/config/mcp_config.json（observed，json，只读取）`；`mcp.adapter: json-mcpServers`，`remote_url_key: serverUrl`，`write: package`；`hooks.events`：`session-start`、`stop`；`hooks.output: injectSteps`；`unsupported`：见 §6。
- **gemini**：`lifecycle: deprecated`；`detect.executables: [gemini]`，`detect.dirs: [~/.gemini]`；`distribution`：`marketplace-cli`，`source: bundle-dir`，`interactive: trust-prompt`，`installed_state: extensions-dir`（只读）；`content.manifest: [gemini-extension]`，`companions: [gemini-extension.json]`；`stores.skills.user: ~/.gemini/skills（observed）`、`.agents/skills` 别名（documented）；`capabilities.project_trust_required: true`；`hooks.events`：`session-start`；`hooks.output: hookSpecificOutput`。

---

## 6. 本版支持矩阵（agy 与 Gemini）

第一列的反引号名是**功能名**，`unsupported[].feature` 只能取这些名字（守卫三从本表读取并对账）。

| 功能（功能名） | agy | gemini |
| --- | --- | --- |
| 检测与能力显示（`clients`） | 支持 | 支持，标 `deprecated`（不再维护） |
| `install`、`update`（`install-update`） | 支持（`plugin install <目录>`；`update` 为卸载后重装，因为没有 `plugin update`） | 支持，预览打印命令，`--apply` 把终端交给用户（D-K6） |
| `inventory` 读（`inventory`） | 支持：`plugin list --json`（`cli`）加文件读取（`file`）；用户级技能目录 `undetermined`，不下结论 | 支持：技能目录与扩展目录，扩展目录只读 |
| `relocate`、`dedupe`（`relocate`、`dedupe`） | 不支持：技能存储未确定，插件内容不可移动 | 支持：仅限技能目录（`dir` 存储），不处理扩展目录 |
| `doctor`（`doctor`） | 支持：插件启用状态、`mcp_config.json` 与 `hooks.json` 是否随包、`enable-agent-plugins-spec` 状态未知时显示「未知」 | 支持：显示文件夹信任对项目级内容的影响 |
| `sync` 写技能（`sync-skills`；只限项目级：`sync-skills-project`） | 用户级随包交付（包形态，`install` 的技能计数已实测），不写独立的技能目录（用户级目录未确定）；项目级不支持（`sync-skills-project`） | 不支持（`sync-skills`）：技能用 `gemini skills link` |
| `sync` 写 MCP（`sync-mcp`；只限项目级：`sync-mcp-project`） | 用户级：生成含 `mcp.json` 与 `mcp_config.json` 的包再 `plugin install <目录>`；项目级不支持（`sync-mcp-project`，与 Codex、Cursor 相同，项目级插件目录 `.agents/plugins/` 未验证） | 不支持（`sync-mcp`） |
| agents-init 的 `agent_cli` 与 `check`（`agents-init-agent-cli`，#115） | 不支持（需要模板变化，影响既有项目） | 不支持 |
| `nudge install-hooks`（`nudge-install-hooks`） | 不适用：hooks 随插件交付 | 不适用 |
| `prompt-submit` 事件（`hook-event:prompt-submit`） | 不支持（未验证） | 不支持（未验证） |
| `stop` 事件（`hook-event:stop`） | 支持（输出格式未验证） | 不支持（未验证） |
| `session-start` 事件（`hook-event:session-start`） | 支持（输出格式未验证） | 支持 |
| Windows（`windows`） | 沿用 §1 的范围 | 同左 |

「不支持」写进声明的 `unsupported`，对应命令遇到时输出该条理由和替代做法，退出码沿用「需要注意」，不静默跳过。

---

## 7. 「零改动」守卫

### 7.1 数据文件化

built-in 驱动从 `agent_pack_clients.py` 里的 Python 字面量移到 `runtime/drivers/<id>.json`；`agent_pack_clients.py` 只保留加载、校验、查询函数。`sync-runtime.mjs` 与发布源码绑定要包含这些 JSON（`release_meta.py` 的 `UNSHIPPED_PARTS` 只排除 `tests/`，已满足，需测试确认）。

### 7.2 守卫一：字面量扫描

`plugins/agent-pack/tests/test_client_protocol_guard.py`：用 `ast` 扫描 `runtime/*.py`（排除 `agent_pack_clients.py`、`i18n_agent_pack.py`），收集所有字符串常量，断言**没有一个等于已注册驱动的 id**；同时扫描 `runtime/locale/*.json` 之外的 `plugins/agent-pack/hooks`、`skills` 目录里的代码文件。唯一的豁免是 `plugins/agents-init/skills/agents-init/launcher.sh` 的第 4 级降级，登记在测试内的豁免表里，每条带 `reason` 与 `until`。**白名单的目标值是除这条豁免之外为 0。**

字面量扫描不覆盖字符串拼接与外部文案；`locale/en.json` 里的客户端名属于文案，由「文案键」引用，不在扫描范围内，但守卫二会检查文案键存在。

### 7.3 守卫二：合成客户端

测试在临时目录里写一份合成驱动（id 取自「未注册」的随机名）和一套夹具（桩可执行文件、配置树、插件包），通过 `AGENTHELM_DRIVERS_DIR`（仅测试可用的加载参数）加载，然后依次运行：`clients`、`install` 预览、`inventory`、`doctor`、`relocate` 预览，断言这些命令对它产生合理输出且**无需任何代码改动**。这一条把「新增客户端只加声明与夹具」从口号变成回归测试。`agy` 与 `gemini` 各自的夹具位于 `tests/fixtures/clients/<id>/`，由参数化测试覆盖。

### 7.4 守卫三：声明自洽

参数化遍历 `drivers/*.json`：词汇合法；存储声明的路径与格式匹配；`unsupported[].feature` 属于 §6 的功能名；每个驱动有对应夹具目录；`companions` 里列出的文件在 `plugins/agent-pack` 内真实存在（agy 的 `hooks.json` 与 `mcp_config.json`）；`mcp_config.json` 与 `mcp.json` 的服务器集合一致（防止两份随包数据漂移）。

---

**批 E 的落地**（`plugins/agent-pack/tests/`）：

- 守卫一（`test_client_protocol_guard.py`）：`CAPS` 为空表；`EXEMPT` 登记 `launcher.sh` 与它的英文孪生 `launcher.en.sh`（同一处第 4 级降级的两个语言版本，各带 `reason` 与 `until`），并检查豁免仍然必要；同时扫描 agent-pack 的 `hooks`、`skills` 与 `plugins/` 下的所有 shell 脚本，没有豁免的文件里不得出现客户端 id。
- 守卫二（`test_synthetic_client_guard.py`）：随机 id 的合成驱动加桩程序、配置树与插件源，经 `AGENTHELM_DRIVERS_DIR`（加 `AGENTHELM_TEST_DRIVERS=1`）加载，作为真实进程运行 `clients`、`install` 预览、`inventory`、`doctor`（`agent-pack doctor` 与 `agenthelm doctor`）、`relocate` 预览与 `sync` 预览，不改任何代码。写这条测试时发现 `relocate` 与 MCP 迁移只在默认客户端里解析引用，已改成「默认客户端加引用里的那个客户端」（`inventory.clients_with`），既有客户端的输出不变。
- 守卫三（`test_client_declaration_guards.py`）：逐个驱动检查词汇、存储路径与格式、`unsupported[].feature` 属于 §6、夹具目录、`companions` 文件存在；agy 的 `mcp_config.json` 与 `mcp.json` 的服务器集合一致由 `test_agy_static_files.py` 检查。

## 8. 一次清零的迁移批次

同一批文件不并行；并行不超过两个 session。每批的验收是「对照基线逐字节核对既有输出」（沿用 Phase 1 的做法），并在路径长度不少于 138 字符的工作树里跑全套测试。

- **批 A（注册表 v2 与单一存储来源）**：`drivers/*.json`、加载与校验、`agent_pack_inventory.py`、`agent_pack_relocate.py`、`agent_pack_config.py` 的存储表改读注册表，`--client` 选项与 `mcp_server.py` 的 `enum` 改读注册表。风险低，其余批的前置。
- **批 B（检测、inventory、relocate、dedupe、doctor）**（读取侧已完成，见 §4.2、§4.5、§4.6；过渡版守卫 `tests/test_client_protocol_guard.py` 带一张逐文件上限表，上限必须恰好等于当前计数，后续批次减少字面量时同步下调）：`precedence` 与存储进声明，`cli` 探针适配，空文件容忍，共享存储去重。
- **批 C（install、update、legacy）**：`distribution.steps` 与 `installed_state` 读取器取代 `agenthelm.py:312-380`、`1230-1232`、`1888-2003` 的按名字分支，文案走文案键。风险最高，要求既有三家输出逐字节不变，Cursor 的目录解包与 Codex 的残留清理各有回归用例。**已完成**：`agenthelm.py` 的客户端 id 字面量清零（守卫上限表移除该文件）；`agent_pack_claude.py`、`agent_pack_scope.py`、`agent_pack_mcp_write.py`、`agent_pack_codex_mcp.py` 不在 install、update、legacy 的调用路径上（只被 `sync` 与 `agent_pack_config` 的写入侧使用），改名与字面量清零留给批 D；旧安装清理里 `legacy_artifacts` 与 `retire_legacy` 描述的是预发布时代引导脚本留下的一组固定文件，不按客户端 id 分支，未改。
- **批 D（nudge 与 hooks）**（D1 已完成第一阶段：事件映射、输出适配器、停止提示默认值与嗅探改读声明，`agent_pack_nudge.py` 的客户端 id 字面量清零；根目录 `hooks.json` 与 `mcp_config.json` 属第二阶段，待 agy 实机探测）：事件映射与输出适配器取代 `agent_pack_nudge.py` 的名字分支，hook 命令带 `--client`，保留嗅探给已有安装，新增 `injectSteps` 适配器与 agent-pack 根目录的 `hooks.json`、`mcp_config.json`。
- **批 E（agy 与 gemini 声明、夹具、守卫收尾）**：两份声明加夹具，守卫一的豁免表只剩 `launcher.sh`，支持矩阵的 `unsupported` 条目与命令输出落地。**agy 部分已完成**（Gemini 另有 session）：`drivers/agy.json`、`tests/fixtures/clients/agy/`（桩 `agy`、配置树、插件包）、随包的根目录 `hooks.json` 与 `mcp_config.json`、`detect.cli` 接线、`--client agy` 进入受支持集合（`installable_ids`，不进默认集合）、写入侧容忍 0 字节 JSON、三条守卫收尾。核心代码里新增的是**按格式与分发类型命名**的能力（`cli-list-json` 读取器、`plugin-install` 写入、`update_by_reinstall`、`content` 块），没有 agy 的字面量。对既有三个客户端的输出逐字节不变，已知并允许的差异只有：`agenthelm clients`、`inventory --client all` 的客户端列表与 `--client` 的取值列表里多出 agy，以及上面的 0 字节文件。
- **并行轨 F（Phase 3，§9）**：运行时解析函数与同级插件查找；与批 A、B 文件不交叠时可并行，与批 C 交叠（`agenthelm.py`）时串行。

`agent_pack_claude.py`、`agent_pack_codex_mcp.py`、`agent_pack_mcp_write.py`、`agent_pack_scope.py` 的文件名含客户端名，批 C 与批 D 中按职责重命名（例如 `agent_pack_claude.py` 里的 Claude 插件包构造按「native-package」职责归类），重命名随对应批进行，不单独成批。**批 D2 已完成重命名**（`git mv` 保留历史）：

- `agent_pack_claude.py` → `agent_pack_native_package.py`（`native-package` 写入：包构造、计划、应用、漂移）
- `agent_pack_codex_mcp.py` → `agent_pack_mcp_toml.py`（`toml` MCP 适配器）
- `agent_pack_mcp_write.py` → `agent_pack_mcp_move.py`（`relocate`、`dedupe` 对 `native-package` 客户端 MCP 条目的移动与退役）
- `agent_pack_scope.py` → `agent_pack_sync_scope.py`（`sync` 的作用域视图与遮蔽发现，读 `precedence`）
- 新增 `agent_pack_mcp_json.py`（`json` MCP 适配器）；测试 `test_agent_pack_claude.py` → `test_native_package.py`。

上限表里的五行（`agent_pack_config.py` 31、`agent_pack_claude.py` 12、`agent_pack_scope.py` 4、`agent_pack_mcp_write.py` 3、`agent_pack_codex_mcp.py` 1）已清零，守卫新增「没有 runtime 模块名含客户端 id」与「`sync` 写入侧文件字面量为 0」两条；还剩 `agent_pack_nudge.py`（批 D1）。验收对照：固定夹具下 `sync` 预览与 `--apply`、`doctor`、`inventory`、`dedupe`、`relocate`、各 `--help` 的输出与写出的文件树，改前改后逐字节一致。

## 9. Phase 3：运行时查找

### 9.1 现状（已读到源码）

- `launcher.sh` 的顺序：`AGENTHELM_BIN`、`${XDG_DATA_HOME:-~/.local/share}/agenthelm/current/bin/agenthelm`、PATH 上的 `agenthelm`、客户端私有缓存（第 4 级，三家路径写死在一段内嵌 Python 里）。XDG 优先在这里已经成立。
- `agenthelm.py:773`、`872`、`2814`：同级插件查找先看 `PLUGIN_ROOT.parent / <名>`，再看各客户端已装副本，不先看 XDG 的 `current/plugins/<名>`。
- `agenthelm_runtime.py:97`：按路径片段 `/plugins/cache/` 与 `/.cursor/plugins/` 判断「在客户端里运行」。
- `hooks.json` 的四条命令用 `${CLAUDE_PLUGIN_ROOT}`，`mcp.json` 的 `args` 用 `${PLUGIN_ROOT}`。

### 9.2 方案

- **最终实现（#134 Phase 3）**：`agenthelm.py` 的 `resolve_plugin(name)` 是唯一的同级插件查找，`locate_companion`、`scaffold_module`、`run_project` 都走它。三层按固定顺序，**层与层之间严格按顺序**，一个靠前的层里有可用副本就用它，即使靠后的层版本更高：
  1. 同级目录 `PLUGIN_ROOT.parent/<名>`，只在当前进程不是从客户端缓存运行时计入（`running_from` 不是 `client-plugin`）。
  2. 用户级运行时 `${XDG_DATA_HOME:-~/.local/share}/agenthelm/current/plugins/<名>`。
  3. 客户端私有缓存：各驱动 `runtime_cache` 声明的通配（`env` 覆盖配置目录，默认目录也保留），加上客户端记录里的安装路径。
  同一层内部才比较版本（清单 `plugin.json` 的 `version`，按数字比较），取最高。副本须有 `plugin.json` 并通过调用方给的 `accept` 判断（例如 `project_cli.py` 是否存在）。找不到返回 `Resolution(None, "not-found")`。需要「不能低于某版本」的调用方（内容刷新，#48）传 `minimum`：低于它的副本不计入，过旧的早层副本不会否决靠后层里够新的副本；都不够时仍返回版本最高的那份，由调用方报告「过旧」。`clients` 参数把第 3 层限制在调用方选定的客户端内。
  与草案的差异：显式覆盖环境变量与 PATH 两层未实现（运行时之外没有对应的插件目录）；`locate_companion` 原先把同级与各客户端副本混在一起取最高版本，现改为严格分层。
- 「在客户端里运行」的判断（`running_from`）读驱动 `runtime_cache` 声明的缓存路径模式，取代路径片段 `/plugins/cache/` 与 `/.cursor/plugins/`。
- hook 与 MCP 命令不改为「运行时优先」：插件目录是随版本固定的，运行时 `current` 可能是别的版本，混用会造成版本错配。agy 的根 `hooks.json` 用相对路径还是 `${PLUGIN_ROOT}`，取决于 agy 对 hook 命令的工作目录与变量展开，**未验证**，列入 §12。

### 9.3 `launcher.sh` 的例外（D-K3）

`launcher.sh` 是内容包 `agents-init/project-contract` 的来源文件，改动会触发 `template_changes`，语义变化对既有项目需要用户动作（`refresh`）。第 4 级降级只在运行时、PATH 都找不到时才用，新客户端的用户装的是运行时，走前三级即可。因此本版不改它，守卫登记一条豁免。**代价**：`launcher.sh` 里仍有三个客户端名。**替代**：改造第 4 级，接受内容包 minor 加 `refresh`；可在设计评审时选择。

### 9.4 启动器的适用范围

`launcher.sh` 是 POSIX `sh` 脚本，是 agents-init 为项目根目录生成的「人用入口」（`./menu`），让人不经过 AI Agent 就能打开项目菜单。Windows 原生 shell 不能运行它，仓库口径是「运行时命令不支持 Windows」，本版不改。

---

## 10. 对既有功能的影响

- `inventory`：新增 `cli` 证据来源与空文件容忍；JSON 追加字段，既有键不变。
- `relocate`、`dedupe`：存储表读注册表；对 `undetermined` 存储拒绝并说明。
- `doctor`：新增「开关未知」「项目未被信任」等只读提示，默认 advisory，不改 `ok` 与退出码。
- `nudge`：hook 命令带 `--client`；既有三家的输出逐字节不变。
- agent-pack 插件新增两个静态文件：根目录 `hooks.json`（agy 格式，只含 `SessionStart` 与 `Stop`，命令用 `--client agy`）与 `mcp_config.json`（与 `mcp.json` 同一服务器集合、去掉 `type`，agy 格式）。`sync` 生成的包里的 `mcp_config.json` 由适配器生成，不属于这两个静态文件。
  - **其他客户端的加载器会不会读它们**（批 E 查证，官方文档读取日期 2026-11-23，**只有文档依据，没有在三个客户端上实测**）：Claude Code 按固定默认位置加载组件，hooks 在 `hooks/hooks.json`（或清单的 `hooks` 键指向的文件），MCP 在 `.mcp.json`（或清单的 `mcpServers` 键），文档的 Standard layout 表没有根目录 `hooks.json` 与 `mcp_config.json`，所以不会被加载；Codex 在 `hooks/hooks.json`（或 `extensions.com.openai.hooks`）发现 hooks，MCP 读 `.mcp.json` 或 `mcp.json`，文档没有提到这两个文件；Cursor 的 Agent Plugin 布局是 `plugin.json`、`skills/`、`mcp.json`，文档没有提到这两个文件。结论：按文档，三家不读取，agent-pack 的既有加载路径不变。**未确认**：三个客户端的加载器或 `validate` 命令是否会对插件根目录里的未知文件报 warning（Claude Code 的文档只点名 `CLAUDE.md` 会被 `validate` 警告）；Cursor 对 Agent Plugin 根目录多余文件的处理；Codex 文档对插件自带 hooks 有「仅限手动安装的桌面插件」的说明，与本批无关但影响 §12 第 4 项。需要在候选发布阶段用三个客户端各装一次确认。
- 会话开始注入的文本总量不变（`docs/design/progressive-loading.md` §1.5 的约 2 KB）。
- SKILL.md 体积：相对 `v6.13.1` 的净增长预算只剩 2 字节，本版不改 `SKILL.md`，说明放在 `references`。

## 11. 版本与发布声明（建议）

- `agent-pack`：minor；`default_for_existing: off`（新客户端不在默认集合）；无用户动作；`touches: []`。
- 批 A 到 D 不改变既有行为，可并入同一插件版本；每个 PR 一个片段。
- `agents-init`：本版不改，内容包不变；`launcher.sh` 不动。
- 套件：随 `agent-pack` minor；`latest.json` 迁移窗口（#28）另按 `release-hardening.md` 实施。

## 12. 未验证与需要的后续补测

已回答的项划去并注明出处，剩下的需要模型会话（候选发布阶段，在 Mac 与云端各做一次）。

1. **agy MCP 的运行时行为**：`agy mcp` 的落点、格式、键名、`disable` 的落点已实测（§2.2）；`${VAR}` 在 agy 启动 MCP 时是否展开、`disabled: true` 是否真的不启动、包内 `mcp_config.json` 里 `${PLUGIN_ROOT}` 是否展开（文档称展开），需要模型会话。`sync` 的包形态因此要沿用现有的 `mcp_env_launcher` 包装，不依赖客户端展开。
2. **`enable-agent-plugins-spec` 开关的存放位置与切换方式**：在 `config.json` 里没有找到；`mcp.json` 是否被运行时使用只有推断。本设计按「总是随包带 `mcp_config.json`」处理，`doctor` 把该开关报告为「未知」。
3. ~~**根目录 `hooks.json` 对 Claude 格式文件的接受程度**~~：**已回答（probe-v4，§2.2）**：Claude 格式放根目录时 `validate` 报 3 个 error、退出码 1，`install` 与 `list` 却把顶层键 `hooks` 当分组名，互相矛盾，不使用；agy 自有格式 `{分组: {事件: [处理器]}}` 被三个命令一致接受。
4. **agy hook 的实际行为**：hook 是否触发（`SessionStart`、`Stop` 两个事件是否都被收录——`list --json` 的 `hooks[]` 只列分组名）、命令的工作目录（`validate` 称在插件目录下运行）与 `${PLUGIN_ROOT}` 展开（随包命令用相对路径，所以不依赖它）、`injectSteps` 输出是否被接受、hook 输入里项目目录的字段名（`nudge hook` 目前读 `cwd`，没有时静默）：需要模型会话。
5. **MCP 是否真的加载、`${VAR}` 是否展开**：需要模型会话。
6. **agy 的用户级与项目级技能目录**：文档列出两个候选，实测机上都不存在，没有 CLI 命令可以创建技能；声明为 `undetermined`。
7. **Gemini 的 MCP、`$VAR` 展开、`.agents/skills` 别名、AGENTS.md 处理**：只有官方文档依据。
8. **agy 的 GitHub 地址与市场形式安装**：只文档化，未试。
9. **Agent Plugins 1.1.0 草案的可移植 hooks**：草案正文未读；它若定稿，`hooks.events` 的映射可以简化。
10. **Gemini 安装的交互结果**：用户在信任确认处拒绝时的退出码与输出、`extensions uninstall` 是否也要确认、`gemini extensions update` 对本地目录安装的行为（本版 `update` 用卸载后重装代替），需要真实 Gemini CLI 或其源码确认；本批只用桩验证了命令行、终端继承与读回。
11. **随包提供 `gemini-extension.json`**：版本载体同步、`hooks/hooks.json` 的变量名、`skills/` 的加载行为都没有实测；本版不随包（`shipped: false`），发布包安装因此受阻，见 §2.3「批 E-gemini 已实现」。
12. **Gemini 扩展内的技能**：`~/.gemini/extensions/<插件>/skills/` 没有作为 inventory 的存储（存储路径不支持通配）；扩展自带的技能只出现在 `extensions list -o json` 的 `skills[]`，本版不读取。
13. **（批 E 新增）`agy plugin install` 对已装同名插件的行为**：桩假定「已装则失败」，所以 `update` 与 `sync` 先卸载再安装；真实行为未试。`uninstall` 是否保留启用状态（`config.json` 的 `plugins.<名>.enabled`）、重装后默认是否启用，都未验证，现行做法是按重装前读回的 `enabled` 恢复。
14. **（批 E 新增）三个既有客户端对根目录多余文件的容忍**：见 §10，只有文档依据。
15. **（批 E 新增）`plugin list --json` 在没有任何插件时的输出**（空数组还是别的形状）与 `path` 字段对符号链接安装的表现：读取器按「JSON 数组，或含 `plugins` 数组的对象」解析，其他形状读作未安装。

## 13. 决策记录

以下各项已由维护者在 2026-11-22 确认「按倾向」，D-K11 在此前已单独确认；括号里的替代做法保留，作为将来推翻时的参照。

- **D-K3（已决）** `launcher.sh` 的例外保留（替代见 §9.3）。
- **D-K8（已决）** `hooks.output` 的 `injectSteps` 适配器本版随 agy 一起发（标「输出是否被接受未验证」，验收用模型会话冒烟）。
- **D-K9（已决）** agent-pack 自己的插件目录里的 `hooks.json` 与 `mcp_config.json` 静态提交，加一致性测试（替代：安装时生成，会使安装结果依赖运行时状态，且 `agy plugin install` 复制的是目录）。`sync` 生成的包不受此影响，始终由适配器生成（§4.4）。
- **D-K11（已决）** agy 的 `sync` 顺带支持用户级技能（包形态已含技能，`install` 的技能计数已实测，不需要新存储；替代：在声明里写 `unsupported`，与最初的支持范围一致）。
- **D-K10（已决）** `agy` 的 `update` 用「卸载后重装」实现（因为没有 `plugin update`；风险是失去已有的启用状态，需要在预览里写明，并在重装后按读回的 `enabled` 恢复）。

## 14. 术语对照

- 驱动（driver）：以数据声明一个客户端如何被识别、如何接收插件、存储在哪里、有哪些能力。
- 清单协议（manifest protocol）：插件或扩展的元数据文件格式，如 `plugin.json`、`gemini-extension.json`。
- 伴随文件（companion file）：某客户端要求出现在插件根目录的额外文件，如 agy 的 `mcp_config.json` 与 `hooks.json`。
- 棘轮（ratchet）：只允许下降、不允许回升的约束；本版守卫的白名单目标是 0，除一条登记的豁免。
- `cli` 证据：由客户端命令输出得到的事实，区别于 `file`（读文件）与 `setting`（读设置）。

## 15. 2026-11-28 官方文档核对（6.16.0，#185）

读取日期均为 **2026-11-28**，读取方式为直接取页面全文（`antigravity.google` 的静态页，未执行任何 `agy` 命令）。官方页面互有出入时以 `antigravity.google/docs` 为准，出入处列在 §15.4。

### 15.1 逐条事实

1. **插件目录**（<https://antigravity.google/docs/plugins>）：全局 `~/.gemini/config/plugins/<名>/`，工作区 `.agents/plugins/`；App、CLI、IDE 共用同一全局目录（页面「Manual plugin installation」与「CLI filesystem location」）。页面注记写明「在 Antigravity App 里安装的插件会自动更新并显示在 CLI 的 Installed 标签里」。**反方向（经 `agy` 安装的插件在 App 里可见）页面没有明说**，只能由共用目录推断，列入未确认（§15.5）。`agy plugin list --json` 的样例键为 `name enabled version source path skills[] agents[]`，与 §2.2 实测一致（`source` 样例值是 `antigravity-plugins-official`，经本地目录安装的实测为 `antigravity`）。
2. **技能**（<https://antigravity.google/docs/skills>）：
   - App 读两处：工作区 `<workspace-root>/.agents/skills/`（并读各级父目录的 `.agents/skills/` 直到仓库根）与全局 `~/.gemini/config/skills/`。
   - CLI 读：工作区 `.agents/skills/`、全局 `~/.gemini/config/skills/`（页面写明「与 App 共用」）、插件内 `~/.gemini/config/plugins/<插件>/skills/`，另外读 `~/.gemini/antigravity-cli/skills/` 与 `~/.gemini/skills/`，页面明说 **App 不读这两个**。
   - IDE：`.agents/skills/` 与 `~/.gemini/config/skills/`，旧目录 `~/.gemini/antigravity/skills/` 也支持（IDE 不在本版范围，未声明）。
   - 页面注记：默认 `.agents/skills`，仍兼容 `.agent/skills`（单数；未声明，见 §15.4）。
3. **MCP**（<https://antigravity.google/docs/mcp>）：全局 `~/.gemini/config/mcp_config.json`，工作区 `<workspace>/.agents/mcp_config.json`；插件根目录的 `mcp_config.json` 也会加入。App 的「View raw config」指向同一组文件。工具模式缓存写在 App 数据目录（`~/.gemini/antigravity/mcp/`）或 CLI 数据目录（`~/.gemini/antigravity-cli/mcp/`），OAuth 令牌在 `~/.gemini/antigravity/mcp_oauth_tokens.json`；这些是运行时数据，不声明为存储。
4. **hooks**（<https://antigravity.google/docs/hooks.md>）：全局 `~/.gemini/config/hooks.json`，工作区 `.agents/hooks.json`，插件级是插件根的 `hooks.json`（App 在 Customizations › Installed 里管理）。CLI 页面明说 `~/.gemini/antigravity-cli/settings.json` 里的 hooks **不加载**。数据目录：App `~/.gemini/antigravity`，CLI `~/.gemini/antigravity-cli`，IDE `~/.gemini/antigravity-ide`。事件载荷公共字段含 `conversationId`、`workspacePaths`，`SessionStart` 输出可带 `injectSteps`，与现有 `hooks` 声明一致。

### 15.2 本版对声明的改动

- `agy.json` 的用户级技能存储：新增主路径 `~/.gemini/config/skills`（`documented`，排第一，所以是 `inventory` 与 `relocate` 眼里的主路径）；`~/.gemini/skills`、`~/.gemini/antigravity-cli/skills` 由 `undetermined` 改为 `documented`。三者现在都被 `inventory` 读取。
- 新增项目级 MCP 存储 `<project>/.agents/mcp_config.json`（`documented`，格式与全局文件相同，`root_key: mcpServers`），与现有 MCP 读取实现兼容（项目级 `json` 存储的做法与 Cursor 的 `<project>/.cursor/mcp.json` 相同，测试 `test_the_workspace_mcp_file_is_read` 固定）。`sync` 仍不写项目级（`sync-mcp-project` 不变）。
- `relocate`、`dedupe` 的 `unsupported` 理由原文写「用户级技能目录未确定」，已不符合事实，改为「插件内容不可移动，用户级技能目录有文档但未在真实机器上验证（App 只读其中部分）」。两者仍不支持：agy 没有声明 `write_target`，这是本版没有动的行为。
- **存储没有 `source_url` 字段**，不为此扩 schema；各路径的出处 URL 记在本节 §15.1。

**已知限制（不扩 schema，只写文档）**：App 不读 `~/.gemini/skills` 与 `~/.gemini/antigravity-cli/skills`，而存储声明无法表达「只有 CLI 读」。`inventory` 把这两处的技能也列为 agy 可见，对 App 用户是过估；`unsupported` 也没有对应的功能名可借，所以只在这里与 `README.md`、`INSTALL.md` 说明。

### 15.3 agy 进入默认集合

- 决定：`agy.json` 的 `default_set` 为 true；`gemini` 不变。排序由 `order` 保持 `claude, codex, cursor, agy`（§4.1）。
- 默认集合读取 `default_ids()` 的地方都会多出 agy：`check`、`install`、`update`、`inventory`、`doctor`、`config ignore-client` 的可选值与 `ignored_clients`、nudge 的 `stop_prompt` 默认表、`mcp_server` 工具的 `client` 枚举、`--client` 帮助文案。
- 检测依据不变：`agy` 可执行文件存在，或 `~/.gemini/config` 目录存在（沿用 `detect`，没有扩大）。`clients` 的检测**仍不运行** `detect.cli`。
- **对 §4.2「检测不运行 `detect.cli`」的修订**：`agy` 的安装状态来自 `agy plugin list --json`（`installed_state: cli-list-json`），原实现只在 `--client` 点名时运行；`agy` 进默认集合后，用桩实测：已装四个插件时默认 `check` 报「Not installed」，`install` 提示重装，还会建议 `ignore-client agy`。现在 `check`（不含 `--hook`）、`install`、`update`、`fix`、`doctor` 在 `agy` 可执行文件存在时也运行这条只读命令（官方文档把它列为只读命令；6.15.0 的事故是对叶子子命令 `--help`，与 `list` 无关）。约束：
  - 只有 `~/.gemini/config` 目录而没有可执行文件时不运行，没有 `agy` 的机器不启动任何进程；
  - **静默路径永不运行**：`check --hook`、`nudge hook` 与其他 hook 路径不设置 `Env.read_default_cli_state`，测试 `test_a_session_hook_never_starts_the_client` 用桩的 argv 日志固定；
  - `clients` 与检测不运行；运行器沿用现有的超时、无标准输入、不经 shell，没有新增更长的超时。
- 各命令对 agy：`check` 报安装状态与落后；`install`、`update` 走 §6 的 `plugin install`（更新为卸载后重装）；`inventory` 读技能与 MCP 文件，默认不运行 `plugin list`，需要时用 `--client agy`；`doctor` 同其他客户端，`clients.agy.cli` 与 advisory 仍只在 `--client agy` 时出现；`clients` 只列出。
- 没有 `agy` 的机器上，除 §15.6 列出的有意差异外所有输出逐字不变（`release/verify/compare_runs.py` 对照，见 PR）。

### 15.4 官方文档与现有实现的不一致点

1. 原声明缺主路径 `~/.gemini/config/skills`（已补）。
2. 原声明把两个 CLI 目录标 `undetermined`（已改 `documented`）。
3. 原声明缺工作区 `.agents/mcp_config.json`（已补）。
4. App 不读 `~/.gemini/skills` 与 `~/.gemini/antigravity-cli/skills`：声明无法表达（§15.2 已知限制，未改）。
5. `.agent/skills`（单数）兼容读取、IDE 的旧目录 `~/.gemini/antigravity/skills/`、各级父目录的 `.agents/skills/`：官方文档有，声明与 `inventory` 都没有（未改；IDE 不在范围）。
6. 工作区插件目录 `.agents/plugins/` 在官方文档里是 App 与 IDE 的页面内容，CLI 的章节没有列它；`sync-skills-project`、`sync-mcp-project` 因此继续标不支持（未改）。
7. 全局 `~/.gemini/config/hooks.json` 与工作区 `.agents/hooks.json` 官方支持，agent-pack 的 hooks 随插件交付（插件根 `hooks.json`），不写这两处，`nudge install-hooks` 对 agy 仍是不适用（未改）。
8. hooks 页面互相矛盾：文字说 CLI 的数据目录是 `~/.gemini/antigravity-cli`，同页的载荷样例里 `transcriptPath` 却在 `~/.gemini/antigravity/brain/…`（实机载荷两者可区分，见 §15.7）。声明不依赖该路径。
9. `agy plugin list --json` 样例的 `source` 为 `antigravity-plugins-official`，§2.2 实测本地目录安装为 `antigravity`；读取器不依赖该字段。
10. 官方页面之外的文章（如博客）写的插件目录与官方文档不同，本次只读官方文档，不采信。

### 15.5 依赖 agy 实机验证的未确认项

1. 经 `agy plugin install` 装入 `~/.gemini/config/plugins/` 的插件在 **App** 里是否出现、是否启用（文档只写了 App → CLI 的同步）。
2. `injectSteps`、`decision` 输出是否被接受（hook 的执行本身已实机观察，见 §15.7）；App 界面里的插件列表入口与 IDE 是否同样执行。
3. App 是否读取工作区 `.agents/mcp_config.json`（MCP 页面在 App 的 UI 说明里提到该路径，行为未验证）；MCP 的 `${VAR}` 展开，沿用 §12。
4. 项目级插件目录 `.agents/plugins/` 是否被 CLI 读取。
5. `agy plugin list --json` 在真实机器上的耗时与无插件时的输出（§12 第 15 项仍未确认）；默认流程现在每次 `check`、`update` 都会运行它一次。
6. 真实 `agy plugin install` 对同名已装插件的行为（§12 第 13 项）。

### 15.6 有意的输出差异（无 `agy` 的机器上也会出现）

- `agenthelm clients`（text 与 json）：`agy` 行的能力由 `-` 变为 `default_set`（json 为 `default_set: true`），行序保持 `claude, codex, cursor, agy, …`。
- `--client` 的帮助文案：默认客户端列出 `agy`。
- `mcp_server` 工具 schema 的 `client` 枚举、`config ignore-client` 的可选值与 `ignored_clients` 的合法值、nudge 的 `stop_prompt` 默认表：多出 `agy`。

### 15.7 hook 的实机探测（维护者 Mac，Antigravity CLI 1.5.19 的 `agy -p` 与 Antigravity App 的一次对话）

证据等级：**实机观察**（各一次，不是回归测试）。

- 插件级 `hooks.json` 的 `SessionStart` 与 `Stop` 在 CLI 与 App 都执行，App 无需重启；hook 命令的工作目录是**插件目录**（工作区在载荷的 `cwd`），所以随包的相对路径 `./runtime/agenthelm.py` 可解析；agenthelm 自己的 hook 在真实载荷下退出码为 0。
- `/hooks` 只列 hook 类型，类型列表里**没有 `SessionStart`**，但它确实执行，因此不能用 `/hooks` 判断 `SessionStart`。插件的 `Stop` hook 显示为 `[agenthelm] agenthelm 1 hook (workspace) [on/off]`，来源标注 `(workspace)` 的含义未确认；每个 hook 有 on/off 开关，关掉后 nudge 不再执行。
- 真实载荷比官方文档多的字段：`SessionStart` 含 `cwd`、`hookEventName`；`Stop` 另含 `continuationActive`、`executionNum`、`fullyIdle`、`terminationReason`、`error`。驱动的 `hooks.payload` 用 `workspacePaths` 与 `conversationId`，仍然有效，不改。
- 载荷里 `artifactDirectoryPath` 的根可以区分来源：CLI 为 `~/.gemini/antigravity-cli/brain/<id>`，App 为 `~/.gemini/antigravity/brain/<id>`。不做代码。
- 仍未验证：App 界面里的插件列表入口、IDE。

### 15.8 `plugin list --json` 结果的缓存与读取失败的表示（#185）

真机上 `agy plugin list --json` 每次约 5 秒，6.16.0-rc.2 里同一次运行会重复调用（桩实测：带 agents-init 内容的项目里 `check` 3 次，`update` 预览 4 次；真机另有 `install` 预览 3 次、`update` 预览 6 次）。重复来自 `installed_plugins` 每次调用都重新运行读取器，调用点有 `run_check`、`content_companion`、`scaffold_module`、`locate`、`untouched_steps`、`installed_versions` 等。

- **缓存**：`Env.cli_list_cache`（客户端 id → `agent_pack_probe` 结果）。`cached_plugin_list` 只供 `cli-list-json` 读取器使用：同一进程里同一客户端只运行一次，成功与失败的结果都记住（失败的命令不重试）。缓存在 `Env` 上，没有模块全局；命名客户端（`--client agy`）与默认集合走同一份。
- **失效**：`execute_steps` 在 `--apply` 下每个实际运行的步骤之后调用 `Env.forget_cli_lists(step.client)`（步骤没有客户端时清空全部），所以 `installed_versions` 的「之后」读到新状态；「之前」沿用预览时的读取（此前没有步骤运行过）。安装后核对用的 `installed_entry` 不缓存，`doctor` 的 `_cli_doctor` 与 `inventory` 的探测保持原样，仍各自运行命令。预览（不带 `--apply`）的命令对 agy 最多一次；`check --hook` 与 `nudge hook` 仍为零次。
- **读取失败**：`installed_plugins` 的返回值契约不变（失败仍是该客户端无条目）。失败的客户端与原因记在 `Env.cli_read_failures`（原因取 `agent_pack_probe.REASONS` 的词，不含命令的 stderr 原文，那里可能有账号信息）。`check` 据此把该客户端的 `install_state.clients.<id>` 换成「状态未知」条目：
  - json：条目含 `read_failure: {"reason": <原因词>}`，`state` 与 `base_state` 为 `null`（不是 `INSTALL_STATES` 的取值，没有新增取值），`next_command` 为 `null`；`summary.install_states` 不含该客户端；`summary.install_state_unknown` 为 `{客户端: 原因词}`，只在有失败时出现，成功路径的 json 与 text 逐字不变；
  - text：`[Antigravity·状态未知] …（读取失败：原因）`，不显示「未安装」，没有「下一步」；
  - 不进入「可更新」「建议安装」「看起来没在用」的判断，也不改变 `up_to_date` 与退出码（与读取失败前的行为一致：该客户端没有条目，从不计入）。
- **未确认**：`install` 与 `update` 预览在读取失败时仍按「没有读到安装记录」规划步骤（本次不改）；agy 对「没有任何插件」输出的形状（`[]` 以外）未实测，非数组的 JSON 对象目前仍当作空列表。
