"""Project entry adapter for the host's static inventory, discovery and guarded switches."""
from __future__ import annotations

import getpass
import json
import warnings
from pathlib import Path

from i18n_orchestrator import _
from project_base import EntryError


def unavailable():
    return EntryError(_("请通过带静态清单的 agenthelm project 进入，或离线更新运行时。"), "unavailable")


def modules(host):
    # Only use the host's own runtime. No PATH lookup or project-supplied plugin location.
    if host is None or not hasattr(host, "resolve_plugin"):
        raise unavailable()
    try:
        import agent_pack_control as control
        import agent_pack_capability_probe as probe
        for module in (control, probe):
            if Path(module.__file__).resolve().parent != Path(host.__file__).resolve().parent:
                raise unavailable()
        return control, probe
    except (ImportError, AttributeError, OSError):
        raise unavailable() from None


def refresh(host, projects):
    control, _probe = modules(host)
    try:
        report = control.refresh(host.current_env().home, projects)
        # Static inventory has directory basenames but no verified asset boundaries.
        # Keep order, project IDs and the snapshot used by the control interface.
        return dict(report, projects=[dict(item, label=_("项目")) for item in report["projects"]])
    except control.ERRORS:
        raise EntryError(_("无法读取项目或配置，请检查所选目录后刷新。"), "unavailable") from None


def facts(report, row):
    lines = [f"{row['client']} · {row['scope']} · {row['source_kind']} · {row['store']}",
             f"{row['kind']} {row['name']} · {row['ref']} · {row['revision']}",
             f"logical_id={row['logical_id']}  source_id={row['source_id']}  file_id={row['file_id']}",
             f"ownership={row['ownership']['status']}  project_id={row['project_id'] or '*'}"]
    for key, fact in row["status"].items():
        lines.append(f"  {key}={fact['state']} · {fact['evidence']} {fact.get('source', '')} "
                     f"· {fact['reason']} · {fact.get('checked_at', report['checked_at'])}")
    return lines


def render(report):
    lines = [_("离线静态清单。配置和开关不能证明会话已加载。"), report["snapshot_id"], report["checked_at"]]
    for index, project in enumerate(report["projects"], 1):
        lines.append(f"{index}  {project['label']}  {project['project_id']}")
    for row in report["skills"] + report["mcps"]:
        lines.extend(facts(report, row))
    for item in report["unknown"]:
        lines.append(f"? {item['project_id'] or '*'} {item['client']} {item['store']} {item['reason']}")
    return lines


def control_plan(host, projects, pid, row, action, digest=None):
    control, _probe = modules(host)
    env = host.current_env()
    manager = None
    if row["kind"] == "skill":
        manager = host.resolve_plugin("opinion-manager", env,
                                      accept=lambda p: (p / "runtime/route_check.py").is_file()).path
    return control.control(env.home, projects, selected_project_id=pid, client=row["client"],
                           ref=row["ref"], action=action, manager=manager, apply=digest is not None,
                           expect_plan=digest)


def switch(menu, host, projects, report, pid, row, action):
    plan = control_plan(host, projects, pid, row, action)["plan"]
    print(f"{action} · {pid} · {row['client']} · {row['name']} · {row['ref']}")
    for key in ("routes", "aliases", "conflicts", "effects"):
        if key in plan:
            print("route_impacts" if key == "routes" else key, json.dumps(plan[key], ensure_ascii=False))
    if (plan["status"] != "ready" or plan.get("snapshot_id") != report["snapshot_id"]
            or plan.get("revision") != row["revision"] or plan.get("routes", {}).get("unknown_projects")):
        print(_("已阻止 · {0}。请核对 {1} 和项目路由，再刷新。").format(
            plan.get("reason", "refresh-static"), plan["manual"]))
        return
    print(_("仅更改当前项目的 {0} 和本机恢复记录。保留源文件和批准状态。恢复依赖原记录。").format(plan["setting"]))
    print(".claude/settings.local.json" if row["kind"] == "skill" else "~/.claude.json · projects[project]")
    print(plan["plan_digest"])
    if menu.ask(_("输入 yes 确认本次操作，回车取消")).lower() != "yes":
        return
    done = control_plan(host, projects, pid, row, action, plan["plan_digest"])["applied"]
    if done["status"] != "applied" or done.get("readback", {}).get("ok") is not True:
        menu.ATTENTION[0] = True
        print(_("未确认完成，请核对恢复结果并刷新。"), done["status"], done.get("reason", ""))
        for key in ("restored", "unrestored"):
            print(key, done.get(key, []))
        return
    print(_("配置已读回。请重启客户端或新建会话，用 {0} 复核。MCP 可能仍需项目批准。").format(plan["manual"]))
    for fact in done["readback"]["readiness"]:
        print(f"{fact['kind']}={fact['state']} · {fact['evidence']} · {fact['checked_at']}")


def hidden(prompt):
    # Never fall back to an echoed prompt or put evidence in readline history.
    with warnings.catch_warnings():
        warnings.simplefilter("error", getpass.GetPassWarning)
        try:
            return getpass.getpass(prompt + " › ")
        except (getpass.GetPassWarning, EOFError, OSError):
            raise EntryError(_("无法安全输入，已取消。"), "unavailable") from None


def discover(menu, host, projects, report, pid, row, action, offline):
    _control, probe = modules(host)
    identity = dict(project_id=pid, ref=row["ref"], revision=row["revision"], snapshot_id=report["snapshot_id"])
    print(json.dumps(identity))
    home = host.current_env().home
    try:
        options = {}
        if action in ("i", "c"):
            raw = hidden(_("粘贴已脱敏且绑定此选择的单行客户端 JSON（未核验），回车取消")).encode()
            if not raw or len(raw) > probe.mcp.MAX_BYTES:
                return
            options["client_record"] = probe.mcp.decode(raw)
        if action in ("p", "c"):
            if offline:
                print(_("离线模式不启动程序或联网。"))
                return
            remote = row["transport"] == "http"
            target = hidden(_("核对原配置后输入公开 HTTPS 地址或可信程序绝对路径，不含凭据，回车取消"))
            if not target:
                return
            trust = {"trust_https" if remote else "trust_executable": target}
            preview = probe.probe(home, projects, **identity, **trust, prepare_probe=True)
            if "error" in preview:
                print(preview["error"], preview["manual_review"])
                return
            print(probe.render_text(preview))
            if "executable_sha256" in preview:
                print("SHA256", preview["executable_sha256"], "argc", preview["argument_count"])
            print(_("将访问所选 HTTPS 地址。") if remote else _("将启动所选程序，程序本身可能有副作用。"))
            if menu.ask(_("只握手和发现工具，不调用工具。输入 yes 授权本次检查")).lower() != "yes":
                return
            options.update(trust, expect_target=preview["target_digest"])
        result = probe.probe(home, projects, **identity, **options, expand_tools=True)
        print(probe.render_text(result))
        for key in ("client_tools", "independent"):
            side = result[key]
            print(side["source"], side.get("checked_at", "-"), "connected=" + side["connected"],
                  "pages=" + str(side["pages"]))
    except (probe.Refused, probe.mcp.Failure) as exc:
        print(_("检查已拒绝，请核对来源、批准和授权后刷新。"), exc.args[0])
    except (OSError, RuntimeError, ValueError, KeyError, TypeError, AttributeError):
        print(_("检查已拒绝，请核对来源、批准和授权后刷新。"))


def detail(menu, host, projects, report, pid, row, offline):
    menu.show(facts(report, row))
    owner = row["ownership"]
    if owner["status"] in ("legacy", "ambiguous") or owner["project_id"] not in (None, pid):
        print(_("归属未核实。用 inventory --static --project 核对项目 ID、来源和物理文件，再到客户端核对。旧名称不能授权。"))
        return
    native = row["source_kind"] == "native"
    writable = native and row["client"] == "claude" and row["scope"] == "project" and row["project_id"] == pid
    mcp = native and row["kind"] == "mcp"
    if writable:
        print(_("d 停用 · u 恢复（先预览）"))
    else:
        print(_("该客户端或来源只读，请在客户端中管理。"))
    if mcp:
        print(_("i 导入未核验记录 · p 受控发现并展开 · c 导入并对照发现。请在客户端 /mcp 或 MCP 设置中手动登录、批准并刷新。"))
    if not (writable or mcp):
        return
    action = menu.ask(_("操作，回车返回"))
    if writable and action in ("d", "u"):
        switch(menu, host, projects, report, pid, row, "disable" if action == "d" else "restore")
    elif mcp and action in ("i", "p", "c"):
        discover(menu, host, projects, report, pid, row, action, offline)
    else:
        print(_("没有这个操作。"))


def screen(host, projects, offline):
    import project_menu as menu

    projects = list(dict.fromkeys(projects))
    report = refresh(host, projects)
    pid = report["projects"][0]["project_id"]
    print(_("离线静态清单。配置和开关不能证明会话已加载。"))
    while True:
        if not any(p["project_id"] == pid for p in report["projects"]):
            raise EntryError(_("所选目录已变更。请重新选择项目并核对项目 ID。"), "conflict")
        for index, project in enumerate(report["projects"]):
            mark = "*" if project["project_id"] == pid else " "
            print(f"{mark} {index + 1}  {project['label']}  {project['project_id']}")
        print(report["checked_at"], report["snapshot_id"])
        rows = [r for r in report["skills"] + report["mcps"] if pid in r["project_ids"]]
        for index, row in enumerate(rows, 1):
            print(f"{index}  {row['client']} {row['kind']} {row['name']} · {row['scope']} "
                  f"{row['source_kind']} {row['store']} · {row['file_id']}")
        for item in report["unknown"]:
            if item["project_id"] in (None, pid):
                print(f"? {item['client']} {item['store']} {item['reason']}")
        print(_("a 添加目录 · s2 切换到项目 2 · r 刷新手改 · 条目序号看状态和操作 · 回车返回"))
        line = menu.ask(_("扩展清单"))
        if line == "a":
            try:
                path = Path(menu.ask(_("项目目录")))
                paths = list(dict.fromkeys([*projects, path]))
                fresh = refresh(host, paths)
                control, _probe = modules(host)
                added_id = control.core.project_id(path)
            except (RuntimeError, OSError, ValueError):
                print(_("无法读取项目或配置，请检查所选目录后刷新。"))
                continue
            except menu.Back:
                continue
            except EntryError as exc:
                menu.fail(exc)
                continue
            projects, report = paths, fresh
            pid = added_id
        elif line == "r":
            report = refresh(host, projects)
        elif line.startswith("s") and len(line) < 12 and line[1:].isdecimal() and 0 < int(line[1:]) <= len(report["projects"]):
            pid = report["projects"][int(line[1:]) - 1]["project_id"]
        elif len(line) < 12 and line.isdecimal() and 0 < int(line) <= len(rows):
            try:
                menu.sub(detail, menu, host, projects, report, pid, rows[int(line) - 1], offline)
            except EntryError as exc:
                menu.fail(exc)
            report = refresh(host, projects)
        else:
            print(_("没有这一项。"))
