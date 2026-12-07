# 整体精简 R2：入口收敛、弃用窗口与 7.0.0 删除计划（设计，#226）

状态：设计稿，待维护者审阅。基线 `dev` 头提交 `8b85997`（6.17.0 发布提交，`git fetch --tags origin dev` 后读取，读取日期 2026-12-07）。本文只做现状复核、命令与输出形态、弃用文案、迁移声明草稿、测试矩阵与发版切分，不改任何运行时代码、测试、模板、`SKILL.md`、`launcher.sh`、版本或发布载体。
议题：[#226](https://github.com/lc4t/agenthelm/issues/226)。上游：审计稿 [`product-simplification-audit.md`](./product-simplification-audit.md)（#225，R1 已在 6.17.0 完成）；内容刷新入口的实测见 #234 的 PR 描述。编号沿用审计的 A/B/C 与路线 R2-1 至 R2-4，本文新增 R2-5。
读者：仓库维护者与后续实现者。术语首次出现标注中英对照，文末有术语对照表。行号均指 `8b85997`。

## 0. 结论摘要

**总体判断：R2 的五项里有三项的前提被代码推翻或需要修正，按审计原样执行会删掉仍在使用的路径。** 复核后真正「只为迁移存在」的只有 opinion-manager 的旧格式 `compose`（A6）与 `migrate`（A7）、`wf.py`（A9）；`agenthelm migrate`（A5）仍是离线安装路径的出口，catalog 1.0.0（A8）仍是 `SKILL.md` 推荐给新项目的默认模板版本。

**各项一句话结论**

- **R2-1 `doctor` 并入 `check`**：`agenthelm doctor` 的 5 类问题加旧安装清单作为 `check` JSON 的新键 `diagnostics` 追加（只在显式 `check` 计算，不进 `summary`、不改退出码，沿用 `opinion_migrate`、`inventory_hint` 的先例）；`agent_pack_config.py doctor`（能力体检，含 6.17.0 的 PATH 提示、密钥文件与 `user:` 共用密钥检查）以新键 `capability_doctor` 并入 `check --project`，它本身是 MCP 工具 `agent_pack_doctor` 的契约，**不在 R2 改名或删除**；`agenthelm doctor` 在 6.18.0 与 6.19.0 保留为别名并输出弃用提示，7.0.0 删除。
- **R2-2 迁移专用旧路径**：A6、A7 按「6.18.0 与 6.19.0 提示、7.0.0 删除」执行；**A5 不适用这个窗口**（`scripts/bootstrap_and_init.py` 与 `agent_pack_config.py bootstrap` 今天仍把插件写进 `check` 判为「旧方式安装」的目录，见 §3.1）；**A8 先在 6.18.0 把新项目默认改到 1.1.0**，再在 7.0.0 删除 1.0.0（复核发现 `verify` 不读 catalog、Profile 内嵌来源全文，删除不会让既有锁核验失败，与审计「核验失败」的判断不同）。
- **R2-3 legacy 工作模式**：`check` 已经对缺少 `work.mode` 的 Profile 报 `profile:work.mode` 发现；新增的信号只覆盖「显式 `legacy` 且没有声明事项工具」与「仍有 `work.task`」两种，`legacy` 本身是「项目用自己的方式管理事项」的合法模式，不列入删除。
- **R2-4 `update --only content` 覆盖无锁项目与语言漂移**：三个入口最终都调用 `init_project.py --mode refresh`，差别只在「何时生成刷新步骤」与「改过的文件默认怎么处理」；设计是把 `fix update-content` 的直通分支移进 `agenthelm` 的 `update_steps`，只在显式 `--only content` 时生效；`--mode refresh` 是两个插件共用的内部接口，建议只从对外文档撤下、**不加运行时弃用提示、不删除**（与「弃用另外两个入口」的方向有出入，列为决策项 D-4）。
- **R2-5 `wf.py` 下线与词汇统一**：`wf.py` 6.18.0 起提示、7.0.0 删除（443 行、6 个测试、41 个只被它使用的翻译键约 5 KB）；`init_project.py --mode migrate` 的 `--replace` 在 6.18.0 增加同义的 `--accept`，7.0.0 删除 `--replace`；`--skip` 与 refresh 的 `--keep` 语义不同，保留。
- **审计勘误**：审计文档末尾新增「勘误（6.17.0 实施后）」，记录 6.17.0 实测推翻的 5 条与本次复核新增的 5 条。

**建议的发版切分**（详见 §7）

- **6.18.0（minor）**：`check` 增加 `diagnostics`、`capability_doctor`、`work_mode` 三个只读键；`update --only content` 覆盖无锁与语言漂移；全部弃用提示首次出现；opinion 新项目默认 1.1.0；`--accept` 别名。
- **6.19.0（minor）**：第二个提示版本；新增演练开关 `AGENTHELM_DEPRECATIONS=error`（按「已删除」行为运行，供用户在 7.0.0 前自测）；补上 `release/VERSIONING.md` 要求「首次插件 major 前实施」的接口版本登记与依赖范围校验。
- **7.0.0（major）**：删除 `agenthelm doctor` 命令、旧格式 `compose`、`opinion migrate`、catalog 1.0.0、`wf.py`、`--replace`、`fix update-content` 的显式名字；每项带迁移声明。

**需要维护者拍板**的 9 项见 §8（D-1 至 D-9），其中 D-1（A5 是否进入删除窗口）与 D-4（`--mode refresh` 的处置）与已确定的方向有出入。

## 1. 前提与通用约定

### 1.1 已确定的方向（本文不重新讨论）

- **支持窗口**：旧路径先在两个 minor 版本里给出弃用提示，再在一个 major 版本里删除；没有遥测，只靠公开通告（CHANGELOG、迁移声明、发布说明）与运行时警告。
- **`doctor`**：独有检查并入 `check`；`doctor` 保留一个版本的别名并输出弃用提示。
- **内容刷新**：对用户只推荐 `update --only content` 这一个名字；先让它覆盖无锁项目与语言漂移（行为变更），再弃用另外两个入口，入口在弃用期内继续可用。
- **`wf.py`**：目前没有用户，可以下线，与其他破坏性项一起放进同一个 major，带迁移声明。
- **安装文档**以 `npx` 为主路径（6.17.0 已做）；`archive/` 保留（`.github/workflows/pages.yml:40` 把它拷进站点）。

**与方向的一处衔接**：「`doctor` 保留一个版本的别名」若理解为只在 6.18.0 保留、6.19.0 删除，就是在 minor 里删命令，违反 `release/VERSIONING.md:27`（删除或改变既有命令行为属插件 major）。本文按「别名覆盖 6.18.0 与 6.19.0 两个提示版本、7.0.0 删除」设计，与总窗口一致（D-2）。

### 1.2 弃用提示的统一形态（R2 全部条目共用）

- **文本输出**：在正常输出之后、向 stderr 写一行，固定结构「`<旧用法>` 已弃用，将在 7.0.0 移除；改用 `<新用法>`。」；英文「`<old>` is deprecated and will be removed in 7.0.0; use `<new>` instead.」。stdout 保持逐字节不变，脚本解析 stdout 的调用方不受影响。
- **JSON 输出**：只追加顶层键 `deprecations`，值为列表 `[{"id": "agenthelm-doctor", "since": "6.18.0", "removal": "7.0.0", "use": "agenthelm check"}]`；没有弃用用法时**不出现这个键**（沿用 `agenthelm.py:1724-1726` 的「只在有内容时出现，其余输出形状不变」做法）。
- **不输出的地方**：会话开始的 hook（`check --hook`、`nudge hook`）、菜单内部调用、插件之间的子进程调用（例如 `agenthelm` 调 `init_project.py --mode refresh`、`check` 调 `opinion_manager.py migrate`）。理由：hook 输出进入会话上下文，内部调用的 stderr 会被调用方当错误摘要截取（`agenthelm.py:2743`）。
- **判定「人在调用」**：由入口函数显式传参（例如 `main(argv, *, announce=True)` 只在 `__main__` 路径为真），不靠环境变量猜测。
- **翻译**：每条提示进入各插件自己的 `locale/en.json`（插件独立分发，不能共用目录，见审计 B1）；`tests/i18n_catalog.py` 的顺序检查照常。
- **6.19.0 的演练开关**：`AGENTHELM_DEPRECATIONS=error` 时，弃用用法直接按 7.0.0 的行为失败（退出码 2，stderr 给出替代用法），让用户在升级前自测脚本；默认不设，不影响任何人。

### 1.3 7.0.0 的前置条件

- **接口版本登记**：`release/VERSIONING.md:29` 写明「独立接口版本注册与依赖范围校验留待首次插件 major / 跨插件不兼容前实施」。`release/history/*/changes/*.json` 里至今没有一条 `level: major`（本次用脚本遍历确认），7.0.0 是首次插件 major，所以这项校验必须先于 7.0.0 合入（§7 的 P7）。
- **跨插件版本偏差**：插件独立更新，用户机器上可能出现新 project-orchestrator 配旧 agent-pack，或反之。R2 删除的只能是**对用户的名字**；被其他插件调用的内部接口（`agenthelm.doctor()` 函数、`init_project.py --mode refresh`）在 7.0.0 仍须保留，或由调用方先做能力探测后再删。

## 2. R2-1 `doctor` 并入 `check`

### 2.1 复核：三个「体检」入口

- **`agenthelm doctor`**（`agenthelm.py:3277-3278` 解析器，`:3685-3695` 分发，`:3145-3172` 函数）：先 `run_check` 再派生 5 类问题：`duplicate`、`version-skew`、`incomplete`、`update-check-disabled`、`hook-error`，加 `legacy` 清单（`legacy_artifacts`）与 `last_hook_error`；后两类问题是 `INFORMATIONAL_ISSUES`（`:3138`），不影响 `ok`；退出码 `0/1`。
- **`agent_pack_config.py doctor`**（`:2188`，CLI `:2353-2358`、`:2421-2422`）：能力层体检。项目级检查有 Skill 与 MCP 条目问题、客户端策略引用未知服务、适配器版本与 `plugin.json` 不一致、`${PLUGIN_ROOT}` 路径问题、凭据文件缺键与 `user:` 引用的安全检查（`:1016-1041`，文件 `0600`、目录不可组写、拒绝符号链接）；建议级有 stdio MCP 命令不在 PATH 上（`:2163-2185`，6.17.0 新增，永不影响 `ok`）；`--client` 时再比较客户端漂移。它同时是 MCP 工具 `agent_pack_doctor`（`mcp_server.py:113,255`），并被 `scripts/bootstrap_and_init.py:80-87`、`INSTALL.md:52`、`README.md:203`、`MIGRATION.md:30,76`、`llms.txt:20`（`doctor.ok=true`）、agent-pack `SKILL.md:13,17,46,48,56` 引用。
- **`agenthelm project health`**（`project_real.py:351`，菜单第 4 项）：项目与环境检查，其中「插件」区域调用 `project_maintain.check_updates`，后者**直接调用 `host.doctor(env, report)`**（`project_maintain.py:196`）并把 `version-skew`、`duplicate`、`incomplete` 转成发现，下一步文字写「运行 agenthelm doctor 查看」（`:204`）。
- **`check` 已有的能力信息**：`report["capabilities"]` 只含客户端漂移（`capability_findings`，`agenthelm.py:1560-1580`），不含上面的项目级问题与 PATH 提示；会话开始的提示 `capability_notice`（`:1587`）让用户「运行 agent-pack doctor --client <客户端>」，但本仓库没有名为 `agent-pack` 的可执行文件（`git ls-files | grep bin/` 只有 `packages/cli/bin/agenthelm.js`），这条提示指向的命令用户无法直接运行。

### 2.2 合并后的入口与输出结构

- **唯一对用户的入口**：`agenthelm check`（`--project`、`--client` 沿用现有标志）。`project health` 保留为菜单的人用视图（它的发现结构服务菜单的「下一步」，定位为菜单视图），只改提示文字。
- **新增 JSON 键 `diagnostics`**（只追加，形状等于今天 `doctor` 的输出去掉重复的 `summary`）：
  - `{"ok": bool, "issues": [{"plugin", "issue", "detail"}], "legacy": [...], "last_hook_error": {...}|null}`；
  - 只在显式 `check` 计算（`hook_mode` 为假），不写入 `summary`、不参与 `up_to_date`，`--strict` 的退出码不变；
  - 文本输出在现有报告末尾增加「诊断」小节，只在 `issues` 或 `legacy` 非空时出现，没有问题时不打印任何新行（现有 `check` 的文本输出在无问题时逐字节不变）。
- **新增 JSON 键 `capability_doctor`**（只在解析到项目、且项目 Profile 声明了 `capabilities` 时出现）：`{"ok", "issues", "warnings"}`，取自 `agent_pack_config.doctor(project, clients=[])` 的项目级部分；客户端漂移仍在现有的 `capabilities` 键里，不重复。异常一律吞掉并使该键缺失（沿用 `capability_findings` 的「提示永不打断 check」）。
- **哪些检查归 `check`**：
  - 归入：`duplicate`、`version-skew`、`incomplete`、`update-check-disabled`、`hook-error`、旧安装清单（来自 `agenthelm doctor`）；能力层的项目级 `issues` 与 `warnings`（含 PATH、凭据文件、`user:`）。
  - 不归入：能力层的 `--client` 客户端 CLI 探测（`_cli_doctor`，会启动客户端进程；`check` 已有的漂移比较足够触发提示），留在 `agent_pack_config.py doctor --client`。
  - 与 `install_state` 的重叠：`duplicate` 与 `mixed` 状态、`incomplete` 与「缺少可补装」可能重复描述同一事实；实现时在文本输出里只出现一次，JSON 两边都保留（只追加的约束）。审计 A1 已标注「未逐项比对」，本文仍未逐项比对（§9）。
- **`capability_notice` 的提示改为可执行的命令**：「运行 `agenthelm check --client <客户端>` 查看详情」。

### 2.3 别名与弃用文案

- `agenthelm doctor` 在 6.18.0、6.19.0 内部改为「运行 `check` 的同一套计算，再按今天的形状输出」，stdout 与退出码逐字节不变，stderr 追加一行；`--output json` 追加 `deprecations`。
- 文案草稿：
  - zh：「`agenthelm doctor` 已弃用，将在 7.0.0 移除；同样的检查已并入 `agenthelm check`（JSON 键 `diagnostics`）。」
  - en：「`agenthelm doctor` is deprecated and will be removed in 7.0.0; the same checks now run in `agenthelm check` (JSON key `diagnostics`).」
- `agent_pack_config.py doctor` 与 MCP 工具 `agent_pack_doctor`：**不提示弃用**。它的名字与 `agenthelm doctor` 冲突属于审计 R3-1（拆分与命名）的范围；R2 只消除「用户需要两个 doctor 才能看全」的问题。

### 2.4 对 hook、菜单与其他调用方的影响

- **hook**：无。`diagnostics` 与 `capability_doctor` 只在 `hook_mode` 为假时计算；`check --hook` 的耗时与输出不变。`agenthelm.py:3642` 的 `read_default_cli_state` 名单在 7.0.0 去掉 `doctor`。
- **菜单与 `project health`**：`project_maintain.py:204` 的提示改为「运行 agenthelm check 查看」；`:196` 对 `host.doctor()` 的函数调用保持（内部接口，见 §1.3）。agent-pack 在 7.0.0 删除的是 CLI 子命令，函数 `doctor()` 保留；若要改名为 `diagnostics()`，先保留旧名一个 major，project-orchestrator 改为 `getattr(host, "diagnostics", None) or host.doctor`。
- **文档**：`INSTALL.md:120`（`mixed` 行的「否则 `agenthelm doctor` 查看」）、`nudge.md:38`、`agenthelm.py:999`（`mixed` 状态给出的命令）改指 `agenthelm check`。

### 2.5 测试与改动量（估算）

- 新增：`check --output json` 在有重复安装、版本不一致、钩子错误、检查关闭时出现 `diagnostics` 且 `summary`、退出码不变；无问题时文本输出逐字节不变（与 6.17.0 对照，用 `release/verify/compare_runs.py`）；`capability_doctor` 对缺 PATH 命令、凭据缺键、`user:` 权限过宽各一例，且值不出现在输出里；`check --hook` 不出现两个新键；`doctor` 别名的 stdout 与退出码与 6.17.0 相同、stderr 有一行、JSON 有 `deprecations`。
- 改动量：agent-pack 约 3 个运行时文件、约 120 行加翻译键；project-orchestrator 1 处文案；测试约 1 个新文件、约 200 行。

## 3. R2-2 迁移专用旧路径的弃用

### 3.1 A5 `agenthelm migrate`：复核推翻「迁移专用」

- **证据**：`_legacy_roots`（`agenthelm.py:2994-2995`）是 `~/.agents/plugins/plugins` 与 `~/.claude/agent-pack/plugins`；这两个目录正是 Codex 与 Claude 驱动的 `sync.package_dir`（`drivers/codex.json:168`、`drivers/claude.json:188`），也就是 `agent_pack_config.py bootstrap --plugin <目录> --client codex|claude` 今天的写入位置。`scripts/bootstrap_and_init.py:64-77` 用这条命令安装本仓库的插件，`INSTALL.md:139` 明写「这种方式不经市场，之后需用 `npx @sakanano-moe/agenthelm migrate --install` 改为市场安装」。
- **结论**：只要离线安装路径存在，`check` 就会持续产生 `legacy` 状态，`migrate` 是它唯一的出口；删除 `migrate` 前必须先决定离线安装路径的去向（D-1）。
- **调用方**：`INSTALL.md:39,119,120,139`、`MIGRATION.md:9`、`README.md:230-231`、`llms.txt:18`、`agenthelm.py:992,999,1740,3154`、`project_maintain.py:195`；测试按名称匹配 `legacy|migrat` 的方法 26 个，分布在 12 个 agent-pack 测试文件（含与本项无关的同名词，实际可删数未逐个判定）。
- **可删规模**（若 D-1 选择删除）：`agenthelm.py:2976-3122` 的「legacy migration」段 147 行（不含 `locate`，它在 `:3123` 起，属 A4，`MIGRATION.md:18-22` 声明为契约）、解析器 `:3268-3275`、分发 `:3767-3781`，合计约 170 行，加 `check` 的 `legacy` 状态与 `INSTALL.md` 状态表两行。
- **6.18.0 可以先做的**（不依赖 D-1）：`check` 的 `legacy` 状态说明里区分「离线 bootstrap 安装」（路径在驱动的 `package_dir` 下，且该目录存在 bootstrap 留下的清单）与「早期复制加软链安装」；后者才输出弃用提示。区分规则需要读 bootstrap 的落盘痕迹，**实现前要先确认 bootstrap 是否留有可识别的清单**（§9）。

### 3.2 A6 opinion-manager 旧格式 `compose --template/--rule/--custom-file`

- **复核**：参数 `opinion_manager.py:349-356`；有锁即拒绝（`:387-389`）；`TEMPLATE_ROOT = PLUGIN_ROOT / "templates"`（`:25`），`git ls-files plugins/opinion-manager/templates` 只有 `.gitkeep`。**新增事实**：旧模板目录位于已安装插件的目录内部，插件每次更新都会被替换，所以「用户自备旧模板」在已安装的插件里无法长期存在；旧路径今天唯一能产生结果的用法是不带 `--profile` 的 `compose --project P --custom-file F`（写出无锁的 `OPINION.md`）。
- **调用方**：`SKILL.md:54`（246 字节，声明「保持兼容」）；非测试代码零调用；测试 `test_opinion_manager.py:137` 等。
- **弃用提示位置**：`execute` 的旧路径分支（`:387` 之后）；文本 stderr，JSON 追加 `deprecations`。文案：zh「不带 `--profile` 的 `compose` 已弃用，将在 7.0.0 移除；改用 `profile` 预览后 `compose --profile`（自定义内容用 `profile --custom-file`）。」
- **`SKILL.md:54` 的改法**（腾出体积）：整行替换为「旧格式 `compose`（不带 `--profile`）已弃用，7.0.0 移除；只用版本化 Profile 流程。」（含换行 104 字节），为 opinion-manager 腾出 142 字节（当前余量 2 字节：预算 `12554 + 400 = 12954`，`plugins/opinion-manager/tests/inbox_budgets.py:18`；文件 12,952 字节）。
- **7.0.0 删除**：`opinion_manager.py:46-315` 中只被旧路径使用的函数（`validate_rule`、`validate_template`、`load_catalog`、`parse_template_spec`、`rule_index`、`read_custom_file`、`select_rules`、`selection_mode`、`render_opinion`、`apply_opinion` 等；`catalog_markdown`、`catalog_payload` 仍服务 `catalog` 命令，保留），估算约 250 行；`templates/.gitkeep`；`--template/--rule` 两个 `compose` 参数（`profile` 的同名参数属新格式，保留）；相关测试。运行时其他模块不导入这些函数（本次 `git grep` 确认）。

### 3.3 A7 opinion-manager `migrate`

- **复核**：`migrate.py` 582 行、39,114 字节；`tests/test_migrate.py` 34 个测试、37,549 字节；夹具 `tests/fixtures/migrate-v6.13.1/` 24 个文件、**309,598 字节**（审计写的 520 KB 是 `du -sk` 的磁盘块占用）；文档 `versioning.md:186`。功能：Profile 2.0、2.1 迁到 2.2，并把公开模板与规则从 1.0.0 升到 1.1.0。
- **调用方（审计未列）**：`agenthelm check` 对有锁项目运行 `opinion_manager.py migrate --project P --output json` 作为只读建议（`agenthelm.py:1268-1300`，`opinion_migrate` 键，文档 `references/check-opinion-migrate.md`），测试 `test_agenthelm_check_opinion_migrate.py` 19 个、15,908 字节。
- **删除后的影响**：`PROFILE_SCHEMAS = ("2.0", "2.1", "2.2")`（`versioned.py:36`）仍接受旧 Profile，`verify` 与 `compose --profile` 照常工作；失去的只是「一键迁到标签加载」。仍想迁移的用户可用 `profile --from-profile <旧> --template <模板>@1.1.0` 手工派生（`versioning.md:156-161` 已有说明）。
- **弃用提示位置**：`migrate` 的人用入口（`--output` 为文本时 stderr）；`check` 的 `opinion_migrate` 建议文字追加「请在 7.0.0 前完成」。`check` 以子进程调用 `migrate` 时不输出（§1.2）。
- **7.0.0 删除**：`migrate.py`、其测试与夹具；agent-pack 的 `opinion_migrate_findings` 与渲染、对应测试与两份 references。跨插件偏差：旧 agent-pack 调新 opinion-manager 时，`migrate` 子命令不存在会让 argparse 输出非 JSON，`opinion_migrate_findings` 在「非 JSON 输出」时已静默返回空列表（`:1269-1274` 的文档字符串与 `:1301-1302` 的异常路径），不会打断 `check`。

### 3.4 A8 catalog 1.0.0：复核修正「删了会核验失败」

- **复核**：41 个 `versions/1.0.0.json`，合计 27,155 字节（与审计一致）。
- **新增事实 1：1.0.0 仍是新项目的推荐默认。** opinion-manager `SKILL.md:16` 与 `references/onboarding.md:13,30` 让 Agent 预览 `scenario/reviewed-project@1.0.0` 与 `scenario/concise-project@1.0.0`，而 `catalog/README.md:15` 写「当前推荐版本为 1.1.0」。所以 1.0.0 今天仍在被新项目固定。
- **新增事实 2：删除 1.0.0 不会让既有锁核验失败。** `verify_project`（`versioned.py:851-856`）只比较 `OPINION.md` 摘要与锁，不读 catalog；`compose --profile` 只读 Profile；`profile --from-profile` 用 Profile 内嵌的来源全文补齐 catalog（`versioned.py:573-580` 的 `setdefault`）；`updates` 对 catalog 里找不到的来源跳过校验、照常列出更高版本（`:869-873`）。会失败的只有显式新选 `--template X@1.0.0` / `--rule Y@1.0.0`。
- **检测与迁移路径**：`opinion_manager.py updates --profile <Profile>` 已能列出停在 1.0.0 的模板与规则；`check` 的 `opinion_migrate` 建议覆盖 2.0、2.1 Profile。6.18.0 补一个测试：用去掉 1.0.0 的 catalog 副本跑既有夹具的 `verify`、`compose --profile`、`profile --from-profile`、`updates`，把「删除安全」变成可检验的事实后再进 7.0.0。
- **6.18.0**：`SKILL.md:16` 与 `onboarding.md:13,30` 的 `@1.0.0` 改为 `@1.1.0`（字节数不变）；`test_onboarding.py:76,86-87` 同步。该改动让新项目得到标签加载声明（schema 2.2），属可见行为变化，按 6.14.0 的先例（`121-catalog-tags-loading.json`）记 minor、`default_for_existing: advisory`。
- **7.0.0 删除**：41 个文件；`test_catalog_bilingual.py` 的 1.0.0 白名单；约 11 个测试文件中引用公开 catalog `@1.0.0` 的用例改到 1.1.0（测试自建的 `fixture/*@1.0.0` 不受影响，需逐个区分）。若维护者更看重「已发布版本永不删除」的承诺，可改为冻结保留（D-6）。

### 3.5 迁移声明草稿

7.0.0 各插件的变更片段草稿（字段按 `release/VERSIONING.md:9-29`；`summary` 省略；文件名待实现 PR 决定）：

```json
{"scope": "agent-pack", "level": "major",
 "actions": ["删除 agenthelm doctor 子命令，检查已在 agenthelm check 的 diagnostics 键里",
             "删除 check 的 opinion_migrate 建议（opinion-manager 已删除 migrate）"],
 "user_action_required": [{"what": "脚本里调用 agenthelm doctor 的，改为 agenthelm check --output json 并读取 diagnostics；退出码改看 diagnostics.ok", "session": "current"}],
 "touches": [], "default_for_existing": "on", "template_changes": [],
 "contracts": ["agenthelm doctor"]}
```

```json
{"scope": "opinion-manager", "level": "major",
 "actions": ["删除不带 --profile 的 compose 旧格式（--template / --rule / --custom-file）",
             "删除 migrate 子命令", "删除公开 catalog 的 1.0.0 模板与规则"],
 "user_action_required": [
   {"what": "仍用旧格式 compose 的：改用 profile 预览后 compose --profile", "session": "current"},
   {"what": "Profile 仍是 2.0 / 2.1 且想用标签加载的：升级前在 6.19.0 运行 migrate，或之后用 profile --from-profile 手工派生；不迁移也能继续使用", "session": "current"},
   {"what": "脚本里显式选择 @1.0.0 的：改为 @1.1.0；已有锁与 OPINION.md 不受影响", "session": "current"}],
 "touches": ["opinion.lock.json", ".opinion/profiles"], "default_for_existing": "on", "template_changes": [],
 "contracts": ["opinion_manager.py compose (legacy)", "opinion_manager.py migrate", "catalog 1.0.0"]}
```

```json
{"scope": "project-orchestrator", "level": "major",
 "actions": ["删除 runtime/wf.py", "fix 的显式 update-content 改为指向 agenthelm update --only content 的报错"],
 "user_action_required": [{"what": "用 wf 查文件的：改用 agenthelm project find（人用）或 runtime/assets.py find（Agent）；内容刷新用 agenthelm update --only content", "session": "current"}],
 "touches": [], "default_for_existing": "on", "template_changes": [],
 "contracts": ["runtime/wf.py", "fix update-content"]}
```

```json
{"scope": "agents-init", "level": "major",
 "actions": ["删除 init_project.py --mode migrate 的 --replace（6.18.0 起的同义标志 --accept 保留）"],
 "user_action_required": [{"what": "脚本里 --mode migrate --replace <路径> 改为 --accept <路径>", "session": "current"}],
 "touches": [], "default_for_existing": "on", "template_changes": [],
 "contracts": ["init_project.py --mode migrate --replace"]}
```

`touches` 只列用户项目里的路径或 Profile 字段（`VERSIONING.md:29`）；删除命令本身不触碰项目文件的条目留空。`agenthelm migrate` 是否进入 7.0.0 取决于 D-1，故不列草稿。

## 4. R2-3 legacy 工作模式

### 4.1 复核

- **已有信号**：Profile 缺少 `work.mode` 时，`check` 已报发现 `profile:work.mode`（`skeleton.json:43` 声明为 `manual` 字段，`scaffold.py:964-973` 生成「Profile 缺少：work.mode，需要你自己填写」）。审计 A12 说的「先为 `check` 增加提示」对这一半已经存在。
- **`legacy` 的两种含义**：`project_real.py:194-197` 把 `legacy` 解释为「事项由项目自己的方式管理」，并提示可在 `entry.items` 声明事项工具；这是合法的长期模式。另一种是 v5 时代的 Task 模式（`work.task` 非空），迁移出口是 `init_project.py --mode migrate --work-mode case-workspace`（`configure_work_mode` 把 `task` 移到 `legacy_task` 并标 `migrate-only`，`init_project.py:412-425`）加 `case_workspace.py migrate`。
- **新增事实**：`init_project.py --mode migrate` 不带 `--work-mode` 时缺省写 `legacy`（`:1915`），所以 v5 项目经官方迁移后仍是 `legacy`。

### 4.2 信号设计

- **位置**：agents-init 的 `scaffold` 报告新增一个 `info` 级发现 `work-mode:legacy`（复用发现的指纹与 `fix --skip` 决定机制，不新增忽略开关）；`check` 的 JSON 追加键 `work_mode`：`{"declared": "case-workspace"|"legacy"|null, "effective": ..., "task": bool, "items_adapter": bool}`，不进 `summary`。
- **何时提示**：`effective == "legacy"` 且没有 `entry.items`，并且满足其一：`work.task` 非空；或 `work.mode` 显式为 `legacy` 而项目根存在 `cases/` 目录。其余组合（显式 `legacy` 加 `entry.items`、缺少 `work.mode`）不新增提示，后者由已有的 `profile:work.mode` 发现负责，避免重复。
- **文案草稿**：zh「项目仍使用 Task 模式（work.mode 为 legacy）。改用 Case 工作目录：先预览 `init_project.py --mode migrate --work-mode case-workspace`，再按 case-workspaces.md「迁移工具」迁移历史 Task；项目自己管理事项时在 Profile 声明 `entry.items` 即可消除本提示。」
- **收敛条件**（没有遥测，只能用可公开的条件）：两个 minor 版本带提示；`case_workspace.py migrate` 有覆盖 Task 模式的代表性夹具；议题区在 7.0.0 发布说明草稿公开后一个发布周期内没有反对。满足后可讨论的收敛**只限于**把 `--mode migrate` 的缺省 `--work-mode` 改为 `case-workspace`（major）；`legacy` 模式本身不删除（D-7）。

## 5. R2-4 `update --only content` 覆盖无锁项目与语言漂移

### 5.1 复核：三个入口的实际关系

- **同一个引擎**：`update --only content` 的内容步骤（`content_step`，`agenthelm.py:2710-2745`）与 `fix update-content` 的直通分支（`_run_refresh`，`project_maintain.py:370-392`）都运行 `init_project.py --mode refresh --output json`。
- **差异 1：何时生成步骤。** `update_steps`（`agenthelm.py:2631-2638`）只遍历内容锁里的包，状态为 `update-available` / `conflict`，或用户点名文件且包为 `current` / `unknown`；无锁时 `report["content"]` 为空（`content_findings` 在锁文件不存在时返回 `[]`，`:1093-1096`），所以不生成任何步骤。`fix update-content` 先问同一个 `update_steps`，得不到步骤时走直通分支（`project_maintain.py:403-425`）。
- **差异 2：语言漂移。** `config project-language` 只改 Profile；内容锁的版本没有变化，`update_steps` 不生成步骤，`update` 只在消息里追加 `drift_hint`（`agenthelm.py:3755-3757`）；直通分支的 refresh 会按 Profile 的新语言重新渲染，预览为整份替换。
- **差异 3（#234 未列）：改过的文件默认怎么处理。** `fix update-content` 把被阻止的文件默认按「保留」处理并继续（`project_maintain.py:445-460`，`MIGRATION.md:136`：退出码 0）；`update --only content` 只传用户点名的 `--keep`，有一个改过的文件就整体阻塞（`init_project.py --mode refresh` 退出码 1，`MIGRATION.md:137`）。

### 5.2 设计：把直通分支移进 `update_steps`

- **触发**：仅当 `only == "content"`（用户显式 `--only content`）且解析到项目时，`update_steps` 在「锁里没有产生内容步骤」之后判断三种情况，命中任一就追加一个直通刷新步骤：项目没有可用内容锁（`has_content_lock` 为假，`agenthelm.py:1459-1464`）且项目已初始化（Profile 存在）；`language_drift` 非空；`baseline_less_differences` 非空。
- **不触发**：不带 `--only` 的 `update`。理由：`update --apply` 常被脚本整体运行，无锁项目在今天的 `update --apply` 下不会被改写，默认改成改写属于对更多人的行为变化；6.18.0 只在消息里追加一句「运行 `update --only content` 预览」。是否在 7.0.0 把它并入默认 `update` 交回维护者（D-5）。
- **步骤形态**：沿用 `Step("content", ...)` 与 `content_step` 的 `run` 实现（把 `item` 设为可选）；JSON 的步骤记录追加 `route: "direct"` 与 `reason: "no-lock" | "language-drift" | "baseline-less"`（只追加）。
- **改过的文件**：沿用 `update` 今天的语义（阻塞，逐文件 `--keep/--accept/--append/--merge`），不引入 `fix` 的「默认保留」。理由：`update` 是可脚本化的命令，静默保留会让模板变化在无人察觉时丢失；菜单仍可以在人用界面里把每个改过的文件默认选成「保留」，它向引擎传的是显式 `--keep`（D-5 一并决定）。
- **`fix update-content` 的收敛**：6.18.0 起它先调用新的 `update_steps(..., "content")`；直通分支 `_run_refresh` 只作为「宿主 agent-pack 版本过旧、没有直通路由」时的回退保留到 7.0.0（跨插件偏差，§1.3），探测方式为步骤记录里有没有 `route` 字段。

### 5.3 预览、确认、备份与回退

- **预览**：默认只预览，输出与 `fix update-content` 预览相同的文件计划（每个文件的 `state`、`action`、`lines_lost`），加一行原因：无锁时「项目没有内容锁：写入后会按当前模板建立内容锁」；语言漂移时「项目文件语言从 {旧} 改为 {新}：未改动的模板文件将整份替换」。
- **确认**：`--apply`。语言漂移的整份替换不额外加确认标志，理由是用户已经用 `config project-language ... --apply` 表态过一次，且改过的文件默认阻塞、未改动的文件先备份（D-5 可改为要求 `--confirm-language <语言>`）。
- **备份**：沿用 `recovery_dir_for(env, "content")`，即 `~/.agent-pack/recovery/<时间>-agenthelm-content/`；预览里给出备份目录（`agenthelm.py:2748-2751` 已有 `backup.planned`）。
- **回退**：从备份目录按清单复制回原位；无锁项目写入后新建的内容锁需要一并删除。refresh 的备份清单是否记录「新建」的文件（含内容锁）本文未核实（§9）；若未记录，实现 PR 需先补上，否则回退会留下新锁。

### 5.4 弃用另外两个对外名字

- **`fix update-content`**（`agenthelm fix update-content` 与 `agenthelm project fix update-content`）：6.18.0 起，命令行显式给出 `update-content` 时 stderr 一行提示「`fix update-content` 已弃用，将在 7.0.0 移除；改用 `agenthelm update --only content`」；菜单与不带 id 的 `fix` 内部处理内容发现时不提示。7.0.0：显式 id 报错并指向新命令（退出码 2）；发现的 id `update-content`（`check` JSON 的 `fix` 字段、`project health` 的 `action: "fix:update-content"`）是数据契约，**不改名**。
- **`init_project.py --mode refresh`**：它是两个插件调用的内部接口（`agenthelm.py:2727-2728`、`project_maintain.py:376`），版本偏差下旧调用方仍会调用它。建议：从用户文档撤下（`MIGRATION.md:137,146`、agents-init `SKILL.md:104`），`--mode` 帮助文字改写为「内部接口；对用户请用 agenthelm update --only content」，**不输出运行时弃用提示、7.0.0 也不删除**。这与「弃用另外两个入口」的方向在 `--mode refresh` 上有出入，列为 D-4。
- **运行时提示改指新命令**：`agenthelm.py:1846`（`check` 的 `content` 发现给出的命令）、`:3743-3744`、`:3762-3764`（无锁提示）、`user_settings.py:93-95`（语言漂移提示）、`scaffold.py:573,586`（渲染输入漂移的「运行 --mode refresh」）；`scaffold.py` 由 agents-init 单独运行时不一定有 `agenthelm` 命令，文案写「`agenthelm update --only content`（或 agents-init 的 `--mode refresh`）」只在独立运行的输出里出现。

### 5.5 测试矩阵

维度：项目状态 × 触发 × 命令 × 界面语言（zh、en 各一遍，英文输出不含中文）。预期：

- **有锁、包有新版本**：`update --only content` 预览与 `--apply` 行为不变（与 6.17.0 用 `compare_runs.py` 对照）；`update` 不带 `--only` 不变。
- **有锁、无基线差异**：`update --only content` 生成 `route: direct`、`reason: baseline-less` 的步骤；不点名文件时这些文件阻塞，`--keep <文件>` 后可 `--apply`。
- **无锁、已初始化**：`update --only content` 预览列出文件计划且零写入；`--apply` 后建立内容锁、未改动的文件已替换、改过的文件按选择处理；备份目录存在且可复制回原状；再次运行为「没有需要更新的内容」。
- **无锁、未初始化（没有 Profile）**：不生成步骤，消息指向 `agents-init` 初始化，退出码与 6.17.0 相同。
- **语言漂移**：zh 项目切到 en 后，`update --only content` 预览为整份替换；改过的文件阻塞；`--apply` 后锁的 `render_inputs.language` 为 `en`，`check` 不再报漂移。
- **锁损坏**：不走直通（避免在不可读的锁上重建），沿用 `content_findings` 的 `error` 状态。
- **`update`（不带 `--only`）在无锁与漂移场景**：不生成直通步骤，消息含「运行 update --only content」，退出码不变。
- **`fix update-content`**：预览与 `--apply` 结果与 6.18.0 的 `update --only content` 在同一项目上产生相同的文件计划（改过的文件除外：`fix` 默认保留）；命令行显式 id 时 stderr 有弃用提示、菜单路径没有；宿主为旧 agent-pack（步骤无 `route`）时回退到直通分支。
- **hook**：`check --hook` 输出不变。
- **跨插件偏差**：新 agent-pack 配 6.17.0 的 agents-init（`--mode refresh` 无变化，应可用）；新 project-orchestrator 配 6.17.0 的 agent-pack（走回退）。

### 5.6 Skill 文档与模板里的说法（不增加体积）

- **agents-init `SKILL.md`**（16,118 字节，本仓库没有对它的体积断言，但审计 C10 的方向是不增加）：
  - `:56` 把「`agenthelm fix update-content` 预览（直接运行 `agenthelm fix` 会按 `check` 的差异列出同样的项）」（114 字节）改为「`agenthelm update --only content` 预览」（40 字节）；
  - `:104` 把「内容刷新（`--mode refresh`）」（34 字节）改为「内容刷新（`update --only content`）」（41 字节）；
  - 合计减少 67 字节。
- **opinion-manager `SKILL.md`**：见 §3.2（`:54` 腾出 142 字节）与 §3.4（`:16` 字节不变）。
- **project-orchestrator `SKILL.md`**：没有 `update-content` 或 `--mode refresh` 字样（`git grep` 确认），无需改。
- **模板**：`AGENT.template.md:329` 的「由 `update-content --append AGENTS.md` 补入」位于模板区块之外的说明段，改为 `update --only content --append AGENTS.md`；它是否随项目渲染需实现时确认（§9）；`launcher.sh` 不涉及。
- **文档**：`MIGRATION.md:86,88,109,112,136-139,146`、`INSTALL.md` §4 统一为 `update --only content`；MIGRATION 里的历史版本说明保留原命令，并在段首注明「6.18.0 起改用 …」，避免改写历史记录。

## 6. R2-5 `wf.py` 下线与词汇统一

### 6.1 `wf.py`

- **复核**：443 行；测试 `test_wf.py` 6 个、111 行、5,275 字节；`locale/en.json` 里只被 `wf.py` 使用的键 41 个、约 5,010 字节（脚本比对 `ast` 字符串常量，不入库）；其余引用：`tests/test_i18n.py:295`、`tests/test_i18n_commands.py:46`、`tests/test_i18n_lint.py:53-54`、`references/case-workspaces.md:87`、project-orchestrator `SKILL.md:90`（「（人用入口 `runtime/wf.py`）」35 字节）。
- **功能对照**：`wf <词>`、`refs`、`o/v/r <序号>` 对应 `agenthelm project find`、`refs`、`open`（`project_cli.py:724-728`）与菜单第 1 项；`recent`、`cases`、`check`、`rebuild` 对应 `runtime/assets.py` 的同名命令（`assets.py:1191-1256`）。`-o` 直接打开最新一个与 `f/c/p` 序号动作没有逐一对应，实现 PR 需列出差距（§9）。
- **6.18.0**：`wf.py` 的 `main` 在人用路径输出弃用提示（文案：「`wf.py` 已弃用，将在 7.0.0 移除；查找用 `agenthelm project find`，台账命令用 `runtime/assets.py`」）；`SKILL.md:90` 删去该括注（减少 35 字节）；`case-workspaces.md:87` 的示例改为 `agenthelm project find 笔记 9月1号`。
- **7.0.0**：删除 `wf.py`、`test_wf.py`、41 个翻译键与三个根目录测试里的条目。

### 6.2 `--replace` 与 `--accept`（审计 C4）

- **复核**：`--mode migrate` 的 `--replace <路径>`（`init_project.py:1795`）是「用模板覆盖已存在的碰撞文件，先备份」；refresh 的 `--accept <路径>`（`:1781`）是「用新模板替换本地改过的文件」，另需 `--confirm-discard`。两者都是「以模板为准覆盖本地文件」，差别在 refresh 会计算丢失行数并要求二次确认。`--skip`（`:1796`）是「这个骨架路径项目不要」，对不存在的路径意味着「不新建」，与 refresh 的 `--keep`（保留本地内容）语义不同，**不合并**。
- **新增事实**：`--replace` 与 `--skip` 的帮助文字是未包 `_()` 的英文字面量（`:1795-1796`），中文界面下也显示英文，实现时顺带修正。
- **6.18.0**：`--mode migrate` 接受 `--accept` 作为 `--replace` 的同义标志（两者写进同一个集合）；帮助文字只列 `--accept`，`--replace` 改为 `argparse.SUPPRESS` 并在使用时 stderr 提示；`SKILL.md:157` 的「每个 `--replace` 路径」改为「每个 `--accept` 路径」（减少 1 字节）。代码路径上 migrate 不读取 `args.accept`（只有 `refresh_project`、`add_entry` 与 region 模式读取，`init_project.py:1248,1628,1842`），也没有拒绝它的校验，赋予它含义属于 minor（未实跑确认，§9）。
- **是否让 migrate 的 `--accept` 也要求 `--confirm-discard`**：不要求。migrate 的碰撞文件没有内容锁基线，`lines_lost` 无从计算；保持今天 `--replace` 的「先备份」语义。

## 7. 版本规划

```mermaid
flowchart LR
  subgraph v618["6.18.0 minor"]
    P1["P1 check: diagnostics / capability_doctor<br/>doctor 别名"]
    P2["P2 update --only content 直通<br/>fix update-content 提示"]
    P3["P3 opinion: 旧 compose / migrate 提示<br/>新项目默认 1.1.0"]
    P4["P4 work_mode 信号"]
    P5["P5 wf.py 提示<br/>--accept 别名"]
  end
  subgraph v619["6.19.0 minor"]
    P6["P6 AGENTHELM_DEPRECATIONS=error"]
    P7["P7 接口版本登记与依赖范围校验"]
  end
  subgraph v700["7.0.0 major"]
    P8["P8 agent-pack 删除"]
    P9["P9 opinion-manager 删除"]
    P10["P10 project-orchestrator 删除"]
    P11["P11 agents-init 删除"]
  end
  P1 --> P2
  P1 --> P6
  P3 --> P6
  P5 --> P6
  P2 --> P10
  P6 --> P8
  P7 --> P8
  P7 --> P9
  P7 --> P10
  P7 --> P11
  P3 --> P9
```

**6.18.0（套件 minor）**：五个 PR，等级与 `default_for_existing` 如下。

- **P1** R2-1：agent-pack `minor`（新的 `check` 键与弃用提示）、project-orchestrator `patch`（提示文字）；`default_for_existing: on`（只读信息，不改任何文件）。
- **P2** R2-4：agent-pack `minor`（`update --only content` 行为增补）、project-orchestrator `minor`（`fix update-content` 改走新路由并提示）、agents-init `patch`（`scaffold.py` 提示与 `SKILL.md`）；`default_for_existing: advisory`，`user_action_required` 草稿：「可选：无内容锁或切换过项目语言的项目，运行 `agenthelm update --only content` 预览，确认后 `--apply`；改过的文件逐个选择，写入前备份」。
- **P3** R2-2 的 A6、A7、A8 前半：opinion-manager `minor`（新项目默认 1.1.0 是可见变化，加两处弃用提示）、agent-pack `patch`（`opinion_migrate` 建议文字）；`default_for_existing: advisory`（只影响新建 Profile）。
- **P4** R2-3：agents-init `minor`（新发现）、agent-pack `patch`（`work_mode` 键透传）；`default_for_existing: on`（`info` 级，不改退出码）。
- **P5** R2-5：project-orchestrator `minor`（`wf.py` 提示、`SKILL.md` 括注）、agents-init `minor`（`--accept` 同义）；`default_for_existing: on`。
- **并行与依赖**：P1 与 P2 都改 `agenthelm.py` 与 agent-pack 的 `locale/en.json`，**串行**（P1 先合）；P3、P4、P5 落在不同插件，可与 P1 并行。弃用提示的形态由 §1.2 固定，各 PR 不必互等。

**6.19.0（套件 minor）**

- **P6**：各插件的弃用入口读 `AGENTHELM_DEPRECATIONS=error`，按 7.0.0 行为失败；四个插件各 `patch`（默认行为不变）；`default_for_existing: off`。依赖 P1、P3、P5 的提示点。
- **P7**：`release/VERSIONING.md:29` 要求的接口版本登记与依赖范围校验（`suite` 范围，发布工具与 `check-release` 门禁）；需要单独设计稿，本文只给出它是 7.0.0 的阻塞项。
- 发布说明里公开 7.0.0 的删除清单与迁移声明草稿（§3.5），作为「公开通告」的那一步。

**7.0.0（套件 major）**：每个插件一个删除 PR，彼此只在 `CHANGELOG` 与 `release/changes` 上相邻，可并行；全部依赖 P7。

- **P8** agent-pack：删 `doctor` 子命令（函数保留）、`opinion_migrate` 建议；若 D-1 选择删除，再删 `migrate` 与 legacy 段。
- **P9** opinion-manager：删旧 `compose`、`migrate`、catalog 1.0.0（D-6）。
- **P10** project-orchestrator：删 `wf.py`；`fix update-content` 显式 id 改为指向新命令的报错；`_run_refresh` 回退在确认最低 agent-pack 版本后删除（依赖 P7 的依赖范围）。
- **P11** agents-init：删 `--replace`。
- **删除量合计**（实测部分）：`migrate.py` 582 行、`wf.py` 443 行、相关测试 `test_migrate.py` 37,549 字节、`test_agenthelm_check_opinion_migrate.py` 15,908 字节、`test_wf.py` 5,275 字节、夹具 309,598 字节、catalog 1.0.0 27,155 字节、`wf.py` 翻译键约 5,010 字节；估算部分：旧 `compose` 约 250 行、`doctor` 命令与 `opinion_migrate` 约 60 行、`agenthelm migrate`（若删）约 170 行。

## 8. 决策项

区分：读代码、统计、结构化比较是本文擅长的；产品取向、对仓库外用户的风险偏好、承诺口径交回维护者。

- **D-1 `agenthelm migrate`（A5）是否进入 7.0.0 删除。**
  - 倾向：**不进入**，先在 6.18.0 区分「离线 bootstrap 安装」与「早期复制加软链安装」，只对后者提示；离线路径去留另立议题。理由：`scripts/bootstrap_and_init.py` 与 `bootstrap --client codex|claude` 今天仍写入 `_legacy_roots`，`INSTALL.md:139` 把 `migrate` 写成它的后续步骤。
  - 替代：同时下线离线 bootstrap 路径（改为离线 tar 包加 `install --source`），然后 `migrate` 按窗口删除。代价：`INSTALL.md` 的离线安装章节与 `tests/test_bootstrap_and_init.py` 重写。
  - 排除：按原方向直接删除。理由：会让仍受支持的安装方式失去出口。
- **D-2 `doctor` 别名的保留期。** 倾向：6.18.0 与 6.19.0 两个提示版本，7.0.0 删除（与总窗口一致）；替代：只保留 6.18.0，6.19.0 改为报错（仍保留命令名）；排除：6.19.0 删除命令（minor 里删除命令违反 `VERSIONING.md:27`）。
- **D-3 `agent_pack_config.py doctor` 与 MCP `agent_pack_doctor`。** 倾向：R2 不动名字，只把项目级结果并进 `check`；替代：在 R3-1 统一改名（例如 `capabilities check`），MCP 工具名同时加别名；排除：R2 内改名（MCP 工具名是客户端侧的契约，且 `llms.txt:20` 把 `doctor.ok=true` 写成成功判据）。
- **D-4 `init_project.py --mode refresh` 的处置。** 倾向：只从对外文档撤下，帮助文字标「内部接口」，不提示、不删除。理由：两个插件以子进程调用它，跨插件版本偏差下删除会让旧调用方失效；对它加 stderr 提示会被调用方当成错误摘要（`agenthelm.py:2743`）。替代：按方向加弃用提示，同时给内部调用方加一个不触发提示的参数（例如 `--internal`），7.0.0 再删人用名字；代价是多一个专为内部存在的参数。排除：7.0.0 删除 `refresh` 模式本身。
- **D-5 内容刷新的三处取舍。** (a) 不带 `--only` 的 `update` 是否也走直通：倾向 6.x 不走、7.0.0 再议；替代：6.18.0 就走（更彻底，但改变 `update --apply` 脚本的结果）。(b) 改过的文件默认处理：倾向沿用 `update` 的「阻塞并逐个选择」；替代：采用 `fix` 的「默认保留」（更顺滑，但模板变化可能被静默丢下）。(c) 语言漂移整份替换是否要求 `--confirm-language`：倾向不要求；替代：要求（多一次表态，防误切换）。
- **D-6 catalog 1.0.0。** 倾向：6.18.0 把新项目默认改到 1.1.0 并加「删除安全」测试，7.0.0 删除；替代：冻结保留（成本 27,155 字节与白名单维护，换来「已发布版本永不删除」的承诺）；排除：6.18.0 前删除（`SKILL.md` 仍推荐它）。
- **D-7 legacy 工作模式的终点。** 倾向：`legacy` 作为「项目自己管理事项」长期保留，只收敛 v5 Task 模式的提示；7.0.0 可选择把 `--mode migrate` 的缺省 `--work-mode` 改为 `case-workspace`。替代：7.0.0 删除 `legacy` 取值。排除：没有收敛信号前改变缺省。交回：是否改缺省。
- **D-8 `fix update-content` 在 7.0.0 的形态。** 倾向：显式 id 报错并指路，发现 id 与菜单动作保留；替代：永久保留为隐藏别名（成本约 3 行）；排除：改发现 id（`check` JSON 契约）。
- **D-9 `AGENTHELM_DEPRECATIONS=error` 演练开关。** 倾向：6.19.0 加入；替代：不加，只靠警告；理由：没有遥测时，让用户自己在升级前跑一遍是唯一能提前暴露脚本依赖的手段。

## 9. 未确认清单

1. 仓库外脚本是否调用 `agenthelm doctor --output json`、`wf.py`、`--replace`、旧格式 `compose`（无遥测，仓库内无法确认）。
2. `diagnostics` 的 `duplicate`、`incomplete` 与 `install_state` 的 `mixed`、「缺少可补装」是否逐项重复（审计 A1 起一直未逐项比对）。
3. `agent_pack_config.py bootstrap` 是否在 `package_dir` 下留有可与「早期复制加软链安装」区分的落盘清单（D-1 的 6.18.0 前置）。
4. `init_project.py --mode refresh --apply` 在无锁项目上新建内容锁时，备份清单是否记录「新建」的文件（§5.3 回退）。
5. `wf.py` 的 `-o`（直接打开最新一个）与 `f/c/p` 序号动作在 `agenthelm project` 与菜单里的对应程度。
6. 6.18.0 把新项目默认改到 catalog 1.1.0 后，`test_onboarding.py` 之外还有哪些用例隐含依赖 1.0.0 的规则数（`onboarding.md:13` 写「各包含 27 条规则」，1.1.0 的条数未在本文复核）。
7. 跨插件版本偏差的实际组合（用户机器上同时存在哪些版本）无法统计；§5.5 只覆盖「新配 6.17.0」的两种。
8. Kubernetes 弃用策略的原文本次未能读取（原始文件路径返回 404），§10 中相关表述为**未确认**。
9. `legacy` 一词在运行时的其余命中（审计 D3 的 164 处）本文只处理了 A5、A12 涉及的部分。
10. `init_project.py --mode migrate --accept <路径>` 在 6.17.0 上是否确实被静默接受（只读了代码，未实跑）。
11. `AGENT.template.md:329` 所在的说明段是否会被渲染进用户项目（决定它算模板变化还是仓库文档变化）。

## 10. 这个领域的标准流程与评判标准

公开接口的弃用通常走「公告 → 带警告的过渡期 → 在大版本里移除 → 发布迁移说明」四步，关键环节是警告必须出现在用户实际运行的地方、移除只发生在不兼容版本里、每个移除都有最小迁移路径。语义化版本 2.0.0 规范第 7 条要求把公共 API 标记为弃用时递增 minor，其 FAQ「How should I handle deprecating functionality?」要求在大版本移除前至少有一个包含弃用的 minor 发布（来源：semver/semver 仓库 `semver.md`，本次读取原文）。Python 的 PEP 387「Backwards Compatibility Policy」要求警告至少出现在同一大版本的两个 minor 版本里（或旧大版本的一个 minor），并建议警告文字写明预计移除的版本与反馈渠道（来源：python/peps 仓库 `peps/pep-0387.rst` 第 3 步，本次读取原文）；本仓库「两个 minor 提示加一个 major 删除」的方向与它一致。Kubernetes 的弃用策略对命令行元素要求使用时输出警告（**未确认**，本次未能读取原文，仅凭训练数据记忆）。评判一份弃用计划好坏的通行标准是：调用证据是否可复核、警告是否到达真实调用方且不污染机器可读输出、迁移路径是否在移除前已经可用、是否给了用户在升级前自测的手段；本仓库自己的约束来自 `release/VERSIONING.md`（major 需 `actions` 与 `user_action_required`，首次插件 major 前须实施接口版本登记）。

## 11. 术语对照表

- **弃用（deprecation）**：宣布某用法将被移除并输出警告，期间仍可用。
- **支持窗口（support window）**：从首次弃用提示到移除之间的版本范围；本文为两个 minor 加一个 major。
- **别名（alias）**：旧名字在过渡期内调用新实现。
- **演练开关（rehearsal switch）**：`AGENTHELM_DEPRECATIONS=error`，让弃用用法按移除后的行为失败。
- **迁移声明（migration declaration）**：变更片段里的 `actions`、`user_action_required`、`default_for_existing` 等字段，见 `release/VERSIONING.md`。
- **变更片段（change fragment）**：`release/changes/*.json`。
- **内容锁（content lock）**：项目里记录模板包版本与文件基线的 `content.lock.json`。
- **语言漂移（language drift）**：Profile 的 `language` 与内容锁记录的上次渲染语言不一致。
- **直通刷新（direct refresh）**：没有内容锁步骤时直接运行 `init_project.py --mode refresh` 的路径。
- **无基线差异（baseline-less difference）**：文件与模板不同、但内容锁里没有该文件基线。
- **离线 bootstrap 安装（offline bootstrap install）**：`scripts/bootstrap_and_init.py` 经 `agent_pack_config.py bootstrap` 的安装方式。
- **旧方式安装（legacy install）**：`check` 在 `_legacy_roots` 下发现的插件副本与软链。
- **legacy 工作模式（legacy work mode）**：Profile `work.mode` 为 `legacy` 或缺省，事项不由 Case 工作目录管理。
- **Case 工作目录模式（case-workspace mode）**：事项以 `cases/` 下的 Case 管理。
- **Profile（项目档案）**：项目的 `project.json` 声明；opinion 侧另有个人 Profile（`.opinion/profiles`）。
- **catalog（公开目录）**：opinion-manager 随包的版本化规则与模板。
- **跨插件版本偏差（cross-plugin version skew）**：独立分发的插件在同一机器上处于不同版本。
- **MCP（Model Context Protocol，模型上下文协议）**：客户端连接外部工具的协议。
- **hook（钩子）**：客户端在会话事件上调用的命令。
- **major / minor / patch**：按 `release/VERSIONING.md` 的不兼容、新能力、兼容修复三级。
