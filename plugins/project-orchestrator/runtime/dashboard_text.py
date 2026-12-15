"""Short, width-aware home summaries. Only render labels, validated aggregates and timestamps."""
from __future__ import annotations

import shutil

from i18n_orchestrator import _
from terminal_render import S, clip, display_width


def width():
    return max(20, min(120, shutil.get_terminal_size((100, 24)).columns))


def wrap(lines):
    result = []
    limit = width()
    for line in lines:
        prefix = ""
        while display_width(line) > limit - len(prefix):
            head = clip(line, limit - len(prefix) + 1)[:-1]
            split = max(head.rfind(" "), head.rfind(_("、")) + 1)
            if split > len(head) // 2:
                head = head[:split]
            result.append(prefix + head.rstrip())
            line = line[len(head):].lstrip()
            prefix = "  "
        result.append(prefix + line)
    return result


def _progress(data, groups):
    info = data["progress"]
    if info["visible"] is None:
        return {"adapter": _("事项未知 · 需显式运行 progress"),
                "project": _("事项未知 · 以项目工具为准"),
                "legacy": _("事项未知 · 旧项目未配置来源")}.get(info["source"], _("事项未知 · 无法核对共享记录"))
    counts = data["items"]
    label = _("演示事项") if data["mode"] == "demo" else _("共享事项")
    parts = [_("{0} {1}（含已关闭 {2}）").format(label, info["visible"], info["closed"])]
    parts.extend(f"{_(title)} {counts[key]}" for key, title in groups if counts.get(key))
    if info["invalid"]:
        parts.append(_("另有 {0} 条无效记录").format(info["invalid"]))
    return " · ".join(parts)


def _graph(data):
    index, graph = data["index"], data["graph"]
    if index["status"] == "fresh":
        text = _("资料 {0} 份 · 索引 {1}").format(index["file_count"], index["built_at"][:16].replace("T", " "))
    elif graph.get("reason") == "git-required":
        text = _("资料未知 · 需由 Git 核对忽略规则")
    else:
        text = {"missing": _("资料索引尚未建立"), "stale": _("资料索引已过期"),
                "broken": _("资料索引损坏或不兼容")}.get(index["status"], _("资料索引未知"))
    if data["mode"] == "demo":
        return [text]
    mode = {"legacy": _("未选择收录范围"), "include": _("含私密收录"), "exclude": _("不含私密收录")}
    text += " · " + mode.get(graph["private_mode"], _("收录范围未知"))
    if graph["visible"] is not None:
        detail = _("图谱 {0} 个节点 · 可见 {1} · 受限 {2} · {3} 条边").format(
            graph["total"], graph["visible"], graph["restricted"], graph["edges"])
    else:
        detail = {"empty": _("图谱查询为空"), "no_path": _("未找到路径"),
                  "graph_limit": _("图谱超限 · 数量未知"), "traversal_limit": _("遍历超限 · 数量未知")
                  }.get(graph["outcome"], _("图谱未知"))
    return [text, detail + _(" · 导出离线图用 graph view")]


def _extensions(ext):
    if ext["status"] == "unknown":
        detail = {"missing-host": _("未找到插件"), "incompatible": _("插件接口不兼容"),
                  "cli-only": _("仅有命令行入口"), "restricted": _("读取受限"),
                  "not-observed": _("未观察到项目声明")}.get(ext["reason"], _("清单不可用"))
        return _("技能与 MCP 未知 · {0}").format(detail)
    summary = _("技能 {0} · MCP {1}").format(ext["skills"] if ext["skills"] is not None else _("未知"),
                                        ext["mcps"] if ext["mcps"] is not None else _("未知"))
    if ext["status"] == "demo":
        return summary
    facts = ext["observations"]
    enabled = sum(item["status"]["enabled"]["state"] == "yes" for item in facts)
    disabled = sum(item["status"]["enabled"]["state"] == "no" for item in facts)
    parts = [_("静态清单") if ext["status"] == "observed" else _("部分清单"), summary]
    if enabled or disabled:
        parts.append(_("设置启用 {0} / 停用 {1}").format(enabled, disabled))
    denied = sum(item["status"]["approved"]["state"] == "no" for item in facts)
    if denied:
        parts.append(_("项目拒绝 {0} 项").format(denied))
    has_count = False
    for key, label in (("client_tools", _("客户端记录（未核实）")), ("independent", _("独立检测"))):
        for item in facts:
            side = item.get(key)
            if side and side["count"] is not None:
                has_count = True
                parts.append(_("{0}工具数 {1}").format(label, side["count"]))
    if not has_count:
        parts.append(_("工具数未知"))
    parts.append(_("会话加载未知"))
    parts.append(ext["checked_at"].replace("T", " "))
    return " · ".join(parts)


def render(data, groups, levels, banner):
    title = clip(data["name"] + "  " + data["kind_label"], width())
    lines = [S.bold(S.cyan(title))]
    if data["mode"] == "demo":
        lines.extend(wrap([banner]))
    body = [_progress(data, groups)]
    health = data["health"]
    if data["health_checked"]:
        result = " · ".join(f"{_(text)} {health[k]}" for k, text in levels if health.get(k)) or _("未发现问题")
        body.append(_("上次检查 {0} · {1}").format(data["checks"]["checked_at"][:16].replace("T", " "), result))
    else:
        body.append(_("尚未检查 · 运行 health 查看"))
    memory = data["memory"]
    if memory["status"] == "not-configured" and data["mode"] != "demo":
        body.append(_("记忆启动层 · 未配置预算"))
    if memory["status"] != "not-configured":
        message = {"checked": _("已计量"), "partial": _("计量不完整")}.get(memory["status"], _("未知"))
        if "startup-too-large" in memory["problems"]:
            message += _(" · 超出预算")
        body.append(_("记忆启动层 · {0}").format(message))
    body.extend(_graph(data))
    body.append(_extensions(data["extensions"]))
    return lines + wrap(body)
