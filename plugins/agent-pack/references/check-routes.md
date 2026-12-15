# 安装与能力诊断、Opinion 路由检查

[English](check-routes.en.md)

## 显式检查

`agenthelm check --project . --client codex --output json` 沿用版本检查的客户端选择与缓存约定。新增诊断复用现有结果和本地项目校验，不增加客户端命令、网络请求或服务启动。会话钩子、指纹、更新预览均不附加诊断。

- `diagnostics` 含 `ok/issues/legacy/last_hook_error`。重复、版本不一致、缺装使本组 `ok=false`。关闭更新检查、最近钩子错误仅提示。旧安装信息无法读取时 `ok=null`。
- 项目 Profile 声明了对象类型的 `capabilities` 时，`capability_doctor` 返回项目级 `ok/issues/warnings`。PATH 上找不到命令只作提示。凭据引用沿用项目校验的权限与缺键检查，只报告键名。未声明、无法解析或校验异常时省略该组，不能据此判定通过。
- 逐项客户端差异仍在 `capabilities`。上述诊断独立于 `summary.up_to_date` 和 `--strict`。无问题时文本保持原样。
- `agenthelm doctor` 自 7.0.0 起弃用，移除版本未定。请改用 `agenthelm check` 并读取 JSON 中的 `diagnostics` 与顶层 `summary`。旧命令保留原退出码和文本 stdout，文本模式在 stderr 追加一行提示。
- 6.17.0 的 `doctor` JSON 没有 `deprecations`。自 7.0.0 起，JSON 只新增 `deprecations` 数组，提示项为 `{"id":"agenthelm-doctor","since":"7.0.0","removal":null,"use":"agenthelm check"}`。`since` 固定为首次公开提示版本，`removal` 为 JSON 空值 `null` 表示尚未确定移除版本。
- 从首次公开提示起保留旧命令两个次版本。满足迁移与兼容性要求后，才可在后续主版本另行安排移除。内部 `doctor(env, report)`、`agent_pack_config.py doctor` 及 MCP 工具 `agent_pack_doctor` 不受影响。

## 静态引用检查

`agenthelm routes check --project ./A --project ./B --client codex --output json` 读取 A 的 Opinion 规则，用 A、B 和用户级 Skill 静态清单核对。默认只检查当前目录，无需 Profile，不向上查找。默认客户端集合用于比较，显式选择的客户端也会纳入。省略 `--client` 时任一默认客户端的记录均可匹配。

| `routes[].target.status` | 含义 |
| --- | --- |
| `found` | 检查范围内存在一份可识别的静态来源 |
| `found-other-scope` | 仅在其他指定项目找到 |
| `found-other-client` | 当前范围内仅在其他客户端找到 |
| `disabled` | 对应条目或所属插件有明确停用证据 |
| `ambiguous` | 同名候选来自多个不同文件 |
| `missing` | 已检查的存储内没有匹配记录 |
| `unknown` | 读取不完整、格式异常或证据不足 |

`selected_project_id` 标识检查上下文。用户级来源的 `matches[].project_id` 为 null。共享文件按 `file_id` 去重判定歧义，各入口保留 `ref/source_id/client`。`enabled` 和 `plugin_enabled` 只反映对应设置。文件、开关、独立握手和导入记录都无法证明会话加载，`loaded` 保持 `unknown`。

`summary.warnings` 按冲突组和目标提示计数，默认退出 0。标记损坏计入 `errors`，加 `--strict` 时退出 1。项目参数无效退出 2。旧版 opinion-manager 或不可读的规则返回 `status=unknown` 和 `reason`。未识别的手写行只计入 `summary.unstructured`。结果不包含规则正文、Skill 描述或 MCP 配置。

## 停用预览的只读接口

`agenthelm_routes.route_impacts(manager, snapshot, projects, ref)` 接受宿主解析的 opinion-manager 目录、调用方已取得的静态清单、明确授权的项目目录列表和唯一的 Skill 静态引用。返回 `snapshot_id/ref/impacts/unknown_projects`。仅核对本次清单覆盖的目录，含共享文件别名。未提供、无法读取或解析不完整的相关项目列入 `unknown_projects`。空结果不能证明清单外没有依赖。调用方负责在操作前复核快照和引用。本接口不执行停用或写入。
