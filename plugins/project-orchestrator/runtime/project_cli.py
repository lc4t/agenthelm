#!/usr/bin/env python3
"""项目入口：不需要 AI Agent 的项目自助菜单与命令。"""
from __future__ import annotations

import argparse
import contextlib
import io
import json
import sys
from pathlib import Path
from typing import Any, Callable

sys.path.insert(0, str(Path(__file__).resolve().parent))
import assets  # noqa: E402
import project_graph  # noqa: E402
import project_inventory  # noqa: E402
import project_demo  # noqa: E402
import project_extensions as ext  # noqa: E402
from project_base import LAUNCHER_API, RUNTIME_API, EntryError  # noqa: E402
from project_demo import DemoProvider  # noqa: E402
from terminal_render import S, clip, display_width, term_width  # noqa: E402
from i18n_orchestrator import _, N_  # noqa: E402
from i18n_orchestrator import _  # noqa: E402

USAGE = N_("""项目入口：不需要 AI Agent 的项目自助菜单与命令。

    agenthelm project                  交互菜单（终端里）；非终端时打印概览后退出，不等待输入
    agenthelm project find <词…>        找资料：关键词、日期（2026-10-01、1001）、--type、--in；--open N 打开第 N 项
    agenthelm project recent           最近改动的交付物
    agenthelm project graph              收录选择与图谱菜单；build / overview / search / neighbors / lineage / path / view
    agenthelm project p 1              打印上一次 find 或 recent 的首项路径，o/f/c/v/r 依次为打开、显示、复制、版本、引用
    agenthelm project open <路径>       打开资料（--reveal 显示所在目录，--copy 复制路径）
    agenthelm project refs <路径>       谁引用它 / 它引用谁
    agenthelm project progress [词]     看进展：按状态分组；--status 只看一种，--all 含已完成
    agenthelm project show <事项>       事项详情：编号、旧编号、别名或标题片段都可以
    agenthelm project guide            项目指南
    agenthelm project health           检查项目与环境（含脚手架是否与最新版一致）；有必须处理的项时退出码为 1
    agenthelm project fix [项…]         修复与更新：默认只预览，--apply 执行；--keep / --accept / --append 选择定制文件
    agenthelm project fix add-skeleton [路径…]   按模板补上缺少的骨架文件（已有文件不动）
    agenthelm project fix profile [字段…]        只改所选 Profile 字段，预览里有 diff
    agenthelm project fix --accept-current --reason …  把当前全部脚手架差异一次性记为“保留现状”（默认预览，--apply 写入）
    agenthelm project fix --skip <ID> --reason …  永久跳过某个发现（记入随项目同步的决定文件）；--unskip <ID> 撤销
    agenthelm project record <事项|new> 记录事项：默认只预览，--apply 写入
    agenthelm project tools [工具]      项目自行声明的工具；--run --apply 执行
    agenthelm project sop <子命令>      流程（SOP）：list / index / show / new / interview / defaults / preflight /
                                       activate / run / step / status / due / validate …；写入默认只预览，--apply 执行
    agenthelm project extensions static [--also 目录]  普通目录的离线清单与项目开关
    agenthelm project extensions <list|dups|show|check>  技能与 MCP 清单（只读）：list 按客户端/作用域/重复分组，dups 重复组，
                                       show <引用|名字|分组> 详情，check 机械体检；MCP 只显示名字、作用域、指纹前缀、变量名
    agenthelm project capabilities     各项能力当前是否可用、为什么

项目根目录的启动器（缺省 ./menu）等同于 agenthelm project --project <项目根目录>。
全局选项可写在任意位置：--project <目录>、--output text|json、--no-input、--offline。
--demo study|personal|research|blank 使用内置的虚构项目体验，可加 --demo-fault
index-broken|offline|runtime-old|conflict；演示结果都标注「演示」，不读写真实文件。

退出码：0 成功；1 没有结果或有必须处理的项；2 用法错误（含 --skip 了现在不存在的发现 ID）；
3 运行时与项目入口不兼容；4 能力当前不可用（含决定文件损坏）；5 写入冲突（别人刚改过，
含决定文件刚被另一台机器同步更新）；6 执行失败；130 中断。
脚手架差异只算“建议处理”或“信息”，不会让 health 退出码变成 1（只有“必须处理”的项才会）。
""")

Provider = Any  # DemoProvider 或 project_real.RealProvider：方法与返回结构相同
# 经 ``agenthelm project`` 启动时，agent-pack 把自己的模块放在这里，供检查与更新使用。
HOST: Any = None

EXIT_OK, EXIT_ATTENTION, EXIT_USAGE, EXIT_INCOMPATIBLE, EXIT_UNAVAILABLE, EXIT_CONFLICT = 0, 1, 2, 3, 4, 5
EXIT_FAILED, EXIT_INTERRUPTED = 6, 130
EXIT_BY_CODE = {"usage": EXIT_USAGE, "not-found": EXIT_ATTENTION, "ambiguous": EXIT_ATTENTION,
                "runtime-incompatible": EXIT_INCOMPATIBLE, "unavailable": EXIT_UNAVAILABLE,
                "tools-invalid": EXIT_ATTENTION, "index-broken": EXIT_UNAVAILABLE, "not-a-project": EXIT_UNAVAILABLE,
                "profile-invalid": EXIT_UNAVAILABLE, "offline": EXIT_UNAVAILABLE,
                "conflict": EXIT_CONFLICT, "failed": EXIT_FAILED, "outcome_unknown": EXIT_ATTENTION}
GROUPS = (("active", N_("进行中")), ("waiting", N_("等待")), ("captured", N_("待澄清")), ("suspended", N_("挂起")),
          ("done", N_("已完成")), ("abandoned", N_("放弃")), ("other", N_("其他状态")))
GROUP_LABEL = dict(GROUPS)
CLOSED = {"done", "abandoned"}
LEVELS = (("must", N_("必须处理")), ("suggest", N_("建议处理")), ("update", N_("可选更新")), ("info", N_("信息")), ("unavailable", N_("当前不可用")))
DEMO_BANNER = N_("【演示数据 · 打开和记录为模拟，SOP 在临时项目运行】")


def hhmm(value: str | None) -> str:
    """2026-10-24T21:30:00+08:00 -> 10-24 21:30"""
    return (value or "")[5:16].replace("T", " ")


def pad(text: str, width: int) -> str:
    return text + " " * max(0, width - display_width(text))


# ---------------------------------------------------------------- provider

def open_provider(args: argparse.Namespace) -> Provider:
    if args.demo:
        return DemoProvider(args.demo, args.demo_fault)
    import project_real  # noqa: PLC0415 - only real runs need the project tools

    return project_real.RealProvider(args.project, args.project is not None, offline=args.offline,
                                     host=HOST, via_launcher=args.via_launcher)


def check_entry_api(entry_api: int) -> None:
    low, high = RUNTIME_API
    if entry_api > high:
        raise EntryError(_("这个项目的入口需要接口版本 {0}，当前 agenthelm 运行时只支持到 {1}").format(entry_api, high),
                         "runtime-incompatible",
                         [_("更新运行时：agenthelm runtime update --apply（联网）"),
                          _("离线：agenthelm runtime install --source <新版发布包> --apply，见 INSTALL.md「离线安装」"),
                          _("项目文件没有被改动")])
    if entry_api < low:
        raise EntryError(_("这个项目的入口较旧（接口版本 {0}），当前运行时最低支持 {1}").format(entry_api, low),
                         "runtime-incompatible", [_("更新项目入口：agenthelm update --only content，按提示保留或采用")])


# ---------------------------------------------------------------- renderers (text)

def header(provider: Provider, title: str) -> list[str]:
    banner = S.yellow(_(DEMO_BANNER)) if provider.simulated else ""
    name = provider.name if provider.simulated else getattr(provider, "public_name", None) or _("项目")
    return [f"{S.bold(name)} · {title}  {banner}".rstrip()]


def home_snapshot(provider):
    import project_dashboard
    return project_dashboard.demo(provider) if provider.simulated else provider.overview()


def render_overview(provider: Provider, overview=None) -> list[str]:
    import dashboard_text
    return dashboard_text.render(overview or home_snapshot(provider), GROUPS, LEVELS, _(DEMO_BANNER))


def render_find(result: dict) -> list[str]:
    width = term_width()
    lines = []
    if not result["results"]:
        return [S.yellow(_("没有找到。")) + S.dim(_("试试更短的词、去掉日期，或先在「看进展」里找到事项。"))]
    for number, item in enumerate(result["results"], 1):
        label = item["title"] or item["name"]
        date = hhmm(item["modified"])
        left = f" {S.bold(S.cyan(f'{number:>2}'))}  {S.bold(clip(label, width - 24))}"
        lines.append(pad(left, width - len(date)) + S.dim(date))
        owner = item["case_title"] or (_("项目根目录") if item["container"] == "project" else _("目录 {0}/").format(item['container']))
        status = _(GROUP_LABEL.get(item["status"], item["status"])) if item["status"] else ""
        owner_text = _("{0}（{1}）").format(owner, status) if status else owner
        if item.get("sensitivity", "shared") != "shared":
            owner_text += _("（私密）")
        refs = _(" · 被引用 {0} 处").format(item['referenced_by']) if item["referenced_by"] else ""
        lines.append(_("     归属：{0}{1}").format(clip(owner_text, width - 30), refs))
        lines.append(S.dim(f"     {clip(item['path'], width - 6)}"))
        if item["versions"]:
            lines.append(S.dim(_("     └ 同系列另有 {0} 个版本（v{1} 查看）").format(len(item['versions']), number)))
    index = result["index"]
    lines.append(S.dim(_("共 {0} 项 · 索引 {1}，{2} 个文件").format(result['total'], hhmm(index['built_at']), index['file_count'])))
    return lines


def render_versions(item: dict) -> list[str]:
    lines = [S.bold(item["title"] or item["name"]),
             f"  {hhmm(item['modified'])}  {item['path']}  {S.green(_('最新'))}"]
    lines += [f"  {hhmm(version['modified'])}  {version['path']}" for version in item["versions"]]
    return lines


def render_refs(result: dict) -> list[str]:
    lines = [S.bold(result["path"])]
    if result["inbound"]:
        lines.append(S.cyan(_("  被引用：")))
        details = result.get("inbound_details") or [{"src": path} for path in result["inbound"]]
        for item in details:
            via = item.get("via", "file")
            route = "" if via == "file" else _("（经目录 {0}）").format(via.partition(":")[2])
            layer = _("（第 {0} 层）").format(item["depth"]) if item.get("depth", 1) > 1 else ""
            lines.append(f"    ← {item['src']}{route}{layer}")
    else:
        lines.append(S.dim(_("  没有被其他资料或事项引用")))
    if result["outbound"]:
        lines += [S.cyan(_("  引用了："))] + [f"    → {path}" for path in result["outbound"]]
    if result.get("affected"):
        lines.append(S.yellow(_("  改动会波及：")) + _("、").join(result["affected"]))
    return lines


def render_items(result: dict, *, expand_closed: bool = False) -> tuple[list[str], list[dict]]:
    """Grouped list; returns the lines and the numbered rows (closed groups only when expanded)."""
    width = term_width()
    lines, numbered = [], []
    rows = result["items"]
    for key, label in GROUPS:
        members = [item for item in rows if item["group"] == key]
        if not members:
            continue
        if key in CLOSED and not expand_closed:
            lines.append(S.dim(_("{0}（{1}）  输入 all 展开").format(_(label), len(members))))
            continue
        lines.append(S.bold(_("{0}（{1}）").format(_(label), len(members))))
        for item in members:
            numbered.append(item)
            date = hhmm(item["updated_at"])
            left = f" {S.bold(S.cyan(f'{len(numbered):>2}'))}  {clip(item['title'], 26)}"
            if item["waiting_for"]:
                hint = _("等待：{0}").format(item['waiting_for'])
            elif item["next_action"] and key not in CLOSED:
                hint = _("下一步：{0}").format(item['next_action'])
            else:
                hint = (item["last_record"] or {}).get("text", "") or item["goal"]
            line = pad(left, 36) + S.dim(clip(hint, width - 52))
            lines.append(pad(line, width - len(date)) + S.dim(date))
    if not rows:
        lines.append(S.yellow(_("还没有事项。")) + S.dim(_("可以在「记录事项」里新建第一个。")))
    lines.append(S.dim(_("来源：{0} · 读取于 {1}").format(result['source'], hhmm(result['read_at']))))
    return lines, numbered


def render_item(item: dict) -> list[str]:
    def row(label: str, value: str) -> str:
        return f"  {pad(label, 12)}{value or S.dim('—')}"

    group = _(GROUP_LABEL.get(item["group"], item["status"]))
    status = item["status"] if item["status"] != item["group"] else group
    last = item["last_record"]
    lines = [f"{S.bold(item['title'])}  [{status}]", row(_("编号"), item["id"]), row(_("目标"), item["goal"]),
             row(_("最后记录"), f"{hhmm(last['at'])}  {last['text']}" if last else ""),
             row(_("下一动作"), item["next_action"]), row(_("等待"), item["waiting_for"]),
             row(_("恢复条件"), item["resume_when"])]
    if item["deliverables"]:
        lines.append(row(_("交付物"), f"d1  {item['deliverables'][0]}"))
        lines += [f"  {pad('', 12)}d{number}  {path}" for number, path in enumerate(item["deliverables"][1:], 2)]
    else:
        lines.append(row(_("交付物"), ""))
    names = [*item["aliases"], *item["legacy_ids"]]
    if names:
        lines.append(row(_("别名/旧编号"), _("、").join(names)))
    lines.append(row(_("权威记录"), _("{0} · 更新于 {1}").format(item['path'], hhmm(item['updated_at']))))
    lines.append(S.dim(_("  只显示已记录的内容，不推断优先级、重要性或是否完成。")))
    return lines


def render_guide(guide: dict) -> list[str]:
    lines = [S.bold(_("这个项目做什么")), f"  {guide['about']}", "", S.bold(_("资料在哪"))]
    lines += [f"  {pad(label, 18)}{path}" for label, path in guide["where"]]
    lines += ["", S.bold(_("怎样开始"))] + [f"  {number}. {step}" for number, step in enumerate(guide["start"], 1)]
    lines += ["", S.bold(_("常用操作"))]
    command = guide.get("command") or f"./{guide['launcher']}"
    for goal, menu, cli in guide["examples"]:
        lines.append(_("  · {0}：菜单 {1}；命令 {2} {3}").format(goal, menu, command, cli))
    lines += ["", S.bold(_("现在能用的功能"))]
    for capability in guide["capabilities"]:
        mark = S.green(_("可用")) if capability["state"] == "available" else S.yellow(_("不可用"))
        offline = _("，断网可用") if capability["offline"] else _("，需要联网")
        reason = _("：{0}").format(capability['reason']) if capability["reason"] else ""
        lines.append(f"  {pad(capability['title'], 16)}{mark}{reason}{S.dim(offline)}")
    lines += ["", S.dim(_("这份指南在本地生成，断网可读。随时运行 {0} 打开本菜单。").format(command))]
    if guide.get("readme_mentions_entry") is False:
        lines.append(S.yellow(_("README 还没有提到这个入口：在 README 写一句“运行 ") + command + _(" 打开项目菜单”，新接手的人就能找到。")))
    return lines


def render_health(health: dict, show_skipped: bool = False, details: bool = False) -> tuple[list[str], list[dict]]:
    lines, numbered = [], []
    source = health["update_source"]
    if source["status"] == "online":
        online = _("联网检查：最新")
    elif source["status"] == "cache":
        online = _("联网检查：使用 {0} 的缓存（一天内）").format(hhmm(source['cached_at']))
    elif source["status"] == "unavailable":
        online = S.yellow(_("联网检查：不可用（没有 agent-pack）"))
    elif source.get("cached_at"):
        online = S.yellow(_("联网检查：当前离线，使用 {0} 的缓存").format(hhmm(source['cached_at'])))
    else:
        online = S.yellow(_("联网检查：当前离线，也没有缓存的版本信息"))
    lines.append(S.dim(_("读取于 {0} · ").format(hhmm(health['read_at']))) + online)
    for key, label in LEVELS:
        members = [finding for finding in health["findings"] if finding["level"] == key]
        if not members:
            continue
        colour = S.red if key == "must" else S.yellow if key in ("suggest", "update") else S.dim
        # Count the numbered rows the user can actually see; JSON keeps the full finding count.
        shown: list[tuple[dict, list[dict]]] = []
        index: dict[str, int] = {}
        for finding in members:
            group = finding.get("group")
            if group and not details:
                if group["id"] in index:
                    shown[index[group["id"]]][1].append(finding)
                    continue
                index[group["id"]] = len(shown)
            shown.append((finding, [finding]))
        count = (_("{0}（{1} 项，展开 {2} 项）").format(_(label), len(shown), len(members))
                 if len(shown) != len(members) else _("{0}（{1}）").format(_(label), len(members)))
        lines.append(colour(S.bold(count)))
        for finding, merged in shown:
            numbered.append(finding)
            number = S.bold(S.cyan(f'{len(numbered):>2}'))
            if len(merged) > 1 or (finding.get("group") and not details):
                lines += _group_lines(number, finding, merged)
                continue
            lines.append(f" {number}  [{finding['area']}] {S.bold(finding['title'])}")
            lines.append(_("     原因：{0}").format(finding['reason']))
            lines.append(_("     影响：{0}").format(finding['impact']))
            for step in finding["next"]:
                lines.append(_("     下一步：{0}").format(step['label']) + S.dim(command_hint(step["action"])))
            if finding.get("decision"):
                where = _("只记在这台机器上") if finding["decision"]["scope"] == "machine" else _("记入项目，所有机器生效")
                lines.append(S.dim(_("     不需要？fix --skip {0} --reason …（{1}）").format(finding['decision']['id'], where)))
    skipped = health.get("skipped") or []
    if show_skipped:
        lines.append(S.bold(_("已跳过（{0}）").format(len(skipped))) if skipped else S.dim(_("没有被跳过的项。")))
        for item in skipped:
            decision = item["decision"]
            lines.append(_("     {0}：{1} ").format(item['id'], decision.get('reason') or _('（未写理由）'))
                         + S.dim(f"[{decision['decision']} {decision.get('decided_at', '')}]"))
    elif skipped:
        lines.append(S.dim(_("另有 {0} 项已被跳过：health --show-skipped 查看").format(len(skipped))))
    if health["ok"]:
        lines.append(S.green(_("正常：")) + _("、").join(health["ok"]))
    return lines, numbered


def _group_lines(number: str, first: dict, members: list[dict]) -> list[str]:
    """One merged entry for several findings of one category: label with the count, a few names, how to view / handle / accept."""
    group = first["group"]
    names = [item["group"]["member"] if item["group"].get("member") is not None
             else item["decision"]["id"].split(":", 1)[-1] if item.get("decision") else item["title"] for item in members]
    names = _("、").join([name for name in names if name][:3])
    shown = len([name for name in (item["group"].get("member", "x") for item in members) if name])
    lines = [f" {number}  [{first['area']}] {S.bold(group['label'])}"]
    if names:
        lines.append(_("     包含：{0}").format(names + (_("……共 {0} 项").format(shown) if shown > 3 else "")))
    seen: set[str] = set()
    for item in members:
        for step in item["next"]:
            key = step["action"] or step["label"]
            if key in seen:
                continue
            seen.add(key)
            label = item["group"].get("next_label") or step["label"] if item is not first else step["label"]
            lines.append(_("     下一步：{0}").format(label) + S.dim(command_hint(step["action"])))
    kind = group.get("kind", "scaffold")
    if kind == "machine":
        lines.append(S.dim(_("     查看逐项：health --details（或 --output json）；这些都不需要：fix --skip <ID> --reason …（只记在这台机器上）")))
    elif kind == "plain":
        lines.append(S.dim(_("     查看逐项：health --details（或 --output json）")))
    else:
        lines.append(S.dim(_("     查看逐项：health --details（或 --output json）；这些都不需要：fix --accept-current --reason …；单项：fix --skip <ID> --reason …")))
    return lines


def command_hint(action: str) -> str:
    """fix:rebuild-index -> （命令：fix rebuild-index）; empty for advice-only steps."""
    verb, _sep, target = action.partition(":")
    if verb == "ext" and target:
        return _("（命令：extensions dups）")
    return _("（命令：{0} {1}）").format(verb, target) if verb in ("fix", "open") and target else ""


def render_plan(plan: dict, choices: dict[str, str] | None = None) -> list[str]:
    lines = []
    for number, step in enumerate(plan["steps"], 1):
        lines.append(f" {S.bold(S.cyan(str(number)))}  {S.bold(step['title'])}"
                     + (S.red(_("  含不兼容变更")) if step["breaking"] else ""))
        lines += [_("     变化：{0}").format(change) for change in step["changes"]]
        for write in step["writes"]:
            lines.append(_("     将写入：{0}（{1}）").format(write['path'], write['scope']))
        for item in step["custom"]:
            chosen = (choices or {}).get(item["path"])
            decision = chosen or item["default"]
            if item.get("options"):
                label = {"accept": _("采用（按模板处理）"), "skip": _("永久跳过（记入决定文件）"),
                         "later": _("稍后（本次不处理）")}.get(decision, decision)
            elif item["path"] == "README.md":
                label = _("不改") if decision == "keep" else _("追加「怎样使用」")
            else:
                lost = _("（丢弃 {0} 行本地内容）").format(item["lost"]) if decision == "accept" and item.get("lost") else ""
                label = {"keep": _("保留你的版本"), "append": _("保留你的版本并追加带标记的区块")}.get(
                    decision, _("采用新模板") + lost)
            if not chosen:  # a whole sentence per language: gluing "默认" in front leaves "defaultkeep your version" in English
                label = _("默认{0}").format(label)
            lines.append(S.yellow(_("     定制文件：{0}（{1}）→ {2}").format(item['path'], item['state'], label)))
        lines.append(_("     联网：{0} · 恢复：{1}").format(_('需要') if step['network'] else _('不需要'), step['recovery']))
        if step["blocked"]:
            lines.append(S.yellow(_("     暂不能执行：{0}").format(step['blocked'])))
    if not plan["steps"]:
        lines.append(S.green(_("没有需要处理的项。")))
    return lines


def fix_failed(result: dict) -> bool:
    return any(item["status"] == "failed" or item.get("ok") is False
               or (not result.get("simulated") and item["id"] == "update-plugins" and item["status"] != "applied")
               for item in result["results"])


def render_apply(result: dict) -> list[str]:
    prefix = _("【演示】") if result.get("simulated") else ""
    lines = []
    for item in result["results"]:
        if item["status"] == "skipped":
            lines.append(S.yellow(_("  跳过 {0}：{1}").format(item['id'], item['detail'])))
            continue
        if item["status"] == "failed" and "written" not in item:
            lines.append(S.red(_("  失败 {0}：{1}").format(item['id'], item['detail'])))
            continue
        if item["status"] not in ("applied", "simulated") or item.get("ok") is False:
            lines.append(S.red(_("  失败 {0}：{1}").format(item["id"], item.get("detail") or item["status"])))
        else:
            lines.append(S.green(_("  {0}已处理 {1}").format(prefix, item['id'])))
        if item["written"]:
            lines.append(_("    写入：{0}").format(_('、').join(item['written'])))
        if item["kept"]:
            lines.append(_("    保留：{0}（未改动）").format(_('、').join(item['kept'])))
        if item["accepted"]:
            lines.append(_("    采用新模板：{0}").format(_('、').join(item['accepted'])))
        if item.get("appended"):
            lines.append(_("    保留原文并追加区块：{0}").format(_('、').join(item['appended'])))
        lines.append(_("    验证：{0}").format(item['verify']))
        lines.append(_("    恢复位置：{0}").format(item['recovery']))
    return lines


def render_preview(preview: dict) -> list[str]:
    verb = _("将新建") if preview.get("kind") == "new" or preview.get("target") is None else _("将修改")
    lines = [S.bold(f"{verb} {preview['path']}")]
    for line in preview["lines"]:
        lines.append(S.green(line) if line.startswith("+") else S.red(line) if line.startswith("-") else S.dim(line))
    if preview["expect_updated_at"]:
        lines.append(S.dim(_("写入前会核对 updated_at 仍为 {0}，别人改过就不写入").format(preview['expect_updated_at'])))
    return lines


def render_tools(tools: list[dict]) -> list[str]:
    if not tools:
        return [S.dim(_("这个项目没有声明专用工具。项目可在 .agents/moe.sakanano.agent-pack/tools.json 声明。"))]
    lines = []
    for number, tool in enumerate(tools, 1):
        mark = S.green(_("可用")) if tool["state"] == "available" else S.yellow(_("不可用：{0}").format(tool['reason']))
        lines.append(f" {S.bold(S.cyan(str(number)))}  {S.bold(tool['title'])}  {mark}")
        if tool["description"]:
            lines.append(f"     {tool['description']}")
        lines.append(S.dim(_("     命令：{0}").format(' '.join(tool['command']))))
        account = _(" · 账号：{0}").format(tool['account']) if tool["account"] else ""
        lines.append(S.dim(_("     联网：{0}{1} · 写入：{2}").format(_('需要') if tool['network'] else _('不需要'), account, _('、').join(tool['writes']) or _('无'))))
    return lines


def render_capabilities(capabilities: list[dict]) -> list[str]:
    return [f"  {pad(item['title'], 16)}{S.green(_('可用')) if item['state'] == 'available' else S.yellow(_('不可用'))}"
            + (_("：{0}").format(item['reason']) if item["reason"] else "") for item in capabilities]


def render_error(error: EntryError) -> list[str]:
    lines = [S.red(_("出错：{0}").format(error))]
    lines += [f"  · {step}" for step in error.next_steps]
    return lines


# ---------------------------------------------------------------- commands

def _act_target(result: dict, number: int) -> dict:
    if not 1 <= number <= len(result["results"]):
        raise EntryError(_("没有第 {0} 项（共 {1} 项）").format(number, len(result['results'])), "not-found")
    return result["results"][number - 1]


def cmd_find(provider: Provider, args: argparse.Namespace) -> tuple[int, Any, list[str]]:
    if args.first and any(getattr(args, name) is not None for name in ("open", "reveal", "copy")):
        raise EntryError(_("首项快捷操作与指定序号操作不能同时使用"))
    criteria = (*args.terms, args.type, args.container, args.kind)
    if (args.first or args.terms) and not any((value or "").strip() for value in criteria):
        if not provider.simulated:
            provider.clear_last()
        raise EntryError(_("请提供查找词或过滤条件"))
    result = provider.find(args.terms, ext=args.type, container=args.container, kind=args.kind, limit=args.limit)
    lines = header(provider, _("找资料")) + render_find(result)
    targets = [(action, _act_target(result, number)) for action, number in
               (("open", args.open), ("reveal", args.reveal), ("copy", args.copy)) if number is not None]
    if args.output == "text" and args.first and result["results"]:
        targets.append((args.first, result["results"][0]))
    for action, item in targets:
        if not provider.simulated and not provider.last(expected=result["results"]):
            raise EntryError(_("上次结果已失效，请重新查找"), "not-found")
        done = provider.act(action, item["path"])
        result = {**result, "action": done}
        lines.append(done["message"])
    return (EXIT_OK if result["results"] else EXIT_ATTENTION), result, lines


def cmd_recent(provider: Provider, args: argparse.Namespace) -> tuple[int, Any, list[str]]:
    result = provider.recent(limit=args.limit)
    lines = header(provider, _("最近改动的交付物")) + render_find({**result, "total": result["returned"]})
    return EXIT_OK, result, lines


NUMBERED = {"o": "open", "f": "reveal", "c": "copy", "p": "path", "v": "versions", "r": "refs"}


def cmd_numbered(provider: Provider, args: argparse.Namespace) -> tuple[int, Any, list[str]]:
    if provider.simulated:
        raise EntryError(_("演示模式不保存跨进程序号，请在查找菜单中操作"), "unavailable")
    rows = provider.last()
    if not rows:
        raise EntryError(_("上次结果已失效，请重新查找"), "not-found")
    item = _act_target({"results": rows}, args.number)
    action = NUMBERED[args.command]
    if action == "versions":
        return EXIT_OK, item, render_versions(item)
    if action == "refs":
        result = provider.refs(item["path"], depth=args.depth)
        return EXIT_OK, result, render_refs(result)
    if args.output == "json":
        done = {**provider.act("path", item["path"]), "action": action}
    else:
        done = provider.act(action, item["path"])
    return EXIT_OK, done, [done["message"]]


def cmd_open(provider: Provider, args: argparse.Namespace) -> tuple[int, Any, list[str]]:
    action = "reveal" if args.reveal else "copy" if args.copy else "open"
    done = provider.act(action, args.path)
    return EXIT_OK, done, [done["message"]]


def cmd_refs(provider: Provider, args: argparse.Namespace) -> tuple[int, Any, list[str]]:
    result = provider.refs(args.path, depth=args.depth)
    return EXIT_OK, result, render_refs(result)


def cmd_progress(provider: Provider, args: argparse.Namespace) -> tuple[int, Any, list[str]]:
    result = provider.items(status=args.status, term=args.term)
    lines, _ignored = render_items(result, expand_closed=args.all or args.status in CLOSED)
    return (EXIT_OK if result["items"] or not (args.term or args.status) else EXIT_ATTENTION), result, \
        header(provider, _("看进展")) + lines


def cmd_show(provider: Provider, args: argparse.Namespace) -> tuple[int, Any, list[str]]:
    item = provider.item(args.item)
    return EXIT_OK, item, render_item(item)


def cmd_guide(provider: Provider, args: argparse.Namespace) -> tuple[int, Any, list[str]]:
    guide = provider.guide()
    return EXIT_OK, guide, header(provider, _("项目指南")) + render_guide(guide)


def cmd_health(provider: Provider, args: argparse.Namespace) -> tuple[int, Any, list[str]]:
    provider.reprompt = bool(getattr(args, "reprompt", False))
    health = provider.health()
    lines, _ignored = render_health(health, bool(getattr(args, "show_skipped", False)), bool(getattr(args, "details", False)))
    must = any(finding["level"] == "must" for finding in health["findings"])
    return (EXIT_ATTENTION if must else EXIT_OK), health, header(provider, _("检查项目与环境")) + lines


def cmd_fix(provider: Provider, args: argparse.Namespace) -> tuple[int, Any, list[str]]:
    if getattr(args, "accept_current", False):
        return _fix_accept_current(provider, args)
    if args.skip or args.unskip:
        return _fix_decisions(provider, args)
    choices = {path: "keep" for path in args.keep} | {path: "accept" for path in args.accept} \
        | {path: "append" for path in args.append}
    if args.confirm_discard:
        choices["_confirm"] = "\n".join(args.confirm_discard)
    for key, values in (("_merge", args.merge), ("_pick", args.pick), ("_diff", args.diff)):
        if values:
            choices[key] = "\n".join(values)
    if args.diff and args.apply:
        raise EntryError(_("--diff 只用于查看，不能与 --apply 同用"), "usage")
    if args.entry_name:
        choices["entry-name"] = args.entry_name
    ids, targets = _split_targets(args.ids)
    if targets:
        choices["_targets"] = "\n".join(targets)
    if args.reason:
        choices["_reason"] = args.reason
    plan = provider.fix_plan(ids, choices)
    if args.diff:  # --diff：只输出差异，不再重复完整预览
        diffs = {path: text for step in plan["steps"] if step["id"] == "update-content"
                 for path, text in (step["payload"].get("diffs") or {}).items()}
        blocked = next((step["blocked"] for step in plan["steps"] if step["id"] == "update-content" and step["blocked"]), "")
        lines = header(provider, _("修复与更新"))
        lines += [S.yellow(_("暂不能给出差异：{0}").format(blocked))] if blocked else \
            ["\n".join([diffs[path].rstrip("\n")] if diffs.get(path) else [_("（{0} 与新模板没有差异）").format(path)]) for path in args.diff]
        return EXIT_OK, {"plan": plan, "applied": False}, lines
    lines = header(provider, _("修复与更新")) + render_plan(plan, choices)
    if not args.apply:
        custom = [item["path"] for step in plan["steps"] for item in step["custom"] if item.get("content")]
        lines.append(S.dim(_("以上为预览，没有写入。确认后加 --apply。")))
        if custom:  # 建议命令一律带上文件名（以第一个定制文件为例，其余同理）
            name = custom[0]
            lines.append(S.dim(_("定制文件逐个处理，例如 {0}：--keep {0} 保留你的版本；--accept {0} 用新模板替换（会丢弃本地内容时再加 --confirm-discard {0}）；"
                                 "--merge {0} 三方合并（冲突块用 --pick {0}#<序号>=mine|theirs|both）；--diff {0} 只看差异。"
                                 ).format(name) + (_("AGENTS.md / CLAUDE.md 也可用 --append {0} 保留原文、只追加带标记的区块。").format(name)
                                                   if name in ("AGENTS.md", "CLAUDE.md") else "")))
        if any(item.get("options") for step in plan["steps"] for item in step["custom"]):
            lines.append(S.dim(_("不想要其中某项：fix --skip <ID> --reason …（ID 见 health / check）；只处理几项：在处理项后列出路径或字段。")))
        return EXIT_OK, {"plan": plan, "applied": False}, lines
    result = provider.apply_fix(plan, choices)
    failed = fix_failed(result)
    applied = any(item["status"] in ("applied", "simulated") for item in result["results"])
    return (EXIT_ATTENTION if failed else EXIT_OK), {"plan": plan, "applied": applied, "ok": not failed, **result}, lines + render_apply(result)


def _split_targets(ids: list[str]) -> tuple[list[str], list[str]]:
    if ids and ids[0] in ("add-skeleton", "profile"):
        return ids[:1], ids[1:]
    return ids, []


def _fix_accept_current(provider: Provider, args: argparse.Namespace) -> tuple[int, Any, list[str]]:
    """--accept-current: one batch of keep decisions in the project decisions file; project files stay untouched."""
    if not hasattr(provider, "accept_current"):
        raise EntryError(_("演示项目没有决定文件"), "usage")
    result = provider.accept_current(args.reason or "", args.apply)
    lines = header(provider, _("接受现状"))
    verb = _("已记录") if result["applied"] else _("将记录")
    if not result["count"]:
        lines.append(_("当前没有需要接受的脚手架差异。"))
    else:
        lines.append(_("{0}：把当前 {1} 项脚手架差异记为“已决定、保留现状”").format(verb, result["count"]))
        lines += [f"  {row['label']}" for row in result["categories"]]
        lines.append(_("  写入 {0}（随项目同步，换一台机器不再提示；理由：{1}）").format(result["file"], result["reason"]))
    for item in result["excluded"]:
        lines.append(S.yellow(_("  未包含（需要处理）：[{0}] {1}").format(item["id"], item["title"])))
    if not args.reason:
        lines.append(S.dim(_("没有写理由：建议加 --reason \"<原因>\"，以后审阅决定文件时看得懂。")))
    if not args.apply and result["count"]:
        lines.append(S.dim(_("以上为预览，没有写入。确认后加 --apply。之后只有新出现的差异（或模板期望内容变化的项）才会再次提示；"
                             "撤销单项：fix --unskip <ID>。")))
    return EXIT_OK, result, lines


def _fix_decisions(provider: Provider, args: argparse.Namespace) -> tuple[int, Any, list[str]]:
    """--skip / --unskip: write only the decision file; the check itself stays read-only."""
    if not hasattr(provider, "decide"):
        raise EntryError(_("演示项目没有决定文件"), "usage")
    result = provider.decide(args.skip, args.unskip, args.reason or "", args.apply)
    lines = header(provider, _("记录决定"))
    for item in result["decisions"]:
        if item["mode"] == "decide":
            verb = _("已记录") if item["applied"] else _("将记录")
            lines.append(_("  {0}：{1} → {2}").format(verb, item['id'], item['entry']['decision'])
                         + (_("（{0}）").format(item['entry']['reason']) if item["entry"].get("reason") else _("（没有写理由）"))
                         + _("，写入 {0}（{1}）").format(item['file'], _('随项目同步') if item['scope'] == 'project' else _('只在这台机器')))
        else:
            lines.append(_("  {0}：{1}（{2}）").format(_('已撤销') if item['applied'] else _('将撤销'), item['id'], item['file']))
    if not args.apply:
        lines.append(S.dim(_("以上为预览，没有写入。确认后加 --apply。")))
    return EXIT_OK, result, lines


def _record_change(args: argparse.Namespace) -> dict:
    status = "done" if args.close else "active" if args.reopen else args.status
    return {"title": args.title, "goal": args.goal, "slug": args.slug, "log": args.log,
            "next_action": args.next, "waiting_for": args.waiting, "status": status,
            "add_deliverable": args.add_deliverable}


def cmd_record(provider: Provider, args: argparse.Namespace) -> tuple[int, Any, list[str]]:
    target = None if args.item == "new" else args.item
    if target is None and not (args.title and args.goal):
        raise EntryError(_("新建事项需要 --title 与 --goal"), "usage")
    preview = provider.record_preview(target, _record_change(args))
    # 预览与写入分两次运行时，用预览当时的值核对；同一次运行里预览本身就是核对基准。
    for key in ("expect_updated_at", "expect_sha256"):
        if getattr(args, key):
            preview[key] = getattr(args, key)
    lines = header(provider, _("记录事项")) + render_preview(preview)
    if not args.apply:
        lines.append(S.dim(_("以上为预览，没有写入。确认后加 --apply。")))
        return EXIT_OK, {"preview": preview, "applied": False}, lines
    result = provider.record_apply(preview)
    lines += [S.green(result["verify"])]
    events = result.get("sop_events") or []
    if events:
        lines += ["", S.bold(_("命中流程（SOP）："))]
        for event in events:
            lines.append(_("  {0}（{1}）：{2}").format(event['id'], event['title'], event['trigger']))
            lines.append(S.dim(_("    是否按它执行由你决定；确认后运行：{0}").format(event['command'])))
    return EXIT_OK, {"preview": preview, "applied": True, **result}, lines


def cmd_tools(provider: Provider, args: argparse.Namespace) -> tuple[int, Any, list[str]]:
    tools = provider.tools()
    if args.tool is None:
        return EXIT_OK, tools, header(provider, _("项目工具")) + render_tools(tools)
    tool = next((tool for tool in tools if tool["id"] == args.tool), None)
    if tool is None:
        raise EntryError(_("项目没有声明这个工具：{0}").format(args.tool), "not-found",
                         [_("已声明：") + (_("、").join(tool["id"] for tool in tools) or _("（无）"))])
    lines = render_tools([tool])
    if not (args.run and args.apply):
        lines.append(S.dim(_("以上为说明，没有执行。确认后加 --run --apply。")))
        return EXIT_OK, tool, lines
    result = provider.run_tool(args.tool, expected=tool)
    return EXIT_OK, result, lines + [result["message"]]


def cmd_sop(provider: Provider, args: argparse.Namespace) -> tuple[int, Any, list[str]]:
    rest = list(args.sop_args)
    for flag in ("--output",):  # 子命令后面的 --output 交给本入口处理，保持与其他子命令一致
        if flag in rest and rest.index(flag) + 1 < len(rest):
            position = rest.index(flag)
            args.output = rest[position + 1]
            del rest[position:position + 2]
    if not rest:
        rest = ["list"]
    code, data, lines = provider.sop(rest)
    return code, data, header(provider, _("流程（SOP）")) + lines


EXT_HINTS = N_("需要 agent-pack 提供 agenthelm inventory：更新 agent-pack 或运行时后再试；本项目其他功能不受影响")


def cmd_extensions(provider: Provider, args: argparse.Namespace) -> tuple[int, Any, list[str]]:
    """技能与 MCP：全部只读。inventory 不可用时是「能力不可用」（退出码 4）并写明原因，不猜测。"""
    view = getattr(args, "ext_command", None) or "list"
    title = header(provider, _("技能与 MCP"))
    if view in ("move", "dedupe", "scope"):
        return _cmd_extensions_write(provider, args, view, title)
    if view == "list":
        data = provider.extensions_list(getattr(args, "kind", None), getattr(args, "client", None),
                                        getattr(args, "scope", None), getattr(args, "group", None) or "client")
    elif view == "dups":
        data = provider.extensions_dups(getattr(args, "kind", None))
    elif view == "show":
        data = provider.extensions_show(args.ref)
    else:
        data = provider.extensions_check(bool(getattr(args, "include_description", False)))
    if data["state"] != "available":
        raise EntryError(data["reason"], "unavailable", [_(EXT_HINTS)])
    data = {"view": view, **data}
    if view == "list":
        lines = ext.render_list(data, data["summary"])
    elif view == "dups":
        lines = ext.render_dups(data)[0]
    elif view == "show":
        lines = ext.render_show(data["entry"]) if data["view"] == "entry" else ext.render_group(1, data["group"])
    else:
        lines = ext.render_check(data)
    if view in ("list", "dups"):
        lines += [S.dim(note) for note in data["notes"]]
    return EXIT_OK, data, title + lines


def _cmd_extensions_write(provider: Provider, args: argparse.Namespace, view: str, title: list[str]) -> tuple[int, Any, list[str]]:
    """move / dedupe / scope：默认预览；--apply 必须带预览的 plan_digest。blocked、摘要不一致、读回失败都是 EXIT_ATTENTION。"""
    import project_ext_actions as actions  # noqa: PLC0415

    apply, expect = bool(args.apply), args.expect_plan
    if view == "move":
        result = provider.extensions_move(args.ref, args.to, mode=args.mode, keep_source=args.keep_source, allow_widen=args.allow_widen,
                                          confirm_content=args.confirm_project_content, apply=apply, expect=expect)
    elif view == "dedupe":
        result = provider.extensions_dedupe(args.group, keep=args.keep, retire_others=args.retire_others, keep_all=args.keep_all,
                                            note=args.note, ignore=args.ignore, unignore=args.unignore, apply=apply, expect=expect)
    else:
        result = provider.extensions_scope(args.ref, args.effective, allow_widen=args.allow_widen, apply=apply, expect=expect)
    attention = actions.finish(provider, view, result, getattr(args, "group", None))
    data = {"view": view, **result}
    return (EXIT_ATTENTION if attention else EXIT_OK), data, title + actions.render_action(result)


def cmd_capabilities(provider: Provider, args: argparse.Namespace) -> tuple[int, Any, list[str]]:
    capabilities = provider.capabilities()
    return EXIT_OK, capabilities, header(provider, _("能力状态")) + render_capabilities(capabilities)


def cmd_scenarios(_provider: Any, args: argparse.Namespace) -> tuple[int, Any, list[str]]:
    items = project_demo.describe()
    lines = [_("  --demo {0}{1}（{2}）").format(pad(item['id'], 10), item['name'], item['kind']) for item in items]
    lines.append("  --demo-fault " + " | ".join(project_demo.FAULTS))
    return EXIT_OK, {"scenarios": items, "faults": list(project_demo.FAULTS)}, lines


def interactive(args):
    return args.output == "text" and not args.no_input and sys.stdin.isatty() and sys.stdout.isatty()


def cmd_home(provider: Provider, args: argparse.Namespace) -> tuple[int, Any, list[str]]:
    if interactive(args):
        import project_menu
        return project_menu.run(provider), None, []
    data = home_snapshot(provider)
    if args.output == "json":
        return EXIT_OK, data, []
    import project_menu
    import dashboard_text
    lines = render_overview(provider, data) + ["", S.bold(_("可做的事"))]
    lines += dashboard_text.wrap([_("、").join(_(item[1]) for item in project_menu.MENU if item),
                                  _("在终端里直接运行可进入菜单；脚本中请用子命令，见 --help。")])
    return EXIT_OK, data, lines


COMMANDS: dict[str, Callable[[Any, argparse.Namespace], tuple[int, Any, list[str]]]] = {
    **dict.fromkeys(NUMBERED, cmd_numbered), "recent": cmd_recent,
    "find": cmd_find, "open": cmd_open, "refs": cmd_refs, "progress": cmd_progress, "show": cmd_show,
    "guide": cmd_guide, "health": cmd_health, "fix": cmd_fix, "record": cmd_record, "tools": cmd_tools,
    "sop": cmd_sop, "extensions": cmd_extensions, "capabilities": cmd_capabilities, "scenarios": cmd_scenarios, "home": cmd_home,
}


def parser() -> argparse.ArgumentParser:
    shared = argparse.ArgumentParser(add_help=False)
    result =argparse.ArgumentParser(prog="agenthelm project", description=_("项目入口：不需要 AI Agent 的项目自助菜单"),
                                     formatter_class=argparse.RawDescriptionHelpFormatter, epilog=_(USAGE))

    def globals_on(target: argparse.ArgumentParser, default: Any) -> None:
        def value(normal: Any) -> Any:
            return argparse.SUPPRESS if default is argparse.SUPPRESS else normal
        target.add_argument("--project", type=Path, default=value(None), help=_("项目目录；缺省从当前目录向上查找"))
        target.add_argument("--output", choices=("text", "json"), default=value("text"))
        target.add_argument("--no-input", action="store_true", default=value(False), help=_("不进入交互菜单"))
        target.add_argument("--demo", default=value(None), help=_("演示场景：study / personal / research / blank"))
        target.add_argument("--demo-fault", default=value(None), choices=project_demo.FAULTS)
        target.add_argument("--offline", action="store_true", default=value(False),
                            help=_("不联网：版本检查只用缓存，需要联网的维护只预览"))
        target.add_argument("--via-launcher", type=int, default=value(None), help=argparse.SUPPRESS)

    globals_on(result, None)
    globals_on(shared, argparse.SUPPRESS)
    sub = result.add_subparsers(dest="command")

    def positive(value: str) -> int:
        number = int(value)
        if number < 1:
            raise argparse.ArgumentTypeError(_("序号或数量无效"))
        return number

    def add(name: str, help_text: str) -> argparse.ArgumentParser:
        return sub.add_parser(name, parents=[shared], help=help_text)

    project_graph.register(add("graph", _("收录选择与关系图")), shared)
    find = add("find", _("找资料"))
    find.add_argument("terms", nargs="*")
    find.add_argument("--kind", help=_("角色：deliverable / draft / source / data / image / script / process / project-file"))
    find.add_argument("--type", "--ext", help=_("文件类型，如 pdf、xlsx"))
    find.add_argument("--in", dest="container", help=_("限定事项或目录（片段）"))
    find.add_argument("--limit", type=int, default=10)
    for action in ("open", "reveal", "copy"):
        find.add_argument(f"--{action}", type=int, metavar="N", help=_("对第 N 项执行 {0}").format(action))
    shortcuts = find.add_mutually_exclusive_group()
    for key in ("o", "f", "c"):
        shortcuts.add_argument("-" + key, dest="first", action="store_const", const=NUMBERED[key],
                               help=_("对首项执行 {0}（JSON 只查询）").format(NUMBERED[key]))
    add("recent", _("最近改动的交付物")).add_argument("--limit", type=positive, default=15)
    for key, action in NUMBERED.items():
        numbered = add(key, _("对上一次查找的第 N 项执行 {0}").format(action))
        numbered.add_argument("number", type=int, metavar="N")
        if key == "r":
            numbered.add_argument("--depth", type=positive, default=1)
    opener = add("open", _("打开资料"))
    opener.add_argument("path")
    opener.add_argument("--reveal", action="store_true")
    opener.add_argument("--copy", action="store_true")
    refs = add("refs", _("引用关系"))
    refs.add_argument("path")
    refs.add_argument("--depth", type=positive, default=1)
    progress = add("progress", _("看进展"))
    progress.add_argument("term", nargs="?")
    progress.add_argument("--status", choices=tuple(GROUP_LABEL))
    progress.add_argument("--all", action="store_true", help=_("同时列出已完成与放弃的事项"))
    add("show", _("事项详情")).add_argument("item")
    add("guide", _("项目指南"))
    health = add("health", _("检查项目与环境"))
    health.add_argument("--show-skipped", action="store_true", help=_("列出被你跳过的项及理由"))
    health.add_argument("--details", action="store_true", help=_("同类建议逐项展开（默认合并为一行）"))
    health.add_argument("--reprompt", action="store_true", help=_("忽略已记录的决定，重新评估全部差异"))
    fix = add("fix", _("修复与更新"))
    fix.add_argument("ids", nargs="*", help=_("处理项；add-skeleton / profile 后可跟路径 / 字段；update-content 是项目内容刷新的另一入口，项目有内容锁时推荐 agenthelm update --only content"))
    fix.add_argument("--skip", action="append", default=[], metavar="ID", help=_("永久跳过这个发现（记入决定文件）"))
    fix.add_argument("--unskip", action="append", default=[], metavar="ID", help=_("撤销对这个发现的跳过"))
    fix.add_argument("--accept-current", action="store_true", dest="accept_current",
                     help=_("把当前全部脚手架差异一次性记为“已决定、保留现状”（写入随项目同步的决定文件；默认预览，--apply 写入；与 --reason 合用）"))
    fix.add_argument("--reason", help=_("--skip / --accept-current 的理由（建议写；随项目同步，换一台机器也看得到）"))
    fix.add_argument("--apply", action="store_true")
    fix.add_argument("--keep", action="append", default=[])
    fix.add_argument("--accept", action="append", default=[])
    fix.add_argument("--append", action="append", default=[])
    fix.add_argument("--confirm-discard", action="append", default=[], dest="confirm_discard")
    fix.add_argument("--merge", action="append", default=[], metavar=_("文件"),
                     help=_("update-content：三方合并这个文件（还原升级前的基线，保留你的改动并带入新模板的变化；--apply 前先备份）"))
    fix.add_argument("--pick", action="append", default=[], metavar=_("文件#块=mine|theirs|both"),
                     help=_("update-content：为 --merge 的冲突块选择 mine（保留你的）/ theirs（取新模板）/ both（两边都留）"))
    fix.add_argument("--diff", action="append", default=[], metavar=_("文件"), help=_("update-content：只查看这个文件与新模板的完整差异，不写入"))
    fix.add_argument("--entry-name", help=_("add-entry：启动器文件名（缺省 menu）"))
    record = add("record", _("记录事项"))
    record.add_argument("item", help=_("事项，或 new 新建"))
    for name in ("title", "goal", "slug", "log", "next", "waiting"):
        record.add_argument(f"--{name}")
    record.add_argument("--add-deliverable", action="append", default=[], metavar=_("路径"),
                        help=_("登记资料或交付物（相对项目根目录，可重复）"))
    record.add_argument("--status", choices=tuple(GROUP_LABEL))
    record.add_argument("--close", action="store_true")
    record.add_argument("--reopen", action="store_true")
    record.add_argument("--expect-updated-at", help=_("只在事项的 updated_at 仍为这个值时写入（取自预览的 JSON）"))
    record.add_argument("--expect-sha256", help=_("只在权威记录的内容摘要仍为这个值时写入（取自预览的 JSON）"))
    record.add_argument("--apply", action="store_true")
    tools = add("tools", _("项目工具"))
    tools.add_argument("tool", nargs="?")
    tools.add_argument("--run", action="store_true")
    tools.add_argument("--apply", action="store_true")
    sop_parser = add("sop", _("流程（SOP）：用户自己的步骤序列，触发、前置检查、逐步记录"))
    sop_parser.add_argument("sop_args", nargs=argparse.REMAINDER, help=_("子命令与参数，见 agenthelm project sop --help"))
    extensions = add("extensions", _("技能与 MCP：只读清单、重复、详情与机械体检"))
    extensions_sub = extensions.add_subparsers(dest="ext_command")

    def add_ext(name: str, help_text: str) -> argparse.ArgumentParser:
        return extensions_sub.add_parser(name, parents=[shared], help=help_text)

    static = add_ext("static", _("离线清单与项目开关，不需要 Profile"))
    static.add_argument("--also", type=Path, action="append", default=[], help=_("另选项目目录，可重复"))
    listing = add_ext("list", _("按客户端、作用域或重复分组列出技能与 MCP"))
    listing.add_argument("--kind", choices=("skill", "mcp"), help=_("只看技能或只看 MCP"))
    listing.add_argument("--client", help=_("只看某个客户端，如 claude、codex、cursor"))
    listing.add_argument("--scope", help=_("只看某个作用域，如 user、project、local"))
    listing.add_argument("--group", choices=("client", "scope", "dup"), default="client", help=_("分组方式（默认 client）"))
    add_ext("dups", _("重复组：同名、同指纹、同名不同内容；只在官方文档写明优先级时才说哪份生效")).add_argument(
        "--kind", choices=("skill", "mcp"), help=_("只看技能或只看 MCP"))
    add_ext("show", _("条目详情（引用 <kind>:<名>@<客户端>:<作用域>、条目名或分组 id）；MCP 不显示命令参数与任何值")).add_argument("ref")
    check = add_ext("check", _("技能体检：只列机械事实与阈值，不打分、不排名、不建议删除"))
    check.add_argument("--include-description", action="store_true", dest="include_description",
                       help=_("同时比较 description 文本相似度（阈值 0.6，没有外部依据，只作提示）"))
    for name_, text_ in (("move", _("移动或复制一个技能（默认预览；--apply 才写；转发给 agenthelm relocate）")),
                         ("dedupe", _("处置一组重复（默认预览；--apply 才写；转发给 agenthelm dedupe）")),
                         ("scope", _("设置条目的生效范围：写 Project Profile 的声明（默认预览；--apply 先备份再写）"))):
        action = add_ext(name_, text_)
        if name_ == "dedupe":
            action.add_argument("group", help=_("分组 id（来自 agenthelm dedupe --list）"))
            action.add_argument("--keep", help=_("保留的条目引用（配合 --retire-others）"))
            action.add_argument("--retire-others", action="store_true", dest="retire_others", help=_("归档其余技能副本（MCP 副本只给手工命令）"))
            action.add_argument("--keep-all", action="store_true", dest="keep_all", help=_("都保留并记录备注（只写机器级决定文件）"))
            action.add_argument("--note", help=_("--keep-all 的备注"))
            action.add_argument("--ignore", action="store_true", help=_("在本机忽略这一组"))
            action.add_argument("--unignore", action="store_true", help=_("撤销忽略"))
        else:
            action.add_argument("ref", help=_("条目引用 <kind>:<名>@<客户端>:<作用域>"))
        if name_ == "move":
            action.add_argument("--to", required=True, help=_("目标 <客户端>:<作用域>，如 codex:project"))
            action.add_argument("--mode", choices=("copy", "link"), help=_("copy（默认）或 link"))
            action.add_argument("--keep-source", action="store_true", dest="keep_source", help=_("复制并保留源（默认归档源）"))
            action.add_argument("--confirm-project-content", action="store_true", dest="confirm_project_content",
                                help=_("确认进入项目目录的内容许可证合适且不含私有内容（用户级→项目级需要）"))
        if name_ == "scope":
            action.add_argument("--effective", required=True, choices=("project", "user"), help=_("生效范围：project 仅此项目；user 所有项目"))
        if name_ != "dedupe":
            action.add_argument("--allow-widen", action="store_true", dest="allow_widen", help=_("允许放宽（项目→用户级）"))
        action.add_argument("--apply", action="store_true", help=_("确认并写入（需要 --expect-plan）"))
        action.add_argument("--expect-plan", dest="expect_plan", help=_("预览里的 plan_digest；应用时摘要不一致即拒绝"))
    add("capabilities", _("能力状态"))
    add("scenarios", _("列出演示场景"))
    return result


def emit(output: str, code: int, command: str, data: Any, lines: list[str], demo: bool) -> None:
    if output == "json":
        ok = code in (EXIT_OK, EXIT_ATTENTION) and not (command == "fix" and data.get("ok") is False)
        print(json.dumps({"ok": ok, "attention": code == EXIT_ATTENTION,
                          "exit_code": code, "command": command, "demo": demo, "data": data}, ensure_ascii=False, indent=2))
    elif lines:
        print("\n".join(lines))


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    machine = "--output=json" in argv or any(argv[i:i + 2] == ["--output", "json"] for i in range(len(argv)))
    captured = io.StringIO()
    graph_args = "graph" in argv
    try:
        with contextlib.redirect_stdout(captured) if machine else contextlib.nullcontext():
            with contextlib.redirect_stderr(io.StringIO()) if graph_args else contextlib.nullcontext():
                args = parser().parse_args(argv)
    except SystemExit as exc:
        code = EXIT_OK if exc.code in (0, None) else EXIT_USAGE
        if machine:
            if code == EXIT_OK:
                emit("json", code, "help", {"help": captured.getvalue()}, [], "--demo" in argv)
            else:
                print(json.dumps({"ok": False, "exit_code": code, "error": {"code": "usage",
                                  "message": _("命令参数无效，请查看 --help"), "next": []}}, ensure_ascii=False))
        elif graph_args and code != EXIT_OK:
            print(_("命令参数无效，请查看 --help"), file=sys.stderr)
        return code
    command = args.command or "home"
    try:
        if command == "graph":
            if args.operation is None and interactive(args) and not (args.demo or args.demo_fault):
                import project_menu
                return project_menu.standalone(project_menu.graph_screen, args.project)
            data = project_graph.run(args, check_entry_api)
            code = EXIT_OK if data["outcome"] == "ok" else EXIT_ATTENTION
            lines = project_graph.render(data, compact=getattr(args, "compact", False))
            emit(args.output, code, command, data, lines, False)
            return code
        if command == "scenarios":
            code, data, lines = cmd_scenarios(None, args)
            emit(args.output, code, command, data, lines, True)
            return code
        if command == "extensions" and args.ext_command == "static":
            if args.demo or args.demo_fault:
                raise EntryError(_("演示仅提供示例清单，不连接本机扩展。"), "unavailable")
            projects = [args.project or Path.cwd(), *args.also]
            if interactive(args):
                import project_menu
                return project_menu.standalone(project_inventory.screen, HOST, projects, args.offline)
            data = project_inventory.refresh(HOST, projects)
            emit(args.output, EXIT_OK, command, data, project_inventory.render(data), False)
            return EXIT_OK
        try:
            provider = open_provider(args)
        except EntryError as exc:
            if (exc.code != "not-a-project" or command != "extensions"
                    or args.ext_command not in (None, "list")):
                raise
            root = args.project or Path.cwd()
            if args.ext_command is None and interactive(args):
                import project_menu
                return project_menu.standalone(project_inventory.screen, HOST, [root], args.offline)
            provider = ext.StaticListing(project_inventory.refresh(HOST, [root]))
        check_entry_api(provider.entry_api)
        code, data, lines = COMMANDS[command](provider, args)
        emit(args.output, code, command, data, lines, provider.simulated)
        return code
    except EntryError as exc:
        if (command == "fix" and not args.demo and args.apply and "rebuild-index" in _split_targets(args.ids)[0]
                and not (args.skip or args.unskip or args.accept_current or args.diff)):
            assets.discard_stale(args.project)
        code = EXIT_BY_CODE.get(exc.code, EXIT_USAGE)
        if args.output == "json":
            print(json.dumps({"ok": False, "exit_code": code, "command": command, "demo": bool(args.demo),
                              "error": {"code": exc.code, "message": str(exc), "next": exc.next_steps,
                                        **getattr(exc, "migration", {})}},
                             ensure_ascii=False, indent=2))
        else:
            print("\n".join(render_error(EntryError(str(exc), exc.code, exc.next_steps))), file=sys.stderr)
        return code
    except KeyboardInterrupt:
        print()
        return EXIT_INTERRUPTED


if __name__ == "__main__":
    raise SystemExit(main())
