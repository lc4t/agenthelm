"""Publish one offline page from the complete default graph. Never trust a cached page."""
from __future__ import annotations

import base64
from contextlib import suppress
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import stat
import subprocess
import sys
from urllib.parse import unquote

import asset_graph
import asset_cache as cache
import assets
import graph_query
from i18n_orchestrator import _, resolve_language

HTML_AGGREGATE_THRESHOLD = 1500
EXPORT = assets.GRAPH_EXPORT_NAME
# Drop recognisable credentials and absolute paths even in otherwise public display fields.
_UNSAFE = re.compile(
    r"(?i)(?:[a-z][\w+.-]*://|\b(?:bearer|basic)\s+\S+|(?:password|passwd|token|secret|api[-_]?key|"
    r"authorization|credential|signature)\s*['\"]?\s*[:=]|\b(?:sk-|gh[pousr]_|github_pat_|AKIA)[\w-]{8,}|"
    r"(?:^|[\s=(\"'])[~/]?/[^/\s]|[a-z]:[\\/]|\\\\|-----BEGIN .*PRIVATE KEY)"
)


def _text(value):
    if not isinstance(value, str) or len(value) > 4096 or not value.isprintable():
        return ""
    return "" if _UNSAFE.search(unquote(value)) else value


def _path(value):
    path = _text(value)
    decoded = unquote(path)
    if not path or not decoded.isprintable() or any(c in decoded for c in ":\\?#") or decoded.startswith(("~", "-")):
        return ""
    if any(part in ("", ".", "..") for part in decoded.split("/")):
        return ""
    return path


def _require(valid):
    if not valid:
        raise ValueError("invalid export")


def public_label(value, public):
    """A label needs a verified public boundary, including for directory fallbacks."""
    if public is None:
        return ""
    safe = _text(value)
    decoded = unquote(safe)
    if not safe or "/" in decoded or "\\" in decoded or public.sensitive_text(safe):
        return ""
    return safe


def project_title(project, public):
    if public is None:
        return _("项目")
    return public_label(project.profile.get("name") or project.root.name, public) or _("项目")


def _data(project, graph, now):
    mode = graph["private_mode"]
    _require(graph["visibility"] == "default" and not graph.get("truncated")
             and mode in ("legacy", "include", "exclude")
             and re.fullmatch("[0-9a-f]{64}", graph["fingerprint"])
             and graph["cache_key"] == graph["fingerprint"] + ":default")
    nodes, edges, indices = [], [], {}
    due = redacted = 0
    for row in graph["nodes"]:
        key, kind = row["node_id"], row["kind"]
        _require(key not in indices and kind in graph_query.KINDS)
        indices[key] = len(nodes)
        if row["sensitivity"] != "shared":
            _require(mode != "exclude" and row["sensitivity"] == "private"
                     and re.fullmatch("private:[0-9a-f]{24}", key))
            nodes.append(dict(node_id=key, kind=kind, sensitivity="private"))
            redacted += 1
            continue
        _require(not key.startswith("private:") and not project.boundary.blocks(row["source_path"]))
        item = {k: _text(row.get(k)) for k in ("title", "summary", "subtype", "status", "provider", *asset_graph.TIMES)}
        meta = row["meta"]
        public_id = "" if asset_graph.sensitive_identity(project.boundary, kind, key, row["source_path"]) else _text(key)
        item.update(kind=kind, sensitivity="shared", node_id=public_id, source_path=_path(row["source_path"]),
                    confidence=_text(meta.get("confidence")), review_status=_text(meta.get("review_status")))
        for field in ("aliases", "tags"):
            item[field] = [v for v in meta.get(field, []) if _text(v)]
        if kind == "memory" and item["review_after"] and asset_graph._instant(item["review_after"]) <= now:
            item["due"] = True
            due += 1
        nodes.append(item)
    for row in graph["edges"]:
        # Evidence text can repeat paths, fragments, credentials or arbitrary markup.
        _require(row["relation"] in graph_query.RELATIONS and row["origin"] in ("declared", "deterministic"))
        edges.append(dict(src=indices[row["src"]], dst=indices[row["dst"]], relation=row["relation"],
                          origin=row["origin"], inferred=bool(row["inferred"]),
                          evidence_kind=_text(row["evidence_kind"])))
    return dict(format=1, project=project_title(project, project.public_boundary),
                generated_at=now.isoformat(timespec="seconds"),
                lang=resolve_language(), labels=_labels(), nodes=nodes, edges=edges,
                html_aggregate_threshold=HTML_AGGREGATE_THRESHOLD, private_mode=mode,
                redacted_count=redacted, due_count=due, broken_count=graph["broken_count"])


def _render(data):
    template = Path(__file__).with_name("graph_view.html.in").read_text(encoding="utf-8")
    script = template.split("<script>")[1].split("</script>")[0]
    digest = base64.b64encode(hashlib.sha256(script.encode()).digest()).decode()
    payload = json.dumps(data, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    payload = payload.replace("&", "\\u0026").replace("<", "\\u003c").replace(">", "\\u003e")
    return template.replace("@HASH@", digest).replace("@DATA@", payload).encode()


def _open(path):
    # No shell, project-specified launcher, BROWSER command or arbitrary URL.
    program = "/usr/bin/open" if sys.platform == "darwin" else "/usr/bin/xdg-open"
    try:
        result = subprocess.run([program, path.as_uri()], cwd=path.parent, stdin=subprocess.DEVNULL,
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=15,
                                env={**os.environ, "PATH": "/usr/bin:/bin", "BROWSER": ""}, check=False)
        return result.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def _identity(directory, name):
    try:
        info = os.stat(name, dir_fd=directory, follow_symlinks=False)
    except FileNotFoundError:
        return None
    _require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and info.st_uid == os.getuid())
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns


def _outside_worktree(root, directory):
    _require(directory.is_absolute() and not directory.is_relative_to(root))
    resolved = directory.resolve()
    _require(not resolved.is_relative_to(root) and not directory.is_symlink())
    _require(not any((p / ".git").exists() for p in (resolved, *resolved.parents)))


def _publish(project, directory, target, graph, data, open_browser, guard):
    previous = _identity(directory, EXPORT)
    payload = _render(data)
    name = ".graph-" + secrets.token_hex(16)
    fd = os.open(name, os.O_RDWR | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=directory)
    created = os.fstat(fd)
    try:
        with os.fdopen(fd, "w+b") as stream:
            payload = cache.page_bytes(guard.owner, created, payload)
            _require(stream.write(payload) == len(payload))
            stream.flush()
            os.fsync(fd)
            original = os.fstat(fd)
            expected = (original.st_dev, original.st_ino, len(payload), original.st_mtime_ns)
            current = assets.status(project)
            _require(current["status"] == "fresh" and current["fingerprint"] == graph["fingerprint"]
                     and current["private_mode"] == graph["private_mode"])
            _outside_worktree(project.root, target.parent)
            _require(os.path.samestat(os.fstat(directory), target.parent.lstat())
                     and _identity(directory, EXPORT) == previous and _identity(directory, name) == expected)
            guard.check()
            os.replace(name, EXPORT, src_dir_fd=directory, dst_dir_fd=directory)
            _require(_identity(directory, EXPORT) == expected)
            published = cache.stamp(os.fstat(fd))
            stream.seek(0)
            _require(stream.read(len(payload) + 1) == payload)
            guard.files[EXPORT] = published
            guard.check()
            # Catch both changes during rename and swaps/truncation before handing off to the opener.
            _require(assets.graph_snapshot(project, refresh=False, count_broken=True) == graph
                     and project_title(assets.Project(project.root), project.public_boundary) == data["project"])
            _outside_worktree(project.root, target.parent)
            _require(not os.fstat(directory).st_mode & 0o077)
            stream.seek(0)
            _require(stream.read(len(payload) + 1) == payload
                     and stat.S_IMODE(os.fstat(fd).st_mode) == 0o600
                     and os.path.samestat(os.fstat(directory), target.parent.lstat())
                     and _identity(directory, EXPORT) == expected)
            guard.check()
            return open_browser and _open(target)
    finally:
        with suppress(FileNotFoundError):
            if os.path.samestat(created, os.stat(name, dir_fd=directory, follow_symlinks=False)):
                os.unlink(name, dir_fd=directory)


def export(project: assets.Project, *, open_browser=False, redact_private=True) -> dict:
    """Always regenerate. --redact-private explicitly requests the only permitted visibility."""
    try:
        _require(not project.static_check)
        location = assets.cache_location(project.root)
        _outside_worktree(project.root, location)
        _require(redact_private is True and type(open_browser) is bool)
        graph = assets.graph_snapshot(project, count_broken=True)
        target = project.state_dir() / EXPORT
        _require(target.parent == location)
        _outside_worktree(project.root, target.parent)
        with assets.cache_write(project.root, target.parent) as guard:
            directory = os.open(target.parent, os.O_DIRECTORY | os.O_NOFOLLOW)
            try:
                info = os.fstat(directory)
                _require(info.st_uid == os.getuid() and not info.st_mode & 0o077)
                current = assets.Project(project.root)
                current.public_boundary = project.public_boundary
                data = _data(current, graph, datetime.now(timezone.utc))
                opened = _publish(project, directory, target, graph, data, open_browser, guard)
            except BaseException:
                with suppress(assets.AssetError, OSError, ValueError):
                    guard.remove([EXPORT])
                raise
            finally:
                os.close(directory)
        return dict(operation="view", visibility="default", cache_key=graph["cache_key"],
                    private_mode=graph["private_mode"], path=str(target), opened=opened,
                    outcome="open_failed" if open_browser and not opened else "ok", truncated=False,
                    generated_at=data["generated_at"], node_count=len(data["nodes"]), edge_count=len(data["edges"]),
                    redacted_count=data["redacted_count"], broken_count=data["broken_count"], due_count=data["due_count"],
                    aggregated=len(data["nodes"]) > HTML_AGGREGATE_THRESHOLD)
    except Exception:
        raise assets.AssetError(_("无法安全生成离线图，请检查项目策略、台账和缓存权限"), "view-unavailable") from None


def _labels():
    return {
        "graph": _("项目关系图"),
        "offline": _("离线快照"),
        "nodes": _("节点总数"),
        "edges": _("关系总数"),
        "broken": _("断链"),
        "due": _("到期记忆"),
        "hide": _("隐藏私密节点"),
        "excluded": _("私密资料已排除"),
        "private": _("私密占位"),
        "protected": _("无权查看私密内容、跳转或复制路径。"),
        "filters": _("筛选"),
        "map": _("图谱"),
        "details": _("详情"),
        "search": _("搜索标题、编号、标签或路径"),
        "reset": _("重置"),
        "types": _("各类节点总数"),
        "facets": _("类型、状态和时间"),
        "container": _("容器"),
        "document": _("文档"),
        "memory": _("记忆"),
        "sop": _("流程"),
        "topic": _("主题"),
        "state": _("事项状态"),
        "all": _("全部状态"),
        "active": _("进行中"),
        "waiting": _("等待"),
        "closed": _("已关闭"),
        "other": _("其他状态"),
        "since": _("更新起点"),
        "any": _("不限时间"),
        "undated": _("无更新时间"),
        "matches": _("符合筛选"),
        "empty": _("暂无节点。请检查收录范围和读取权限。"),
        "miss": _("没有匹配节点，请调整筛选条件。"),
        "layout": _("布局"),
        "cluster": _("分组"),
        "force": _("力导向"),
        "hops": _("邻域"),
        "one": _("一跳"),
        "two": _("两跳"),
        "zoomIn": _("放大"),
        "zoomOut": _("缩小"),
        "fit": _("适应画布"),
        "focus": _("定位"),
        "legend": _("越大表示邻居越多 · 虚线表示已关闭、退役或可能过期"),
        "help": _("拖动平移，滚轮缩放。方向键选择节点，回车查看详情。"),
        "aggregate": _("选择容器展开，或搜索文档。"),
        "collapse": _("收起文档"),
        "expand": _("展开文档"),
        "shown": _("图中显示"),
        "pick": _("选择一个节点查看详情"),
        "copy": _("复制相对路径"),
        "copied": _("已复制相对路径"),
        "failed": _("无法写入剪贴板，请手动选择上方路径复制。"),
        "guide": _("仅在可信的本地编辑器中，从项目根目录按此相对路径打开。"),
        "noPath": _("无有效的项目相对路径"),
        "missing": _("未记录"),
        "degree": _("图中邻居"),
        "status": _("状态"),
        "subtype": _("子类型"),
        "provider": _("来源"),
        "node_id": _("节点编号"),
        "tags": _("标签"),
        "aliases": _("别名"),
        "confidence": _("置信度"),
        "review_status": _("复核状态"),
        "observed_at": _("观察时间"),
        "recorded_at": _("记录 / 创建"),
        "verified_at": _("最近核实"),
        "review_after": _("复核截止"),
        "updated_at": _("最近更新"),
        "dueNow": _("已到复核时间"),
        "out": _("全部出边"),
        "in": _("全部入边"),
        "inferred": _("推断"),
        "next": _("下一页"),
        "prev": _("上一页"),
        "clear": _("清除搜索"),
        "allDegree": _("全部邻居"),
        "listDegree": _("图中邻居数"),
        "folded": _("已折叠文档"),
        "custom": _("自定义值"),
        "unknownSource": _("来源未知"),
        "unknownRelation": _("关系未知"),
        "unknownOrigin": _("识别方式未知"),
        "unknownEvidence": _("依据未知"),
        "status.active": _("进行中"),
        "status.memory.active": _("有效"),
        "status.sop.active": _("已启用"),
        "status.waiting": _("等待中"),
        "status.captured": _("已收集"),
        "status.suspended": _("已暂停"),
        "status.done": _("已完成"),
        "status.abandoned": _("已放弃"),
        "status.closed": _("已关闭"),
        "status.retired": _("已退役"),
        "status.archived": _("已归档"),
        "status.superseded": _("已被替代"),
        "status.stale": _("可能过期"),
        "status.expired": _("已过期"),
        "status.draft": _("草拟中"),
        "provider.builtin:assets": _("内置资料台账"),
        "provider.builtin:memory": _("内置记忆库"),
        "provider.builtin:sop": _("内置流程库"),
        "subtype.container.case": _("事项工作区"),
        "subtype.container.project": _("项目目录"),
        "subtype.topic.tag": _("主题标签"),
        "subtype.document.case-record": _("事项记录"),
        "subtype.document.deliverable": _("交付文档"),
        "subtype.document.draft": _("草稿文档"),
        "subtype.document.source": _("参考资料"),
        "subtype.document.data": _("数据文件"),
        "subtype.document.image": _("图片"),
        "subtype.document.script": _("脚本"),
        "subtype.document.process": _("过程记录"),
        "subtype.document.work-item": _("工作项"),
        "subtype.document.project-file": _("项目文件"),
        "subtype.document.other": _("其他文档"),
        "subtype.memory.reference": _("参考信息"),
        "subtype.memory.project": _("项目记忆"),
        "subtype.memory.assumption": _("假设"),
        "subtype.memory.conflict": _("冲突记录"),
        "confidence.high": _("高"),
        "confidence.medium": _("中"),
        "confidence.low": _("低"),
        "review_status.verified": _("已核实"),
        "review_status.pending": _("待复核"),
        "review_status.reviewed": _("已复核"),
        "review_status.due": _("待复核"),
        "review_status.overdue": _("复核逾期"),
        "review_status.stale": _("可能过期"),
        "review_status.expired": _("已过期"),
        "out.contains": _("包含"),
        "in.contains": _("归属于"),
        "out.declares_deliverable": _("列为交付物"),
        "in.declares_deliverable": _("被列为交付物"),
        "out.declares_evidence": _("列为证据"),
        "in.declares_evidence": _("为其提供证据"),
        "out.mentions_case": _("提及事项"),
        "in.mentions_case": _("被其提及"),
        "out.links_to": _("链接到"),
        "in.links_to": _("链接来源"),
        "out.relates_to": _("关联"),
        "in.relates_to": _("被其关联"),
        "out.supported_by": _("依据来自"),
        "in.supported_by": _("为其提供依据"),
        "out.supersedes": _("替代"),
        "in.supersedes": _("被替代"),
        "out.conflicts_with": _("与其冲突"),
        "in.conflicts_with": _("与其冲突"),
        "out.tagged_as": _("标记为"),
        "in.tagged_as": _("用于标记"),
        "origin.declared": _("明确声明"),
        "origin.deterministic": _("自动识别"),
        "evidence.directory": _("目录结构"),
        "evidence.declared:deliverables": _("交付物清单"),
        "evidence.declared:evidence": _("证据清单"),
        "evidence.case-id": _("事项编号"),
        "evidence.legacy-id": _("旧编号"),
        "evidence.link": _("文档链接"),
        "evidence.wikilink": _("双括号链接"),
        "evidence.mention": _("文中提及"),
        "evidence.tags": _("标签字段"),
        "evidence.sources": _("来源清单"),
        "evidence.supported_by": _("依据字段"),
        "evidence.supersedes": _("替代记录"),
        "evidence.conflicts_with": _("冲突记录"),
        "evidence.relates_to": _("关联记录"),
        "evidence.sop": _("流程引用"),
    }
