"""Static project graph entry. No item provider, tool discovery or menu initialization."""
from __future__ import annotations

import json

import asset_policy
import assets
import graph_query as query
import graph_view
from i18n_orchestrator import _
from project_base import EntryError, entry_section


class Preview:
    """Pin the discovered project and policies across interactive prompts."""

    def __init__(self, start, expected_root=None):
        self.start = start
        try:
            self.root = assets.project_root(start, start is not None)
            if expected_root is not None and self.root != expected_root:
                raise ValueError
            self.expected = self.identity()
        except (assets.AssetError, OSError, ValueError, RuntimeError) as exc:
            raise EntryError(_("项目或策略已变化，请重新预览"), "unavailable") from exc

    @staticmethod
    def file(path):
        try:
            info = path.lstat()
        except FileNotFoundError:
            return None
        return info.st_dev, info.st_ino, info.st_size, info.st_ctime_ns, info.st_mtime_ns

    def identity(self):
        root = assets.project_root(self.start, self.start is not None)
        if root != self.root:
            raise ValueError
        info = root.stat()
        choice = asset_policy.choice_path(root)
        return (info.st_dev, info.st_ino, self.file(root / assets.PROFILE),
                choice, self.file(choice), assets.cache_location(root))

    def current(self):
        try:
            return self.identity() == self.expected
        except (assets.AssetError, OSError, ValueError, RuntimeError):
            return False


def register(graph, shared):
    operations = graph.add_subparsers(dest="operation")
    build = operations.add_parser("build", parents=[shared], help=_("选择收录范围并重建台账（默认预览）"), allow_abbrev=False)
    mode = build.add_mutually_exclusive_group(required=True)
    mode.add_argument("--index-private", dest="private_mode", action="store_const", const="include", help=_("包含私密资料"))
    mode.add_argument("--exclude-private", dest="private_mode", action="store_const", const="exclude", help=_("排除私密资料"))
    build.add_argument("--apply", action="store_true", help=_("保存选择并重建台账"))
    view = operations.add_parser("view", parents=[shared], help=_("生成离线交互图"), allow_abbrev=False)
    view.add_argument("--open", action="store_true", help=_("生成后用系统浏览器打开离线图"))
    view.add_argument("--redact-private", action="store_true", default=True, help=_("仅显示不透明私密占位符（默认）"))
    for name, help_text in (
        ("overview", _("图概览与断链、记忆提示")),
        ("search", _("检索节点元数据")),
        ("neighbors", _("查看相邻节点和证据")),
        ("lineage", _("沿证据、替代和冲突关系溯源")),
        ("path", _("查找最短关联路径")),
    ):
        parser = operations.add_parser(name, parents=[shared], help=help_text, allow_abbrev=False)
        parser.add_argument("--include-private", action="store_true", help=_("仅本次展开已收录的私密元数据"))
        parser.add_argument("--no-refresh", dest="refresh", action="store_false", help=_("仅使用仍然有效的台账"))
        parser.add_argument("--compact", action="store_true", help=_("精简文本，保留来源和关系，JSON 输出不变"))
        if name != "overview":
            parser.add_argument("--limit", type=int, help=_("最多返回的节点数（1 至 100）"))
        if name in ("neighbors", "path"):
            parser.add_argument("--direction", choices=query.DIRECTIONS, default="both")
            parser.add_argument("--relations", action="append", default=[], help=_("关系名，逗号分隔或重复指定"))
        if name == "search":
            parser.add_argument("terms", nargs="*")
            parser.add_argument("--kind", choices=query.KINDS)
            parser.add_argument("--status")
            parser.add_argument("--sensitivity", choices=("shared", "private"))
            parser.add_argument("--updated-after", metavar="ISO_DATE")
        elif name == "neighbors":
            parser.add_argument("seeds", nargs="+", metavar="NODE")
            parser.add_argument("--depth", type=int, default=1, help=_("邻域深度（1 至 3）"))
        elif name == "lineage":
            parser.add_argument("node_id")
        elif name == "path":
            parser.add_argument("src")
            parser.add_argument("dst")


def run(args, check_api):
    if args.demo is not None or args.demo_fault is not None:
        raise EntryError(_("图查询不支持演示项目"), "unavailable")
    options = {}
    if getattr(args, "limit", None) is not None:
        options["limit"] = args.limit
    if args.operation in ("neighbors", "path"):
        options.update(direction=args.direction, relations=[r.strip() for group in args.relations
                                                           for r in group.split(",")])
    started = False
    try:
        project = assets.Project.discover(args.project, explicit=args.project is not None)
        check_api(entry_section(project.profile)["api"])
        if args.operation in (None, "build"):
            try:
                mode = assets.collection_mode(project.root)
            except assets.AssetError as exc:
                if exc.code not in ("choice-invalid", "choice-missing"):
                    raise
                mode = "invalid"
            result = {"operation": args.operation or "policy", "outcome": "ok", "private_mode": mode}
            if args.operation == "build":
                result.update(requested=args.private_mode, applied=False)
                if args.apply:
                    started = True
                    built = rebuild(project, args.private_mode)
                    result.update(applied=True, private_mode=built["private_mode"], file_count=built["file_count"],
                                  **migration_fields(built))
            return result
        if args.operation == "view":
            started = True
            return graph_view.export(project, open_browser=args.open, redact_private=args.redact_private)
        options.update(include_private=args.include_private, refresh=args.refresh)
        if args.operation == "search":
            return query.search(project, " ".join(args.terms), kind=args.kind, status=args.status,
                                sensitivity=args.sensitivity, updated_after=args.updated_after, **options)
        if args.operation == "neighbors":
            return query.neighbors(project, args.seeds, depth=args.depth, **options)
        if args.operation == "lineage":
            return query.lineage(project, args.node_id, **options)
        if args.operation == "path":
            return query.path(project, args.src, args.dst, **options)
        return query.overview(project, **options)
    except (assets.AssetError, EntryError, OSError, RuntimeError, TypeError, ValueError) as exc:
        if not started and (args.operation == "view" or (args.operation == "build" and args.apply)):
            assets.discard_stale(args.project)
            if args.operation == "build":
                error = build_error(args.private_mode, {}, exc)
                error.code = exc.code if isinstance(exc, EntryError) else "unavailable"
                raise error from exc
        if isinstance(exc, EntryError):
            raise
        if args.operation == "view":
            raise EntryError(_("无法安全生成离线图，请检查项目策略、台账和缓存权限"), "unavailable") from None
        if isinstance(exc, assets.AssetError) and exc.code in ("invalid-request", "not-found"):
            raise EntryError(str(exc), "usage" if exc.code == "invalid-request" else exc.code) from exc
        raise EntryError(_("图索引不可用，请检查配置和台账状态"), "unavailable") from exc


def migration_fields(data):
    return {key: data[key] for key in ("legacy_cache", "legacy_files") if key in data}


def build_error(mode, built, cause):
    info = migration_fields(built)
    if mode is not None and not info:
        info = {"legacy_cache": "not-run", "legacy_files": {}}
    reason = str(cause) if isinstance(cause, EntryError) else _(
        "重建未确认，选择可能已保存。请重新查看收录范围并检查缓存权限。")
    if getattr(cause, "code", "") == "state-unsafe":
        reason = str(assets.cache.unsafe())
    error = EntryError(" ".join(filter(None, (reason, migration_notice(info)))), "failed")
    error.migration = info
    return error


def rebuild(project, mode):
    built = {}
    try:
        built = assets.rebuild(project, force=True, private_mode=mode)
        state = assets.status(project)
        if (state["status"] != "fresh" or state["private_mode"] != built["private_mode"]
                or state["fingerprint"] != built["fingerprint"]):
            raise assets.AssetError(_("重建后索引读回不一致"), "index-stale")
    except (assets.AssetError, OSError, ValueError, RuntimeError) as exc:
        raise build_error(mode, built, exc) from exc
    return built


def mode_label(mode):
    return {"invalid": _("选择损坏，请重新选择"), "legacy": _("未选择，沿用旧范围"), "include": _("包含私密资料"), "exclude": _("排除私密资料")}[mode]


def migration_notice(data):
    status = data.get("legacy_cache")
    if status == "not-run":
        return _("未执行旧版缓存清理。")
    if status == "retired":
        return _("已清除本项目的旧版台账与序号。旧版仍可自行重扫源文件。")
    if status in ("partial", "unverified"):
        reason = (_("旧版缓存仅部分清除，回退前请检查残留。") if status == "partial" else
                  _("无法确认旧版缓存已清除，回退前请检查缓存和源文件访问权限。"))
        files = [f"{key}={value}" for key, value in data.get("legacy_files", {}).items()]
        return " ".join([reason, *files])
    return ""


def _compact(data):
    """Project only the already authorized result. Never open sources or re-query the index."""
    lines = [f'{data["operation"]} {data["visibility"]}/{data["private_mode"]}']
    if "counts" in data:
        lines.append(_("节点 {0} · 边 {1} · 断链 {2} · 已脱敏 {3}").format(
            sum(data["counts"].values()), data["edge_count"], data["broken_count"], data["redacted_count"]))
        lines.append(_("到期记忆 {0}").format(data["due_count"]) + "  " +
                     _("冲突记忆 {0}").format(data["conflict_count"]))
    # Local ordinals refer only to this response. Keep full IDs for follow-up queries.
    numbers = {}
    for num, node in enumerate(data.get("nodes", ()), 1):
        key = node["node_id"]
        numbers[key] = num
        fields = [str(num), key]
        source = node.get("source_path")
        if source and key != "doc:" + source:
            fields.append(source)
        if data["operation"] == "search" and node.get("title"):
            fields.append(node["title"])
        if node.get("status"):
            fields.append(node["status"])
        if node.get("verified_at"):
            fields.append(_("核实时点 {0}").format(node["verified_at"]))
        lines.append("  ".join(fields))
    for edge in data.get("edges", ()):
        detail = f'{edge["origin"]}/{edge["evidence_kind"]}'
        if edge.get("inferred"):
            detail += "/inferred"
        lines.append(f'{numbers[edge["src"]]} {edge["relation"]} {numbers[edge["dst"]]} [{detail}]')
    return lines


def render(data, *, compact=False):
    if data["operation"] in ("policy", "build"):
        lines = [_("本项目收录范围 · {0}").format(mode_label(data["private_mode"])),
                 _("禁读始终有效。自动刷新沿用选择，查询展开需单次授权，HTML 始终脱敏。")]
        if data.get("applied"):
            lines.append(_("已重建并读回，共 {0} 个文件").format(data["file_count"]))
            if notice := migration_notice(data):
                lines.append(notice)
        elif "requested" in data:
            lines.append(_("仅预览 · {0}，加 --apply 保存并重建").format(mode_label(data["requested"])))
            lines.append(_("明确选择范围时会清除可核实的本项目旧版台账与序号。旧版仍可自行重扫源文件。"))
        else:
            lines.append("graph build (--exclude-private | --index-private) [--apply]")
        return lines
    if compact and data["operation"] != "view":
        return _finish(data, _compact(data))
    lines = [_("关系图 · {0} · {1} · {2}").format(data["operation"], data["visibility"], data["private_mode"])]
    if data["operation"] == "view":
        lines += [_("节点 {0} · 边 {1} · 断链 {2} · 已脱敏 {3}").format(
            data["node_count"], data["edge_count"], data["broken_count"], data["redacted_count"]),
            _("离线图已生成：{0}").format(data["path"])]
        if data["outcome"] == "open_failed":
            lines.append(_("浏览器未能打开，请手动打开此离线文件"))
    if data["operation"] == "overview" and "counts" in data:
        lines += [_("节点 {0} · 边 {1} · 断链 {2} · 已脱敏 {3}").format(
            json.dumps(data["counts"]), data["edge_count"], data["broken_count"], data["redacted_count"]),
            _("可见事项状态 {0}").format(json.dumps(data["case_status"])),
            _("枢纽节点（相邻节点数）") + "  " + "  ".join(f'{h["node_id"]} ({h["degree"]})' for h in data["hubs"]),
            _("到期记忆 {0}").format(data["due_count"]) + "  " + "  ".join(data["due"]),
            _("冲突记忆 {0}").format(data["conflict_count"]) + "  " + "  ".join(data["conflicts"])]
    for item in data.get("nodes", []):
        lines.append("  ".join(str(item[k]) for k in ("depth", "node_id", "title", "status", "source_path") if k in item))
        if item.get("verified_at"):
            lines.append("  " + _("核实时点 {0}").format(item["verified_at"]))
    for edge in data.get("edges", []):
        lines.append(f'{edge["src"]} --{edge["relation"]}--> {edge["dst"]}  '
                     f'[{edge["origin"]}/{edge["evidence_kind"]}] {edge.get("evidence_raw", "")}')
    return _finish(data, lines)


def _finish(data, lines):
    if data["outcome"] not in ("ok", "open_failed"):
        lines.append({"empty": _("没有匹配节点"), "no_path": _("没有符合条件的路径"),
                      "graph_limit": _("图规模超过上限"), "traversal_limit": _("遍历达到上限，路径未确定")}[data["outcome"]])
    if data["truncated"]:
        lines.append(_("已截断"))
    return ["".join(c if c.isprintable() else " " for c in line) for line in lines]
