# 台账收录选择与图索引

[English](asset-graph.en.md)

## 本机收录选择

运行 `./menu graph` 或 `agenthelm project graph`，也可以在首页按 `g`。选 1 后，1 包含私密资料，2 排除，输入 yes 保存并强制重建，回车取消。健康台账也能重建。直接进入 graph 不运行项目事项工具，选择页只读本机策略。策略先于重建保存，失败后请重看策略。非终端运行 graph 显示当前选择。

- 菜单以预览时发现的项目为准。配置消失、项目目录被替换、链接改指或收录选择变化时，确认会停止，保留台账、页面和序号。重新进入并确认项目后再预览。直接执行已授权的重建仍会按归属核验结果处理失效的派生文件。
- 首页菜单 5 输入 `1` 只预览重建索引，回车取消。输入 `check` 才执行完整检查并选择其他维护项，可能运行项目工具、联网或刷新缓存。当前进程一旦发现收录选择损坏，恢复原文件或撤销修改后也要重新查找。只读检查不写失效标记，未观察到拒绝的其他进程不受此标记约束。
- 2–6 查询图谱，可能按当前范围自动刷新。仅本次展开已收录的私密元数据，在序号前加 +。7 导出脱敏 HTML，8 重新导出并打开。图谱不写查找序号。
- `./menu graph build --exclude-private` 预览。加 `--apply` 保存并重建，改用 `--index-private` 可包含私密资料。原有自动刷新及未指定时的兼容行为不变。
- 查找页可输入 `p 1`、`r1 --depth 2`。真实项目用文件名或标题中的日期（如 2026-10-01 或 1001）。演示还会匹配修改时间和月份，真实项目不提供月份筛选。最近改动按修改时间，查找不记录访问。
- 查找菜单和 `wf` 的序号只对应当时显示的那批结果。另一终端重新查找（即使结果相同）、重建台账或修改文件后，请重新查找再使用 `o/f/c/p/v/r`。新开的命令仍可共用最近一次有效的序号。

下列命令在插件目录运行。

```sh
python3 runtime/assets.py --project "$project" status --output json
python3 runtime/assets.py --project "$project" rebuild --exclude-private
python3 runtime/assets.py --project "$project" rebuild --index-private
```

两个构建选项互斥。最后一条命令会将上一条的排除选择改为收录。Python 调用为 `assets.rebuild(project, private_mode="exclude")` 或 `"include"`，省略参数时沿用选择。另加 `force=True` 或 `--force` 可强制重建。

| `private_mode` | 人用台账 | 图新增来源 |
| --- | --- | --- |
| `legacy` 未选 | 保留原范围内的私密事项 | 无 |
| `exclude` 排除 | 只收录可共享资料 | 仅可共享记录 |
| `include` 收录 | 可查本机私密资料 | 含受限记录 |

- 状态文件为 `$XDG_STATE_HOME/agenthelm/assets/<项目摘要>.json`，缺省基目录是 `~/.local/state`。摘要取规范项目绝对路径的 SHA-256 前 16 个十六进制字符。换项目路径会得到独立选择。选择先于扫描原子写入，重建失败仍沿用此次选择。清除 SQLite 不清除选择。状态文件损坏或已有显式模式的库缺失选择时，需要重新显式选择。
- 只读输入来自[台账原有扫描根](case-workspaces.md#交付物台账与-wf-查找官方样例)。显式选择后，图额外读取内置 `memory.root/MEM-*.md` 和项目 `sop.root/*/SOP.md` 的文件头，根目录缺省为 `memory`、`sops`。这些额外记录不扩展 `wf` 或 `find`。不读取用户级流程，不调用项目命令，不访问项目自有记忆库或声明的项目相对 Case 状态索引。项目声明 Case 命令后，仍按原契约只读扫描根内的 CASE.md。
- 所有模式先剪去 `privacy.forbidden_default_reads`、根目录 `private/`、链接、多硬链接文件和未下载占位项。相对路径按 Unicode 规范化并忽略大小写比较。禁读清单畸形时停止扫描。若 CASE.md 禁读，跳过整个 Case。项目配置本身是识别策略的必要输入。
- Case、记忆、流程缺少敏感度时记作 `unknown`。结构不合法或重复声明分别记作 `malformed`、`conflict`。这些状态和 `local-only` 都按受限处理。原生记忆和流程未写敏感度时也遵循该规则。普通文档继承 Case 设置，额外资料根的普通文件默认共享，Markdown 文件头可收紧。排除时最多只解析 64 KiB 文件头，私密 Case 不进入子目录。为防止断链反推出标题，排除模式省略未解析的裸 wikilink 标题。可从 `status.classification` 查阅分类计数。
- 项目配置、记忆参数和本机收录选择中的 JSON 对象不允许重复键，即使两个值相同也会拒绝。先合并禁读清单并修复配置。选择文件损坏时可明确选择范围并重建。修改选择文件后，旧序号失效。首页无法确认记忆摘要路径时不读取图谱。
- 未选择时只对原扫描范围内的记录识别身份。记忆与流程根可以相同，也可以落在资料根内。记录缺少敏感度时默认隐藏，即使声明共享也无法解除所属私密 Case 的限制。人用台账仍可搜索原范围内的记录。共享元数据和引用会过滤受限记录的路径、名称和可从分类文件头识别的编号，即使编号与文件名不同。排除时仅用这些信息过滤引用，不保存原编号。首页无法确认分类时隐藏图谱统计。
- 中文中紧邻受限编号的引用也会脱敏，如“参见MEM-0001更新”。编号后仍有英文字母、数字、下划线或连字符时按不同编号处理。路径本身暴露受限编号时，默认图谱隐藏对应节点详情，排除模式不收录该路径。
- 不同 Case 或资料目录可以各自拥有 `docs/report.md`。图谱用本项目内的完整来源路径标识文档。另一份同名私密文件不影响共享文档的编号、标题和归属边。禁读路径和受限编号仍然生效。
- 正文、摘要、标签和别名中的同名引用仍按受限文本检查。能唯一定位到已登记共享文件的链接可以保留关系，证据中有歧义的原文会隐藏。旧规则生成的台账会显示过期，只读查看保留旧文件。刷新台账后重新查找并导出离线页。
- 名称以 `.icloud` 结尾（不区分大小写）或带系统未下载标记的文件及目录在枚举时跳过，相关引用不列为断链。旧规则的索引需刷新，刷新后请重新查找并重新导出离线页。
- `find --content` 是既有本机人用正文匹配入口。图只检索元数据。选择收录不提供正文读取授权。SQLite 是本机可重建派生数据，包含模式下可能含明文私密元数据，不能直接交给 Agent 或页面。

## 图读取接口

```python
import assets

project = assets.Project(root)  # pathlib.Path
graph = assets.graph_snapshot(project)
hits = assets.graph_snapshot(project, terms=["季度", "review"], kind="document",
                             sensitivity="shared", time_field="updated_at", since="2026-01-01")
```

读取返回 `nodes`、`edges`、`visibility`、`private_mode`、`fingerprint`、`cache_key` 和 `search_backend`。路径和证据只在允许时返回。搜索条件求交，结果只含两端都命中的边。需要邻接关系时使用完整快照。

- `visibility=default` 下受限节点只有不透明的 `node_id`、`kind`、`status`、`sensitivity`。与之相连的边不返回 `evidence_raw`。关键词和时间过滤不匹配隐藏字段。只有用户另行授权后，调用方才可传 `include_private=True` 展开已收录元数据。此参数不改变收录选择，不恢复已排除内容。
- `kind`、`status`、`sensitivity` 精确匹配。时间字段支持 `observed_at`、`recorded_at`、`verified_at`、`review_after` 和缺省的 `updated_at`。`since`、`until` 含端点，纯日期结束值覆盖当天，无时区按 UTC 处理。FTS5（Full-Text Search 5，全文检索扩展）索引编号、标题、结构化摘要、标签、别名及中文双字。单字和混合符号走子串匹配。SQLite 缺少扩展时 `search_backend=scan`，可用相同接口。
- SQLite v3 保留 `containers/files/edges/broken`。新增 `graph_nodes`、`graph_edges`、`fts_nodes`。节点为 `case:` 和 `container:` 容器、`doc:` 文档、`mem:` 记忆、`sop:` 流程及 `topic:` 标签。Case 记录本身映射到容器。可选 `work.case.id_pattern` 例如 `^REQ-[0-9]+$`，仅对已知编号做完整匹配。命中时优先采用记录的 `id`，否则沿用目录编号。
- `contains` 来自目录，`declares_deliverable`、`declares_evidence` 来自声明，`links_to`、`mentions_case` 来自引用。`sources` 和 `supported_by` 生成 `supported_by`，替代和冲突仅按显式 `supersedes`、`conflicts_with` 字段建立。`tagged_as` 来自显式标签。按起点、终点、关系、证据类型和原文去重。`origin` 区分声明和确定性提取，路径前缀或文件名猜测等另标 `inferred=1`，不写回项目。

## 缓存与离线页

静态首页、收录预览、单独预览 `fix rebuild-index` 和取消均不清理缓存或运行外部程序。状态检查和 `--no-refresh` 遇到过期图谱时拒用旧结果，保留磁盘文件。只有确认重建或重新导出后才更新受管文件。若项目配置解析失败，已确认的重建或导出会尝试清除本项目受管页面和序号。目录、锁或台账归属无法核实时保留文件。请修复配置和缓存权限后重建并重新导出，勿直接打开旧页面。

重建、查找写入序号和导出共用缓存归属检查。工具只新建缺失的专用目录。已有目录须为本人私有，目录权限为 `0700`，文件为 `0600`。先核对锁、库结构、项目路径和派生物，再写入。新缓存还把文件身份和校验值绑定到项目、目录、锁和库。早期 v3 序号必须与项目根、配置、原库和台账记录相符。旧页面没有归属校验标记时，即使节点和页面内容完全相同，也不能确认来源。工具保留该目录及其中的文件，不打开旧页或给它补标记。空查询不再写入空列表。旧的空列表、同名文件、损坏库、未知格式、链接和异常权限均可能阻止自动刷新。工具不代改权限或删除无法核实的文件。

出现 `state-unsafe` 时，先停止相关读写，确认缓存根、项目摘要和文件归属。确认可安全移动后，将该项目的整个缓存目录保留到独立的私有位置，勿覆盖备份或移动源资料。重新核对收录选择，显式重建，再查找和导出。未确认归属的内容留在原处。锁只约束配合的写入者。逐项复核能发现替换和修改，最后一次检查与文件操作之间仍有竞争窗口。请暂停同步后再处理冲突。

当前策略、收录选择、解析规则、项目和文件清单参与指纹。新版按需从项目重新建库，不导入旧版 v2 缓存。更新收录选择和降级前请看[升级和回退](wf-compatibility.md#升级和回退)。无变化时返回 `action=no-op`。图调用 `refresh=False` 仍检查指纹，遇到过期快照抛出 `AssetError`，不得回退到旧结果。只有旧人用 `legacy --no-refresh` 允许在已有行和策略未变时忽略新增文件。

离线页仅可复用默认完整快照。每次先调用 `graph_snapshot`，核对 `cache_key`（指纹与授权视图）及页面自身的格式版本。受管页面位置为 `project.state_dir() / assets.GRAPH_EXPORT_NAME`。重建时同时作废该文件与 `wf-last.json`。授权视图不落入默认缓存。项目外另存副本及已打开的浏览器内容无法由索引撤回。

## 五项离线查询

在项目目录下运行，也可用全局选项 `--project <目录>`。未找到 Project Profile（项目配置）时沿用台账默认根。命令只检查入口兼容性并读取台账，不启动项目事项列表、工具或外部服务。默认核对并刷新项目外缓存，`--no-refresh` 只接受有效的现有快照。查询不设置收录策略，不分配或覆盖查找序号。策略、规则、文件或台账变化后，旧序号可能失效，需要重新查找。

```sh
agenthelm project graph overview --output json
agenthelm project graph search 季度 --kind document --status active --sensitivity shared --updated-after 2026-01-01 --limit 10
agenthelm project graph neighbors case:REQ-1 mem:MEM-b --depth 2 --direction out --relations contains,supported_by
agenthelm project graph lineage mem:MEM-b --output json
agenthelm project graph path case:REQ-1 sop:check --output json
```

需要减少重复输出时，在这五个查询后加 `--compact`。检索保留标题，文档编号 `doc:` 后就是来源路径。邻域、溯源和路径用本次结果的序号标记边的起点与终点，保留方向、证据类型、推断标记和节点核实时点。后续查询请用完整编号。概览只列汇总。查看枢纽、原始证据或深度时去掉此选项。截断提示仍然有效，不能据此断言结果完整。`--output json` 不受影响。

先看概览，检索出实际 `node_id` 后再查邻域、证据链或路径。JSON（JavaScript Object Notation，JavaScript 对象表示法）使用 Project 的统一外层，查询结果在 `data`，含 `operation`、`visibility`、`private_mode`、`cache_key`、`search_backend`、`outcome` 和 `truncated`。省略 `--output json` 输出人读文本。

- **overview** 按类型计数，列出可见 Case 的状态分布、不同相邻节点数最多的枢纽、已到复核时间和存在显式冲突的记忆、可见来源的断链数。隐藏的容器不推测子类。时间按 UTC（Coordinated Universal Time，协调世界时）比较。三份示例列表各最多 5 项，概览约 4 KiB 以内。
- **search** 接受关键词或至少一个过滤条件。用同一台账的全文检索、[项目同义词](asset-synonyms.example.json)和元数据，词间求交、同义词内求并。可按 `kind`（container、document、memory、sop、topic）、`status`、`sensitivity`（shared、private）和含端点的 `updated_after` 筛选。评分采用台账文档角色分、状态分及标题和编号匹配加分，同分按节点编号排序。默认 10 项。
- **neighbors** 接受 1 至 16 个种子，默认深度 1，可选 1 至 3 跳。默认 30 个节点，包含种子。与 **path** 都支持 `--direction both|in|out`（默认双向）及逗号分隔或重复的 `--relations`。边保留原始方向、关系、证据种类、来源和推断标记。同一对节点可以有多条证据。涉及受限端点时省去原始证据，共享边的链接片段或敏感路径也会隐藏。
- **lineage** 从种子沿出边递归遍历 `supported_by`、`supersedes`、`conflicts_with`，返回可见的核实时点。环路保留边，每个节点只展开一次。
- **path** 按跳数做广度优先搜索。返回一条最短路径，`nodes` 按经过次序排列，`edges` 保留原方向。起终点相同为 0 跳。与溯源均默认最多 100 个节点。

除概览外，`--limit` 为 1 至 100，输出最多 200 条证据，结果预算 128 KiB。一次查询最多处理 10,000 个候选节点和 50,000 条边。路径最多访问 4,096 个节点，遍历最多检查 20,000 个邻接项。列表裁剪时 `truncated=true`，路径可只返回前缀。图或遍历超限时 `outcome=graph_limit|traversal_limit`，不得解读为无路径。空检索为 `empty`，确认无路径为 `no_path`。这些状态退出码为 1。未知或不可见节点也退出 1，返回 `error.code=not-found`。参数错误、接口不兼容和台账不可用分别退出 2、3、4。

## Python 接口与授权

```python
import graph_query as graph

summary = graph.overview(project)
hits = graph.search(project, "季度", kind="document", limit=10)
near = graph.neighbors(project, ["case:REQ-1"], depth=2, direction="out", relations=["contains"])
history = graph.lineage(project, "mem:MEM-b")
route = graph.path(project, "case:REQ-1", "sop:check")
```

对已单独获准且已经读入本机的文本，可按来源合并回读结果。下面的 `text` 是一份获准文本，`label` 是允许展示的来源名。把同一文件的多个查询词一起传入。同一行命中多次只返回一次，不同行保留各自行号和全文。查引用可传入已获准的完整路径或明确编号，作为同一行还须命中的字面量。省略 `references` 只匹配查询词，空列表不返回任何行。短名称或重名可能误命中，相对链接也可能漏掉，须核对原文。图查询不会自动回读正文。此函数不打开文件、不授权也不脱敏，发送到上下文前仍须确认内容可共享。

```python
print(label)
for number, line in graph.matching_lines(text, ["sources", "related"], references=["MEM-0021", "docs/plan.md"]):
    print(f"{number}:{line}")
```

五个函数都接受 `assets.Project`、`refresh=True` 和 `include_private=False`，返回与 CLI（Command-Line Interface，命令行接口）的 `data` 相同的字典，失败抛出 `assets.AssetError`。默认视图用 `[redacted:private]` 占位，私密标题、路径、别名、摘要与时间不参与匹配。收录过的受限节点可用 `search --sensitivity private` 查询不透明编号。只有获得用户当次授权后才传 `--include-private` 或 `include_private=True`，可继续使用该编号。单次授权不能恢复排除或禁读内容。页面使用上文完整默认快照，不能把截断结果当作完整图，也不能仅凭缓存键复用搜索、日期或授权结果。

## 单文件离线图

在项目目录运行，也可在 `project` 后传 `--project <目录>`。第一条只生成页面并返回结果。第二条额外请求系统用默认浏览器打开这一份本地文件。

```sh
agenthelm project graph view --output json
agenthelm project graph view --open --redact-private
```

- 文件固定为 `$XDG_CACHE_HOME/agenthelm/assets/v3-<项目摘要>/graph.html`，缓存基目录缺省为 `~/.cache`。缓存须位于项目和 Git 工作区之外。收录选择仍在独立的状态目录。页面使用插件自带模板和浏览器 Canvas（画布），无需联网、安装依赖或启动服务。用 `AGENTHELM_LANG=en` 或 `zh` 重新生成可切换语言。
- `--redact-private` 显式指定默认行为。页面只接受完整默认快照，拒绝 `--include-private`、`--limit` 和自定义输出位置。每次核对策略与指纹并重新生成，原子替换后再校验快照和文件内容。私密节点只有不透明编号、类型与敏感度，勾选隐藏时同时移除画布和详情里的相关边。排除模式没有这些节点或边。所有边均省去证据原文。公开字段仍可能包含用户主动写入的敏感信息，请保管好本地文件。
- 页首和各类节点总数按当前隐私范围统计，隐藏私密节点时扣除占位及相关边。断链只计共享来源，到期记忆按生成时刻计算。**符合筛选**统计折叠前的命中数，**图中显示**统计折叠后进入画布和列表的节点数。展开容器会增加显示量，匹配量保持不变。缩放、平移和列表分页都不改变计数。
- 列表右侧的**图中邻居数**和节点大小按画布中的不同相邻节点计算。详情同时列出**全部邻居**，计入被筛选或折叠的节点，始终遵守隐私开关。同一邻居的多条边只算一个邻居。关系短语以当前节点为参照，出边和入边分别说明关联方向、识别方式和依据。已知字段值随界面语言显示，自定义状态和子类型保留原文。
- 筛选中的事项状态包括所属文档，已关闭含完成和放弃。时间滑块采用 `updated_at` 标注的日期，设定起点后无日期的节点不参与。搜索在本页按公开元数据做子串求交。详情的入边和出边保留其他筛选条件之外的关联，点击可跳到目标并恢复所需筛选范围。
- 超过 1,500 个节点时默认按容器折叠文档。选择容器展开，搜索可直接定位已折叠文档。可切换分组和力导向布局，拖动节点或空白处，滚轮或加减按钮缩放。聚焦画布后用方向键选择、回车查看、Esc 取消，窄屏用顶部标签切换。可复制有效的项目相对路径，在可信本地编辑器内打开。浏览器拒绝访问剪贴板时可手动复制。页面不打开项目文件或执行其中的链接。
- Python 调用 `graph_view.export(project, open_browser=False, redact_private=True)` 返回与命令行 `data` 相同的字典，含 `operation=view`、`path`、`cache_key`、`visibility=default`、`private_mode`、`generated_at`、`node_count`、`edge_count`、`broken_count`、`due_count`、`redacted_count`、`aggregated`、`truncated=false`、`opened` 和 `outcome`。成功含空图退出 0。仅打开失败时退出 1，`outcome=open_failed`，仍可手动打开本次文件。`opened=true` 只表示系统接受打开请求。参数错误、入口不兼容、导出失败分别退出 2、3、4。导出异常为 `assets.AssetError`，不得回退打开旧文件。
