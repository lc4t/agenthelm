"""Agent-pack interface baselines for the release gates. Never infer a generation from a receipt or manifest."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

# Use the trusted script copy even under python -I. Do not import from a plugin being checked.
if str(Path(__file__).resolve().parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
from native_contracts import (OWNER, PROVIDER, PROVIDER_MODULES, PROVIDES, ROLES, STATE, SYNC, USE,
                              inspect_plugin, literals, providers, range_problems)

V617 = '8b8599786f75c69fedccae30e99601919f453642'


def historical_providers(meta, ref):
    """Only the reviewed official commit predates declarations. Never use for a distribution."""
    if (meta.git('rev-parse', '--verify', f'{ref}^{{commit}}') or '').strip() == V617:
        return {SYNC: 1, STATE: 1, USE: 1}
    return None


def historical_archive(meta, suite):
    """Replay only an unchanged, already published pre-registration tree, never a new candidate."""
    ref = f'refs/tags/v{suite}'
    return (meta.git('merge-base', '--is-ancestor', ref, V617) is not None
            and meta.git('diff', '--quiet', ref, '--') is not None
            and meta.git('ls-files', '--others', '--exclude-standard') == '')


def inspect_tree(root):
    """An unpacked suite, npm runtime or installed runtime, or an independent agent-pack directory."""
    if root.is_symlink():
        raise ValueError(f'{root}: linked root')
    directory = root / 'plugins'
    if directory.is_symlink():
        raise ValueError(f'{directory}: linked plugins')
    # Never let an extra root manifest redirect a suite check to a standalone decoy.
    if not directory.exists() and (root / 'plugin.json').is_file():
        result = inspect_plugin(root)
        if not result[1]:
            raise ValueError(f'{root}: expected the agent-pack plugin')
        return result
    result = inspect_plugin(directory / OWNER)
    if not result[1]:
        raise ValueError(f'{OWNER}: missing interface consumers')
    for path in sorted(directory.glob('*/plugin.json')):
        if path.parent.name != OWNER:
            if any(inspect_plugin(path.parent)):
                raise ValueError(f'{path}: duplicate {OWNER} plugin')
    return result


def providers_at(meta, ref, *, official):
    """No release-tag fallback for arbitrary development snapshots or installed copies."""
    if official:
        historical = historical_providers(meta, ref)
        if historical is not None:
            return historical
    result = {}
    for module in sorted(set(PROVIDER_MODULES.values())):
        path = f'plugins/{OWNER}/runtime/{module}.py'
        source = meta.git('show', f'{ref}:{path}')
        if not source:
            raise ValueError(f'{ref}: missing {path}')
        rows = literals(source, f'{ref}:{path}')
        if not official and PROVIDES not in rows:
            continue  # The official comparison still requires a complete registration.
        values = providers(rows.get(PROVIDES, []), path)
        if set(values) != {name for name, owner in PROVIDER_MODULES.items() if owner == module}:
            raise ValueError(f'{ref}:{path}: missing or misplaced provider declaration')
        result.update(values)
    return result


def contract_changes(items):
    names = {}
    for filename, fragment in items:
        for change in fragment['changes']:
            if 'supplement' in change and change['scope'] != OWNER:
                raise ValueError(f'{filename}: only the provider may supplement a contract')
            if (change['scope'] == OWNER and change['level'] == 'major' and not change['contracts']
                    and 'supplement' not in change):
                raise ValueError(f'{filename}: {OWNER} major needs explicit contracts')
            for name in change['contracts']:
                if change['scope'] != OWNER or name not in PROVIDER_MODULES:
                    raise ValueError(f'{filename}: unknown or misplaced contract {name!r} for {change["scope"]}')
                if name in names:
                    raise ValueError(f'{filename}: duplicate contract {name} also declared by {names[name]}')
                names[name] = filename
    return names


def validate_supplements(items, registrations, supplied):
    """A reference can follow a primary already in the feature base, never a past release."""
    seen, leads, clarified = set(), set(), []
    for filename, fragment in items:
        for change in fragment['changes']:
            if 'supplement' not in change:
                continue
            ref = change['supplement']
            name = ref['contract']
            if name not in registrations or supplied.get(name) != ref['generation'] or name in seen:
                raise ValueError(f'{filename}: missing, stale or duplicate supplement for {name}')
            seen.add(name)
            leads.add(ref['lead'])
            if len(leads) > 1:
                raise ValueError(f'{filename}: supplements must agree on one migration lead')
            if 'clarifies' in ref:
                prior = ref['clarifies']
                matches = [c for _, f in items if f['summary'] == prior
                           for c in f['changes'] if c['scope'] == OWNER]
                if (len(matches) != 1 or prior in clarified or matches[0]['level'] != 'patch'
                        or any(matches[0][k] for k in ('actions', 'user_action_required', 'touches', 'template_changes'))):
                    raise ValueError(f'{filename}: clarifies must identify one action-free provider patch')
                clarified.append(prior)


def upgrades(previous, supplied):
    missing = previous.keys() - supplied.keys()
    if missing:
        raise ValueError(f'missing providers for {sorted(missing)}')
    for name, generation in supplied.items():
        if name not in previous and generation != 1:
            raise ValueError(f'{name}: new interfaces must start at 1')
        if generation < previous.get(name, 1):
            raise ValueError(f'{name}: interface generation decreased from {previous[name]} to {generation}')
    return {name for name in previous if previous[name] < supplied[name]}


def validate(meta, baseline, current, items, *, feature=None, fresh=None):
    """Compare the entire release queue to the official tag, plus new changes to their feature base."""
    changes = contract_changes(items)
    if OWNER not in current['plugins']:
        if OWNER in baseline['plugins'] or changes or any('supplement' in c for _, f in items for c in f['changes']):
            raise ValueError(f'{OWNER}: missing provider plugin')
        return
    supplied, required = inspect_tree(meta.ROOT)
    problems = range_problems(supplied, required)
    if problems:
        raise ValueError('\n'.join(problems))
    previous = providers_at(meta, baseline['tag'], official=True) if OWNER in baseline['plugins'] else {}
    expected = upgrades(previous, supplied)
    if expected != changes.keys():
        raise ValueError(f'{OWNER}: major contracts must match interface upgrades, '
                         f'missing {sorted(expected - changes.keys())}, unexpected {sorted(changes.keys() - expected)}')
    validate_supplements(items, changes, supplied)
    if feature and OWNER in baseline['plugins']:
        before = providers_at(meta, feature, official=False)
        # Compare already registered interfaces separately. A first registration
        # may have its major in the feature base, checked against the full queue above.
        added = upgrades(before, {name: supplied[name] for name in before})
        if added != (contract_changes(fresh).keys() & before.keys()):
            raise ValueError(f'{OWNER}: new major contracts must match feature upgrades {sorted(added)}')


def validate_plan(baseline, items, release):
    """An override never supplies the migration decision missing from a plugin's own fragments."""
    for name, plugin in release['plugins'].items():
        old = baseline['plugins'].get(name)
        if not old or old['version'].split('.')[0] == plugin['version'].split('.')[0]:
            continue
        majors = [c for _, fragment in items for c in fragment['changes']
                  if c['scope'] == name and c['level'] == 'major' and 'supplement' not in c]
        if not majors:
            raise ValueError(f'{name}: major override needs an explicit plugin major fragment')
        migration = next((m for m in release['migrations'] if m['plugin'] == name), None)
        if not migration or not migration['breaking'] or not migration['actions'] or not migration['user_action_required']:
            raise ValueError(f'{name}: missing migration actions for plugin major')


def main(argv=None):
    parser = argparse.ArgumentParser(description='Statically inspect an agent-pack plugin or distribution')
    parser.add_argument('root', type=Path)
    args = parser.parse_args(argv)
    try:
        supplied, required = inspect_tree(args.root)
        problems = range_problems(supplied, required)
        print(json.dumps({'providers': supplied, 'requirements': [list(k + v) for k, v in sorted(required.items())],
                          'problems': problems}, ensure_ascii=False, sort_keys=True))
        return int(bool(problems))
    except (OSError, ValueError, RecursionError) as exc:
        print(str(exc), file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
