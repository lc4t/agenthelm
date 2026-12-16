# WF、Project 和 Assets 文件查找

[English](wf-compatibility.en.md)

**`runtime/wf.py` 继续可用。** 普通目录可以直接运行 `python3 runtime/wf.py --project <目录> 报告`。没有 Project Profile（项目配置）时，WF 和 Assets 默认只扫描该目录的 `cases/`。项目自有工具、旧版目录和既有脚本都可以保留原入口。用户级运行时不提供独立的 `wf` 命令。

已有兼容 Profile 的项目可以先在项目内试用以下命令。确认路径、版本顺序、平台动作和脚本输出都符合预期后，再迁移对应操作。

```bash
agenthelm project find 报告 --type md --kind deliverable
agenthelm project p 1
agenthelm project v 1
agenthelm project r 1 --depth 2
```

`p 1` 在文本模式下只输出一行绝对路径。`v 1` 按台账顺序列出当前组的版本。`r 1` 查看引用来源，第二层会继续追溯谁引用了第一层的文件。

## 命令对照

下表省略各列的命令前缀。WF 用 `python3 runtime/wf.py`，Project 用 `agenthelm project`，Assets 用 `python3 runtime/assets.py`。三者都可用 `--project <目录>` 指定根目录。Project 也可直接运行 `python3 runtime/project_cli.py`。

| WF | Project | Assets |
|---|---|---|
| `报告 9月1号` | `find 报告 9月1号` | `find 报告 9月1号` |
| `ext:md in:a` | `find --type md --in a` | `find --ext md --in a` |
| `kind:draft` | `find --kind draft` | `find --kind draft` |
| `-o 报告` | `find -o 报告` | 只查找 |
| `-f 报告` | `find -f 报告` | 只查找 |
| `-c 报告` | `find -c 报告` | 只查找 |
| `o 1`、`f 1`、`c 1` | 同左，打开、显示、复制 | 无序号动作 |
| `p 1`、`v 1` | 同左，路径、版本 | 查找结果含版本 |
| `r 1 2` 或 `refs 1 2` | `r 1 --depth 2` | 按路径查询 |
| `refs 路径 2` | `refs 路径 --depth 2` | `refs 路径 --depth 2` |
| `recent 15` | `recent --limit 15` | `recent --limit 15` |
| `cases 词` | 保留 WF 或 Assets | `cases 词` |
| `check --output json` | 保留 WF 或 Assets | `check --output json` |
| `rebuild` | `fix rebuild-index --apply` | `rebuild --force` |
| 索引状态用 Assets | 索引状态用 Assets | `status` |
| 正文查找用 Assets | 正文查找用 Assets | `find 词 --content` |

- **首项与最近改动**。查找按匹配得分、文件角色和事项状态等排序。组内先看显式版本号和文件名末尾日期，再看修改时间。`-o` 打开排名第一组的首项。`recent` 按修改时间取最多 400 个交付物、草稿和项目文件，再分组，默认返回 15 组。两者都不记录访问历史。
- **路径与序号**。`project open 1` 和 `project refs 1` 仍把 `1` 当路径。序号用 `project o 1` 和 `project r 1`。WF 和 Project 查找菜单均支持 `o1/f1/c1/p1/v1/r1`。Project 菜单可用 `r1 --depth 2` 查看二层引用。
- **平台**。WF 在 macOS 调用 `open`、`open -R`、`pbcopy`，其他系统或命令缺失时打印路径。Project 在 Linux 也会尝试系统命令，`AGENTHELM_OPEN=print` 可跳过执行并显示说明。依赖其他平台只打印路径的脚本可继续用 WF，或明确使用 `p`。
- **机器输出**。WF 和 Project 的 `-o/-f/-c` 配合 `--output json` 只查询。Project 新增的 `o/f/c` 在 JSON 模式仅返回目标，`executed` 为 `false`。原有 `project find --open N/--reveal N/--copy N` 以及 `project open` 在 JSON 模式仍会尝试动作。WF 的 JSON 模式保留原有查找语法，除 `r/refs` 外的字母加数字仍作搜索词。要按序号读取结构化路径或版本，用 `agenthelm project p 1 --output json` 或 `v 1`，读取 `data`。
- **引用和巡检**。Project 保留 `inbound`、`outbound`、`affected`，新增 `inbound_details`（含 `via`、`depth`）和 `outbound_details`。深度用于入向追溯。自有事项工具可改变 `progress` 的数据源，`cases` 仍按台账列出 Case。`health` 只给摘要。完整报告用 WF 或 Assets 的 `check --output json`，含认领层级、断链、重复、上游更新、未跟踪和跳过项。Assets 的 `--limit` 控制样例数。

## 序号有效期与缓存

真实项目的 Project 查找（含菜单）与 WF 共用最近一次查找或最近改动的结果。文本和 JSON 都会更新序号。Assets 独立命令不写序号。演示模式不读写真实序号。两个终端交替查找时，新命令使用最后写入的结果。菜单会记住本次显示的批次，回到首页直接输入 `p1` 或再次进入查找页时仍会核验。另一终端即使写入相同列表也需重新查找。退出并重新进入菜单，可使用最新有效序号。

序号保存在项目外的 `$XDG_CACHE_HOME/agenthelm/assets/v3-<根目录摘要>/wf-last.json`，默认缓存根为 `~/.cache`。查询可刷新同目录的 SQLite 台账。序号文件只存一批结果的路径、名称、标题、修改时间、版本和校验信息。查找与序号操作均不写项目文件。

- 有效期 24 小时，从保存时算起。空结果会清空旧序号，显式空白关键词或缺少条件的首项快捷操作会报用法错误。Project 单独运行 `find` 仍可列出资料。
- 旧缓存缺少校验信息、项目或 Profile 改变、索引过期或重建、任一版本不可见、文件被替换时，整批序号失效。请重新查找，避免按旧位置操作其他文件。过期只影响使用，缓存文件在下次查找时替换。
- WF 关键词查找和 Project `find` 无结果时退出 1，`recent` 空列表仍退出 0。无效序号退出 1，用法错误退出 2。Project 缺 Profile 退出 4，此时可继续运行 WF 和 Assets。

## 升级和回退

- **升级**。6.18 是原计划版本号。7.0.0 待审方案将台账、锁、序号和离线页放在独立的 `v3-<根目录摘要>` 目录。摘要取规范项目绝对路径的 SHA-256 前 16 个十六进制字符。6.17 的 v2 台账和早期开发版的 v3 台账都使用无前缀的摘要目录。新旧目录分别用于查询和重建。旧序号不导入，第一次请重新查找。收录选择仍在独立的状态目录。
- **旧缓存**。静态首页、预览、取消和普通查找都保留旧目录。旧 WF 仍能读取它自己留下的序号。关闭旧进程后，确认当前范围，在使用独立 v3 缓存目录的新版中运行 `agenthelm project graph build --exclude-private` 预览，加 `--apply` 确认。需保留私密资料时改用 `--index-private`。显式选择才尝试清理本项目的旧台账和序号。目录须在项目和 Git 工作区外，锁、文件归属及库内项目路径必须可核实。v2 不管理 HTML，另存页面和已打开内容不受影响。
- **早期开发版**。还要检查无前缀目录中的 v3 缓存。即使 6.17 的查询报告 `index-incompatible`，旧 WF 仍可单独读取序号，重建也可复用文件路径和哈希。请勿将新版缓存移入旧目录。显式选择范围时，仅清理能核实归属的旧缓存。无标记的旧 `graph.html` 或范围摘要不符的 v3 序号会使整个旧目录保留，返回 `unverified`。这不影响独立新目录建库。回退前检查旧目录，旧 WF 仍可能读到其中的序号。若当前目录也有无法核实的文件，按[缓存恢复说明](asset-graph.md#缓存与离线页)处理。
- **收录选择丢失**。新目录尚无台账且选择文件缺失时，会只读检查旧库的格式和项目策略元数据。旧 v3 已明确选择包含或排除，或无法安全核实时，先停止并提示重新选择。旧 v2 和真正首次使用保留原有检索范围。
- **核对**。先确认重建的台账可读且符合本次选择，再尝试清理。Project 命令查看 JSON 的 `data.legacy_cache`，失败时看 `error.legacy_cache`。Assets 显式选择查看顶层 `legacy_cache`。取值有 `absent`（未发现旧状态）、`not-run`（重建或读回失败，未清理）、`unverified`（无法确认）、`partial`（部分清理）和 `retired`（已核实的旧产物清理完毕，保留锁）。`legacy_files` 逐项标示 `removed`、`preserved`、`absent`、`changed`、`failed` 或 `unverified`，空对象表示没有可报告的核验明细。
- **恢复旧缓存清理**。处理未完成时不要依赖旧序号或页面。检查相应目录、权限、进程占用和文件归属。仅锁被占用或暂时写入失败时，解除占用或故障后再次确认收录范围。旧库最后清理，便于重试。已保存的新选择可能在重建失败后保留。其他设备、项目路径或缓存根需分别核实。
- **回退前**。确认实际加载的宿主和项目插件，以及旧进程能访问的源文件。6.17 可以直接从源文件重新生成自己的台账和序号，无法执行新版排除选择和禁读规则。若仍需限制，使用文件系统权限隔离受限源文件，或让旧版仅访问另备的可共享资料。分开缓存无法限制旧程序的源文件访问。
- **恢复**。切回配套的新版宿主和插件，核对项目配置及 `agenthelm project graph` 显示的收录范围，重新确认选择并重建。核对结果后重新查找并导出，旧进程重扫过的缓存也需再次检查。
