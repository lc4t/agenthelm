# 产品收敛审计：冗余、残留与不应存在的路径（整体优化前置）

状态：审计稿，待维护者逐项决定「删除 / 合并 / 简化 / 保留」。基线 `dev` 头提交 `3faed7e`（6.16.0 已发布，含其后合并的 #200 至 #210、#212）。读取日期 2026-12-02。本文只列证据、使用线索与代价，不改任何运行时代码、测试、模板、`SKILL.md` 或发布载体。
附录：[`product-simplification-audit-appendix.md`](./product-simplification-audit-appendix.md)（A 维度入口清单、B 维度静态扫描明细、未使用的翻译键）。
读者：仓库维护者。术语首次出现标注中英对照，文末有术语对照表。

## 0. 结论摘要

**总体判断：产品面比代码面更需要收敛。** 死代码很少（10 个函数合计 34 行，加 10 个常量），真正的冗余来自三类：同一件事有多个入口与多套提示；只为迁移存在的路径仍随每个版本分发并占用测试时间；公开文档与 `SKILL.md` 里残留本仓库不存在的路径。

**各维度一句话结论**

- **A 功能面**：15 个顶层子命令（`nudge` 另有隐藏入口）、`check` 约 17 个标志、`update` 11 个标志、opinion-manager 的 11 个子命令与 13 个 `inbox` 动作；重叠集中在「更新项目内容」（三个前门）、「Case 的读与写」（五个视图、三个写入口）与「`doctor` 与 `check`」；迁移专用路径共 6 条（A5 至 A8、A11、A12）。
- **B 架构与代码**：死代码接近零；真正的重复是 4 份逐字节相同的 i18n 运行时与 4 份相同的测试环境夹具（独立分发的代价，缺一致性测试）；`agenthelm.py` 3809 行含 10 个职责段；测试 41,348 行对生产 40,245 行，耗时集中在 i18n 与迁移演练（根目录套件的两个 i18n 模块占 58%，agents-init 的迁移演练占 44%）；`docs/design/` 有 3 篇状态头已落后于代码。
- **C 使用流程**：README 与 INSTALL 合计给出 7 条安装路径；同一更新动作在 README、INSTALL、运行时提示里给出不同命令；固定 tag 的升级需要手工改 `settings.json` 并重启；会话开始注入的 opinion 协议英文版实测 3063 字节，超过测试只对中文版断言的 3000 字节预算。
- **D 残留**：`SKILL.md` 里 4 处指向本仓库不存在的 `tools/agent-*` 目录；`archive/` 只剩一份规则说明；`docs/checks.md` 被 3 处引用但不存在；`TODO` 的 20 处命中全是模板占位符，不是残留。

**最重要的 10 条发现**

1. **D1** 两个 `SKILL.md` 共 4 行引用本仓库不存在的 `tools/agent-bootstrap`、`tools/agent-pack/`（`plugins/agent-pack/skills/agent-pack/SKILL.md:13`，`plugins/project-orchestrator/skills/project-orchestrator/SKILL.md:17,161,239`）。每个会话加载，且对读者没有可执行含义。
2. **A2** 项目内容刷新有三个前门：`agenthelm update --only content`、`agenthelm fix update-content`、`init_project.py --mode refresh`，运行时提示在 `agenthelm.py:3729,3746` 与 `user_settings.py:94` 之间互相指向不同入口。
3. **B1** 4 份 i18n 运行时与 4 份 `test_00_hermetic_env.py` 逐字节相同（`md5sum` 各 1 个值），没有一致性测试守护（对照 `tests/test_private_paths_sync.py` 已有这种守护）。
4. **C9** `inbox_text.protocol("en")` 实测 3063 字节，中文 2659 字节；预算测试只断言中文 `≤ 3000`（`plugins/opinion-manager/tests/test_inbox_fields.py:199`）。
5. **B10** CI 的 `unittest` 作业对 `test_upgrade_matrix` 跑两遍（目录发现一次，显式步骤一次）；`locale` 作业把 5 套测试各重复 3 次。
6. **A6/A7** opinion-manager 的旧格式 `compose --template/--rule`（`templates/` 只有 `.gitkeep`）与 `migrate`（582 行、37.5 KB 测试、520 KB 夹具）都只服务旧数据。
7. **A1** `agenthelm doctor` 不是 `check` 的子集（多出 `version-skew`、`hook-error`、`update-check-disabled` 三类问题），但非测试引用只有 4 处提示文字；是合并进 `check` 还是保留，需要维护者取舍。
8. **B11** 迁移演练 `test_rc1_to_rc2_rehearsal`（基线 `v6.11.0-rc.1`）占 agents-init 套件约 44% 的时间（62 秒 / 140 秒）。
9. **A9/A10** `wf.py`（443 行，人用查找）与 `project find`、`assets.py find` 三者共享一个引擎；Case 有 5 个读视图与 3 个写入口。
10. **B9** 3 篇设计稿状态头落后于实现：`inventory-recommendations.md`（T1、T2 已实现）、`release-hardening.md`（`promote.yml` 与迁移窗口已存在）、`progressive-loading.md`（目标 6.13.1 已过期）。

**最值得做的 3 件事**（收益与风险最划算）：D1（删除 `SKILL.md` 的失效路径，同时给 opinion-manager 之外的体积预算腾出空间）；B10（去掉重复的升级矩阵步骤，纯 CI 改动，不影响用户）；A2 的提示统一（只改文案，不改命令）。

**最危险的 3 件事**（看似冗余但删了会出事）：`locate`（`MIGRATION.md:18-22` 声明下游脚本依赖，外部调用方未知）；agent-pack 的三份 MCP 配置文件（各对应一个客户端的安装器，见 A13）；`release/history/*/plan.json`（发布门禁用它绑定源文件摘要，见 B8）。

## 1. 方法与证据来源

- **基线**：`origin/dev` 头提交 `3faed7e`（`git rev-parse origin/dev`），在路径长度超过 138 字符的独立 worktree 中读取。标签通过 `git fetch --tags origin` 同步（`v6.16.0` 已存在）。
- **并行改动**：#118（`inbox ask`、`adopt --apply --shown`）、#67（`agent_pack_config.py`、`mcp_env_launcher.py` 的 `credential_env_file`）、#64 的 I2（`memory.py`）正在进行。以下引用均基于 `3faed7e`；这些文件里尚未出现的新增内容不算冗余，`inbox.py` 中的 `shown_matches`（`inbox.py:531-538`、`:591-611`）是 #118 的前置，不在审计范围。
- **入口枚举**：`grep -n add_parser`、各 `main` 的 argparse 定义，加 `agenthelm --help` 实际输出（顶层 15 个子命令，`nudge` 不在其中，见 A14）。
- **调用方统计**：`git grep -F -- '<标志或命令>'` 分别统计测试与非测试、文档与代码的命中文件数（排除 `locale/`、`CHANGELOG.md`、`release/history`、`release/migrations.json`、`latest.json`）。
- **静态扫描**：只用标准库 `ast` 的脚本（不入库）。规则：顶层 `def`、`class`、全大写常量，若其标识符在仓库全部跟踪文本中仅出现一次，记 `NO-REF`；若仅在测试文件里出现，记 `TEST-ONLY`。字符串派发、`getattr` 因按词元匹配而不会误报。已知盲区：方法与嵌套函数未扫；「只被死函数引用」的二阶死代码未扫；同名定义互相掩盖。结果见附录 B。**提议入库**：该脚本约 60 行、无依赖，若维护者要长期守护，可放到 `scripts/` 并加测试（本 PR 不提交）。
- **翻译键**：用 `ast` 取各插件运行时目录内所有字符串常量，与该目录 `locale/en.json` 的键比对（`tests/i18n_catalog.py` 只管顺序，不管孤键）。
- **耗时**：`unittest` 逐测试计时（自写计时器，不入库），五套各跑一次，容器 CPU，四套并行，数字偏保守，只看相对占比。
- **子 agent 线索**：4 个只读子 agent 分别枚举入口与文档，结论全部由本文复核。**已纠正的线索**：「`--no-input` 无消费者」不成立（`project_cli.py:721`）；「设计稿点名的 11 个测试文件不存在」不成立（`git ls-files | grep` 显示 `test_reach.py` 等 9 个已存在于 `plugins/*/tests/`）。
- **读不到的一手来源**：本会话的网络策略拒绝了 `semver.org`、`peps.python.org`、`kubernetes.io`、`abseil.io`（HTTP 403 隧道失败），§9 的外部来源因此标「未确认」。

## 2. A 维度：功能面

处置建议取值：`删除` / `合并` / `简化` / `保留（理由）` / `无法判断（缺什么）`。「用户可见」指删除后用户是否能感知。兼容代价依据 [`release/VERSIONING.md`](../../release/VERSIONING.md)：删除或改变既有命令行为是插件 major（需 `actions` 与 `user_action_required`），提示文字与文档是 patch。改动量为估算。

### A1 `agenthelm doctor` 与 `check` 的关系

- **证据**：`agenthelm.py:3670-3681` 先 `run_check` 再 `doctor(env, report)`（`agenthelm.py:3132-3170`）。`doctor` 产出 5 类问题：`duplicate`、`version-skew`、`incomplete`、`update-check-disabled`、`hook-error`，外加 `legacy_artifacts` 清单；其中 `version-skew`、`update-check-disabled`、`hook-error` 在 `check` 的输出里没有对应项（未逐项比对 `check` 的全部输出，`duplicate`、`incomplete` 可能与「安装状态」重叠）。非测试引用：`INSTALL.md:115`、`agenthelm.py:994`、`project_maintain.py:204`、`nudge.md:38` 共 4 处，且都是提示；未单独统计 `agenthelm doctor` 的测试数（`test_doctor_mcp_command.py` 测的主要是 `agent_pack_config` 的 `doctor`）。`agent_pack_config.py:2141` 另有一个同名 `doctor`（MCP 与客户端配置体检，被 `mcp_server.py:113` 暴露），语义不同。
- **处置**：`无法判断`。缺：下游是否有脚本调用 `agenthelm doctor --output json`（仓库内无法确认）。若无，倾向 `合并`（把 3 类独有问题并入 `check` 的安装状态，`doctor` 保留一个版本的别名并打印提示）。
- **用户可见**：是（命令消失）。**兼容代价**：major（删除命令）；或 minor（保留别名加警告）。**改动量**：约 4 个文件、150 行（估算）。**依赖**：`INSTALL.md`「从任意状态升级」的状态表（`mixed` 行，`:115`）引用 `doctor`。**周期**：别名方案可在 minor 内。

### A2 项目内容刷新的三个前门与互相矛盾的提示

- **证据**：
  - `agenthelm update --only content`（`agenthelm.py:3235-3253`，含 `--accept/--keep/--append/--confirm-discard/--diff/--merge/--pick/--recovery-dir`）。
  - `agenthelm fix update-content`（`project_maintain.py:51,223,277,447`；`fix` 是 `project fix` 的字面别名，`agenthelm.py:3267,3613`）。
  - `init_project.py --mode refresh`（`init_project.py:1754-1766`；`agenthelm.py:2714` 与 `project_maintain.py:385` 都是它的调用方）。
  - 提示分歧：`agenthelm.py:3729` 与 `:3746` 在同一处报错分支里先写 `fix update-content` 再写 `update --only content`；`user_settings.py:94` 只写 `fix update-content`；`INSTALL.md` §4 只写 `update`。
- **处置**：`简化`：保留 `update --only content` 作为唯一对用户的名字，`fix update-content` 与 `--mode refresh` 作为内部实现；统一提示。
- **用户可见**：提示文字可见，命令不删则无破坏。**兼容代价**：patch（文案）；若真删 `fix update-content` 则 major。**改动量**：文案约 6 处、每处 1 至 3 行，加 `locale/en.json` 对应键。**周期**：patch。

### A3 `agenthelm fix` 是 `project fix` 的字面别名

- **证据**：`agenthelm.py:3267-3268`（`add_help=False`，帮助文字「等同 project fix」），分发 `:3613-3614`。`agenthelm.py:1833,1840` 的提示串使用 `fix add-skeleton`、`fix update-content`。README、INSTALL、MIGRATION 等文档中 `fix` 作为命令词出现 14 处。
- **处置**：`保留（理由：提示串与 README 已大量使用，且别名成本是 2 行）`。
- **用户可见**：是。无改动建议。

### A4 `locate` 与 `--include-legacy`

- **证据**：`agenthelm.py:3325-3331`。非测试调用方只有 `MIGRATION.md:18-22`（声明「下游脚本」用它定位插件根）与迁移说明 `release/migrations.json:639`；README、INSTALL、`SKILL.md`、hook、模板均不引用；测试 1 份。
- **处置**：`无法判断`。缺：下游脚本的实际存在性（仓库外）。**不要**当作冗余删除，`MIGRATION.md:19` 把它写成了契约。
- **兼容代价**：major。

### A5 agent-pack 的「旧方式安装」迁移路径

- **证据**：`agenthelm migrate`（`agenthelm.py:3255-3262`）；`agenthelm.py:2963-3185` 的「legacy migration」段（约 220 行）；`_legacy_roots`、`legacy_owner`（`:611-620`）、`legacy_artifacts`；`locate --include-legacy`；`doctor` 的 `duplicate` 问题；`INSTALL.md` 状态表的 `legacy`、`mixed` 行（`:115` 起）。`agenthelm.py` 中含 `legacy` 的行 75 个，是全仓库最多的文件。
- **使用线索**：`check` 在 `legacy`/`mixed` 状态下把用户导向 `migrate`；该路径服务从「agent-pack 复制 + 软链」安装升级的用户。支持窗口没有文档声明，仓库里找不到「何时停止支持」的约定。
- **处置**：`无法判断`。缺：旧方式安装用户的存量（无遥测）与维护者对窗口的取舍；见决策项 D-A1。
- **兼容代价**：major，且需要迁移声明与至少一个版本的警告期（最小路径：先在 `check` 输出里标注「将在 X 版本移除」，下一个 major 删除）。**改动量**：约 3 个文件、500 行加相关测试用例（测试数量未统计）。

### A6 opinion-manager 旧格式 `compose --template/--rule/--custom-file`

- **证据**：`opinion_manager.py:349-356`（参数）、`:395`（有锁即拒绝）；`TEMPLATE_ROOT = PLUGIN_ROOT / "templates"`（`opinion_manager.py:25`）而 `git ls-files plugins/opinion-manager/templates` 只有 `.gitkeep`，所以随包没有任何旧格式模板（`catalog/templates/` 的条目属新格式）；`SKILL.md:54` 声明「保持兼容」；调用方：`SKILL.md:54` 一处文字，非测试代码无调用。
- **处置**：`简化`（无随包模板的旧路径只能服务用户自备的 `templates/*.json`）。缺的信息：是否有用户自备旧模板（无法统计）；见 D-A1。
- **兼容代价**：major（删命令）；或 minor（`SKILL.md:54` 改为「已弃用」）。**改动量**：约 3 个文件、150 行，`SKILL.md:54` 一行 246 字节可腾出（opinion-manager `SKILL.md` 预算只剩 2 字节，见 C10）。

### A7 opinion-manager `migrate`

- **证据**：`migrate.py` 582 行、39,114 字节；`tests/test_migrate.py` 37,549 字节（34 个测试，11.2 秒）；夹具 `tests/fixtures/migrate-v6.13.1/` 520 KB；文档 `versioning.md:184`。功能：把 6.13.1 的 Opinion 迁到标签加载格式（schema 2.1 到 2.2）。`profile --no-tags` 与 `migrate --tags` 是兼容开关。
- **处置**：`无法判断`。缺：6.13.1 之前的用户是否都已迁移（无遥测）。属于「迁移专用」类，等同 A5 的取舍。

### A8 目录里 opinion 规则的 1.0.0 与 1.1.0 并存

- **证据**：`plugins/opinion-manager/catalog/` 有 41 对版本文件：`1.0.0.json` 合计 27,155 字节、`1.1.0.json` 合计 78,605 字节（规则与模板条目合计，`git ls-files | grep versions/1.0.0.json` 为 41）。1.1.0 约为 1.0.0 的 2.9 倍，增加了加载声明与标签。
- **处置**：`无法判断`。缺：`1.0.0` 是否被已发布的锁文件（`opinion.lock.json`）固定。若有，删除会让这些项目的核验失败（见「最危险」）。

### A9 `wf.py` 与项目查找入口

- **证据**：`wf.py` 443 行，`wf.py:361-414` 的 `recent/cases/check/rebuild/refs` 与 `assets.py` 同名命令一一对应；查找则与 `project find`（`project_cli.py:761`）、菜单第 1 项、`assets.py find` 共享 `assets.find`。非测试引用仅 `references/case-workspaces.md:87` 与 `SKILL.md:90`。
- **处置**：`合并`（保留 `project find` 与菜单；`wf.py` 是否保留取决于「命令行里不带 `agenthelm project` 前缀的短入口」是否还有用户）。缺：用户使用情况。
- **兼容代价**：major（`wf.py` 在文档里是公开路径）。**改动量**：2 至 3 个文件、500 行（含测试）。

### A10 Case 的读视图与写入口

- **证据**（`project-orchestrator`）：读视图 5 个：`case.py list/show`、`project progress/show`、`assets.py cases`、`wf cases`、`case_workspace.py inspect`；写入口 3 个：`case.py new/update`、`project record`（菜单第 6 项）、`sop.py run`（创建执行 Case）。`project_menu.py:39-41` 的 `RECORD_ACTIONS` 第 4、5 项与 `project_cli.py:808-809` 的 `record --close/--reopen` 重复。
- **处置**：`保留（理由：三个写入口服务三类用户——人用菜单、Agent 用 CLI、SOP 执行；统一写路径已由 `case.py` 承担）`。读视图中 `case_workspace.py inspect/search` 与 `assets.py find` 有重叠，见 A11。

### A11 `case_workspace.py`（Task 到 Case 的一次性迁移工具）

- **证据**：351 行；`case_workspace.py:323-329` 的 `inspect/search/migrate`；非测试引用：`references/case-workspaces.md:162-180`、`docs/write-commands.md:26`；测试 128 行。
- **处置**：`保留（理由：属一次性迁移工具，被文档声明为授权迁移历史 Task 时使用；没有迁移完成的信号可判断它何时可删）`；`search` 子命令与 `assets.py find` 重叠，可 `简化`（缺：`search` 在迁移里的实际用法）。

### A12 legacy 工作模式与 case-workspace 模式并存

- **证据**：`project_real.py:72`（`work_mode = work.get("mode") or "legacy"`）、`:192`（非 case-workspace 且无 `entry.items` 时进度不可用）、`:283`、`:596`；`project_write.py:45`；`case.py:179-180` 拒绝在 legacy 模式运行；`sop.py:1342`。`SKILL.md` 有并列两节：「Case 工作目录模式」（`:76`）与「既有 Task/Case 模式」（`:94`）。
- **使用线索**：legacy 是未声明 `work.mode` 时的缺省值，即所有 v5 与早期 v6 项目的实际状态；`agents-init --mode migrate`、`case_workspace.py` 是迁移出口。
- **处置**：`保留（理由：缺省值；没有「还有多少项目在 legacy」的信号）`；若要收敛，先要有 `check` 对 legacy 项目的提示与计数，见路线 R2-3。
- **兼容代价**：major。

### A13 agent-pack 随包的三份 MCP 配置与两份 hook 配置

- **证据**：`plugins/agent-pack/mcp.json`（`${PLUGIN_ROOT}`、带 `type` 与 `$schema`）、`.mcp.json`（`${CLAUDE_PLUGIN_ROOT}`）、`mcp_config.json`（`${PLUGIN_ROOT}`、无 `type`）；`hooks/hooks.json`（Claude，4 个注册）、`hooks.json`（`agenthelm` 键，agy，2 个注册）。`docs/design/client-protocols.md:56,73-75` 记录 agy 只安装根目录 `mcp_config.json`、不安装 `mcp.json`，三个文件互不覆盖。
- **处置**：`保留（理由：各自对应一个客户端的安装器，已由 #134 的实机核对记录；合并会让某个客户端装不上）`。

### A14 `nudge` 不在 `agenthelm --help` 中

- **证据**：`agenthelm --help` 的子命令集合是 `{check,install,update,migrate,doctor,fix,local-only,runtime,config,project,inventory,clients,relocate,dedupe,locate}`，没有 `nudge`；分发在 `agenthelm.py:3617`，解析器在 `agent_pack_nudge.py:687-706`。`hooks.json`（2 份）、`README.md:275`、`INSTALL.md:69`、`docs/write-commands.md:32` 都引用它。
- **处置**：`简化`：在 `--help` 里列出（`add_parser(..., help=)` 一行），否则新用户无法发现 `nudge install-hooks`。
- **兼容代价**：patch（文案）。**改动量**：1 文件、3 行加翻译键。

### A15 `--demo-fault`

- **证据**：`project_cli.py:749` 定义（`choices=project_demo.FAULTS`，4 个值：`index-broken`、`offline`、`runtime-old`、`conflict`），帮助仅在 `project_cli.py:45,716`；`references` 与 `SKILL.md` 无引用；测试：`test_project_cli.py`（7 处）、`tests/test_i18n.py:284,302`、`tests/test_project_launcher.py:102`。argparse 在没有 `--demo` 时也接受 `--demo-fault`；这种组合下是否被静默忽略，本审计未核实（列入 §8）。
- **处置**：`保留（理由：测试依赖，4 个故障场景是 i18n 与启动器测试的数据源）`；可 `简化` 为隐藏标志（`help=argparse.SUPPRESS`）。用户可见性：低。

### A16 `check` 的 14 个标志与 `inventory`/`clients`

- **证据**：`agenthelm.py:3207-3224`（含共用标志约 17 个）。`--fingerprint`/`--explain` 的非测试引用只有 `README.md:155`、`MIGRATION.md:97`；`--show-extras` 只出现在提示串 `agenthelm.py:1813` 与帮助中；`--hook-format` 只被 `hooks/hooks.json:9` 使用。`inventory` 与 `clients` 是互不重叠的只读列表（数据分别是 Skill 与 MCP、客户端驱动）。
- **处置**：`保留（理由：每个标志都有一处调用方或文档；`check` 的标志数多是历史累积，不是冗余）`。`check`、`doctor`、`inventory`、`clients`、`project health`、`nudge status`、`local-only check` 是 7 个只读状态命令，见 C 维度 C2 的「读哪个」问题。

### A17 Gemini 驱动占用量（只列，不建议删）

- **证据**：驱动 `drivers/gemini.json` 147 行；测试 `test_gemini_client.py` 293 行；夹具 `tests/fixtures/clients/gemini/` 11 个文件；发布片段 3 个（`release/history/6.15.0` 与 `6.16.0`）；生产代码（非测试、非 `locale`）中含 `gemini` 的行 25 处（`agy.json` 7、`gemini.json` 15、`agent_pack_clients.py` 1、`agenthelm.py` 1、`adopt.py` 1）。`deprecated_ids()`（`agent_pack_clients.py:571`）只被两份测试调用（见 B4）。

### A18 opinion-manager 只有文档引用的子命令与标志

- **证据**（非测试代码与 `SKILL.md` 零调用）：`inbox exposure`（文档 4 处）、`inbox expire`（1 处）、`context index`（文档 2 处、测试 1 处）、`lifecycle queue/status`（各 1 处，`versioning.md`）、`compare`（1 处）。`inbox routes`、`inbox revise` 有 1 个代码调用方。
- **处置**：`无法判断`。缺：它们是为 Agent 之外的人用场景设计，还是为未来 hook 预留。#118 的 L1 至 L4 正在触及 `inbox`，**本项等 #118 合并后再评估**。

## 3. B 维度：架构与代码

### B1 4 份逐字节相同的 i18n 运行时

- **证据**：`md5sum plugins/*/runtime/i18n_*.py plugins/agents-init/skills/agents-init/scripts/i18n_init.py` 四行同一个值 `48eca4a4…`，各 78 行（`normalize`、`configured_language`、`resolve_language`）。`tests/test_i18n.py:25-26` 逐插件加载，没有断言四份相同。
- **被迫复制的理由**：插件独立分发，不能互相导入（`docs/i18n-policy.md` 的前提）。
- **处置**：`保留（理由：分发约束）` 并 `简化` 守护：新增一个一致性测试（仿 `tests/test_private_paths_sync.py`），把「必须相同」变成可检验的事实。**改动量**：1 个测试文件、约 20 行；patch。

### B2 其他跨插件重复（语义是否相同已逐项看过）

- **`test_00_hermetic_env.py` × 4**：`plugins/{agent-pack,opinion-manager,project-orchestrator}/tests/` 与 `agents-init/.../scripts/` 的 md5 相同（`4f139488…`）；根目录 `tests/test_00_hermetic_env.py` 与 `tests/hermetic_env.py` 不同。理由同 B1。
- **私有目录 `.gitignore` 文本 × 2**：`init_project.PRIVATE_IGNORE` 与 `private_paths.IGNORE_TEXT` 已由 `tests/test_private_paths_sync.py` 守护。这是正确做法。
- **原子写 × 7**（`agenthelm.py:94`、`agent_pack_config.py:250`、`local_only.py:103`、`init_project.py:1575`、`opinion_manager.py:280`、`versioned.py:789`、`case.py:226`）与 **sha256 辅助 × 6**：同名异实现，权限与回读语义各不相同，不能简单合并。
- **frontmatter 解析 × 3**（`agent_pack_inventory.py:183`、`case.py:71`、`assets.py:229`）：`case.py` 的是严格子集并抛 `CaseError`，`assets.py` 的是宽松读取，`agent_pack_inventory.py` 支持块标量。语义不同，不是重复。
- **dotenv × 2**（`agent_pack_config.py:991` 只取键并校验 `0600`；`mcp_env_launcher.py:32` 取值）：#67 正在改这两个文件，**不作结论**。
- **`REGION_RE`**：只在 `regions.py:23` 定义一次，未发现重复。
- **`sys.path.insert`**：25 个文件，其中 `agenthelm.py` 13 处（延迟导入，`:512,526,548,1353,…`）。理由是运行时目录靠路径而非包导入。**处置**：`保留`；整治需先决定把运行时做成包，属于大改。

### B3 超大文件与职责混杂

- **行数排名**：`agenthelm.py` 3809、`agent_pack_config.py` 2444、`init_project.py` 2075、`sop.py` 1670、`scaffold.py` 1489、`assets.py` 1283、`agent_pack_native_package.py` 1198、`local_only.py` 1132、`agent_pack_clients.py` 1063、`agent_pack_inventory.py` 1010（`wc -l`）。生产代码合计 40,245 行，测试 41,348 行。
- **`agenthelm.py` 的 10 个职责段**（`grep -nE '^# -{10,} '`）：环境（111）、云端源（192）、已装插件（381）、安装状态（779）、项目内容（1086）、项目脚手架（1301）、报告（1452，约 630 行）、最近钩子错误（2080）、安装与更新与迁移（2169，约 800 行）、旧方式迁移（2963）。
- **`agent_pack_config.py` 有独立 CLI**（`:2302-2347`：`inventory/doctor/transfer/sync/bootstrap/reconcile`），被 `mcp_server.py` 与 `SKILL.md` 使用，命名与 `agenthelm inventory`、`agenthelm doctor` 冲突但语义不同（插件盘点 vs 客户端 Skill 与 MCP 清单）。用户需要区分 `agenthelm doctor` 与 `python3 agent_pack_config.py doctor`，`INSTALL.md:47`（初始化步骤 4）写「`agent-pack` 的 `doctor --project`」，没有说明是哪一个入口。
- **处置**：`无法判断`。拆分是大改，缺：是否愿意为拆分承担迁移风险（见决策 D-B1）。

### B4 死定义（静态扫描结果：规模很小）

- **结论**：20 个候选（10 个函数合计 34 行、10 个常量）；复核后「定义后无任何引用」16 个（8 个函数、8 个常量），「仅测试引用」4 个（2 个函数、2 个常量）。明细见附录 B。
- 例：`local_only.py:739 _same_device`、`:790 _document_digest`；`project_maintain.py:283 split_targets`；`sop_structure.py:221 is_placeholder_free`；`agent_pack_clients.py:571 deprecated_ids`（仅 2 份测试用）；`agent_pack_mcp_json.py:115 with_servers`（仅 1 份测试用）；`release/verify/_common.py:39 TOKENS`。
- **处置**：`删除`。**用户可见**：否。**兼容代价**：patch。**改动量**：约 10 个文件、约 50 行（含 2 个仅供测试的函数连带删除其测试）。

### B5 `locale/en.json` 孤键

- **证据**：脚本比对（附录 B.3）：agent-pack 970 键中 11 个、agents-init 358 键中 5 个、project-orchestrator 1807 键中 8 个在同目录源码里不是任何字符串常量；opinion-manager 0 个。经「前 14 个字符是否出现在源码」的宽松过滤，仍有 10 条（agent-pack 4、agents-init 1、project-orchestrator 5）；对其中 `快照 {0}`、`优先级未文档化`、`步骤 下至少要有一个编号步骤`、`已安装但未启用` 用 `git grep -F` 确认源码里没有该文案。其余条目源码里存在开头相同的相近文案，可能是文案改过而键没跟着改，需逐条复核。四个目录 `en.json` 合计 333 KB。
- **处置**：`删除`（先按键逐条复核；`tests/i18n_catalog.py` 已能规范化，可加「孤键」检查）。**用户可见**：否。**改动量**：4 个文件、约 30 行；patch。

### B6 随包内容与发布数据的体量

- **证据**：`release/history/` 跟踪文本 726 KB（`6.12.0` 93 KB 至 `6.14.0` 199 KB，`6.16.0` 113 KB；其中 `plan.json` 每版 98 至 125 KB）；`release/migrations.json` 134 KB（54 条）；`CHANGELOG.md` 123 KB；`latest.json` 27.6 KB（`migrations_window`，`WINDOW_VERSIONS = 2`，`release_workflow.py:242`）。`latest.json` 的增长已被窗口控制，其余随版本线性增长（约 100 至 200 KB/版）。
- **处置**：`保留（理由：`plan.json` 的 `source_files` 摘要是发布门禁绑定源文件的依据，`VERSIONING.md` 的「唯一基线与载体」一节明确）`。若要压缩，需要先设计「历史归档到 tag 而非主干」，见路线 R3-2。

### B7 `archive/`、`index.html`、站点拷贝

- **证据**：`archive/` 只有 `README.md`（规则说明，无任何归档内容）；`.github/workflows/pages.yml` 把 `archive` 拷入站点；`git grep -n 'archive/'` 非测试引用只有 `layering*.md` 中的无关词。**处置**：见 D2。

### B8 `release/verify/` 与 `release/acceptance/`

- **证据**：`release/verify/` 3 个工具加 `_common.py` 共 1260 行，`release/acceptance/` 2 个脚本共 126 行；`.gitattributes:3-4` 标 `export-ignore`；不在 CI 里运行；各有自检（`tests/test_release_verify.py` 运行 `--self-test`）；`ACCEPTANCE.md` 与 `release/verify/README.md` 引用。三个验证工具职责不同（新旧对照、逐 tag 矩阵、载荷对照），未发现重叠。
- **处置**：`保留（理由：人工发布流程依赖，且有自检）`。

### B9 过期的设计稿与文档引用

- **核对结论**（`git ls-files`、`ls`）：
  - `docs/design/inventory-recommendations.md` 状态头「设计稿，待维护者审阅」；其 §5 的 T1（`agent_pack_reach.py`、`test_reach.py`、`test_reach_plans.py`）与 T2（`agent_pack_mcp_target.py`、`test_mcp_target.py`）均已存在于 `3faed7e`。**状态头落后**。
  - `docs/design/release-hardening.md` 状态头「只设计，不实施」，基线 `v6.13.0`；`.github/workflows/promote.yml` 与 `scripts/promote_check.py` 已存在，`release_workflow.py:241-275` 已实现迁移窗口。**状态头落后**，需核对各节哪些仍未做。
  - `docs/design/progressive-loading.md`：状态头「草案」，目标周期 `6.13.1`（已过）；`opinion-progressive-loading.md` 覆盖其 `OPINION.md` 部分；`inventory-recommendations.md:510` 说 I2 与 S1-S3 仍开放；设计稿点名的 `tests/test_memory_startup_detail.py`、`tests/test_skill_size_budget.py` 不存在（未实施，不是冗余）。**状态头落后**，内容仍有效。
  - `docs/design/mcp-skill-multi-project.md:19,361`、`skills-mcp-menu.md:16` 引用 `docs/checks.md`，该文件不存在（`ls docs/checks.md`）。
  - 无状态头：`opinion-skill-import.md`、`opinion-skill-routing.md`、`release-hardening.md`。
  - `opinion-lightweight.md` 状态是「设计稿」，其 L1、L3、L2 正在实现，**不算过期**。
  - `mcp-skill-multi-project.md:591` 自述「`agent-bootstrap` 与 `machine-local` 状态不在本仓库，来源未确认」，与 D1 同源。
- **处置**：`简化`（改状态头与补「已实施至 X」的一行）。**改动量**：约 6 个文件、每个 1 至 3 行；patch，无用户可见。

### B10 测试与 CI

- **规模**：2,576 个测试方法（`grep -c 'def test'`）。五套墙钟（本会话，容器）：根目录 258 个测试、181 至 196 秒（顺序运行两次）；agents-init 333 个、140 秒；agent-pack 1217 个、251 秒；opinion-manager 346 个、143 秒；project-orchestrator 451 个、205 秒（后四套同时运行，数字偏大）。与维护者给出的「各约 2 到 5 分钟」一致。
- **耗时最长的模块**：
  - agents-init：`test_rc1_to_rc2_rehearsal` 62.0 秒（20 个测试）、`test_upgrade_matrix` 18.9 秒。
  - opinion-manager：`test_tags` 42.1 秒（30 个）、`test_template_loading` 30.3 秒（25 个）、`test_versioned` 20.3 秒。
  - project-orchestrator：`test_project_scaffold` 43.1 秒、`test_project_real` 42.0 秒。
  - agent-pack：`test_reach_plans` 28.5 秒、`test_mcp_placeholders` 20.0 秒、`test_w1b_upgrade_path` 17.8 秒。
  - 根目录：`test_i18n` 53.4 秒（23 个）、`test_i18n_commands` 52.1 秒（18 个）、`test_release_verify` 28.3 秒（18 个，含各工具自检）、`test_migration_window_matrix` 8.7 秒。
- **CI 冗余**（`.github/workflows/tests.yml`）：
  - `unittest` 作业（ubuntu 的 3.11、3.12、3.13 加 macOS 3.12，共 4 个作业）：先 `discover -s plugins/agents-init/skills/agents-init/scripts`（已包含 `test_upgrade_matrix`），第 43-47 行又单独跑一次 `test_upgrade_matrix`，每个作业多 18.9 秒（实测值）。保留的理由是第二次带 `AGENTHELM_REQUIRE_TAGS=1`（缺 tag 时失败而不是跳过）；等价做法是对整套设置该变量。
  - `locale` 作业（3 个）把同样的 5 套各跑一遍，已有注释说明目的（#24，不依赖宿主 locale）。
- **测试内重复**：`SKILL.md` 体积预算在 `test_inbox_fields.py:203` 与 `test_inbox_routes.py:377` 各断言一次（同一个数 `12554 + 400`）；`3000` 字节的协议预算在 `test_inbox_confirm_modes.py:58`、`test_inbox_fields.py:199`、`test_inbox_routes.py:380` 三处断言（输入相同）。
- **处置**：CI 重复步骤 `合并`（patch，只改 `tests.yml`）；测试内重复 `合并`（把预算常量放进一处）。迁移演练 `test_rc1_to_rc2_rehearsal`：`无法判断`（缺：它是每次发布前的演练工具，还是常规回归；基线 `v6.11.0-rc.1` 已过 5 个小版本）。**用户可见**：否。

## 4. C 维度：用户使用流程

以「用户必须做的事」计数；命令数含预览与 `--apply` 各一条；确认次数指用户必须回答的一次表态；文档数指必须读才能继续的文件。数字来自 `README.md`、`INSTALL.md`、`MIGRATION.md` 与命令输出，估算。

### C1 首次安装

- **路径数**：`README.md:20-60` 与 `INSTALL.md` 合计 7 条：`npx install`（预览与 `--apply`）、Claude Code 单命令、Codex 4 条命令、Cursor 本地安装、团队项目 settings、离线 tar 包、`scripts/bootstrap_and_init.py`。
- **最短路径**：2 条命令（`install`、`install --apply`）+ 重启客户端 + 在新会话里让 Agent 运行 `agents-init`；确认次数 2（安装、初始化）加 opinion 首次三选一（`INSTALL.md:48`），文档 0 至 3（Agent 需读 `SKILL.md`、`versioning.md` 36 KB、`onboarding.md` 6 KB）。
- **问题**：Codex 路径要用户自己依次添加 4 个插件（`README.md:32-38`），而 `npx install` 已能做；Claude Code 路径靠依赖拉取。三种分发在同一页并列，没有「默认选哪一条」的结论句（`README.md:20` 写了「推荐」，但下面紧跟 5 种）。

### C2 日常检查与更新

- **常规**：会话开始的 hook 静默检查（有更新才输出一行）；`check`（1）→ `update`（2，预览）→ `update --apply`（3）；有本地改过的模板文件时逐个 `--keep/--append/--accept`（再加 `--confirm-discard`）。
- **问题**：
  1. 7 个只读状态命令（`check`、`doctor`、`inventory`、`clients`、`project health`、`nudge status`、`local-only check`）没有「我该读哪个」的入口说明。
  2. 内容刷新三个前门，见 A2。
  3. `check` 在不同状态下给出不同下一条命令，`INSTALL.md:101-117` 的状态表是主要说明，必须读文档才能判断 `mixed`、`dev`、`market-conflict`。

### C3 新机器就绪

- `runtime install`（预览与 `--apply`，2 条）+ 客户端插件安装（C1）+ 项目 `./menu`；`INSTALL.md:53-60` 同一节混合了启动器补建、运行时安装、离线安装、候选版试用、Codex 候选版验收 6 项，其中候选版相关 2 项只对测试者有意义。

### C4 项目接管（agents-init）

- **证据**：`init_project.py` 15 个 `--mode`（`:1754-1766`）、40 个 `add_argument`；三套决策词汇：`--decision keep|skip`（`:1768`）、refresh 的 `--keep/--accept`（`:1781-1782`）、migrate 的 `--replace/--skip`（`:1795-1796`），`--replace` 与 `--accept` 语义接近。`agenthelm project fix`、agent-pack 的 `fix`、`init_project.py --mode` 是同一批操作的三个前门（`MIGRATION.md` 与 `README.md:124` 对不同场景点名不同入口）。
- **处置建议**：词汇统一（`简化`），代价是 major（改标志名）或 minor（加别名）。

### C5 写一个 Case 并收尾

- 三个写入口（A10）：人在菜单里 `6`；Agent 用 `case.py new` 与 `case.py update --expect-sha256`；SOP 触发用 `sop.py run`。预览默认，`--apply` 或菜单输入 `yes`。`SKILL.md` 与 `case-workspaces.md` 并列两套工作模式的描述（A12），读者要先判断自己在哪个模式。

### C6 记一条规则（opinion 候选到采纳）

- 现状（6.14.0 起）：`inbox add`（模型调用）→ 展示（`inbox gate` 后 `list/present`）→ 用户表态 → `inbox adopt` 预览 → `adopt --apply --confirm`，用户可见确认通常 1 次（`opinion-lightweight.md` §5 的测算）。#118 的 L1、L3 正在改这条路径，**本项不评**。

### C7 退役或迁移一个重复的 Skill 或 MCP

- `inventory`（1）→ `dedupe --list`（2）→ `dedupe <组>` 预览（3）→ `dedupe … --apply --expect-plan <指纹>`（4）；`relocate` 同形；菜单第 9 屏转发到同样命令（`project_cli.py:836-837,852-857`）。确认 2 次（预览、应用）。指纹串要手抄，由 Agent 执行时无负担，由人执行时有负担（`SKILL.md` 说明由 Agent 先展示）。
- **处置**：`保留`。

### C8 遇到升级冲突（固定 tag）

- `INSTALL.md:118-130`：`market-conflict` 且 `pinned` 时「没有可直接执行的单条命令」：用户手工把 `settings.json` 的 `extraKnownMarketplaces.agenthelm` 的 ref 改成目标 tag，重启 Claude Code，再 `update`；Codex 侧 `marketplace add --ref`。至少 3 个手工步骤，必须读文档。#212 刚改了这里的建议，**本项只记录**。

### C9 hook 与会话开始注入

- **hook 清单**：Claude 4 个注册（`hooks/hooks.json`）：SessionStart `startup` 运行 `check --hook`、SessionStart `startup|resume|clear|compact` 运行 `nudge hook --event session-start`、UserPromptSubmit、Stop；agy 2 个（`hooks.json`，不含 `check --hook`）；Cursor 无随包 hook，需 `nudge install-hooks --client cursor`。
- **注入长度**：`inbox_text.protocol()` 在测试使用的参数（运行时路径 119 字符、项目路径 79 字符、会话 ID 24 字符）下实测：中文 2659 字节、英文 3063 字节。守护：中文 `≤ 3000`（`test_inbox_fields.py:199`），英文无断言。英文超出 63 字节。**注意**：协议在哪些 hook 事件与客户端里被注入、英文用户占比，本审计没有核实；仅能确认「测试只守中文」。
- **重复**：协议文本与 `nudge.md` 中的阈值说明、`SKILL.md` 的 inbox 段（约 `:56-73`）重复，见 C10。

### C10 `SKILL.md` 体积与 references 重复

- **体积**：4 个 Skill：agent-pack 10,741、project-orchestrator 21,522、opinion-manager 12,952、agents-init 16,118 字节（合计 61,333）。opinion-manager 预算 `12554 + 400 = 12954`，余量 2 字节（`test_inbox_fields.py:203`）。
- **与 references 重复**（已核对行号）：
  - SOP 协议：project-orchestrator `SKILL.md:121-131`（§3.1）与 `references/sop.md:91-120`（触发协议与执行协议）；其中「范围先于读取」与「授权不变」在两边是同义句。
  - 私有目录：`SKILL.md:133-141`（§3.2）与 `sop.md:136-145`，后者开头写「完整约定见 SKILL.md 3.2」，随后又重复了三条约定。
  - 台账与迁移两段：`SKILL.md:90`（检索与统计）与 `references/case-workspaces.md:78-96`（交付物台账）、`SKILL.md:92`（迁移历史 Task）与 `case-workspaces.md:162-178`（迁移工具）。
  - opinion-manager：`SKILL.md` inbox 段与 `references/inbox.md`；一次内容确认流程（`:24-32`）与 `versioning.md`、`onboarding.md`；交付物审查段（`:51`）与 `versioning.md:104`。
- **处置**：`简化`（把重复段落改为一句指针）。**用户可见**：否（Agent 读取的内容更短）。**依赖**：opinion-manager 的 `SKILL.md` 余量只有 2 字节，任何新增（含 #118 的 L5）都要先腾空间；#64 的随包瘦身是同一方向。

## 5. D 维度：残留与不应存在的路径

### D1 `SKILL.md` 指向本仓库不存在的路径

- **证据**：`ls tools` 不存在；`git grep -nE 'tools/agent-(pack|bootstrap)' -- plugins`：`plugins/agent-pack/skills/agent-pack/SKILL.md:13`（把 `tools/agent-bootstrap` 写成「跨机整机恢复的单一用户入口」，并引用一个与本仓库无关的能力契约文件路径），`plugins/project-orchestrator/skills/project-orchestrator/SKILL.md:17,161,239`（`tools/agent-pack/`、跨机恢复入口）。`docs/design/mcp-skill-multi-project.md:591` 已自述这些「不在本仓库，来源未确认」。
- **处置**：`删除`（保留与本仓库命令一致的说法）。**用户可见**：是（Skill 文本变化，用户读到的内容更准确）。**兼容代价**：patch（`SKILL.md` 内容变化触发对应插件 patch；不是行为变化）。**改动量**：2 个文件、4 行。**依赖**：agent-pack 的 `SKILL.md` 无体积预算守护；project-orchestrator 同理。

### D2 `archive/` 只剩规则说明

- **证据**：`git ls-files archive` 只有 `archive/README.md`；`pages.yml` 把它拷入站点。**处置**：`无法判断`（缺：维护者是否保留「归档位置」约定）。

### D3 `TODO`/`FIXME`/`临时`/`兼容`/`legacy`/`deprecated`/`旧版`

- **统计**（生产代码与文档，排除测试、`locale`、`*.json`，`git grep -InE`）：`TODO|FIXME|XXX` 20 处；`临时` 17；`兼容` 34；`legacy` 164；`deprecated` 12；`旧版` 41。
- **判断**：`TODO` 的 20 处全部在 `AGENT.template.md` 与 `index.html` 中，是给新项目的占位符（`命令：TODO`），不是残留。`deprecated` 的 12 处是 Gemini 驱动的 `lifecycle` 机制（`agent_pack_clients.py:36,47,567-577`），属已定决定。`legacy` 的 164 处按文件：`agenthelm.py` 75、`init_project.py` 25、`assets.py` 10、`agent_pack_native_package.py` 9、`project_demo.py` 8。大部分归入 A5、A12 的路径，**未逐条判定其余**，列入 §8。
- **处置**：`保留`（占位符）；其余随 A5、A12 的决定。

### D4 `.gitignore` 与配置

- **证据**：根 `.gitignore` 3 个模式（`.DS_Store`、`__pycache__/`、`*.pyc`），无指向不存在路径的条目；`packages/cli/.gitignore` 忽略同步的 `runtime/`，`packages/cli/scripts/sync-runtime.mjs` 在 `prepack` 时生成。**未发现问题**。

### D5 README 与 INSTALL 中的命令

- **证据**：提取 README、INSTALL、MIGRATION、CONTRIBUTING、`llms.txt`、`index.html`、`packages/cli/README.md` 里 `agenthelm <词>` 的全部命令词，逐个对照 argparse：`install/check/update/runtime/project/fix/config/migrate/local-only/nudge/clients/relocate/inventory/dedupe/locate/doctor` 均存在，`marketplace` 与 `checkout` 是行文词。**未发现已不存在的命令**。

### D6 只在测试里使用的生产代码

- 见 B4：`agent_pack_clients.py:571 deprecated_ids`（2 份测试）、`agent_pack_mcp_json.py:115 with_servers`（1 份测试）、`agent_pack_inventory.py:40 EVIDENCE`（常量，测试里的同名是字符串）、`release/verify/_common.py:39 TOKENS`（`tests/test_project_file_language.py:20` 的 `TOKENS` 是另一个同名定义）。

### D7 永远为真的开关

- **证据**：`project_menu.py:29-36` 的 `EXTENSION_ENTRIES` 第 4 个布尔字段，注释写「False 表示尚未提供，只显示不进入」；6 个条目全部为 `True`（`:477-486` 是唯一使用处）。**处置**：`简化`（删字段与分支，约 6 行；若有「未来条目」计划则保留）。

## 6. 优化路线建议

按「周期」分三组；顺序与依赖已标；改动量为估算。

### R1 补丁或小版本内可做（全部不改变用户命令行为）

- R1-1 `D1` 删除 `SKILL.md` 中的 4 处失效引用（2 文件、4 行）。
- R1-2 `B4` 删除 16 个无引用定义（约 10 文件、约 50 行）；`B5` 清理孤键（4 文件、约 30 行）。
- R1-3 `A2` 统一内容刷新提示（约 6 处文案加翻译键），`A14` 在 `--help` 里列出 `nudge`。
- R1-4 `B10` 去掉 CI 重复的升级矩阵步骤，改用对整套设置 `AGENTHELM_REQUIRE_TAGS=1`；合并测试里的预算断言（`tests.yml` 与 2 个测试文件）。
- R1-5 `B9` 更新 3 篇设计稿的状态头并补「已实施」说明；`docs/checks.md` 的 3 处引用改为指向实际文件或删除（6 文件、每个 1 至 3 行）。
- R1-6 `B1` 新增 4 份 i18n 运行时与 4 份夹具的一致性测试（1 个测试文件、约 30 行）；`C10` 把 SOP 与私有目录的重复段改为指针，为 opinion-manager 之外的体积腾出空间（约 2 至 4 KB）。
- **总量**：约 25 个文件、约 300 行；顺序：R1-1、R1-2 可并行，R1-6 依赖 R1-1 之后的 `SKILL.md` 稳定；R1-3 与 R1-5 无依赖。**冲突**：R1-3 触及 `agenthelm.py`，与 #118 无直接文件冲突，但与 #67（`agent_pack_config.py`）无关。

### R2 需要迁移期的中项

- R2-1 `A1` 把 `doctor` 的独有检查并入 `check`，`doctor` 保留一个版本别名并输出弃用提示（minor），下个 major 删除。
- R2-2 `A5`、`A6`、`A7` 迁移专用路径的弃用：先在 `check` 里提示、再给版本号、再删（跨 2 个版本）；同时决定 `A8` 的 1.0.0 目录条目能否冻结。
- R2-3 `A12` 先为 `check` 增加「仍处于 legacy 工作模式的项目」提示；有这个信号后再讨论收敛。
- R2-4 `C4` 词汇统一（`--replace` 与 `--accept` 的别名关系），`A9` `wf.py` 弃用路径。
- **总量**：约 15 个文件、约 1,500 行（含测试与夹具的删减，估算）；每项需迁移声明与 `user_action_required`。

### R3 需要设计与大改

- R3-1 `B3` 拆分 `agenthelm.py`（10 个职责段）与 `agent_pack_config.py` 的独立 CLI，同时处理命名冲突（`doctor`、`inventory`）。
- R3-2 `B6` 发布历史的体量（`plan.json` 每版约 100 KB）：设计「历史只留 tag、主干只留最近 N 版」，需要重新设计 `release_workflow` 的基线读取。
- R3-3 `C1`、`C2` 收敛安装与更新的入口数量（7 条安装路径、7 个只读状态命令）。
- **总量**：每项数周量级，需单独设计稿；本文只给证据。

## 7. 决策项

区分：读代码、统计、结构化比较是本文擅长的；产品取向、风险偏好与「谁还在用旧路径」的判断交回维护者。

- **D-A1 旧路径的支持窗口（A5、A6、A7、A8）。**
  - 倾向：声明窗口为「两个 minor 的警告期加一个 major 删除」，并先发提示。理由：删除按 `VERSIONING.md` 属 major；没有遥测，只能靠公开通告与警告。
  - 替代：永久保留（成本是 `agenthelm.py` 约 220 行加 `migrate.py` 582 行加相关测试与 520 KB 夹具）。
  - 排除：直接删除。理由：无法证明没有用户停在旧版本，且 `release/VERSIONING.md` 要求破坏性变更有迁移声明。
  - 交回：存量用户估计、窗口长度。
- **D-A2 `doctor` 去留（A1）。** 倾向 `合并` 进 `check`（保留别名一版）；替代：保留并写清与 `check` 的分工；排除：直接删（`INSTALL.md` 状态表引用）。
- **D-A3 `wf.py` 去留（A9）。** 倾向 `无法判断`，交回：命令行短入口是否有用户。
- **D-A4 内容刷新的对外名字（A2）。** 倾向以 `update --only content` 为唯一对用户的名字；替代：以 `fix update-content` 为唯一名字（因 `project health` 与菜单已引导用户到 `fix`）。排除：三个名字并存。交回：产品取向。
- **D-B1 是否拆分大文件（B3）。** 倾向暂不拆，先做 R1 与 R2；替代：按职责段拆分；排除：本周期启动（风险与 #118、#67 并行）。
- **D-B2 i18n 运行时去重方式（B1）。** 倾向保留 4 份加一致性测试；替代：构建期生成（引入构建步骤）；排除：运行时互相导入（违背独立分发）。
- **D-B3 迁移演练进不进常规 CI（B10）。** 倾向保持现状并标注用途；替代：改为发布前手动运行（省 62 秒加 4 个作业）；缺：演练在发布流程里的角色。
- **D-C1 安装入口收敛（C1）。** 倾向文档里只保留 `npx install` 一条主路径，其余收进「按客户端」折叠段；替代：保持并列；排除：删除任何一种客户端的安装方式。交回：产品取向。
- **D-C2 `archive/`（D2）。** 倾向删除空目录与站点拷贝；替代：保留约定。交回：是否要这个约定。

## 8. 未确认清单

1. 旧方式安装、旧 Opinion 格式、legacy 工作模式的存量用户数量（无遥测，仓库内无法确认）。
2. `agenthelm doctor --output json` 与 `locate` 是否被仓库外脚本调用。
3. `legacy` 的 164 处命中、`临时` 17、`兼容` 34、`旧版` 41 处未逐条判定是否过期（本文只对前 3 个文件归类）。
4. opinion 协议（`inbox_text.protocol`）在哪些客户端、哪些 hook 事件里被注入；英文版超预算是否影响实际客户端。
5. `catalog` 的 `1.0.0` 版本是否被已发布的 `opinion.lock.json` 固定。
6. `inbox exposure/expire`、`context index`、`lifecycle queue/status`、`compare` 有无非文档调用方（#118 进行中，暂缓）。
7. `agent_pack_config.py:991` 与 `mcp_env_launcher.py:32` 的 dotenv 解析是否应合并（#67 进行中）。
8. `docs/checks.md` 引用的含义：是外部客户端文档，还是本仓库曾有的文件（`git log --diff-filter=D` 未查）。
9. 静态扫描的盲区：方法、嵌套函数、二阶死代码。
10. 测试耗时在 CI 真实机器上的分布（本文数字来自单容器，四套并行）。
11. §9 的外部来源本会话无法联网复核。
12. `project --demo-fault` 在没有 `--demo` 时是否被静默忽略（`project_cli.py:87` 把两者一起传给 `DemoProvider`，未做反例运行）。

## 9. 这个领域的标准流程

「软件产品的功能与架构收敛审计」的通行做法是：先盘点（入口、数据、依赖与调用关系），再用调用证据而不是印象判定使用情况，随后按「弃用公告、警告期、迁移路径、移除」的节奏处理有兼容承诺的接口；纯内部死代码用静态分析与引用计数直接清理。评判标准是「是否有可复核的调用证据」「兼容承诺是否明确」「移除后是否有最小迁移路径」。外部来源（本会话无法联网复核，均标**未确认**，仅凭训练数据记忆）：Google 的《Software Engineering at Google》第 15 章「Deprecation」（弃用是流程而非一次删除，强调「代码是负债」与迁移责任）；语义化版本 2.0.0 规范第 7 条（把公共 API 标记弃用应发布 minor）；Python PEP 387「Backwards Compatibility Policy」（弃用期至少两个发布）；Kubernetes 弃用策略（按 GA、beta、alpha 规定最短支持期）。本仓库自己的约定是 `release/VERSIONING.md`：破坏既有项目的行为属 major，需迁移声明与警告期。

## 10. 术语对照表

- **审计（audit）**：本文对功能、架构、流程、残留的证据化盘点。
- **SOP（Standard Operating Procedure，标准作业流程）**：用户固化的常用流程，见 `sop.md`。
- **Case（事项）**：项目中的一件工作记录，位于 case-workspace 模式的工作目录。
- **Profile（项目档案）**：项目的 `project.json` 声明。
- **hook（钩子）**：客户端在会话事件上调用的命令。
- **nudge（提示机制）**：agent-pack 通过 hook 采集候选并提示未决事项的机制。
- **inbox（收件箱）**：`.opinion/inbox.json`，保存 opinion 候选。
- **opinion（行为规则）**：用户与 Agent 之间的规则及其候选、采纳流程。
- **MCP（Model Context Protocol，模型上下文协议）**：客户端连接外部工具的协议。
- **i18n（internationalization，国际化）**：本仓库的多语言运行时与翻译目录。
- **孤键（orphan key）**：翻译目录里源码已不引用的键。
- **死定义（dead definition）**：定义后在仓库内没有任何引用的函数、类或常量。
- **前门（front door）**：对用户暴露的、完成同一件事的入口。
- **迁移专用路径（migration-only path）**：只服务从旧版本升级的代码与命令。
- **迁移窗口（migrations window）**：`latest.json` 中保留迁移全文的最近版本范围（`WINDOW_VERSIONS = 2`）。
- **发布计划（plan.json）**：每次发布生成的、绑定源文件摘要的计划文件。
- **变更片段（change fragment）**：`release/changes/*.json`，声明一次变更的等级与用户动作。
- **major / minor / patch**：按 `VERSIONING.md` 的不兼容、新能力、兼容修复三级。
- **静态扫描（static scan）**：不运行代码、按语法树统计引用的分析。
- **预算（budget）**：测试里对 `SKILL.md` 体积与注入文本字节数的上限断言。

## 勘误（6.17.0 实施后）

本节为 6.17.0 发布后追加（基线 `8b85997`，读取日期 2026-12-07），不改上文既有段落；每条先写原结论，再写复核证据与修正。R2 的设计稿见 [`r2-convergence.md`](./r2-convergence.md)。

### 6.17.0 实施时被实测推翻的结论

1. **D 维度、B9、R1-5「`docs/checks.md` 被 3 处引用但不存在」。** 3 处都是外部链接 `https://github.com/ossf/scorecard/blob/main/docs/checks.md`（OpenSSF Scorecard 的 Pinned-Dependencies 检查说明），位于 `mcp-skill-multi-project.md:19,361` 与 `skills-mcp-menu.md:16`，并非本仓库文件；#230 核对后未改。§8 第 8 条因此关闭。
2. **D2、决策项 D-C2「`archive/` 只剩规则说明，倾向删除」。** `.github/workflows/pages.yml:40` 把 `archive` 拷进站点，目录是站点结构的一部分；处置改为保留。
3. **C10「SOP 协议在 `SKILL.md:121-131` 与 `references/sop.md:91-120` 重复」。** 两处是同义改写：`SKILL.md` §3.1 是一段式摘要（读索引、判断触发、执行、范围、授权、创建与修改），`sop.md` 的「触发协议」「事件触发协议」「执行协议」「范围与私有目录协议」是带编号步骤与命令参数的完整版本（例如 `preflight` 的三种结果、`仅当` 条件项、检查点），逐字重复的只有零散短语，且 `sop.md:138` 已指回 `SKILL.md` 3.2；没有可以改成指针的逐字段落，#229 核对后未改。
4. **A2、R1-3「三个内容刷新前门是同一件事，统一提示即可」。** 三者不是同一功能（#234 实测）：无内容锁的项目，`update --only content` 不处理、只有 `fix update-content` 能预览并建立锁；切换项目语言后，`update --only content` 报「没有需要更新的内容」，`fix update-content` 预览整份替换。所以 6.17.0 只让每条提示指向在该情形下可用的入口；要收敛到一个名字需要行为变更，见 `r2-convergence.md` §5。
5. **B4「`agent_pack_inventory.py:40 EVIDENCE` 无引用，删除」。** 常量确实零引用，但它列出的四个取值是盘点记录 schema 的证据等级（`references/inventory-contract.md:20`：`setting`、`cli` 为后续版本保留），删除会让保留值失去代码内的唯一声明；#232 暂留。

### 本次复核新增的勘误

6. **A5「`agenthelm migrate` 是迁移专用路径」。** `_legacy_roots`（`agenthelm.py:2994-2995`）与 Codex、Claude 驱动的 `sync.package_dir`（`drivers/codex.json:168`、`drivers/claude.json:188`）是同一组目录，`scripts/bootstrap_and_init.py:64-77` 经 `agent_pack_config.py bootstrap` 今天仍写入这里，`INSTALL.md:139` 把 `migrate --install` 写成离线安装的后续步骤。只要离线安装路径存在，`migrate` 就有新用户。
7. **A8「`1.0.0` 若被锁固定，删除会让这些项目的核验失败」。** `verify_project`（`versioned.py:851-856`）只比较 `OPINION.md` 摘要与锁，不读 catalog；`profile --from-profile` 用 Profile 内嵌的来源全文补齐（`versioned.py:573-580`）；`updates` 跳过 catalog 里找不到的来源。删除只影响显式新选 `@1.0.0`。另一方面，opinion-manager `SKILL.md:16` 与 `references/onboarding.md:13,30` 仍把 `scenario/*@1.0.0` 作为新项目的推荐默认（`catalog/README.md:15` 则写推荐 1.1.0），所以 1.0.0 今天不是「只服务旧数据」。
8. **A7「夹具 520 KB」。** `tests/fixtures/migrate-v6.13.1/` 为 24 个文件、309,598 字节；520 KB 是 `du -sk` 的磁盘块占用。另有审计未列的调用方：`agenthelm check` 对有锁项目以子进程运行 `migrate` 预览（`agenthelm.py:1268-1302`，`opinion_migrate` 键）。
9. **A1「`agenthelm doctor` 的非测试引用只有 4 处，且都是提示」。** `project_maintain.py:196` 直接调用 `host.doctor(env, report)` 生成 `project health` 的插件发现，是代码调用方；删除 CLI 子命令时该函数须保留。另，`agenthelm.py:1587` 的提示「运行 agent-pack doctor --client」所指的 `agent-pack` 在本仓库没有对应可执行文件。
10. **A12「先为 `check` 增加 legacy 提示」。** Profile 缺少 `work.mode` 时 `check` 已报 `profile:work.mode` 发现（`skeleton.json:43`、`scaffold.py:964-973`）；`legacy` 同时是「项目用自己的方式管理事项」的合法模式（`project_real.py:194-197`），且 `init_project.py --mode migrate` 不带 `--work-mode` 时缺省写 `legacy`（`init_project.py:1915`）。需要新增的信号只限 v5 Task 模式。
