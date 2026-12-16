"""项目入口的真实数据来源：读当前项目，不调用模型，不需要 AI 客户端。

- 找资料复用交付物台账（assets.py），台账在用户缓存里，项目文件是权威；
- 看进展读 Case（case.py 的格式），或项目在 ``entry.items`` 声明的事项工具的只读接口；
- 检查汇总运行环境、入口、资料索引、事项记录、记忆与（经 agent-pack 的）插件和模板状态；
- 维护与写入分别在 project_maintain.py、project_write.py。

返回结构与 project_demo 一致，界面层不区分来源。
"""
from __future__ import annotations

import hashlib
import json
import os
import platform
import re
import shlex
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

import assets
import graph_view
import search_state
import memory as memory_tool
import case_structure as structure
import case as case_tool
import project_extensions
import project_maintain
import private_paths
import project_write
import sop as sop_tool
from project_base import (GROUP_KEYS, LAUNCHER_API, EntryError, entry_section, find_profile_root, inside,
                          read_profile, sop_call)
from i18n_orchestrator import _  # noqa: E402
from i18n_orchestrator import _  # noqa: E402

RECORD_STAMP = re.compile(r"^(\d{4}-\d{2}-\d{2}T[0-9:]{5,8}(?:Z|[+-]\d{2}:\d{2})?)\s+(.*)$")
TOOL_TIMEOUT_SECONDS = 30


def now_iso() -> str:
    return datetime.now().astimezone().replace(microsecond=0).isoformat()


def last_record(body: str) -> dict | None:
    """The newest bullet under the work-log section, in either language (records are appended, so the last one)."""
    name = structure.existing_heading(body, "work_log")
    if name is None:
        return None
    marker = f"## {name}\n"
    start = body.find(marker)
    end = body.find("\n## ", start + len(marker))
    lines = [line[2:].strip() for line in body[start + len(marker):None if end < 0 else end].splitlines()
             if line.startswith("- ")]
    if not lines:
        return None
    match = RECORD_STAMP.match(lines[-1])
    return {"at": match.group(1), "text": match.group(2)} if match else {"at": "", "text": lines[-1]}


class RealProvider(project_extensions.ExtensionsMixin):
    simulated = False

    def __init__(self, start: Path | None, explicit: bool, *, offline: bool = False, host: Any = None,
                 via_launcher: int | None = None) -> None:
        self.project_start = start
        self.root = find_profile_root(start, explicit)
        self.profile = read_profile(self.root)
        self.entry = entry_section(self.profile)
        self.entry_api = self.entry["api"]
        self.public_name = _("项目")
        work = self.profile.get("work") if isinstance(self.profile.get("work"), dict) else {}
        self.work_mode = work.get("mode") or "legacy"
        case = work.get("case") if isinstance(work.get("case"), dict) else {}
        self.case_command = case.get("command")
        self.offline = offline
        self.host = host
        self.via_launcher = via_launcher
        self._health: dict | None = None
        self._items: dict | None = None
        self.reprompt = False  # health/check：忽略已记录的决定，重新评估
        self._skipped: list[dict] = []
        self._private_skipped: list[dict] = []  # 已登记跳过的 private-* 发现（与 check_updates 的 _skipped 分开收集）

    # -------------------------------------------------------------- shared pieces

    def assets_project(self) -> assets.Project:
        try:
            return assets.Project(self.root)
        except assets.AssetError as exc:
            raise EntryError(_("资料扫描范围配置有误：{0}").format(exc), "profile-invalid",
                             [_("检查 Profile 的 work.case.root 与 work.assets.roots")]) from exc

    def index_state(self) -> dict:
        def verified(project, public):
            self.public_name = graph_view.project_title(project, public)

        self.public_name = _("项目")
        try:
            state = assets.status(self.assets_project(), on_verified=verified)
        except (EntryError, assets.AssetError):
            return {"status": "broken", "built_at": "", "file_count": 0}
        status = {"fresh": "fresh", "stale": "stale", "missing": "missing"}.get(state["status"], "broken")
        return {"status": status, "built_at": state.get("built_at", ""), "file_count": state.get("file_count", 0)}

    def launcher(self) -> str | None:
        return self.entry["launcher"]

    def command_prefix(self) -> str:
        return f"./{self.launcher()}" if self.launcher() else "agenthelm project"

    # -------------------------------------------------------------- overview

    def overview(self, *, observations=()) -> dict:
        import project_dashboard
        data = project_dashboard.overview(self, now_iso(), observations)
        self.public_name = data["name"]
        return data

    # -------------------------------------------------------------- find

    def find(self, terms: list[str], *, ext: str | None = None, container: str | None = None,
             kind: str | None = None, limit: int = 10) -> dict:
        project = self.assets_project()
        try:
            result = search_state.search(project, terms, ext=ext, container=container, kind=kind, limit=limit)
        except assets.AssetError as exc:
            if exc.code != "index-broken":
                raise EntryError(_("查找失败：{0}").format(exc), "unavailable") from exc
            raise EntryError(_("查找失败：{0}").format(exc), "index-broken",
                             [_("重建资料索引（只改用户缓存）：fix rebuild-index --apply")]) from exc
        return {**result, "index": self.index_state()}

    def recent(self, limit: int = 15) -> dict:
        try:
            result = search_state.recent(self.assets_project(), limit=limit)
        except assets.AssetError as exc:
            raise EntryError(_("查找失败：{0}").format(exc), "unavailable") from exc
        return {**result, "index": self.index_state()}

    def clear_last(self) -> None:
        try:
            search_state.clear_last(self.assets_project())
        except assets.AssetError as exc:
            raise EntryError(_("无法更新上一次查找结果"), "unavailable") from exc

    def last(self, expected: list[dict] | None = None) -> list[dict]:
        try:
            return search_state.load_last(self.assets_project(), expected=expected)
        except EntryError:
            return []  # The current Profile cannot authorize a previous result.

    def refs(self, path: str, *, depth: int = 1) -> dict:
        try:
            result = assets.refs(self.assets_project(), path, depth=depth)
        except assets.AssetError as exc:
            code = "not-found" if exc.code == "unknown-path" else "index-broken"
            raise EntryError(_("查不到引用关系：{0}").format(exc), code) from exc
        return {"path": result["path"], "inbound": [item["src"] for item in result["inbound"]],
                "outbound": [item["dst"] for item in result["outbound"]],
                "affected": result.get("affected_containers", []),
                "inbound_details": result["inbound"], "outbound_details": result["outbound"]}

    def act(self, action: str, path: str) -> dict:
        target = inside(self.root, path, _("路径"))
        if not target.exists():
            raise EntryError(_("文件不存在：{0}").format(path), "not-found", [_("索引可能过期：重新查找一次")])
        absolute = str(target)
        if action == "path":
            return {"action": action, "path": path, "executed": False, "absolute": absolute, "message": absolute}
        verbs = {"open": _("打开"), "reveal": _("显示所在目录"), "copy": _("复制路径")}
        command = None if os.environ.get("AGENTHELM_OPEN") == "print" else _open_command(action, target)
        if command and shutil.which(command[0]):
            completed = subprocess.run(command, input=absolute.encode("utf-8") if action == "copy" else None,
                                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False,
                                       timeout=15)
            if completed.returncode == 0:
                return {"action": action, "path": path, "executed": True, "absolute": absolute,
                        "message": _("已{0}：{1}").format(verbs[action], path)}
        return {"action": action, "path": path, "executed": False, "absolute": absolute,
                "message": _("这台机器不能直接{0}，绝对路径：{1}").format(verbs[action], absolute)}

    # -------------------------------------------------------------- progress

    def items_source(self) -> str:
        items = self.entry["items"]
        if items:
            return _("项目工具 {0}（只读接口 list）").format(' '.join(items['command']))
        if self.case_command:
            return _("{0}/*/CASE.md（只读，写入由项目 Case 工具管理）").format(self._case_root_text())
        return _("{0}/*/CASE.md（默认 Case 工具）").format(self._case_root_text())

    def _case_root_text(self) -> str:
        work = self.profile.get("work") or {}
        return str((work.get("case") or {}).get("root") or "cases")

    def items(self, *, status: str | None = None, term: str | None = None) -> dict:
        if self._items is None:
            self._items = self._load_items()
        rows = [item for item in self._items["items"]
                if (not status or item["group"] == status) and (not term or _item_hits(term, item))]
        return {**self._items, "items": rows}

    def _load_items(self) -> dict:
        adapter = self.entry["items"]
        if adapter:
            raw = self._run_items_tool(adapter)
            status_map = adapter.get("status_map") or {}
            rows = [self._normalize(item, status_map) for item in raw]
            return {"items": rows, "invalid": [], "source": self.items_source(), "read_at": now_iso()}
        if self.work_mode != "case-workspace":
            raise EntryError(_("这个项目没有使用 Case 工作目录，也没有声明事项工具"), "unavailable",
                             [_("work.mode 为 legacy：事项由项目自己的方式管理"),
                              _("如需在本入口查看，可在 Profile 的 entry.items 声明事项工具（见 case-workspaces.md「项目入口适配」）")])
        try:
            project = case_tool.Project(self.root)
        except case_tool.CaseError as exc:
            raise EntryError(_("读不了事项：{0}").format(exc), "profile-invalid") from exc
        rows, invalid = [], []
        for directory in project.case_dirs():
            path = directory / "CASE.md"
            relative = path.relative_to(self.root).as_posix()
            try:
                data, body = case_tool.read_case(path)
            except (case_tool.CaseError, OSError, UnicodeDecodeError) as exc:
                invalid.append({"path": relative, "error": str(exc)})
                continue
            item = self._normalize({**data, "path": relative, "last_record": last_record(body)}, {})
            item["deliverables"] = [self._resolve_deliverable(directory, value) for value in item["deliverables"]]
            rows.append(item)
        rows.sort(key=lambda item: item["updated_at"], reverse=True)
        return {"items": rows, "invalid": invalid, "source": self.items_source(), "read_at": now_iso()}

    def _resolve_deliverable(self, case_dir: Path, value: str) -> str:
        """Deliverables may be written relative to the Case or to the project; show what exists."""
        for base in (case_dir, self.root):
            candidate = (base / value).resolve()
            if candidate.exists() and (candidate == self.root or self.root in candidate.parents):
                return candidate.relative_to(self.root).as_posix()
        return value

    def _run_items_tool(self, adapter: dict) -> list[dict]:
        command = [*adapter["command"], "list", "--all", "--output", "json"]
        try:
            completed = subprocess.run(command, cwd=self.root, capture_output=True, text=True, check=False,
                                       timeout=TOOL_TIMEOUT_SECONDS)
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise EntryError(_("项目事项工具无法运行：{0}").format(exc), "unavailable",
                             [_("命令：{0}").format(' '.join(command)), _("检查 Profile 的 entry.items.command")]) from exc
        try:
            data = json.loads(completed.stdout)
        except ValueError as exc:
            detail = (completed.stderr or completed.stdout).strip()[:200]
            raise EntryError(_("项目事项工具的 list 没有返回 JSON"), "unavailable",
                             [_("命令：{0}").format(' '.join(command)), detail or _("（无输出）")]) from exc
        rows = data.get("items", data.get("cases")) if isinstance(data, dict) else data
        if completed.returncode != 0 or not isinstance(rows, list):
            raise EntryError(_("项目事项工具的 list 返回格式不符合约定"), "unavailable",
                             [_("约定：list --all --output json 返回 {\"items\": [...]}，见 case-workspaces.md")])
        return [row for row in rows if isinstance(row, dict)]

    @staticmethod
    def _normalize(data: dict, status_map: dict) -> dict:
        def text(key: str) -> str:
            value = data.get(key)
            return value if isinstance(value, str) else ""

        def strings(key: str) -> list[str]:
            value = data.get(key)
            return [str(item) for item in value] if isinstance(value, list) else []

        status = text("status")
        group = status_map.get(status) or (status if status in GROUP_KEYS else "other")
        record = data.get("last_record")
        return {"id": text("id"), "title": text("title") or text("id"), "status": status, "group": group,
                "goal": text("goal"), "next_action": text("next_action"), "waiting_for": text("waiting_for"),
                "resume_when": text("resume_when"),
                "last_record": record if isinstance(record, dict) and record.get("text") else None,
                "deliverables": strings("deliverables"), "aliases": strings("aliases"),
                "legacy_ids": strings("legacy_ids"), "updated_at": text("updated_at"), "path": text("path")}

    def item(self, token: str) -> dict:
        rows = self.items()["items"]
        exact = [item for item in rows if token in (item["id"], *item["legacy_ids"], *item["aliases"])]
        matches = exact or [item for item in rows if _item_hits(token, item)]
        if not matches:
            raise EntryError(_("没有找到事项：{0}").format(token), "not-found", [_("试试更短的词，或在「看进展」里浏览全部")])
        if len(matches) > 1:
            raise EntryError(_("有 {0} 个事项都匹配“{1}”").format(len(matches), token), "ambiguous",
                             [f"{item['id']}  {item['title']}" for item in matches[:10]])
        return {**matches[0], "source": self.items_source()}

    # -------------------------------------------------------------- guide

    def guide(self) -> dict:
        prefix = self.command_prefix()
        about = self.entry["about"] or _readme_intro(self.root) or \
            _("（项目还没有写简介：可以在 README.md 开头写一段，或在 Profile 的 entry.about 写一句话）")
        where = [(item["label"], item["path"]) for item in self.entry["where"]]
        if not where:
            work = self.profile.get("work") or {}
            if self.work_mode == "case-workspace":
                where.append((_("事项与各自资料"), f"{self._case_root_text()}/"))
            for root in ((work.get("assets") or {}).get("roots") or []):
                where.append((_("资料"), f"{root}/"))
            for label, relative in ((_("参考资料"), "docs/refs"), (_("草稿"), "docs/drafts"), (_("记忆"), "memory"), (_("流程（SOP）"), "sops")):
                if (self.root / relative).is_dir():
                    where.append((label, f"{relative}/"))
        capabilities = self.capabilities()
        available = {row["id"] for row in capabilities if row["state"] == "available"}
        start = self.entry["start"] or [hint for key, hint in (
            ("progress", _("「看进展」先看进行中和等待中的事项")), ("find", _("需要哪份资料，用「找资料」输入关键词")),
            ("record", _("做完一步，用「记录事项」追加一条记录"))) if key in available]
        guide_file = self.entry["guide"]
        if guide_file:
            where.insert(0, (_("项目首页"), guide_file))
        overview = self.overview()
        return {"name": overview["name"], "kind": overview["kind"], "about": about,
                "launcher": self.launcher(), "command": prefix, "where": where, "start": start,
                "examples": [(_("按关键词和日期找资料"), _("1 → 关键词 2026-10-01"), _("find 关键词 2026-10-01")),
                             *([(_("看某个事项现在到哪了"), _("2 → 输入事项名称或旧编号"), _("show 名称"))]
                               if "progress" in available else []),
                             (_("检查项目和环境"), "4", "health"),
                             (_("不进菜单、给脚本用"), "—", "progress --output json" if "progress" in available else "capabilities --output json")],
                "capabilities": capabilities, "readme_mentions_entry": _readme_mentions(self)}

    def _ext_load(self, include_description: bool) -> dict:
        return project_extensions.load(self.host, self.root, include_description=include_description)

    def extensions_capability(self) -> tuple[str, str]:
        """能力探测只做一次：找得到 agenthelm 且它有 inventory 命令才算可用（不读取清单，不联网）。"""
        if "_ext_probe" not in self.__dict__:
            ok, reason = project_extensions.probe(self.host)
            self.__dict__["_ext_probe"] = ("available" if ok else "unavailable", reason)
        return self.__dict__["_ext_probe"]

    def capabilities(self) -> list[dict]:
        index = self.index_state()["status"]
        adapter = self.entry["items"]
        if adapter:
            progress = (("available", _("选择看进展时运行项目事项工具")) if
                        project_write.command_available(self.root, adapter["command"][0])
                        else ("unavailable", _("事项工具缺失或不可执行")))
        else:
            try:
                self.items()
                progress = ("available", "")
            except EntryError as exc:
                progress = ("unavailable", str(exc))
        record = project_write.record_capability(self)
        tools = project_write.load_tools(self)
        if tools["error"]:
            tools_state = ("unavailable", tools["error"])
        elif tools["tools"] and not any(tool["state"] == "available" for tool in tools["tools"]):
            tools_state = ("unavailable", _("；").join(dict.fromkeys(tool["reason"] for tool in tools["tools"])))
        elif tools["tools"]:
            tools_state = ("available", _("{0} 个已声明").format(len(tools['tools'])))
        else:
            tools_state = ("unavailable", _("项目没有声明专用工具"))
        index_reason = {"missing": _("首次查找时建立索引"), "stale": _("查找时自动更新索引"),
                        "broken": _("索引损坏：查找时会尝试重建，也可在「修复与更新」里重建")}.get(index, "")
        sops = {"id": "sop", "title": _("流程（SOP）"), "state": "available", "offline": True,
                "reason": "" if any(True for _unused in sop_tool.load_all(self.root)) else _("还没有流程：sop new 创建，或让 Agent 带你谈清")}
        return [
            {"id": "find", "title": _("找资料"), "state": "available", "reason": index_reason, "offline": True},
            {"id": "progress", "title": _("看进展"), "state": progress[0], "reason": progress[1], "offline": True},
            {"id": "guide", "title": _("项目指南"), "state": "available", "reason": "", "offline": True},
            {"id": "health", "title": _("检查项目与环境"), "state": "available",
             "reason": _("联网检查使用缓存") if self.offline else "", "offline": True},
            {"id": "fix", "title": _("修复与更新"), "state": "available",
             "reason": _("需要联网的项离线时只能预览"), "offline": False},
            {"id": "record", "title": _("记录事项"), "state": record[0], "reason": record[1], "offline": True},
            {"id": "tools", "title": _("项目工具"), "state": tools_state[0], "reason": tools_state[1], "offline": True},
            sops,
            {"id": "extensions", "title": _("技能与 MCP"), "state": self.extensions_capability()[0],
             "reason": self.extensions_capability()[1], "offline": True},
        ]

    # -------------------------------------------------------------- health

    def health(self) -> dict:
        findings: list[dict] = []
        ok: list[str] = []
        self._check_environment(findings, ok)
        self._check_entry(findings, ok)
        self._check_index(findings, ok)
        self._check_items(findings, ok)
        self._check_memory(findings, ok)
        self._check_sop(findings, ok)
        self._check_private(findings, ok)
        self._check_case_state(findings, ok)
        duplicates = self.extensions_health_finding()
        if duplicates:
            findings.append(duplicates)
        project_write.check_tools(self, findings, ok)
        source = project_maintain.check_updates(self, findings, ok)
        self._health = {"findings": findings, "ok": ok, "read_at": now_iso(), "update_source": source,
                        "skipped": [*self._skipped, *self._private_skipped]}
        return self._health

    def _check_environment(self, findings: list[dict], ok: list[str]) -> None:
        ok.append(_("运行环境（Python {0}，{1}）").format(platform.python_version(), platform.system() or sys.platform))
        if self.host is None:
            findings.append({"id": "no-agent-pack", "level": "unavailable", "area": _("环境"),
                             "title": _("找不到 agent-pack，插件、模板与运行时状态无法检查"),
                             "reason": _("当前运行方式没有携带 agent-pack"), "impact": _("找资料、看进展、指南不受影响"),
                             "next": [{"label": _("用 agenthelm 运行时打开（agenthelm runtime install）"), "action": ""}]})

    def _check_entry(self, findings: list[dict], ok: list[str]) -> None:
        launcher = self.launcher()
        if not self.entry["declared"] or not launcher:
            findings.append({"id": "add-entry", "level": "suggest", "area": _("入口"), "title": _("项目根目录还没有人用入口"),
                             "reason": _("Profile 没有 entry.launcher"), "impact": _("不知道命令的人不容易发现本菜单"),
                             "next": [{"label": _("生成根目录启动器（默认名 menu，可改）"), "action": "fix:add-entry"}]})
            return
        path = self.root / launcher
        if not path.is_file():
            findings.append({"id": "update-content", "level": "suggest", "area": _("入口"),
                             "title": _("启动器 {0} 不存在").format(launcher), "reason": _("Profile 声明了它，但根目录没有这个文件"),
                             "impact": _("只能用 agenthelm project 打开"),
                             "next": [{"label": _("按模板重新生成"), "action": "fix:update-content"}]})
        elif not os.access(path, os.X_OK):
            findings.append({"id": "launcher-mode", "level": "suggest", "area": _("入口"),
                             "title": _("启动器 {0} 没有执行权限").format(launcher), "reason": _("可能是复制或解压时丢了权限"),
                             "impact": _("需要用 sh {0} 运行").format(launcher), "next": [{"label": _("运行 chmod +x {0}").format(launcher), "action": ""}]})
        elif "agenthelm" not in path.read_text(encoding="utf-8", errors="replace"):
            findings.append({"id": "launcher-custom", "level": "suggest", "area": _("入口"),
                             "title": _("./{0} 是项目自己的脚本").format(launcher), "reason": _("文件里没有调用 agenthelm"),
                             "impact": _("运行 ./{0} 可能打不开本菜单").format(launcher),
                             "next": [{"label": _("在脚本里调用 agenthelm project --project <项目根目录> \"$@\"，或用 fix add-entry --accept {0} 换成模板（先备份）").format(launcher), "action": ""}]})
        elif self.via_launcher is not None and self.via_launcher < LAUNCHER_API:
            findings.append({"id": "update-content", "level": "update", "area": _("入口"), "title": _("启动器有新版本"),
                             "reason": _("当前启动器接口 {0}，模板为 {1}").format(self.via_launcher, LAUNCHER_API),
                             "impact": _("旧启动器仍能用"), "next": [{"label": _("更新项目模板"), "action": "fix:update-content"}]})
        else:
            ok.append(_("项目入口 ./{0}").format(launcher))
        if not _readme_mentions(self):
            findings.append({"id": "readme-entry", "level": "suggest", "area": _("入口"), "title": _("README 没有提到人用入口"),
                             "reason": _("README.md 里没有 ./{0}").format(launcher), "impact": _("新接手的人可能不知道有这个菜单"),
                             "next": [{"label": _("在 README 末尾追加「怎样使用」（带标记，可删）"), "action": "fix:add-entry"}]})

    def _check_index(self, findings: list[dict], ok: list[str]) -> None:
        state = self.index_state()
        if state["status"] == "broken":
            findings.append({"id": "rebuild-index", "level": "must", "area": _("资料"), "title": _("资料索引损坏"),
                             "reason": _("用户缓存里的索引无法读取或格式不符"), "impact": _("找资料会先尝试重建；项目文件没有受影响"),
                             "next": [{"label": _("重建索引（只改用户缓存）"), "action": "fix:rebuild-index"}]})
            return
        if state["status"] == "missing":
            ok.append(_("资料索引（尚未建立，首次查找时建立）"))
            return
        try:
            report = assets.check(self.assets_project(), limit=5)
        except (assets.AssetError, EntryError) as exc:
            findings.append({"id": "rebuild-index", "level": "must", "area": _("资料"), "title": _("资料巡检失败"),
                             "reason": str(exc), "impact": _("找资料可能不完整"),
                             "next": [{"label": _("重建索引（只改用户缓存）"), "action": "fix:rebuild-index"}]})
            return
        broken = report["broken"].get("real-broken", [])
        count = report["broken_counts"].get("real-broken", 0)
        if count:
            first = broken[0]
            findings.append({"id": "broken-links", "level": "suggest", "area": _("资料"), "title": _("资料里有 {0} 处断链").format(count),
                             "reason": _("例如 {0} 引用的 {1} 不存在").format(first['src'], first['raw']),
                             "impact": _("打开这些文件时链接失效；不影响其他资料"),
                             "next": [{"label": _("打开第一处修正"), "action": f"open:{first['src']}"}]})
        unclaimed = report["claim_tiers"].get("none", 0)
        ok.append(_("资料索引（{0} 个文件，{1} 更新").format(report['totals']['files'], hhmm(report['built_at']))
                  + (_("；{0} 份交付物未被事项引用").format(unclaimed) if unclaimed else "") + _("）"))

    def _check_items(self, findings: list[dict], ok: list[str]) -> None:
        try:
            if self.entry["items"] and self._items is None:
                if project_write.command_available(self.root, self.entry["items"]["command"][0]):
                    ok.append(_("事项工具可执行，未运行 list"))
                    return
                raise EntryError(_("事项工具缺失或不可执行"), "unavailable", [_("检查 Profile 的 entry.items.command")])
            data = self.items()
        except EntryError as exc:
            findings.append({"id": "items-unavailable", "level": "unavailable", "area": _("事项"), "title": _("看进展不可用"),
                             "reason": str(exc), "impact": _("其他功能不受影响"),
                             "next": [{"label": step, "action": ""} for step in exc.next_steps[:1]]})
            return
        if data["invalid"]:
            first = data["invalid"][0]
            findings.append({"id": "invalid-items", "level": "suggest", "area": _("事项"),
                             "title": _("{0} 个事项记录读不出来").format(len(data['invalid'])),
                             "reason": _("{0}：{1}").format(first['path'], first['error']), "impact": _("这些事项不会出现在「看进展」里"),
                             "next": [{"label": _("打开记录修正格式"), "action": f"open:{first['path']}"}]})
        else:
            ok.append(_("事项记录（{0} 个）").format(len(data['items'])))

    def _run_memory_check(self, *, startup_only: bool = False) -> tuple[Path, dict | None]:
        """（memory.py 路径, check 的 JSON 报告）；读不出报告时为 None，health 不因此失败。"""
        script = Path(__file__).resolve().parent / "memory.py"
        try:
            completed = subprocess.run([sys.executable, str(script), "check", "--project", str(self.root),
                                        "--output", "json", *(["--startup-only"] if startup_only else [])],
                                       capture_output=True, text=True, check=False, timeout=60)
            report = json.loads(completed.stdout)
        except (ValueError, OSError, subprocess.TimeoutExpired):
            return script, None
        return script, report if isinstance(report, dict) else None

    def _startup_reason(self, problem: dict, script: Path) -> tuple[str, str] | None:
        """startup-too-large 的 detail 转成（原因, 下一步）；没有可用的分解时为 None。"""
        detail = problem.get("detail") if problem.get("code") == "startup-too-large" and isinstance(problem.get("detail"), dict) else None
        if not detail or "files" not in detail:
            return None
        step = _("运行 {0} 查看每个文件与候选").format(
            shlex.join(["python3", str(script), "check", "--project", str(self.root), "--output", "text"]))
        if not detail.get("sections"):
            return problem["message"], step
        top = detail["sections"][0]
        reason = _("启动层超出预算 {0} 字节（{1}%），最大的章节是 {2}「{3}」{4} 字节").format(
            detail["over_bytes"], detail["over_percent"], top["file"], top["heading"] or _("（文件开头）"), top["bytes"])
        if detail.get("scan_truncated"):
            reason = _("{0}。{1}").format(reason, memory_tool.scan_truncation_note(detail))
        return reason, step

    def _check_memory(self, findings: list[dict], ok: list[str]) -> None:
        memory = self.profile.get("memory")
        if not isinstance(memory, dict):
            return
        if memory.get("provider") != "project-orchestrator":
            # 记忆由项目自己管理时，只检查声明了预算（memory.policy）的启动层体积；索引与条目格式属于 orchestrator 的记忆格式，不检查。
            if isinstance(memory.get("policy"), str) and memory["policy"]:
                self._check_memory_startup_size(findings)
            return
        root = self.root / str(memory.get("root") or "memory")
        if not root.is_dir():
            return
        script, report = self._run_memory_check()
        if report is None or report.get("error"):
            return
        problems = report.get("problems") or report.get("issues") or []
        if problems:
            first = problems[0]
            reason, step = str(first.get("message") or first.get("detail") or first)[:160], _("在 Agent 会话中运行记忆检查并处理")
            if found := self._startup_reason(first, script):
                reason, step = found
            findings.append({"id": "memory", "level": "suggest", "area": _("记忆"), "title": _("记忆条目有 {0} 个问题").format(len(problems)),
                             "reason": reason, "impact": _("只影响 AI Agent 召回记忆"), "next": [{"label": step, "action": ""}]})
        else:
            ok.append(_("记忆条目"))

    def _check_memory_startup_size(self, findings: list[dict]) -> None:
        script, report = self._run_memory_check(startup_only=True)
        if not report:
            return
        if report.get("status") == "partial" and not report.get("problems"):
            report = {**report, "problems": [{"code": "startup-incomplete", "message": _("启动层体积检查不完整")}]}
        if not report.get("problems"):
            return
        first = report["problems"][0]
        title = _("记忆启动层超出预算") if first["code"] == "startup-too-large" else _("启动层体积检查不完整")
        reason, step = self._startup_reason(first, script) or (first["message"], _("核对启动文件清单和读取权限"))
        if len(report["problems"]) > 1:
            reason = _("{0}。{1}").format(reason, report["problems"][1]["message"])
        findings.append({"id": "memory", "level": "suggest", "area": _("记忆"), "title": title,
                         "reason": reason, "impact": _("只影响 AI Agent 召回记忆"), "next": [{"label": step, "action": ""}]})

    def _check_sop(self, findings: list[dict], ok: list[str]) -> None:
        try:
            sops = sop_tool.load_all(self.root)
            if not sops:
                return
            defaults = sop_tool.read_defaults(self.root)
            results = sop_tool.check_all(sops, defaults, self.root)
            runs, _unused = sop_tool.last_runs(self.root)
            due = [info for sop in sops if not sop["shadowed"] and (info := sop_tool.due_info(sop, runs, sop_tool.today())) and info["due"]]
        except (sop_tool.SopError, OSError) as exc:
            findings.append({"id": "sop", "level": "suggest", "area": _("流程"), "title": _("流程（SOP）读取失败"),
                             "reason": str(exc)[:160], "impact": _("AI Agent 和本入口都读不到流程"),
                             "next": [{"label": _("运行 sop validate 查看原因"), "action": ""}]})
            return
        broken = [result for result in results if not result["valid"]]
        if broken:
            first = next(item for result in broken for item in result["issues"] if item["level"] == "error")
            findings.append({"id": "sop", "level": "suggest", "area": _("流程"), "title": _("{0} 个流程有错误").format(len(broken)),
                             "reason": _("{0}：{1}").format(broken[0]['id'], first['message'])[:160],
                             "impact": _("有错误的 active 流程仍会被索引，Agent 可能照着不完整的步骤执行"),
                             "next": [{"label": _("运行 sop validate 查看全部问题"), "action": ""}]})
        else:
            active = sum(1 for sop in sops if sop["meta"].get("status") == "active" and not sop["shadowed"])
            ok.append(_("流程（{0} 个，{1} 个已启用）").format(len(sops), active))
        if due:
            names = _("、").join(_("{0}（{1}，上次 {2}）").format(info['id'], info['schedule'], info['last_run'] or _('从未')) for info in due)
            findings.append({"id": "sop-due", "level": "suggest", "area": _("流程"), "title": _("{0} 个流程已到期").format(len(due)),
                             "reason": names[:160], "impact": _("只是提醒：到期不会自动执行"),
                             "next": [{"label": _("让 Agent 按它执行，或运行 sop run <id>"), "action": ""}]})

    def _private_decisions(self) -> tuple[Any, dict | None]:
        """（脚手架模块, 已记录的决定）；模块太旧或决定文件有问题时决定为 None（发现照常显示，也不提供跳过）。"""
        module = project_maintain.scaffold_module(self)
        if module is None or not hasattr(module, "partition") or not hasattr(module, "load_decisions"):
            return None, None
        try:
            decisions = module.load_decisions(self.root, self.host.current_env().state_dir)
        except Exception:  # noqa: BLE001 - 决定读不出来时不能让 health 失败
            return None, None
        return module, (None if decisions["errors"] else decisions)

    def _decide_finding(self, finding: dict, basis: str, module: Any, decisions: dict | None) -> dict | None:
        """给发现加 decision；已按当前指纹决定过的返回 None（记入 _private_skipped）。"""
        if decisions is None:
            return finding
        fingerprint = hashlib.sha256(basis.encode("utf-8")).hexdigest()
        raw = {"id": finding["id"], "fingerprint": fingerprint, "scope": "project"}
        active, skipped = module.partition([raw], decisions, reprompt=self.reprompt)
        if skipped:
            self._private_skipped.append({**finding, "decision": skipped[0]["decision"]})
            return None
        if active[0].get("changed_since_decision"):
            finding["title"] += _("（期望内容已变化）")
        finding["decision"] = raw
        return finding

    def _check_private(self, findings: list[dict], ok: list[str]) -> None:
        """私有目录：内容默认不进 git；用到它的事项应标为 private。

        private-ignore / private-tracked 带 decision（项目级），可用 fix --skip 登记；
        指纹：tracked = 被跟踪文件列表（排序后）的 sha256；ignore = 目录路径 + 其中 .gitignore 是否存在
        （没被忽略的原因要么没有 .gitignore，要么它没覆盖内容；有无该文件变化时重新提示）。"""
        dirs = private_paths.declared(self.root)
        self._private_skipped = []
        if not dirs:
            return
        module, decisions = self._private_decisions()

        def decide(finding: dict, basis: str) -> dict | None:
            return self._decide_finding(finding, basis, module, decisions)

        for item in dirs:
            state = private_paths.git_state(self.root, item)
            if state["ignored"] is False:
                found = decide({"id": f"private-ignore:{item}", "level": "suggest", "area": _("私有目录"),
                                 "title": _("{0}/ 没有被 git 忽略").format(item), "reason": _("私有目录的内容默认不应进入 git"),
                                 "impact": _("git add 时可能把私有内容一起提交"),
                                 "next": [{"label": _("运行 sop private --apply，在 {0}/ 里创建 .gitignore（先预览）").format(item), "action": ""}]},
                                f"private-ignore\n{item}\n{(self.root / item / private_paths.IGNORE_FILE).exists()}")
                if found:
                    findings.append(found)
            elif state["tracked"]:
                found = decide({"id": f"private-tracked:{item}", "level": "suggest", "area": _("私有目录"),
                                 "title": _("{0}/ 下有 {1} 个文件已被 git 跟踪").format(item, len(state['tracked'])),
                                 "reason": _("例如 {0}").format(state['tracked'][0]), "impact": _("它们会随提交一起上传；.gitignore 对已跟踪的文件无效"),
                                 "next": [{"label": _("确认后运行 git rm -r --cached {0} 取消跟踪（历史里的内容仍在）").format(item), "action": ""}]},
                                "private-tracked\n" + "\n".join(sorted(state["tracked"])))
                if found:
                    findings.append(found)
            else:
                ok.append(_("私有目录 {0}/（").format(item) + (_("已被 git 忽略") if state["ignored"] else _("不在 git 仓库里")) + _("；读取前须经你确认）"))
        loose = []
        try:
            for directory in case_tool.Project(self.root).case_dirs():
                data, _unused = case_tool.read_case(directory / "CASE.md")
                refs = [*(data.get("deliverables") or []), *(data.get("evidence") or [])]
                if data.get("sensitivity") != "private" and any(
                        private_paths.is_private(self.root, value, dirs) or private_paths.is_private(self.root, str(directory / value), dirs)
                        for value in refs):
                    loose.append(data.get("id", directory.name))
        except (case_tool.CaseError, OSError, UnicodeDecodeError):
            return
        if loose:
            findings.append({"id": "private-cases", "level": "suggest", "area": _("私有目录"),
                             "title": _("{0} 个事项用到了私有目录，但没有标为 private").format(len(loose)), "reason": _("、").join(loose[:3]),
                             "impact": _("按约定，用到私有目录的事项应标为 private"),
                             "next": [{"label": _("运行 case.py update <事项> --sensitivity private"), "action": ""}]})

    def _check_case_state(self, findings: list[dict], ok: list[str]) -> None:
        """Case 状态权威的位置（case-workspaces.md「状态权威与索引」）：只读，不写任何文件，不执行 rebuild。

        只在 work.mode 为 case-workspace 且 work.case.state.authority 是非空字符串时检查；未声明的项目
        不产生任何输出（包括 ok 清单）。无 git、git 失败或超时、路径尚不存在时不报 case-state:ignored。"""
        work = self.profile.get("work") if isinstance(self.profile.get("work"), dict) else {}
        case = work.get("case") if isinstance(work.get("case"), dict) else {}
        state = case.get("state") if isinstance(case.get("state"), dict) else {}
        authority = state.get("authority")
        if self.work_mode != "case-workspace" or not isinstance(authority, str) or not authority.strip():
            return
        authority = authority.strip()
        area = _("Case 状态")
        found: list[dict] = []
        advice = _("把权威改成可同步的文本记录，数据库只作可重建的索引（见 case-workspaces.md「状态权威与索引」）。本检查不会修改任何文件。")
        notes: list[str] = []

        def add(identifier: str, level: str, title: str, reason: str, impact: str, nxt: str) -> dict:
            item = {"id": identifier, "level": level, "area": area, "title": title, "reason": reason,
                    "impact": impact, "next": [{"label": nxt, "action": ""}]}
            found.append(item)
            return item

        rel = private_paths.clean(authority)
        if rel is None:
            rel = private_paths.relative(self.root, authority)
            if rel is None:
                add("case-state:outside", "suggest", _("Case 状态权威在项目之外：{0}").format(authority),
                    _("Profile 的 work.case.state.authority 不是项目内的相对路径"),
                    _("项目外的文件不会随项目同步，多台机器各有一份"), advice)
                findings.extend(found)
                return
            notes.append(_("Case 状态权威 {0} 写成了指回项目内的绝对路径，建议改写为相对路径 {1}").format(authority, rel))
        label = rel

        index = state.get("index")
        if isinstance(index, str) and index.strip():
            try:
                base = self.root.resolve()
                text = os.path.expanduser(index.strip())
                other = Path(os.path.normpath(text if os.path.isabs(text) else base / text))
                mine = Path(os.path.normpath(base / rel))
                if other == mine or mine in other.parents or other in mine.parents:
                    add("case-state:index-overlap", "suggest", _("Case 状态索引与权威路径重叠"),
                        _("index（{0}）与 authority（{1}）相同，或其中一个位于另一个之内").format(index.strip(), label),
                        _("索引应当可以丢弃并重建，放在权威之内会把派生数据混进权威"), _("把索引放到权威路径之外"))
            except (OSError, RuntimeError):
                pass

        escape = private_paths.symlink_escape(self.root, rel)
        if escape is not None:
            add("case-state:symlink-outside", "suggest",
                _("Case 状态权威经符号链接指向项目外：{0} → {1}").format(escape[0], escape[1] or _("（无法解析）")),
                _("路径的某一级是符号链接，目标不在项目目录内"), _("项目外的文件不会随项目同步，多台机器各有一份"), advice)
            findings.extend(found)
            return

        target = self.root / rel
        if not (target.exists() or target.is_symlink()):
            placeholder = target.parent / f".{target.name}.icloud"
            reason = (_("尚未下载到本机（iCloud 占位文件 {0}）").format(placeholder.name) if placeholder.exists()
                      else _("新项目，或另一台机器尚未同步到本机"))
            add("case-state:missing", "info", _("Case 状态权威当前不存在：{0}").format(label), reason,
                _("在它出现之前无法检查位置是否可随项目同步"), _("等同步完成，或确认 work.case.state.authority 的路径"))
        else:
            state_git = private_paths.git_path_state(self.root, rel)
            if state_git["ignored"] is True and not state_git["tracked"]:
                module, decisions = self._private_decisions()
                item = add("case-state:ignored", "suggest", _("Case 状态权威被 Git 忽略：{0}").format(label),
                           _("该路径被 .gitignore 忽略且没有被跟踪，换一台机器克隆或拉取后不会包含它"),
                           _("如果本项目靠 Git 在多台机器之间同步，Case 状态会按机器割裂：一台上新建的 Case，另一台上 CASE.md 已同步而项目工具报告找不到"),
                           _("把权威改成可同步的文本记录，数据库只作可重建的索引（见 case-workspaces.md「状态权威与索引」）；如果本项目靠同步盘而不是 Git 同步，可以用 fix --skip 记录决定后不再提示。本检查不会修改任何文件。"))
                found.remove(item)
                decided = self._decide_finding(item, f"case-state-ignored\n{label}", module, decisions)
                if decided is not None:
                    found.append(decided)
            declared = private_paths.declared(self.root)
            if private_paths.is_sqlite(self.root, rel, read_content=not private_paths.is_private(self.root, rel, declared)):
                add("case-state:binary", "info", _("Case 状态权威是二进制数据库：{0}").format(label),
                    _("SQLite 等二进制文件无法逐行比较与合并"), _("两台机器同时修改时无法合并，也不适合放进同步盘"),
                    _("建议改为文本记录，数据库只作可重建的索引"))
        findings.extend(found)
        ok.extend(notes)
        if not found:
            ok.append(_("Case 状态权威 {0}（位置可随项目同步）").format(label))

    def sop(self, argv: list[str]) -> tuple[int, dict, list[str]]:
        return sop_call(argv, self.root, host=self.host)

    # -------------------------------------------------------------- maintenance and writes

    def fix_plan(self, ids: list[str], choices: dict[str, str] | None = None) -> dict:
        return project_maintain.plan(self, ids, choices or {})

    def apply_fix(self, plan: dict, choices: dict[str, str]) -> dict:
        return project_maintain.apply(self, plan, choices)

    def accept_current(self, reason: str, apply: bool) -> dict:
        return project_maintain.accept_current(self, reason, apply)

    def decide(self, skip: list[str], unskip: list[str], reason: str, apply: bool) -> dict:
        return project_maintain.decide_ids(self, skip, unskip, reason, apply)

    def record_preview(self, target: str | None, change: dict) -> dict:
        return project_write.preview(self, target, change)

    def record_apply(self, preview: dict) -> dict:
        result = project_write.apply(self, preview)
        self._items = None
        return result

    def tools(self) -> list[dict]:
        return project_write.declared_tools(self)

    def run_tool(self, tool_id: str, *, capture: bool = True, expected=None) -> dict:
        return project_write.run_tool(self, tool_id, capture=capture, expected=expected)


def hhmm(value: str | None) -> str:
    return (value or "")[5:16].replace("T", " ")


def _item_hits(term: str, item: dict) -> bool:
    fields = [item["id"], item["title"], item["goal"], *item["aliases"], *item["legacy_ids"]]
    return term.lower() in " ".join(fields).lower()


def _open_command(action: str, target: Path) -> list[str] | None:
    absolute = str(target)
    if sys.platform == "darwin":
        return {"open": ["open", absolute], "reveal": ["open", "-R", absolute], "copy": ["pbcopy"]}[action]
    if sys.platform.startswith("linux"):
        if action == "open":
            return ["xdg-open", absolute]
        if action == "reveal":
            return ["xdg-open", str(target.parent)]
        for command in (["wl-copy"], ["xclip", "-selection", "clipboard"], ["xsel", "--clipboard", "--input"]):
            if shutil.which(command[0]):
                return command
    return None


def _readme(root: Path) -> str:
    for name in ("README.md", "readme.md", "README"):
        path = root / name
        if path.is_file() and not path.is_symlink():
            try:
                return path.read_text(encoding="utf-8")[:20000]
            except (OSError, UnicodeDecodeError):
                return ""
    return ""


def _readme_intro(root: Path) -> str:
    """The first plain paragraph after the title."""
    paragraph: list[str] = []
    text = re.sub(r"<!-- agenthelm:entry -->.*?<!-- /agenthelm:entry -->", "", _readme(root), flags=re.S)
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith(("#", "<!--", "|", "```", "![", ">")) or not stripped:
            if paragraph:
                break
            continue
        paragraph.append(stripped)
    return " ".join(paragraph)[:400]


def _readme_mentions(provider: RealProvider) -> bool:
    launcher = provider.launcher()
    text = _readme(provider.root)
    return bool(text) and (f"./{launcher}" in text if launcher else "agenthelm project" in text)
