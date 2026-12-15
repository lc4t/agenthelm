"""Project host compatibility. Inspect installed interfaces without importing or probing the entry."""
from __future__ import annotations

import ast
import contextlib
import io
import json
import sys
from pathlib import Path

from i18n_agent_pack import _


# CLI and project maintenance share this error even when the switcher cannot be loaded.
class RuntimeInstallError(Exception):
    def __init__(self, message: str, next_steps: list[str] | None = None, *, download: bool = False) -> None:
        super().__init__(message)
        self.next_steps = next_steps or []
        self.download = download


class IncompatibleRuntime(RuntimeInstallError):
    """A runtime switch would bypass the project bridge."""


def _module(directory: Path, name: str) -> ast.Module:
    source = directory / (name + ".py")
    if source.is_symlink() or not source.is_file():
        raise ValueError(name)
    return ast.parse(source.read_bytes(), filename=str(source))


def _constant(directory: Path, module: str, name: str):
    for node in _module(directory, module).body:
        if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == name for t in node.targets):
            return ast.literal_eval(node.value)
    raise ValueError(name)


def _functions(node):
    return {f.name: f for f in node.body if isinstance(f, ast.FunctionDef)}


def interface(plugin: Path) -> str | None:
    """Profile API 1 alone also describes the old active home. Check the entry,
    provider, menu and index together, including partially upgraded directories.
    This checks compatibility of trusted plugin installations, not code provenance.
    """
    directory = plugin / "runtime"
    try:
        if directory.is_symlink() or _constant(directory, "project_base", "RUNTIME_API") != (1, 1):
            return None
        cli = _functions(_module(directory, "project_cli"))
        if not {"main", "parser", "emit", "cmd_home", "cmd_progress", "cmd_show", "cmd_scenarios"} <= cli.keys():
            return None
        provider = next(c for c in _module(directory, "project_real").body
                        if isinstance(c, ast.ClassDef) and c.name == "RealProvider")
        methods = _functions(provider)
        schema = _constant(directory, "assets", "ASSET_SCHEMA_VERSION")
        if schema == 2 and "home_snapshot" not in cli and {"items", "item"} <= methods.keys():
            return "items"
        if (schema == 3 and {"home_snapshot", "cmd_numbered"} <= cli.keys()
                and "last" in methods and any(a.arg == "observations" for a in methods["overview"].args.kwonlyargs)
                and "index_choice" in _functions(_module(directory, "project_menu"))
                and "overview" in _functions(_module(directory, "project_dashboard"))
                and "render" in _functions(_module(directory, "dashboard_text"))
                and "choice" in _functions(_module(directory, "asset_policy"))
                and "load_last" in _functions(_module(directory, "search_state"))):
            return "static"
    except (OSError, ValueError, SyntaxError, KeyError, StopIteration, RecursionError):
        pass
    return None


def command(argv: list[str]) -> str:
    """Only exact global options may precede a legacy subcommand. A path or a
    search term named 'progress' must never grant permission to run an adapter.
    """
    args = iter(argv)
    for arg in args:
        option, attached, _value = arg.partition("=")
        if option in ("--project", "--output", "--demo", "--demo-fault", "--via-launcher"):
            if not attached:
                next(args, None)
        elif arg not in ("--no-input", "--offline"):
            if arg in ("-h", "--help"):
                return "help"
            return "home" if arg.startswith("-") else arg
    return "home"


def machine(argv: list[str]) -> bool:
    return "--output=json" in argv or any(a == "--output" and b == "json" for a, b in zip(argv, argv[1:]))


def legacy_main(cli, argv: list[str]) -> int:
    """The legacy parser prints plain help and no JSON on argument errors."""
    if command(argv) == "help":
        text = _("旧项目入口仅支持 progress、show 和 scenarios。仅在信任项目时运行事项命令。") + " " + upgrade()
        cli.emit("json" if machine(argv) else "text", 0, "help", {"help": text}, [text], False)
        return 0
    if not machine(argv):
        return cli.main(argv)
    output = io.StringIO()
    with contextlib.redirect_stdout(output):
        code = cli.main(argv)
    if "-h" in argv or "--help" in argv:
        cli.emit("json", code, "help", {"help": output.getvalue()}, [], False)
    elif output.getvalue():
        sys.stdout.write(output.getvalue())
    else:
        print(json.dumps({"ok": False, "exit_code": code, "command": command(argv),
                          "error": {"code": "usage", "message": _("命令参数无效，请查看 --help"), "next": []}},
                         ensure_ascii=False))
    return code


def upgrade() -> str:
    return _("请一起升级 agent-pack 和 project-orchestrator，或从可信的完整发布包安装新版运行时。")


def unavailable(argv: list[str], reason: str = "") -> int:
    message = reason or _("project-orchestrator 缺失或不兼容，无法确认静态首页和资料隐私保护。未执行项目命令。")
    if machine(argv):
        print(json.dumps({"ok": False, "exit_code": 3, "command": command(argv), "demo": False,
                          "error": {"code": "runtime-incompatible", "message": message, "next": [upgrade()]}},
                         ensure_ascii=False))
    else:
        print(message, upgrade(), sep="\n", file=sys.stderr)
    return 3
