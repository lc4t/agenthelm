# Claude Code 项目级 Skill 与 MCP 开关

[English](control.en.md) · [静态清单](inventory-contract.md) · [路由检查](check-routes.md)

## 单项目操作

在普通项目中使用，无需创建 Profile。第一次刷新后，按目录顺序从 `projects` 取 B 的 `project_id`，再从同一项目的 `skills` 或 `mcps` 取 Claude 原生项目行的 `ref`。下例使用 Bash 数组，`PID`、`REF`、`DIGEST` 分别取自刷新或本次预览。

```bash
projects=(--project /work/A/app --project /work/B/app)
agenthelm control refresh "${projects[@]}" --output json
selection=("${projects[@]}" --client claude --selected-project-id "$PID" --ref "$REF")
agenthelm control disable "${selection[@]}" --output json
agenthelm control disable "${selection[@]}" --apply --expect-plan "$DIGEST"
agenthelm control restore "${selection[@]}" --output json
agenthelm control restore "${selection[@]}" --apply --expect-plan "$RESTORE_DIGEST"
```

每次写入前须核对这次预览的 `plan.effects`、`aliases`、`routes.impacts`、`routes.unknown_projects` 和 `plan_digest`。恢复使用新摘要。`enable` 与 `restore` 都还原本工具停用前的设置。遇到他人设置的禁用、恢复记录失配或配置改写，请刷新后在原客户端核对。命令成功退出 0，受阻、过期或写入失败退出 1，参数错误退出 2。

- 普通项目 Skill 位于 `.claude/skills/<name>/SKILL.md`，目录名与声明一致且有描述。按 [Claude Code 的 skillOverrides 说明](https://code.claude.com/docs/en/skills#override-skill-visibility-from-settings)，仅在 `.claude/settings.local.json` 写该名称的 `off`。用 `/skills` 手工检查。同名插件 Skill 独立，仍可能满足路由，需在 `/plugin` 管理。若存在普通同名用户入口或可见的同名命令，拒绝扩大影响。
- 项目 MCP（Model Context Protocol，模型上下文协议）定义保留在 `.mcp.json`。按 [Claude Code 的项目停用说明](https://code.claude.com/docs/en/mcp#disable-a-server-without-removing-it)，仅编辑 `~/.claude.json` 中 `projects[项目绝对路径].disabledMcpServers`。按路径索引沿用现有 Claude 适配器，具体客户端版本留待实机验证。遇到同名用户、本地或插件入口时拒绝。新会话用 `/mcp` 检查，原项目批准要求保留，可能还需批准或登录。
- 两种操作都保留源文件、其他客户端和 Profile。仅观察显式目录与清单支持的存储。项目别名、不能核实的路由、损坏设置、不安全链接和条目冲突会阻止写入。Codex 和 Cursor 在此接口只读，请按 `manual` 指向的原生存储或插件管理器核对。全局入口也请从所属来源管理。

## 应用程序接口

`agent_pack_control.refresh(home, projects)` 返回新的静态快照。`control(home, projects, *, selected_project_id, client, ref, action, manager=None, apply=False, expect_plan=None)` 返回 `{schema_version, mode, plan, applied}`。目录参数使用绝对的 `Path`。Skill 的 `manager` 由宿主解析为可信的 opinion-manager 根目录，缺失时路由影响未知。拒绝用旧式引用、客户端报告、独立探测或归属记录授权。确认时传同一选择、动作、`apply=True` 和预览的 `expect_plan`，运行时重读快照、路由、内容、路径和权限。写后 `applied.readback.readiness` 仅描述设置，删除停用项后 `enabled` 可能是 `unknown`。会话加载、连接、授权和工具数量需另行确认。

恢复记录位于 `~/.agent-pack/control/<ref>.json`，权限 0600，保存项目与源标识、摘要、编辑位置和旧开关，不保存配置值或启动参数。恢复时反向校验编辑，成功后删除记录和本次新建且内容未变的开关文件。同一文件上有多次改动时，按相反顺序恢复。客户端重排文件后，旧计划失效。重新预览可保留无关字段并仅还原已核实的开关。开关本身已变动时，请使用客户端菜单手工核对。文件替换前检查，未对客户端加锁。遇到 `partial`，按 `restored` 和 `unrestored` 核对 `setting` 与 `receipt`，保留外部改动。

需要新增副本请查看 [relocate](relocate-contract.md) 的 `--keep-source`，迁移或归档重复项查看 [dedupe](dedupe-contract.md)。这两个命令沿用普通清单的 `legacy_ref` 和手工恢复流程。迁移可能影响全部项目，需单独预览。旧归属仅有包名时，先核实原项目、备份配置和归属，再从原生入口管理，禁止依据同名目录自动接管。

## 恢复不完整时

原生同步、Skill 迁移和去重在归档、恢复时核对文件身份、权限、链接目标和内容。遇到 `partial` 时停止重试，先单独备份 `unrestored` 所列位置、仍可用的目标及恢复目录。逐项比较原件与副本后再手工恢复，保留外部新增文件。新建的父目录若被替换或已有其他内容，也会保留并列入 `unrestored`，请勿递归删除。恢复目录内的 `rollback-*` 是本次创建后撤回的副本，可能含相对链接，请按原位置解释。损坏的归档不能证明原件已恢复。检查与重命名之间没有跨进程锁，操作期间请暂停并发修改。

原生同步从规划开始固定用户配置、本地项目段、所选项目文件和归属记录。写入前若文件被替换或内容、权限改变，停止操作，保留并发修改。重新读取并核对预览后再确认。

## Claude 原生同步的归属与升级

`agenthelm check --project . --client claude --output json` 的 `capabilities` 和运行时 `agent_pack_config.py doctor` 的 `clients.claude` 会报告阻断同步的 `ownership_conflict`，即使文件内容一致也会标记 `in_sync: false`。包名只用于定位。同名目录或纯中文名称映射到同一个包名时，应先确认原项目的绝对路径。

- `legacy-state` 表示旧记录缺少项目 ID，`project-mismatch` 表示记录属于另一个项目，`invalid-state` 表示记录损坏或格式不符。
- `missing-state` 表示专用包、安装记录或关联引用仍在，但归属记录已丢失。`legacy-install` 表示无法验证旧外部关联，`coupled` 指向旧位置。缺少证据时保留原件。
- `installation-drift`、`skill-drift` 和 `mcp-drift` 表示无法核实对应安装或安全退役。`competing-claim` 表示有冲突的归属声明。`legacy-selection` 提醒核对原有类型、范围、存储和项目版本。

### 6.17 原位升级与定向恢复

1. 暂停并发写入。用 `agenthelm control refresh --project /path/to/project --output json` 核对原项目的绝对路径与 ID。逐项核对 `~/.claude/agent-pack/` 下的 `state/<包名>.json`、`packages/<包名>`、`plugins/<包名>` 及相关 Skill 链接、MCP 声明和实际存储。在项目外做私有备份，保留原始字节、权限和链接本身。含凭据的备份仅限本人读取。不要移走整份配置。
2. 用原项目与原选择预览。项目声明已有变更时，先核对旧安装与记录，无需为预览还原整套声明。保留原 `--scope`、`--only` 和 `--project-store`。用户级条目在 `~/.claude.json` 顶层，`local` 在其中的原项目绝对路径段，`file` 在项目的 `.mcp.json`。不要为排错改用默认范围或存储。旧记录未保存所有命令参数，无法核实原选择时请停在预览。
3. `upgrade=verified` 要求原项目 ID，或从安装包与实际条目核实生成的项目内凭据启动器及唯一项目根。嵌套项目可能把 `__REPO_ROOT__` 展开为同一路径，只有这类证据时需单独核实身份。核对通过且内容未变时，普通应用只升级记录，保留原配置和权限。来源变更时须单独核对每项更新。`upgrade=external` 还要求注册驱动包、安装记录和各链接完整匹配。应用会建立独立包并改接已验证的链接，外部包保持原样。
4. `upgrade=review` 且 `content_matches=true` 仅表示内容一致。普通预览与未变化检查均不绑定项目。只有从可信历史确认原项目、作用域和所有目标并同意补录身份后，才使用 `--verify-legacy`。它只升级既有记录。下面仅适用于原本只同步项目文件 MCP 的安装，在插件 `runtime` 目录运行。若原来使用 local，请在两次调用中都保留 local。

```bash
selection=(--project /path/to/project --client claude --scope project --only mcp --project-store file)
python3 agent_pack_config.py --output json sync "${selection[@]}" --verify-legacy
# 核对项目路径、ID、位置和改动后，将本次 plan_digest 填入 DIGEST。
python3 agent_pack_config.py --output json sync "${selection[@]}" --verify-legacy --apply --expect-plan "$DIGEST"
```

5. 核对原配置、权限、各项目段和 `unverified_mcps`。旧版可能把原来已有的相同个人服务记入归属，这些条目继续由用户管理。若要替换其中一项，在原范围和存储单独预览并核对全部冲突，只在清单完全符合授权时应用。用户级与 local 保留原有本机 `headers`、`env` 覆盖规则，恢复时不要加 `--reset-overrides`。勿将本机认证复制到项目文件。
6. 原位升级会在恢复目录私密保存 `state.json.before`。仅补录身份的操作如需撤回，先核对升级后的记录未再变化，单独还原该记录。若身份、安装、版本或条目无法验证，保持现状，使用可信的原始备份逐项核对。只恢复能确认属于原项目的条目，保留无关项目及个人修改。禁止补填 ID、凭同名接管或覆盖整份客户端配置。

新状态在原有字段外保存 `installation` 的身份及摘要。`declared_mcps` 仅用于影响提示。相同内容的个人条目保持个人管理。要替换不同的 Skill 或 MCP，先分别用 `--replace-skills` 或 `--replace-mcp` 预览，核对后加 `--apply --expect-plan "$DIGEST"`。这些选项和 `--replace` 都不能绕过归属阻断或强制退役。用户级与本地项目段沿用凭据保留规则，`--reset-overrides` 须单独确认。项目文件不继承本机凭据。

### 同名服务与同名目录

同包名下的 `project_receipts` 只证明该项目内的操作。请核对原项目根与顶层 `project_id`。即使指定 `--allow-widen`，嵌套项目也无法借用顶层身份迁往用户级。定向替换后可先核实身份，也可先在项目内迁移或退役，再用实际存储预览 `--verify-legacy`。保留旧记录与原存储，工具会回查原位置、迁移目标及已完成的处置记录。手工删除、同名重建或缺件时，先根据私有备份核查，勿补造记录。

竞争归属按项目 ID、存储和服务名核对。用户级条目共享。不同项目的 local 段与项目文件可以各自管理同名服务。两个项目共用包名时，只需独立项目条目的项目可以明确使用 `--scope project`，并保持原来的 `--project-store` 和 `--only`。此时独立记录位于 `state/<包名>.<项目ID>.json`，不接管用户级包、链接或依赖该包的启动器。不确定、重复的归属和共享文件别名不能授权覆盖。

同步盘项目 Skill 复制前后会核对源目录身份和实际路径，并将暂存副本与规划时的内容逐项比对。发现变化时停止发布，保留源文件并恢复原有目标。重新检查源文件后再预览。

### 跨进程确认

**Claude 原生 `sync` 和 `reconcile` 实际替换冲突时，必须同时有替换授权和已审预览的摘要。** 查看 `operations` 中的 `conflict-*`，逐项核对 `management` 中的名称、作用域、存储、目标和后续自动更新及退役权限。包括用户和项目 Skill 链接、项目副本、用户 MCP 以及项目的 local 和 file 条目。手改过的受管目标、归属未核实的旧条目和定向项目替换都按本次计划判断。

1. **已核对预览**，沿用同一命令和全部原选项，包含 `--replace-mcp`、`--replace-skills` 或 `--replace`。只需在原 `--apply` 命令上多传 `--expect-plan "$DIGEST"`，其中 `DIGEST` 是该次预览的 `plan_digest`。MCP 工具 `agent_pack_sync` 和 `agent_pack_reconcile` 保留原有的 `replaceMcp`、`replaceSkills` 或 `replace`，在 `apply=true` 时多传 `expectPlan`。
2. **原来直接替换的 6.17 脚本**，先多做一次只读预览。保留替换选项，去掉 `--apply` 或设 `apply=false`。等用户核对并同意，再按上一步应用。预览不保存确认状态。请核实实际执行的命令和 MCP 服务都已更新，独立运行的旧程序仍能按旧规则写入。
3. **预览后出现新冲突**，无摘要或使用旧摘要都会拒绝整批写入。项目、源内容、配置、安装目标、作用域、类型、存储或恢复位置变化后重新预览并核对。显式传入的空值或错误摘要也会拒绝。禁止自动换取摘要或去掉摘要重试。

两个 MCP 工具只接受各自声明的参数。把预览输出 `plan_digest` 的值传给 `arguments.expectPlan`。误用 `expect_plan` 或 `plan_digest` 作参数名，即使同时传了正确字段或本次无冲突，也会在写入前拒绝。删除多余字段，保留已审摘要。

新装、保持原样（`keep-*`）和受管条目按声明更新无需新增步骤。仅附带替换选项、冲突位于未选类型或作用域时也一样。`--verify-legacy` 仍需单独在命令行确认身份。迁移、去重与控制各自的授权和确认要求不变。

### 旧记录中无法核实的条目

旧启动器能帮助核实包所属的项目。即使其配置完全匹配，客户端也可能早已存在同一条目。核实身份或只同步 Skill 后仍保留该条目及其依赖的运行文件。混合存储的旧项目按记录中的原位置选择服务。用 `--scope project --only mcp` 搭配原 `--project-store` 逐处预览，检查 `management` 中实际替换的目标。

6.17 对新建和沿用相同内容的 MCP、Skill 链接或同步盘目录可能写入完全相同的归属字段。移除声明时保留原个人链接及其指向的包内内容。只有本次实际创建或替换并验证过的链接才能自动退役。项目身份和 `--verify-legacy` 都不能证明单个副本由工具创建。`unverified_mcps` 与 `unverified_skills` 保存原位置，`observations` 仅供比对。旧记录若没有摘要，目标变化状态为 `unknown`。

预览展示当前记录。应用后，`unverified_mcps`、`unverified_skills` 和 `pending` 来自回读结果。已替换或重装的目标从待核实清单移除。沿用且内容匹配的个人项仍在清单中，可以没有待处理差异。`complete=true` 仅覆盖本次选择。默认范围只写项目时会提示全局包未完成，单独选择项目不会更新包内命令。

**手工删除旧版未核实目标**会保留未决记录。核实项目身份后，若确需恢复 `missing` 项，在原范围和存储用 `--replace-mcp` 或 `--replace-skills` 明确授权重装（工具用 `replaceMcp` 或 `replaceSkills`）。仅重装缺项可直接 `--apply` 或设 `apply=true`，无需摘要。`operations` 和 `management` 中的 `reinstall=true` 表示重装后将持续管理该目标。若提供摘要仍会校验。悬空链接、不可读配置或仍在的非法键值不算缺项。若同名目标重新出现并产生冲突，或同批另有冲突替换，整个计划都要先核对并回传摘要。

`doctor` 按已记录的实际存储核对，双存储分别检查。写入仍默认使用 local。若全量报告有 `package_difference=version-only`，工具已核对包内运行内容，仅 `plugin.json` 版本指纹不同。全量比对仍会列出此差异。核对原 `--only` 选择即可，无需为指纹扩大范围。启动器的 `carrier-update` 表示实际运行配置待更新，需另行核实包。

用原项目运行检查，核对 `pending` 中的名称、原存储、`target` 和 `reason`。待更新为 `update`，待退役为 `retire`，还有位置变化、缺失和不可读。部分同步也会显示未解决的差异。`complete=false` 表示仍有待核实项，`applied=true` 仅指列出的写入已完成。来源移除不会授权删除个人条目。先核对原件与依赖，必要时从原客户端逐项处理，再重新检查。

确需替换内容不同的目标时，用原作用域、存储和类型加 `--replace-mcp` 或 `--replace-skills` 预览，核对每个冲突后附上本次摘要应用。只有实际写入并核实的新目标才可进入后续自动管理。不要通过改动源或原件来制造冲突。

### 缺少项目 ID 时更新原项目 MCP

旧声明已修改，但实际目标仍符合旧记录的摘要时，先核实项目绝对路径和原存储。对于原 local 段，可在运行时目录使用下列命令。原本使用项目文件时，两次都将 `local` 换成 `file`。

```bash
selection=(--project /path/to/project --client claude --scope project --only mcp --project-store local --replace-mcp)
python3 agent_pack_config.py --output json sync "${selection[@]}"
# 核对目标、原存储和全部冲突，将已核对的 plan_digest 填入 DIGEST。
python3 agent_pack_config.py --output json sync "${selection[@]}" --apply --expect-plan "$DIGEST"
```

`upgrade=project-update` 只处理选中项目的实际目标，原全局记录仍未绑定。独立项目及项目副本都可各自替换选中的文件条目，无需先核实另一项目的包。两个不同路径的 local 段同时含有同包名、同名服务时，旧归属仍有歧义。遇到竞争归属、文件别名或已记录目标漂移时停下核查。

确认前逐行核对 `management` 的名称、范围、存储和目标。原生 sync、reconcile 及对应 MCP 工具实际替换的新目标会持续受管，后续可自动更新，移除声明后可自动退役。`keep`、补录身份和旧 `project_updates` 观察记录都不新增权限。私有备份可以辅助核查，不能单独证明创建权。

替换后，`project_receipts` 按项目 ID 隔离保存写入证据。后续在同范围、同存储预览正常维护，去掉替换参数。只安装项目条目时无需全局包，之后仍可单独用 `--verify-legacy` 核实原记录。替换项目 Skill 时，两次命令都将 MCP 选择换成 `--scope project --only skills --replace-skills`。回读安装后的链接或目录，核对恢复目录中的原件。未变化的相对链接会随源变化，创建权不明时继续由用户管理。

### 完整安装后首次按类型更新

先核对预览的 `operations`。若项目声明改变，运行时在临时目录按 6.17 的导出规则核对安装包指纹（只安装了 Skill 时，未安装的 MCP 部分也要能复算原指纹），另行检查项目身份、链接和实际配置。指纹只能检查内容一致性，不能证明创建者。旧包已手改、缺文件、项目身份冲突或旧部分安装无法核实时，保留原件并核对可信备份。

- `upgrade=verified` 可按原范围用 `--only skills` 更新受管链接对应的包内容，或用 `--only mcp` 处理服务。未选类型继续使用已安装的内容。若目标是未决个人条目，仍须在对应类型的预览中逐项确认替换。
- 全局包缺少项目身份证据时，`--replace` 和分类型替换选项都不能授权绑定。核实可信历史后，用原选择加 `--verify-legacy` 预览并确认。只有 `upgrade-state` 时仅补录记录，`content_matches=false` 表示选中的更新尚未执行。随后去掉 `--verify-legacy`，按所需类型重新预览，再用新摘要确认。不要沿用补录的摘要。
- 原项目独立条目可先按上节定向更新，无需申请全局包归属。对已核实项目中的缺失项，按[旧记录中无法核实的条目](#旧记录中无法核实的条目)单独授权重装。

默认范围下，`--replace-mcp` 可定向更新可核实的 local 或 file 项目条目，不绑定全局包。`operations` 中有 `conflict-project-mcp` 时仍须传入已审摘要。部分写入时 `applied=true` 与 `complete=false` 同时出现。需要完成全局部分时，另行核实原包身份，按原选择预览包更新。只需项目维护时选 `--scope project`。

项目启动器命令可能未变，但用户包中的运行配置已过时。`pending` 中的 `carrier-update` 表示该启动器仍待处理，本次不发布用户包。先核实原项目，另行预览包含 MCP 的包同步，完成后再检查项目。检查通过或写入完成均不能证明运行中的会话已加载。

### 同一个项目中的两处 MCP

`--project-store file` 只选择项目的 `.mcp.json`，`local` 只选择本机配置中该项目的段。切换选择不迁移或删除原位置。两处同名服务分别预览、更新和退役。检查报告同时核对已记录的文件条目。迁移或去重时核对源、保留项和实际目标。

`scopes.project_entries` 按存储和名称记录摘要，`installation` 保存对应写入证据。旧的 `mcps` 与 `project_hashes` 投影只展示一个项目位置，两处都有时展示 local。6.17 可读取投影，写回会丢失新证据。回退前保留归属文件和两处配置的私有备份，避免交替使用新旧版本写入。

切换写入版本前暂停并发修改，私下成套备份两处配置、归属记录、包与链接，核对权限与本机覆盖值。独立启动的旧版仍可能覆盖状态。若已写回，保留后续改动，按位置逐项比对备份。只有确认不丢失后续修改时才成套恢复。否则保留未决对象，核实原范围，逐项重新审阅必要替换。不要把本机认证写进项目文件。

不同包使用同名用户 Skill 时，明确替换只改预览列出的链接，原链接进入恢复目录，原包和其他项目记录保留。旧记录中的同名条目不能退役新链接。存在重复声明或无法核实的旧链接归属时，先核实原件和私有备份。
