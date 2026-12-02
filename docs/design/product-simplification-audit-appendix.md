# 产品收敛审计：附录

正文：[`product-simplification-audit.md`](./product-simplification-audit.md)。基线 `dev` 头提交 `3faed7e`，读取日期 2026-12-02。本附录只放明细与可复核的命令，不含结论。

## A. 用户可见入口清单

「调用方」只列非测试的引用类型（文档、模板、Skill、hook、其他命令）；`测试` 指至少一个测试文件引用。数字为 `git grep -lF` 的命中文件数（排除 `locale/`、`CHANGELOG.md`、`release/history`、`release/migrations.json`、`latest.json`）。

### A.1 `agenthelm`（`plugins/agent-pack/runtime/agenthelm.py:3185-3331`）

- `check`：只读检查插件、模板与 Opinion；调用方：`hooks/hooks.json:9`、README、INSTALL、MIGRATION。专有标志 `--offline --refresh --client --source --hook --hook-format --strict --show-skipped --show-extras --details --reprompt --fingerprint --explain`，另有共用 `--latest --output --project --no-project`。
- `install`：经各客户端市场安装（默认预览）；标志 `--plugin --source --marketplace-source --apply`。
- `update`：更新插件与内容；标志 `--only plugins|content --accept --keep --append --confirm-discard --diff --merge --pick --recovery-dir --source --apply`。
- `migrate`：旧方式安装迁到市场；`--install --source --marketplace-source --apply`。迁移专用。
- `doctor`：安装健康；与 `check` 的关系见正文 A1。
- `fix`：`project fix` 的字面别名（`:3267`、分发 `:3613`）。
- `local-only`：同步盘里的本机专属目录；子命令 `check`、`fix`、`config`（`local_only.py:1032-1056`）。
- `runtime`：用户级运行时；`status|install|update|use`。
- `config`：用户级设置；`show language language-hint ignore-client unignore-client project-language`。
- `project`：转交 project-orchestrator 的项目入口。
- `inventory`：只读，Skill 与 MCP 清单，带 `schema_version` 的 JSON。
- `clients`：只读，客户端驱动与本机检测。
- `relocate`：迁移或复制一个 Skill 或 MCP；`--apply` 须带 `--expect-plan`。
- `dedupe`：处置一个重复分组；同样 `--apply --expect-plan`。
- `locate`：输出已安装插件位置（默认 JSON）；`--include-legacy` 只在迁移说明里出现。
- 隐藏入口：`nudge`（`hook`、`status`、`install-hooks`；`agent_pack_nudge.py:687-706`），不在 `--help` 的子命令集合里。
- 全局：`--version`（`agenthelm.py:3189`）。

### A.2 `agent_pack_config.py`（独立 CLI，`:2302-2347`）

`inventory`、`doctor`、`transfer`、`sync`、`bootstrap`、`reconcile`；被 `mcp_server.py` 的 7 个 MCP 工具（`agent_pack_bootstrap/reconcile/inventory/doctor/cloud_sync_safety_check/transfer/sync`）包装，也被 `SKILL.md` 与 `MIGRATION.md` 直接引用。

### A.3 project-orchestrator

- `agenthelm project`（`project_cli.py:759-862`）：`find open refs progress show guide health fix record tools sop extensions capabilities scenarios`。全局 `--project --output --no-input --demo --demo-fault --offline --via-launcher`（隐藏）。
- 菜单（`project_menu.py:16-27`）：9 屏：找资料、看进展、项目指南、检查、修复与更新、记录、项目工具、SOP、技能与 MCP。
- `case.py`：`new list show update validate`（`:513-587`）。
- `sop.py`：22 个子命令（`:1560-1645`）：`list index show validate interview defaults preflight new activate retire restore decide revise match due events run step status init confirm-read private`。
- `assets.py`：`rebuild status find recent cases refs check`（`:1175-1210`），无参数进入交互模式。
- `wf.py`：人用短入口，`recent cases check rebuild refs` 加单字母动作 `o f c v r p`。
- `memory.py`：`index list check create verify retire`；`--output` 默认 markdown，其余入口默认 text。
- `case_workspace.py`：`inspect search migrate`，迁移专用。

### A.4 opinion-manager（`opinion_manager.py:342-380`）

- 11 个子命令：`catalog compose profile publish updates compare verify context lifecycle inbox migrate`。
- `inbox` 13 个动作（`inbox.py:839-845`）：`add list decide adopt present expire pending brief exposure check revise gate routes`。
- `context`：`core bundle select index check`；`lifecycle`：`queue status event`。

### A.5 agents-init（`init_project.py:1745-1819`）

- `--mode` 15 个值：`init`（缺省）、`migrate`、`refresh`、`entry`、`check`、`add-skeleton`、`profile`、`repair-lock`、`decide`、`case-naming`、`scan`、`adopt`、`region`、`language`、`accept-current`。
- 40 个 `add_argument`。决策词汇三套：`--decision keep|skip`、refresh 的 `--keep/--accept/--append`、migrate 的 `--replace/--skip`。

### A.6 hook

- Claude（`plugins/agent-pack/hooks/hooks.json`）：SessionStart `startup` 运行 `check --hook --hook-format claude-hook`；SessionStart `startup|resume|clear|compact` 运行 `nudge hook --event session-start`；UserPromptSubmit 运行 `nudge hook --event prompt-submit`；Stop 运行 `nudge hook --event stop`。
- agy（`plugins/agent-pack/hooks.json`）：session-start 与 stop 各一个，带 `--client agy`。
- Cursor：无随包 hook，`nudge install-hooks --client cursor`。

### A.7 Skill 触发描述

4 个 `SKILL.md` 的 `description` 均为中英双语；体积：agent-pack 10,741、project-orchestrator 21,522、opinion-manager 12,952、agents-init 16,118 字节。opinion-manager 的 `description` 仍含「at task completion to confirm new candidates」，见 `opinion-lightweight.md` §0 的 G4（#118 范围）。

## B. 静态扫描明细

### B.1 无引用或仅测试引用的顶层定义（生产代码）

复现：把附录 B.5 的脚本跑在仓库根目录，再过滤掉 `/tests/`、`test_*`。

- `NO-REF`（16）：
  - `agent_pack_mcp_move.py:79 _short`（2 行）
  - `agent_pack_nudge.py:71 _positive_int`（2 行）
  - `agent_pack_reach.py:31 VERDICTS`
  - `local_only.py:739 _same_device`（5 行）
  - `local_only.py:790 _document_digest`（2 行）
  - `adopt.py:31 AGENTS_POLICIES`、`:32 CLAUDE_POLICIES`
  - `merge3.py:123 _flatten`（2 行）
  - `scaffold.py:431 _project_fields`（3 行）
  - `case.py:41 LIST_FIELDS`
  - `project_cli.py:70 LEVEL_LABEL`、`:639 SOP_EXIT_CODES`
  - `project_ext_actions.py:33 DISPOSITIONS`
  - `project_maintain.py:283 split_targets`（5 行）
  - `sop_structure.py:70 EMPTY_REVISIONS`、`:221 is_placeholder_free`（2 行）
- `TEST-ONLY`（4）：
  - `agent_pack_clients.py:571 deprecated_ids`（`test_agy_client.py:143`、`test_gemini_client.py:75`）
  - `agent_pack_inventory.py:40 EVIDENCE`（测试里的同名是字符串，不是引用）
  - `agent_pack_mcp_json.py:115 with_servers`（9 行；`test_sync_write_declarations.py:254-258`）
  - `release/verify/_common.py:39 TOKENS`（`tests/test_project_file_language.py:20` 另有同名定义）
- 复核命令：`git grep -nw -- <名字>`，每个候选的命中数与上表一致。
- 说明：`AGENTS_POLICIES`、`CLAUDE_POLICIES`、`DISPOSITIONS`、`VERDICTS` 是枚举常量，删除前应确认没有文档把它们当作契约引用（本审计只确认仓库内无引用）。

### B.2 同名异实现与逐字节相同的文件

- 逐字节相同（`md5sum`）：4 份 i18n 运行时 `48eca4a49bdb5e9dca5849d0e8e0280d`；4 份 `test_00_hermetic_env.py` `4f1394880c26a2a43a8b335be54859f3`。
- AST 完全相同的函数（正文行数不少于 5、跨插件）：只有 i18n 运行时里的 `normalize`、`configured_language`、`resolve_language`。
- 同名异实现：原子写 7 处、sha256 辅助 6 处、frontmatter 解析 3 处，见正文 B2。

### B.3 `locale/en.json` 中源码不是字符串常量的键

四个目录的键总数：agent-pack 970、agents-init 358、opinion-manager 326、project-orchestrator 1807。严格口径（键不是该目录任何生产 `.py` 的字符串常量）共 24 条；宽松口径（键的前 14 个字符也不出现在该目录源码）共 10 条，标 `宽松`。键只列前 48 个字符：

- agent-pack：`{0}；{1}`（宽松）、`保留`、`先更新 agents-init 插件，再用新模板预览`、`已安装但未启用：{0}（current 仍是 {1}）；启用：…`（宽松）、`提示：Claude 的 settings 把 agenthelm 市场固定在 {0}，…`、`有 {0} 项无基线差异（…）`、`本次不改动用户级原条目（项目级写入尚未提供或未选择）`（宽松）、`没有需要更新的内容，--accept / --keep / --append / --diff …`（宽松）、`被替换文件的备份目录（项目外）`、`被替换文件的备份目录（项目外），缺省 ~/.agent-pack/recovery/`、`默认安装到检测到的全部客户端`。
- agents-init：`--accept 会丢弃本地内容：确认后追加 --confirm-discard <文件>`、`保留你的内容，末尾追加带标记的区块（{0} 行，…）`、`内容锁里没有它的基线，无法三方合并；…`、`找不到这个文件升级前的基线（…）`（宽松）、`本地已改动的文件需逐个选择：…`。
- project-orchestrator：`  ./<启动器> find 词 · progress · …`、`  · iCloud：把目录改名为 <名字>.nosync，…`（宽松）、`  · {0}：在它的设置里把这些目录设为不同步（选择性同步）`（宽松）、`## 步骤 下至少要有一个编号步骤`（宽松）、`以上为预览，没有写入。确认后加 --apply；…`、`优先级未文档化，不下结论`（宽松）、`快照 {0}`（宽松）、`；{0}`。
- opinion-manager：0。
- 注意：严格口径下的条目可能是跨行拼接、`+` 连接或在其他目录里使用（同名文案各目录各有一份目录文件）；逐条删除前以 `git grep -F` 复核。`tests/i18n_catalog.py` 当前只检查顺序与规范形式，不检查孤键。

### B.4 各套测试按模块耗时（容器，秒，本会话）

- 根目录 `tests/`：258 个测试，181 秒：`test_i18n` 53.4（23）、`test_i18n_commands` 52.1（18）、`test_release_verify` 28.3（18）、`test_migration_window_matrix` 8.7（4）、`test_project_file_language_audit` 6.1（3）、`test_i18n_lint` 4.2（9）。
- agents-init：333 个，140 秒：`test_rc1_to_rc2_rehearsal` 62.0（20）、`test_upgrade_matrix` 18.9（9）、`test_scaffold` 12.6（73）、`test_init_project` 12.3（70）、`test_fixtures` 9.2（19）、`test_adopt` 6.8（48）。
- agent-pack：1217 个，251 秒：`test_reach_plans` 28.5（23）、`test_mcp_placeholders` 20.0（16）、`test_w1b_upgrade_path` 17.8（24）、`test_sync_preview_parity` 16.9（16）、`test_dedupe` 13.9（22）、`test_agenthelm_runtime` 10.4（12）。
- opinion-manager：346 个，143 秒：`test_tags` 42.1（30）、`test_template_loading` 30.3（25）、`test_versioned` 20.3（36）、`test_context` 13.2（10）、`test_migrate` 11.2（34）、`test_lifecycle` 7.9（17）。
- project-orchestrator：451 个，205 秒：`test_project_scaffold` 43.1（33）、`test_project_real` 42.0（29）、`test_case_state` 17.8（19）、`test_private_decisions` 14.3（4）、`test_project_cli` 13.9（20）、`test_project_extensions_actions` 13.8（21）。
- 口径：`unittest` 的 `TextTestResult` 逐测试计时的自写计时器；除根目录外四套同时运行，墙钟偏大；只可比较相对占比。

### B.5 扫描脚本说明（不入库）

约 60 行、只用标准库：取 `git ls-files` 的文本文件，把全部标识符词元计数；对每个 `.py` 的顶层 `def`、`class`、全大写赋值，词元总数为 1 记 `NO-REF`；词元只出现在测试文件里记 `TEST-ONLY`。字符串里的标识符也计入，因此 `getattr`、字符串派发表、文档引用都算「被引用」，倾向少报。盲区见正文 §1。

## C. 过期设计稿核对表

- `inventory-recommendations.md`：状态头「设计稿，待维护者审阅」；§5 的 T1 文件 `agent_pack_reach.py`、`tests/test_reach.py`、`tests/test_reach_plans.py` 与 T2 文件 `agent_pack_mcp_target.py`、`tests/test_mcp_target.py` 均在 `git ls-files` 中。
- `release-hardening.md`：无状态行，自述「只设计，不实施」，基线 `v6.13.0`；`.github/workflows/promote.yml`、`scripts/promote_check.py` 存在，`release_workflow.py:241`（`WINDOW_SCHEMA`）与 `:242`（`WINDOW_VERSIONS = 2`）存在。
- `progressive-loading.md`：「设计草案，待维护者决策」，基线 `v6.13.0`，目标 6.13.1；`tests/test_memory_startup_detail.py`、`tests/test_skill_size_budget.py` 不存在（未实施）。
- `client-drivers.md`：「设计稿 + Phase 1 实现」；`client-protocols.md`：「设计稿，待维护者审阅」，其 §6 的 `tests/test_client_protocol_guard.py` 存在（`git ls-files`）。
- `opinion-progressive-loading.md`：「已定稿（6.14.0）」，`tests/test_loading_budget.py`、`tests/test_migrate.py` 存在。
- `docs/checks.md`：`mcp-skill-multi-project.md:19,361`、`skills-mcp-menu.md:16` 引用，文件不存在。
- 无状态头：`opinion-skill-import.md`、`opinion-skill-routing.md`、`release-hardening.md`、`write-command-inventory.md` 的头部状态格式与其他稿不同（后者写「盘点与建议，待维护者决定策略」）。
- 子 agent 曾报告「11 个测试文件不存在」，经 `git ls-files | grep` 复核其中 9 个存在于 `plugins/*/tests/` 或 `tests/`；仍不存在的是 `test_inbox_ask.py`（#118 进行中）、`test_memory_startup_detail.py`、`test_skill_size_budget.py`。
