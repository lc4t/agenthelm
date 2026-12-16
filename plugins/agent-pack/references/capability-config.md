# Agent 能力配置

仅在盘点、迁移、同步或验证 Agent Plugin、Skill、MCP 时读取本参考。

## 可移植项目结构

`agents-init v5` 创建以下能力包：

```text
.agents/
├── plugin.json
├── skills/
├── mcp.json
└── moe.sakanano.agent-pack/
    └── project.json
```

- `plugin.json` 与 `mcp.json` 面向 Agent Plugins 1.0.0。
- `skills/` 的直接子目录包含 `SKILL.md`。
- `project.json` 是客户端扩展，也是机器可读的 Project Profile。
- 个人偏好和凭据禁止进入可移植公开模板。

项目的 `capabilities.skill_roots` 和插件的 `skills/` 可通过相对软链指向项目内部，例如 `.agents/skills -> ../skills`。独立插件以插件自身为边界。清单和 doctor 遇到越界、断链、环或非目录根时会停止比较，分别报告 `outside-root`、`broken-symlink`、`symlink-loop` 或 `not-a-directory`，避免根据不完整清单判定过期。普通目录可用[静态清单](inventory-contract.md)核对客户端原生入口。

## CLI

从已加载 Skill 解析插件根目录，再运行：

```bash
python3 <plugin-root>/runtime/agent_pack_config.py --output json inventory --source project:/path/to/project
python3 <plugin-root>/runtime/agent_pack_config.py --output json inventory --source client:codex
python3 <plugin-root>/runtime/agent_pack_config.py --output json inventory --source client:cursor
python3 <plugin-root>/runtime/agent_pack_config.py --output json inventory --source client:claude
python3 <plugin-root>/runtime/agent_pack_config.py --output json doctor --project /path/to/project
python3 <plugin-root>/runtime/agent_pack_config.py --output json doctor --project /path/to/project \
  --client claude --client codex
```

`doctor --client <客户端>`（可重复）在项目检查之外，再把该客户端装的东西和项目权威比一遍，结果放在 `clients.<客户端>`：

- `missing`：项目有、客户端没有；`different`：内容不同；`stale`：本包装过、项目里已经没有；`dangling`：链接或 MCP 参数指向不存在的文件；
- `coupled`：Claude 的安装记录指向别的客户端的包目录（例如 Codex 包）；
- `overrides`：只是本机多了或改了认证类值（`headers` / `env`），只报键名，不算问题；
- `native`：用户自己配置、不属于本包的条目，只列出；`excluded`：被 `mcp_client_policy` 排除的条目。

前四类和 `coupled` 计入 `issues`，`overrides` 计入 `warnings`。不加 `--client` 时行为与以前相同。

运行方式：`python3 -I`、`-P` 与 `PYTHONSAFEPATH=1` 只对 `runtime/agent_pack_config.py` 这一个入口受支持（入口自行把脚本所在目录加入 `sys.path`，与普通运行一致）；同目录其他脚本（`agent_pack_native_package.py`、`mcp_server.py`、`agenthelm.py` 等）在这些模式下无法导入同目录模块，不受支持。

runtime 尚未安装时，bootstrap 包含本 Skill 的插件：

```bash
python3 /path/to/agent-pack/runtime/agent_pack_config.py --output json bootstrap \
  --plugin /path/to/agent-pack --client codex
python3 /path/to/agent-pack/runtime/agent_pack_config.py --output json bootstrap \
  --plugin /path/to/agent-pack --client codex --apply
```

`--client` 可取 `codex`、`cursor`、`claude`。Claude Code 没有 Agent Plugins 加载器，`bootstrap --client claude` 把插件投影成它实际读取的三处：

- `~/.claude/skills/<skill>` → 源插件 `skills/<skill>` 的符号链接；
- `~/.claude/agent-pack/plugins/<name>` → 源插件根目录的符号链接（安装记录，`inventory --source client:claude` 从这里读已安装版本）；
- 插件 `mcp.json` 中每个 server 写入 `~/.claude.json#mcpServers`（user scope）：`${PLUGIN_ROOT}` 展开为安装记录路径，`streamable-http` 映射为 `http`，丢弃 Claude 不支持的 `cwd`；其他 `${VAR}` 原样保留，由 Claude 启动时从进程环境展开。写入保留文件原权限。

`bootstrap` 在 Claude 端是**活链接**，不固定副本：源目录改动立即生效，版本即源 `plugin.json#version`。

- `--skill <名称>` / `--mcp <名称>`（可重复）只处理选中的组件。安装记录仍会建立，因为 MCP 参数要经过它。
- 本机条目与插件版本只差认证类值（`headers` / `env` 里插件没有的键、占位符或凭据类键）时，判为 `keep-override` 并保留本机值；还有其他不同时需要 `--replace`，替换后同样保留本机认证。加 `--reset-overrides` 才丢弃本机值。结果只列出保留的键名（`kept_overrides`），不输出值。
- 旧内容进入 `~/.agent-pack/recovery/<stamp>-claude-<name>/`（`replaced-skills/`、`replaced-plugins/`、`replaced-mcp.json`，后者权限 `0600`）。装完需重启 Claude Code 才会加载新 Skill / MCP。

**项目同步到 Claude 用 `sync` / `reconcile --client claude`**，不要用 `bootstrap` 指向别的客户端的包：

- 按项目和 Claude 的 `mcp_client_policy` 单独生成一份包，放在 `~/.claude/agent-pack/packages/<name>/`；安装记录 `~/.claude/agent-pack/plugins/<name>` 改为指向它；Skill 链接与 MCP 条目都指向这份包。
- `~/.claude/agent-pack/state/<name>.json` 记录安装证据。新装、保持原样和按声明更新受管条目无需新增预览步骤。仅附带替换选项或未选范围内有冲突，也无需新增确认。退役须另有归属证据。
- **实际替换冲突必须同时授权并确认**，包括项目定向替换、未核实的旧条目和手改过的目标。已有预览只需核对 `operations` 和 `management` 中的范围、目标及后续更新和退役权限，把该次 `plan_digest` 作为 `--expect-plan "$DIGEST"` 加到原应用命令（MCP 工具在 `apply=true` 时多传 `expectPlan`）。直接替换多一次预览，保留替换授权，先去掉 `--apply` 或设 `apply=false`。预览后新增冲突、摘要缺失或过期时整批拒绝，重新核对后再应用。旧内容进入恢复目录。用户及 local 认证覆盖值默认保留，`--reset-overrides` 丢弃。详见[跨进程确认](control.md#跨进程确认)。
- **Claude native conflict replacements** require both permission and confirmation. Keep the replacement options and add only `--expect-plan "$DIGEST"` to the apply command, or `expectPlan` with `apply=true`, using the reviewed `plan_digest`. Direct replacements need one extra preview. Review `operations` and `management`, including the target and future rights. New conflicts after preview block unconfirmed writes across the whole batch. Conflict-free updates need no extra step. See [confirmation across processes](control.en.md#confirmation-across-processes).
- **旧版未核实目标已缺失**时，核实项目身份后可用 `--replace-mcp` 或 `--replace-skills` 授权重装。仅重装无需摘要，同批有冲突替换则整批需确认。两个原生 MCP 工具均校验参数名，摘要只传 `expectPlan`，误传 `expect_plan` 或 `plan_digest` 会拒绝写入。
- **Missing unverified legacy targets** require explicit reinstall permission after identity review. Use `--replace-mcp` or `--replace-skills`. Reinstallation alone needs no digest. A conflict replacement in the same batch requires confirmation for the whole plan. Both native MCP tools validate argument names. Pass the digest as `expectPlan`. Using `expect_plan` or `plan_digest` blocks the write.
- **按类型同步（`--only`）与按类型替换（`--replace-mcp` / `--replace-skills`）**，`sync` 与 `reconcile` 共用，MCP Tool `agent_pack_sync` / `agent_pack_reconcile` 暴露同名参数 `only` / `replaceMcp` / `replaceSkills`：
  - `--only mcp|skills|plugins`（可重复或逗号分隔，不带时为全部）：`mcp` = `~/.claude.json` 里的用户级 MCP 条目；`skills` = `~/.claude/skills/` 里的 Skill 链接；`plugins` = 项目包与安装记录。没选中的类型不出现在 `operations`，不计入冲突，也不写入（包括 `~/.claude.json`）；包是另外两类的载体，所以部分同步仍会安装包，但只替换所选类型对应的部分（`skills/`、`mcp.json` 与 `runtime/`、清单），其余保持已安装的内容。`state` 只更新所选类型的归属记录。
  - `--replace` 授权所选范围内的全部冲突替换，`--replace-mcp` 只授权 MCP，`--replace-skills` 只授权 Skill。摘要不能代替授权，未授权的冲突照常阻塞。
  - 预览和结果在有冲突时给出 `conflicts`（按类型计数），并在 `warnings` 里提示：用户级 Skill 与 MCP 条目对所有项目生效，被替换的原件进恢复目录。
  - 显式的 `--retire-skill` / `--retire-plugin` 不受 `--only` 过滤。Codex 与 Cursor 把 Skill、MCP 与清单装在同一个包里，只接受全部类型（`--only mcp,skills,plugins` 等价于不带）；部分选择与 `--replace-skills` 会明确报错、不写入。`--replace-mcp` 在 Codex 等同于对原生远程 MCP 条目使用 `--replace`。`bootstrap` 已有按名称选择的 `--skill` / `--mcp`，不增加 `--only`。

- **作用域声明（`capabilities.default_scope` / `mcp_scope` / `skill_scope`，#67）**：`default_scope` 取 `user`（缺省，对本机所有项目生效）或 `project`（只对本项目生效）；`mcp_scope`、`skill_scope` 是「名称 → `user|project`」的映射，覆盖 `default_scope`。取值非法会明确报错。旧版运行时忽略这些键。未声明作用域时沿用用户级默认值，归属记录另存安装证据。`--project-store local|file`（缺省 `local`，仅 Claude；MCP Tool 参数 `projectStore`）选择项目级 MCP 的存储。
  - 声明为 `project` 的条目**不会写到用户级**。Claude 的 MCP 条目写到 `--project-store` 指定的位置：`local`（缺省）是 `~/.claude.json` 里 `projects[<项目绝对路径>].mcpServers`（私有、不进版本库；该位置是否弹批准，官方文档未说明，**未确认**）；`file` 是项目根 `.mcp.json`，**只允许与机器无关的条目**，命令、参数、工作目录或 env 里含绝对路径、`~`、家目录或本项目路径的条目被拒绝（报错只列字段名，如 `args[0]`，不含值），`.mcp.json` 条目也不保留本机认证值。写 local 时先把原 `~/.claude.json` 备份到恢复目录 `claude.json.before`（权限 `0600`，是用户自己文件的原样副本，输出与我们生成的元数据里没有任何值），原子改写并保持原权限，任一步失败按字节恢复原文件。目标不可写、`projects` 结构无法识别、`.mcp.json` 是符号链接或无法解析时，该条目 `skip-mcp` 并在 `skipped`、`warnings` 里说明原因，**不回退写用户级**。
  - 项目级条目经项目包启动（凭据启动器）时，`--scope project` 要求项目包已安装，否则提示先同步载体（`--scope user` 或 `--only plugins`）。受管项目级条目从项目里删除后，同步会从它所在的 store 移除（只动 `state` 里归属为 `project:local` / `project:file` 的条目）。
  - **Claude 的项目级 Skill**：`<项目>/.claude/skills/<名>` 是指向 Skill 源目录的**相对符号链接**（例如 `../../.agents/skills/<名>`，项目整体搬家后仍有效），不写用户级；项目位于 iCloud、Dropbox、OneDrive、Google Drive 目录（按路径识别）时改为**复制**，预览在 `degraded` 与 `warnings` 里写明（同步盘对符号链接的行为未核实）。同名真实目录或指向别处的链接不属于本包时算冲突，需要 `--replace-skills`（原件进恢复目录 `replaced-project-skills/`）。`.claude` 或 `.claude/skills` 是符号链接、源目录不在项目内时 `skip-skill`，不写入也不回退写用户级。项目里删除该 Skill 或改回用户级时，只归档 `state` 里归属为 `project:link|copy` 的那一份（进恢复目录 `project-skills/`）。
  - Codex 与 Cursor 的项目级当前 `skip-*`：它们的 MCP 不写进用户级包，Skill 由项目 `.agents/skills` 原生加载。
  - **作用域迁移**：条目的声明从 `user` 改为 `project`（收窄）或反向（放宽）时，预览用 `migrations` 列出「写入新位置」与「从旧位置退役」两步（`--scope` 只选其中一侧时不退役另一侧）。Skill 的旧位置由同一事务归档（用户级链接只在指向本包时才归档；用户自己的同名 Skill 不动，并给出屏蔽提示）；MCP 的旧位置**不自动编辑**，只给手工命令（`claude mcp remove --scope user|local|project <名>`，因为 `~/.claude.json` 可能含本地凭据）。放宽另有一条 `warnings`：此后所有项目都会看到它。`sync` / `reconcile` 本身不编辑 MCP 旧位置；受管条目的迁移与退役改用 `agenthelm relocate`（[relocate-contract.md](relocate-contract.md)）或 `agenthelm dedupe --keep <ref> --retire-others`（[dedupe-contract.md](dedupe-contract.md)），手工装的条目仍只给手工命令。
  - **屏蔽检测（建议级）**：同名条目出现在多个存储且官方文档明确优先级时给出 `shadowed`（也进 `warnings`，`doctor --client claude` 的 `advisories`），规则取自 inventory 层已有的 effective 判断（Claude Skill：个人 > 项目；MCP：local > project > user，但 `.mcp.json` 依赖未读取的批准状态，不下结论）。只在项目声明了作用域后出现；不影响 `ok`、`in_sync` 与退出码。
  - 一旦项目声明了作用域（或传了 `--scope`），预览才多出这些键：每条 `operations` 带 `scope`（`user|project`）与 `store`，另有 `by_scope`、`narrowing`、`skipped`、`migrations`、`shadowed`、`degraded`（有内容才出现），文本输出按存储分组；`state` 追加 `scopes`（条目实际所在位置：`user`、`project:local`、`project:file`，缺省视为 `user`）。
  - `--scope user|project|all`（缺省 `all`，仅 Claude；MCP Tool 参数 `scope`）与 `--only` 正交：`user` 只规划用户级条目与载体包，`project` 只规划声明为项目级的条目，不碰用户级。

- 对于旧版记录或外部包链接，先验证项目身份、安装拓扑和各条目。可核实的关联保留自动迁移，证据不足时可只读核对。原存储、类型与作用域必须保留，详见[归属诊断与手动恢复](control.md#claude-原生同步的归属与升级)。手工替换的条目须逐类确认，无法核实的退役保持阻断。
- 默认只预览。`--apply` 失败时逐项核对恢复结果，`partial` 表示恢复不完整，请保留可用副本和恢复目录。

在来源与已初始化项目之间迁移选中的组件：

```bash
# 预演
python3 <plugin-root>/runtime/agent_pack_config.py --output json transfer \
  --from client:codex --to-project /path/to/project --skill example-skill

# 审阅预演结果后再应用
python3 <plugin-root>/runtime/agent_pack_config.py --output json transfer \
  --from project:/path/to/source --to-project /path/to/destination \
  --skill example-skill --mcp example-server --apply
```

为客户端构建并安装项目的可移植能力：

```bash
# 预演（--client 可取 codex、cursor、claude）
python3 <plugin-root>/runtime/agent_pack_config.py --output json sync \
  --project /path/to/project --client cursor

# 获得授权后应用
python3 <plugin-root>/runtime/agent_pack_config.py --output json sync \
  --project /path/to/project --client cursor --apply
```

迁移时使用 `reconcile` 分类目标，并归档明确选择的旧组件。默认只生成只读计划：

```bash
python3 <plugin-root>/runtime/agent_pack_config.py --output json reconcile \
  --project /path/to/project --client cursor \
  --retire-skill old-helper --retire-skill legacy-sync

python3 <plugin-root>/runtime/agent_pack_config.py --output json reconcile \
  --project /path/to/project --client cursor \
  --retire-skill old-helper --retire-skill legacy-sync --apply
```

只退役旧组件、不安装或替换项目包时加 `--retire-only`（至少需要一个 `--retire-skill` / `--retire-plugin`）：

```bash
python3 <plugin-root>/runtime/agent_pack_config.py --output json reconcile \
  --project /path/to/project --client cursor --retire-plugin project-runtime --retire-only --apply
```

### 退役插件的完整清单（`--retire-plugin`）

退役一个插件会同时处理它在该客户端的所有入口；预览（不带 `--apply`）逐项列出，`--apply` 先归档到 `--recovery-root`（默认 `~/.agent-pack/recovery/`）再移除，失败时整体回滚：

| 客户端 | 自动处理（`operations`） | 不自动处理（`residuals`，每项含 `path` 与 `manual`） |
| --- | --- | --- |
| Claude | `archive-plugin`（安装记录）；`archive-skill`（`~/.claude/skills/` 中**仅指向该插件目录**的符号链接，其它链接、真实目录与项目包的链接不动） | 仍指向该插件的 `~/.claude.json` MCP 条目（`claude mcp remove --scope user <名称>`）；由 Claude Code 管理的 `installed_plugins.json` 记录（`claude plugin uninstall`） |
| Codex | `archive-plugin`（缓存版本）；`archive-plugin-copy`（`~/.agents/plugins/plugins/<名称>/`）；`remove-marketplace-entry`（个人市场 `marketplace.json` 中该插件的条目，其它条目与缩进保持） | 缓存里的其它版本、`~/.codex/config.toml` 里的 `[plugins."<名称>@…"]` 表（用户配置，不自动编辑） |
| Cursor | `archive-plugin`（本地插件目录） | 无 |

没有残留项时输出不含 `residuals`；有残留项时文本输出以 `! residual …` 逐行列出（不回显文件内容）。

结果把组件分为 `exact`、`conflict`、`missing`、`native_only` 与 `blocked`。替换包和明确退役的组件移动到 `~/.agent-pack/recovery/`；事务失败时自动恢复。

Codex 同步会写入 `~/.agents/plugins/plugins/<name>` 可移植包、`.codex-plugin` adapter 与 `~/.agents/plugins/marketplace.json` 的 `personal` 条目。之后需在 Codex 桌面版的插件设置里启用 / 重新同步 `<name>@personal`（并确认 `~/.codex/config.toml` 有 `[plugins."<name>@personal"] enabled = true`）来激活；同步只更新 marketplace 源，Codex 自身缓存 `~/.codex/plugins/cache/personal/` 要到下次激活或重启才追平。homebrew 版 `codex-cli` 无 `codex plugin` 子命令，`plugin` / `marketplace` 命令与 UI 随 Codex 版本变化，以当前 Codex 文档为准。Cursor 同步会在本地插件根目录安装真实的 Agent Plugin 目录。

## MCP Tool

随附的 stdio server 暴露以下 Tool：

- `agent_pack_inventory`
- `agent_pack_doctor`
- `agent_pack_transfer`
- `agent_pack_sync`
- `agent_pack_bootstrap`
- `agent_pack_reconcile`

所有会修改状态的 MCP Tool 默认使用 `apply=false`。必须先展示并审阅操作计划，才能使用 `apply=true` 重试。

## 安全与碰撞规则

- 禁止把原生客户端 MCP 配置中的凭据复制进可移植包。
- 拒绝包含疑似密钥环境变量、header 或 token 字面值的 MCP 条目。
- 迁移期间禁止跟随指向来源 Skill 目录之外的 symlink。
- 禁止静默覆盖现有 Skill、MCP 名称、Agent Plugin、客户端包或 marketplace 条目。
- 在 `native_mcp_sources` 中声明历史或客户端专属 MCP 文件。可移植条目成为打包候选；包含密钥的条目保持为 `blocked`/doctor warning，并留在客户端本地。
- 原生 MCP 来源可以使用 `__PROJECT_DIR__` 与 `__REPO_ROOT__`；源文件保留占位符，生成客户端包时解析为当前本地项目路径。
- **stdio 的环境变量引用**：把 `credential_env_file` 设置为项目相对路径的 dotenv 文件，权限必须为 `0600`。生成包只保存 `${VAR}` 引用；本地 launcher 在 MCP 启动时读取值，禁止复制进 Git 或插件 manifest。
- 使用 `mcp_client_policy.<server>.include` 或 `.exclude` 完成客户端路由（`codex`、`cursor`、`claude` 各自生效）。禁止在 MCP 定义中放入 adapter 专属 `_skip` 字段。
- 客户端里本机才有的认证值（例如远程 MCP 的 `headers.Authorization`）不进入项目；同步与 bootstrap 默认保留它们，`--reset-overrides` 才丢弃。
- `${PLUGIN_ROOT}` 用于不可变包文件，`${PLUGIN_DATA}` 用于客户端管理的可写状态。项目合并包只含 Skill、`mcp.json` 与 launcher，详见下一节。

## MCP 条目里的路径与变量占位符

| 写法 | 含义 | 何时解析 |
| --- | --- | --- |
| `${HOME}`、`${USER}`、`${LOGNAME}`、`${TMPDIR}`、`${XDG_CONFIG_HOME}`、`${XDG_DATA_HOME}`、`${XDG_CACHE_HOME}`、`${XDG_STATE_HOME}` | 系统变量，描述本机而不是凭据。`HOME` 取 `--home`（默认当前用户主目录），XDG 变量取进程环境，未设置时用 `HOME` 下的默认目录 | `sync` / `bootstrap` 生成包时展开为本机值；每台机器各自同步，所以是“用户主目录”的可移植写法，禁止写死绝对路径 |
| `__PROJECT_DIR__` | 该条目所在 MCP 来源文件的目录 | 生成包时展开 |
| `__REPO_ROOT__` | 项目根目录 | 生成包时展开 |
| `${PLUGIN_ROOT}/<路径>`（含被 launcher 包装的条目） | 该条目所在来源的插件目录（来源文件所在目录）里的文件 | 生成包时按**各自来源**解析；包内本来就有的（`skills/<名称>/…`）保持 `${PLUGIN_ROOT}`，其余指向来源目录里实际存在的文件的绝对路径；两处都没有则 `sync` 与 `doctor` 阻塞并给出条目名、来源文件与路径。launcher 按自身位置（`<包根>/runtime/`）推导 `PLUGIN_ROOT`，不从进程环境或 `credential_env_file` 读取 |
| `${PLUGIN_DATA}` | 客户端管理的可写状态目录 | 由客户端在启动时解析；被 launcher 包装的条目（含凭据键）引用它时，生成的 launcher 参数末尾追加 `--plugin-data ${PLUGIN_DATA}`，由客户端展开后传给 launcher，launcher 再代入其 config |
| 其他 `${NAME}` | 凭据键 | 必须在 `credential_env_file` 里存在；缺失时 `sync` 阻塞并只列出键名 |

系统变量不要求出现在 `credential_env_file` 中；真正缺失的凭据键仍会被报告。预览与 `--apply` 使用同一套校验。
- 客户端原生 adapter 只在安装阶段使用；Agent Plugins 1.0 文件保持权威源地位。

## 远程 HTTP 认证与更新项目声明

远程 MCP 的 `headers.Authorization: "Bearer ${EXAMPLE_MCP_TOKEN}"` 与 `bearer_token_env_var: "EXAMPLE_MCP_TOKEN"` 等价，不读取 `credential_env_file`。Codex 导入还支持 `http_headers` / `env_http_headers`，Cursor 导入接受 `${env:NAME}`；项目统一保存 `${NAME}` 引用。`doctor --client` 只检查进程环境中变量是否非空，只显示变量名。不要把令牌值传给任何导入或同步命令。

`sync --client codex` 把远程配置写入原生 `~/.codex/config.toml` 的 `bearer_token_env_var` / `env_http_headers`，项目包只加载 stdio MCP，避免远程服务器重复加载。现存同名原生配置不同、或本项目安装的条目被本机改动时，需 `--replace`（替换整条配置）；未被本机改动的条目在后续同步时更新，删除时仅移除仍与记录一致的条目。其他 TOML 内容保留，旧配置进入本机恢复目录。Codex 的 header 变量只支持纯 `${NAME}` 或 Authorization 的 `Bearer ${NAME}`，更复杂的拼接会明确拒绝。Claude Code 原样保存 `${NAME}`，Cursor 输出 `${env:NAME}`；已有 Claude 本机认证值仍按上述覆盖规则保留，需要改为项目引用时显式加 `--reset-overrides`。

`transfer --update` 允许更新已有同名 Skill / MCP；默认预览列出变化路径、Skill 前后摘要和 MCP 变化的键名，不显示配置值。只有同时加 `--apply` 才替换，旧内容进入本机恢复目录，失败时回滚。MCP Tool `agent_pack_transfer` 提供等价的 `update` / `apply` 参数。

`check` / SessionStart 本地比较检测到的客户端与项目声明；一致时不增加提示，联网版本检查失败也不会阻止差异提示。只关闭能力检查可在本机用户配置设置 `capability_check_ignored_clients: ["cursor"]`；忽略整个客户端沿用 `agenthelm config ignore-client cursor --apply`。多机完整步骤见 [README](../../../README.md#A-机新增能力B-机同步)。

## 共用密钥文件：`credential_env_file: "user:<名称>"`

多个项目共用同一个服务时，把 `credential_env_file` 写成 `user:<名称>`，指向用户级固定目录里的 dotenv 文件，不必把密钥复制进每个项目。写法与项目内路径二选一，一个 Profile 只有一个 `credential_env_file`。

- **位置**：`$XDG_CONFIG_HOME/agenthelm/credentials/<名称>`；未设置 `XDG_CONFIG_HOME` 时为 `~/.config/agenthelm/credentials/<名称>`。文件由你手工创建，工具不创建文件，也不写值。
- **名称**：只允许字母、数字、`.`、`_`、`-`（1 到 128 个字符），不含路径分隔符、`..`，不能只由点组成。绝对路径、`~/` 与空名称一律拒绝。
- **文件检查**：必须是普通文件，符号链接一律拒绝；文件权限必须是 `0600` 或更严；所在目录（`credentials`）不得对组或其他人可写（目录本身可以是你的 dotfiles 管理的符号链接，解析后的位置同样检查）。`doctor`、`sync` 预览与 `--apply` 使用同一套检查，启动时 launcher 对符号链接与权限再检查一次。
- **按引用注入**：launcher 只把该 MCP 条目用 `${VAR}` 引用到的键放进子进程环境，文件里其他服务的键不进入。项目内路径的 `credential_env_file` 行为不变（整份文件都注入）。
- **输出**：提示与错误只含 `user:<名称>` 和键名，不含值，也不含本机路径。`sync` 写入客户端的内容与项目内文件一致，只有 `${VAR}` 引用和 launcher 参数。
- **升级顺序**：旧版运行时不认识 `user:`，会把它当项目内路径，并显式报 `credential env file missing or unsafe`，不会静默错用。使用该写法前，先把所有会同步这个项目的机器升级到本版本。
- **对既有项目**：不写 `user:` 则行为与输出不变。
