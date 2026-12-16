"""Pure interface declaration checks shared by trusted release tooling and independent agent-pack installs."""
from __future__ import annotations

from functools import lru_cache
import ast
import importlib.util
import json
from pathlib import Path
import sys
import unicodedata

SYNC = 'agent-pack.native-sync'
STATE = 'agent-pack.native-state'
USE = 'agent-pack.runtime-use'
OWNER = 'agent-pack'
PROVIDER = 'agent_pack_native_package'
PROVIDER_MODULES = {SYNC: PROVIDER, STATE: PROVIDER, USE: 'agenthelm_runtime'}
PROVIDES = 'INTERFACE_PROVIDES'
REQUIRES = 'INTERFACE_REQUIRES'
# Presence is checked independently of the literals. The values live in the shipped modules.
READ = {(STATE, 'read')}
WRITER = READ | {(STATE, 'write')}
ROLES = {
    'agenthelm': {(USE, 'call')},
    'agenthelm_runtime': set(),
    'agent_pack_config': {(SYNC, 'call')},
    'mcp_server': {(SYNC, 'call')},
    PROVIDER: WRITER,
    'agent_pack_mcp_move': WRITER,
    'agent_pack_native_upgrade': WRITER,
    'agent_pack_native_ownership': WRITER,
    'agent_pack_inventory': READ,
    'agent_pack_sync_scope': READ,
}
LIMIT = 1024 * 1024
# Check actual entry points on the executing side as well as declared generations.
ENTRY_POINTS = {
    'agenthelm_runtime': ('main', 'use', 'plan', 'apply', '_switch', '_preflight', '_native_compatible'),
    PROVIDER: ('require_receipt_format', 'sync_project', '_apply'),
    'agent_pack_native_ownership': ('project_receipt', 'publish'),
    'agent_pack_mcp_move': ('inputs', 'ownership', 'build_plan', 'apply_plan', 'apply_edits', 'retire_group'),
}


@lru_cache(maxsize=32)
def literals(source, label, functions=()):
    """One direct, unconditional assignment of each reserved name. Parse UTF-8, never run a loader."""
    try:
        tree = ast.parse(source, filename=label)
        if functions:
            missing = set(functions) - {n.name for n in tree.body if isinstance(n, ast.FunctionDef)}
            if missing:
                raise ValueError(f'missing functions {sorted(missing)}')
        result = {}
        targets = set()
        for node in tree.body:
            if not (isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name)):
                continue
            name = node.targets[0].id
            if name not in (PROVIDES, REQUIRES):
                continue
            if name in result:
                raise ValueError(f'duplicate {name}')
            targets.add(node.targets[0])
            if not isinstance(node.value, ast.Tuple) or not node.value.elts:
                raise ValueError(f'{name} needs a non-empty literal tuple')
            result[name] = []
            for row in node.value.elts:
                if (not isinstance(row, ast.Tuple) or len(row.elts) != (2 if name == PROVIDES else 4)
                        or not all(isinstance(item, ast.Constant) for item in row.elts)):
                    raise ValueError(f'invalid literal in {name}')
                result[name].append(ast.literal_eval(row))
        for node in ast.walk(tree):
            if isinstance(node, ast.Name) and not isinstance(node.ctx, ast.Load) and node not in targets:
                name = node.id
            elif isinstance(node, ast.alias):
                name = node.asname or node.name.split('.')[0]
            elif isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef,
                                   ast.ExceptHandler, ast.MatchAs, ast.MatchStar)):
                name = node.name
            else:
                continue
            if name in (PROVIDES, REQUIRES):
                raise ValueError(f'{name} must be a single top-level assignment')
        return result
    except (SyntaxError, RecursionError, ValueError, OverflowError) as exc:
        raise ValueError(f'{label}: invalid interface declaration ({exc})') from exc


def positive(n):
    return type(n) is int and n > 0


def providers(rows, module):
    result = {}
    for name, version in rows:
        if name not in PROVIDER_MODULES or not positive(version):
            raise ValueError(f'{module}: unknown interface or invalid generation {name!r} {version!r}')
        if name in result:
            raise ValueError(f'{module}: duplicate provider for {name}')
        result[name] = version
    return result


def read_source(path):
    if path.is_symlink() or not path.is_file() or path.stat().st_size > LIMIT:
        raise ValueError(f'{path}: expected a regular source file up to {LIMIT} bytes')
    return path.read_text(encoding='utf-8')


def inspect_plugin(root):
    """Read the actual plugin, including when installed on its own without release/ or Git."""
    if root.is_symlink():
        raise ValueError(f'{root}: linked plugin root')
    manifest = json.loads(read_source(root / 'plugin.json'))
    if not isinstance(manifest, dict) or not isinstance(manifest.get('name'), str):
        raise ValueError(f'{root}: invalid plugin manifest')
    plugin = manifest['name']
    return inspect_runtime(root / 'runtime', plugin)


def same_literal(value, expected):
    if type(value) is not type(expected):
        return False
    if isinstance(expected, tuple):
        return len(value) == len(expected) and all(same_literal(a, b) for a, b in zip(value, expected))
    return value == expected


def check_active(path, rows, functions):
    module = path.stem
    loaded = sys.modules.get(module)
    main = sys.modules.get('__main__')
    entry = getattr(main, '__file__', None)
    if not loaded and entry and Path(entry).resolve() == path:
        loaded = main
    spec = vars(loaded).get('__spec__') if loaded else importlib.util.find_spec(module)
    origin = getattr(spec, 'origin', None)
    if spec is not None and (not origin or Path(origin).resolve() != path):
        raise ValueError(f'{module}: different loader origin')
    if not loaded:
        if not spec:
            raise ValueError(f'{module}: missing runtime module')
        return
    namespace = vars(loaded)
    if not namespace.get('__file__') or Path(namespace['__file__']).resolve() != path:
        raise ValueError(f'{module}: different runtime copy')
    for name in (PROVIDES, REQUIRES):
        expected = tuple(rows[name]) if name in rows else None
        if not same_literal(namespace.get(name), expected):
            raise ValueError(f'{module}: stale {name}')
    for name in functions:
        fn = namespace.get(name)
        if getattr(fn, '__globals__', None) is not namespace or Path(fn.__code__.co_filename).resolve() != path:
            raise ValueError(f'{module}: different implementation of {name}')
    # A long-running process may still hold an earlier binding after sys.modules changed.
    for alias, name in (('core', 'agent_pack_config'), ('evidence', 'agent_pack_native_ownership'),
                        ('legacy', 'agent_pack_native_upgrade'), ('scoping', 'agent_pack_sync_scope')):
        if alias in namespace and namespace[alias] is not sys.modules.get(name):
            raise ValueError(f'{module}: stale binding for {name}')


def inspect_runtime(directory, plugin=OWNER, *, modules=None, active=False):
    """Runtime paths check only the modules involved. Distribution checks examine all declarations."""
    if directory.is_symlink():
        raise ValueError(f'{directory}: linked runtime')
    if plugin == OWNER:
        helper = directory / 'agent_pack_interfaces.py'
        if not helper.is_file() or helper.is_symlink():
            raise ValueError('missing agent_pack_interfaces.py')
    supplied, required, seen = {}, {}, set()
    paths = (directory / f'{name}.py' for name in sorted(modules)) if modules else sorted(directory.glob('*.py'))
    for path in paths:
        if path.name.startswith('test_'):
            continue
        module = path.stem
        seen.add(module)
        label = f'{plugin}/runtime/{path.name}'
        source = read_source(path)
        if module not in ROLES:
            normalized = unicodedata.normalize('NFKC', source)
            if PROVIDES not in normalized and REQUIRES not in normalized:
                continue
        functions = ENTRY_POINTS.get(module, ()) if active else ()
        rows = literals(source, label, functions)
        if active:
            check_active(path.resolve(), rows, functions)
        if PROVIDES in rows:
            values = providers(rows[PROVIDES], label)
            if plugin != OWNER or any(PROVIDER_MODULES[name] != module for name in values):
                raise ValueError(f'{label}: unexpected or duplicate provider for {sorted(values)}')
            supplied.update(values)
        for name, use, low, high in rows.get(REQUIRES, []):
            if plugin != OWNER or (name, use) not in ROLES.get(module, set()):
                raise ValueError(f'{label}: unknown interface or use {name!r} {use!r}')
            if not positive(low) or not positive(high) or low > high:
                raise ValueError(f'{label}: invalid range for {name} {use} [{low!r}, {high!r}]')
            key = module, name, use
            if key in required:
                raise ValueError(f'{label}: duplicate requirement for {name} {use}')
            required[key] = low, high
    if plugin == OWNER:
        for module in modules or ROLES:
            if module not in seen:
                raise ValueError(f"{plugin}/runtime/{module}.py: missing module")
            for name, use in sorted(ROLES[module]):
                if (module, name, use) not in required:
                    raise ValueError(f'{plugin}/runtime/{module}.py: missing requirement for {name} {use}')
    return supplied, required


def range_problems(supplied, required):
    problems = []
    for (module, name, use), (low, high) in sorted(required.items()):
        actual = supplied.get(name)
        if actual is None or not low <= actual <= high:
            problems.append(f'{module}.py: {name} {use} requires [{low}, {high}], '
                            f'{PROVIDER_MODULES[name]}.py provides {actual if actual is not None else "nothing"}')
    return problems
