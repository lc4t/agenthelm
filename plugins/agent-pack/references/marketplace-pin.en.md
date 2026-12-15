# Codex marketplace pins and plugin updates

[中文](marketplace-pin.md)

**Check the marketplace ref and each installed plugin version separately.** Refreshing a marketplace pinned to `v6.15.0` can follow that ref even when the target release is `v6.16.0`. Compare each installed plugin with its own target version.

## Manual checks

1. Run `agenthelm check --client codex --refresh` for release information and `agenthelm update --client codex --only plugins` for a preview. Stop here if you intend to keep the old pin.
2. Consult local help and the [Codex command reference](https://developers.openai.com/codex/cli/reference/#codex-plugin-marketplace). Check the root with `codex plugin marketplace list` and installations with `codex plugin list`. Keep configuration and output containing credentials private.
3. Before changing a ref manually, record the original source, ref and installed plugins. Back up your configuration and any data you need to keep. Check recovery instructions for your client version. For a new marketplace use `codex plugin marketplace add lc4t/agenthelm --ref <target-release-tag>`. For an existing marketplace, verify how your version changes refs and how removal affects caches and installations. Keep the marketplace intact if unsure. The macOS observation in [#238](https://github.com/lc4t/agenthelm/issues/238) covers one environment with an unconfirmed client version.
4. After a manual change, check both lists again and run `agenthelm check --client codex --refresh`. If a plugin is still behind, consult local help to see whether you need to add it separately. agenthelm never rebinds the marketplace automatically.

## Output and evidence

Explicit `check --output json` uses `install_state.clients.codex.market_pin`. Preview and apply report the same pre-update evidence in `steps[].market_pin`. Without confirmed drift, check retains `null` and update omits the field. This leaves `summary`, `--strict`, session hooks, fingerprints, doctor and route checks unchanged.

- Marketplace fields include `scope=user`, `file=config.toml`, `reason=marketplace-tag-behind`, `ref`, `target` and `at_target=false`. Each entry in `plugins[]` lists `plugin/installed/target`. See `next` for manual checks.
- `update --apply` keeps the existing client upgrade step. With a confirmed pin, `ref_after` records the ref checked again after execution or `null` if unknown. Read each plugin's `changes[].before/after/target/changed`. Success requires exit 0 and every plugin reaching its target or exceeding a stable target. If all versions stay unchanged below target, the status is `unchanged`. Partial success, changes below target, loss of version evidence or a command failure yield `failed`. Both return overall exit 1. The client exit code and individual readbacks remain visible. Other clients run independently.
- Only existing release information from default sources qualifies. The configured ref must look like a stable release tag `vX.Y.Z` older than `release.tag`, with at least one managed plugin behind. This follows repository naming conventions without resolving same-named remote branches. Missing targets, stale fallback, offline mode, local or custom sources, branch names, commit hashes, release candidates, matching and newer versions do not establish drift.
- The [Codex rust-v0.135.0 upgrade implementation](https://github.com/openai/codex/blob/rust-v0.135.0/codex-rs/core-plugins/src/marketplace_upgrade.rs#L105-L240) reads user configuration. Under `CODEX_HOME` (default `~/.codex`), compare `ref/last_revision` in [config.toml](https://github.com/openai/codex/blob/rust-v0.135.0/codex-rs/config/src/marketplace_edit.rs#L100-L116) under `[marketplaces.agenthelm]` with `ref_name/revision` in the [installation snapshot](https://github.com/openai/codex/blob/rust-v0.135.0/codex-rs/core-plugins/src/marketplace_upgrade/activation.rs#L10-L20) at `.tmp/marketplaces/agenthelm/.codex-marketplace-install.json`. Both must agree on the official Git source with no sparse paths. Verify `plugins/cache/agenthelm/<plugin>/<version>/plugin.json` against the [plugin cache layout](https://github.com/openai/codex/blob/rust-v0.135.0/codex-rs/core-plugins/src/store.rs#L16-L95). Links, corrupt or incomplete data and unconfirmed layouts provide insufficient evidence. Cache versions cannot prove what a session has loaded.

## Release candidate checks

Verify refresh from an old pin, manual rebinding, cache retention, plugin versions and recovery separately for each Codex version. Record the operating system, client version, refs and individual plugin versions before and after. Evaluate automatic rebinding separately and keep #238 open.
