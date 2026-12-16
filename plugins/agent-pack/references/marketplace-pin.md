# Codex 市场固定标签与插件更新

[English](marketplace-pin.en.md)

**先核对市场引用，再核对每个插件的版本。** 例如市场固定在 `v6.15.0`，目标发布标签是 `v6.16.0`，刷新市场仍可能沿用旧引用。插件有独立的版本号，判断是否更新要比较各自的已装版本与目标版本。

## 用户核查

1. 运行 `agenthelm check --client codex --refresh` 获取当前发布信息，用 `agenthelm update --client codex --only plugins` 预览。检查是否有意固定旧版。若要保留旧版，可停止操作。
2. 按本机 [Codex 命令行帮助](https://developers.openai.com/codex/cli/reference/#codex-plugin-marketplace)，用 `codex plugin marketplace list` 核对市场根目录，用 `codex plugin list` 核对已装插件。只在本机查看来源与配置，避免粘贴含凭据的输出。
3. 要手动换绑时，先记录原来源、引用和已装插件，备份配置与需要保留的数据，核对当前客户端的恢复方式。首次添加市场可用 `codex plugin marketplace add lc4t/agenthelm --ref <目标发布标签>`。已有同名市场时，先确认当前版本如何更换引用以及移除对缓存和已装插件的影响。无法确认就保留原市场。[#238](https://github.com/lc4t/agenthelm/issues/238) 的 macOS 实测只覆盖报告者的环境，客户端版本未确认。
4. 手动调整后重新检查市场与插件清单，再运行 `agenthelm check --client codex --refresh`。若某插件仍旧，按该版本帮助核对是否须单独添加该插件。agenthelm 不自动重新绑定市场。

## 输出与判断依据

显式 `check --output json` 复用 `install_state.clients.codex.market_pin`，更新预览和执行结果在 `steps[].market_pin` 返回相同的更新前证据。只在确认差异时填充，检查无证据时保留 `null`，更新步骤省略该字段。它不影响 `summary`、`--strict`、会话钩子、指纹、doctor 或路由检查。

- `scope=user`、`file=config.toml`、`reason=marketplace-tag-behind`、`ref`、`target`、`at_target=false` 描述市场。`plugins[]` 中的 `plugin/installed/target` 描述插件，`next` 提供人工核查路径。
- `update --apply` 沿用已有客户端升级步骤。若有上述诊断，执行后重新核对的市场引用记为 `ref_after`，无法确认时为 `null`。插件读回见 `changes[].before/after/target/changed`。命令退出 0 且所有插件达到目标或高于稳定目标才算成功。仍落后且全无变化时为 `unchanged`，仅部分成功、版本变化但未达标、更新后丢失版本证据或命令失败时为 `failed`，整体退出 1。保留客户端退出码和各插件读回，其他客户端独立执行。
- 仅使用已有默认来源的有效发布数据，比较 `release.tag` 与旧的 `vX.Y.Z` 形式引用，另要求至少一个受管插件落后。标签形式按本仓库发布约定识别，不联网解析同名分支。缺少目标、过期回退、离线、本地源、自定义源、分支名、提交哈希、候选版、已匹配或更高版本均不据此报警。
- 依据 Codex [rust-v0.135.0 升级实现](https://github.com/openai/codex/blob/rust-v0.135.0/codex-rs/core-plugins/src/marketplace_upgrade.rs#L105-L240)，升级读取用户配置。以 `CODEX_HOME`（默认 `~/.codex`）为根，核对 [config.toml](https://github.com/openai/codex/blob/rust-v0.135.0/codex-rs/config/src/marketplace_edit.rs#L100-L116) 中 `[marketplaces.agenthelm]` 的 `ref/last_revision` 与 [安装快照](https://github.com/openai/codex/blob/rust-v0.135.0/codex-rs/core-plugins/src/marketplace_upgrade/activation.rs#L10-L20) `.tmp/marketplaces/agenthelm/.codex-marketplace-install.json` 的 `ref_name/revision`。两边必须一致，都是官方 Git 来源且无稀疏路径。按[插件缓存布局](https://github.com/openai/codex/blob/rust-v0.135.0/codex-rs/core-plugins/src/store.rs#L16-L95) 核对 `plugins/cache/agenthelm/<插件>/<版本>/plugin.json`。链接、损坏、缺字段及未确认的布局均按证据不足处理。缓存版本不证明当前会话已加载。

## 候选版实机验收

按 Codex 版本分别验证固定旧标签后的刷新、手动换绑、缓存保留、插件实际版本与恢复。记录系统、客户端版本、前后引用及逐插件读回。自动换绑另行评估，#238 保留开放。
