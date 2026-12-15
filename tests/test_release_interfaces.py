"""Native gate tests use private trees. No checked module is ever imported."""
from __future__ import annotations

import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

import test_release_workflow as fixtures

from release_interfaces import (OWNER, PROVIDER, ROLES, STATE, SYNC, USE, inspect_tree, range_problems,
                                providers_at, upgrades)
import release_meta as meta
import release_workflow as workflow

ROOT = Path(__file__).resolve().parents[1]
PLUGIN = ROOT / 'plugins' / OWNER
SOURCE = f'plugins/{OWNER}/runtime/{PROVIDER}.py'
ACTION = '暂停旧写入并备份，恢复见 native-interfaces.md / Stop old writers and back up. See native-interfaces.en.md.'
SUMMARY = {'zh': '旧安装先停用旧写入器并备份，恢复见 native-interfaces.md。',
           'en': 'Stop old writers and back up legacy installs. See native-interfaces.en.md.'}


def major(*contracts, **kw):
    fields = dict(level='major', scope=OWNER, contracts=list(contracts), actions=[ACTION],
                  user_action_required=[{'what': 'Review the old installation', 'session': 'new'}])
    return fixtures.fragment(fixtures.change(**(fields | kw)), summary=SUMMARY)


def bind(target, sync=2, state=2):
    target.write_text(f'INTERFACE_PROVIDES = (({SYNC!r}, {sync!r}), ({STATE!r}, {state!r}))\n'
                      + target.read_text(encoding='utf-8'), encoding='utf-8')


def modules(runtime, sync=2, state=2, use_version=1):
    runtime.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(PLUGIN / 'runtime/agent_pack_interfaces.py', runtime / 'agent_pack_interfaces.py')
    versions = {SYNC: sync, STATE: state, USE: use_version}
    for name, uses in ROLES.items():
        if not uses:
            continue
        rows = tuple((key, use, n, n) for key, use in sorted(uses) for n in [versions[key]])
        (runtime / f'{name}.py').write_text(f'INTERFACE_REQUIRES = {rows!r}\n')
    bind(runtime / (PROVIDER + '.py'), sync, state)
    (runtime / 'agenthelm_runtime.py').write_text(f'INTERFACE_PROVIDES = (({USE!r}, {use_version}),)\n')


class StaticTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.plugin = self.root / 'plugins' / OWNER
        self.plugin.mkdir(parents=True)
        self.runtime = self.plugin / 'runtime'
        self.provider = self.root / SOURCE
        shutil.copy2(PLUGIN / 'plugin.json', self.plugin)
        modules(self.runtime)

    def test_shipped_consumers_require_evidence_and_only_observers_accept_generation_one(self):
        supplied, requirements = inspect_tree(PLUGIN)
        for (module, name, use), bounds in requirements.items():
            observer = module in ('agent_pack_inventory', 'agent_pack_sync_scope')
            self.assertEqual(bounds, (1, 2) if observer else (2, 2), (module, name, use))
            self.assertEqual(bool(range_problems({name: 1}, {(module, name, use): bounds})), not observer)
        self.assertFalse(range_problems({SYNC: 2, STATE: 2, USE: 2}, requirements))
        self.assertEqual(len(range_problems({}, requirements)), len(requirements))
        self.assertEqual(supplied, {SYNC: 2, STATE: 2, USE: 2})
        self.assertFalse(range_problems(supplied, requirements))

    def test_static_inspection_never_runs_top_level_or_declaration_code(self):
        marker = self.root / 'ran'
        code = f'open({str(marker)!r}, "w").close()'
        self.provider.write_text(self.provider.read_text() + code + '\n')
        for expected in (0, 1):
            result = subprocess.run([sys.executable, '-I', ROOT / 'scripts/release_interfaces.py', self.plugin],
                                    cwd=self.root, capture_output=True, text=True)
            self.assertEqual(result.returncode, expected, result.stderr)
            self.assertNotIn('Traceback', result.stderr)
            self.assertFalse(marker.exists())
            self.provider.write_text(f'INTERFACE_PROVIDES = {code}\n')

    def test_receipt_publisher_must_also_accept_the_write_generation(self):
        publisher = 'agent_pack_native_ownership'
        path = self.runtime / (publisher + '.py')
        read = (STATE, 'read', 2, 2)
        path.write_text(f'INTERFACE_REQUIRES = {(read,)!r}\n')
        with self.assertRaisesRegex(ValueError, publisher + '.*missing requirement.*write'):
            inspect_tree(self.root)
        old_write = (STATE, 'write', 1, 1)
        path.write_text(f'INTERFACE_REQUIRES = {(read, old_write)!r}\n')
        problems = range_problems(*inspect_tree(self.root))
        self.assertEqual(len(problems), 1)
        self.assertIn(publisher + '.py: agent-pack.native-state write', problems[0])

    def test_root_plugin_cannot_mask_a_broken_suite(self):
        shutil.copy2(self.plugin / 'plugin.json', self.root)
        shutil.copytree(self.runtime, self.root / 'runtime')
        self.provider.unlink()
        with self.assertRaises(ValueError):
            inspect_tree(self.root)

    def test_absent_module_provider_and_writer_usage(self):
        for module in ROLES:
            path = self.runtime / f'{module}.py'
            original = path.read_bytes()
            path.unlink()
            with self.subTest(module), self.assertRaisesRegex(ValueError, module):
                inspect_tree(self.root)
            path.write_bytes(original)
        move = self.runtime / 'agent_pack_mcp_move.py'
        move.write_text(f'INTERFACE_REQUIRES = (({STATE!r}, "read", 2, 2),)')
        with self.assertRaisesRegex(ValueError, 'missing requirement.*write'):
            inspect_tree(self.root)
        modules(self.runtime)
        self.provider.write_text(self.provider.read_text().split('\n', 1)[1])
        self.assertTrue(range_problems(*inspect_tree(self.root)))

    def test_malformed_and_shadowed_declarations_are_not_usable(self):
        original = self.provider.read_text()
        for bad in ('True', '0', '1.0', '-1', '"2"', 'int("2")', 'None', '[]'):
            with self.subTest(bad), self.assertRaises(ValueError):
                self.provider.write_text(original.replace(', 2)', f', {bad})'))
                inspect_tree(self.root)
        for line in ('INTERFACE_PROVIDES = ()', 'INTERFACE_REQUIRES += ()',
                     'if False: INTERFACE_REQUIRES = ()', 'del INTERFACE_PROVIDES',
                     'import os as INTERFACE_PROVIDES', 'INTERFACE_PROVIDES: tuple = ()',
                     'INTERFACE_PROVIDES = x = ()', 'x = (INTERFACE_REQUIRES := ())', 'x = (', '\0'):
            with self.subTest(line), self.assertRaises(ValueError):
                self.provider.write_text(original + line)
                inspect_tree(self.root)
        self.provider.write_bytes(b'\xff')
        with self.assertRaises(ValueError):
            inspect_tree(self.root)
        self.provider.unlink()
        other = self.root / 'linked'
        other.write_text(original)
        self.provider.symlink_to(other)
        with self.assertRaises(ValueError):
            inspect_tree(self.root)

    def test_wrong_scope_unknown_duplicate_and_out_of_range(self):
        original = self.provider.read_text()
        for bad in (original.replace(STATE, 'agent-pack.unlisted'), original.replace(STATE, SYNC),
                    original.replace('write', 'read'), original.replace('write', 'call'),
                    original.replace("'write', 2, 2", "'write', 2, 1"),
                    original.replace("'write', 2, 2", "'write', True, 2")):
            self.provider.write_text(bad)
            with self.assertRaises(ValueError):
                inspect_tree(self.root)
        for low, high in ((3, 4), (1, 1)):
            self.provider.write_text(original.replace("'write', 2, 2", f"'write', {low}, {high}"))
            problems = range_problems(*inspect_tree(self.root))
            self.assertEqual(len(problems), 1)
            self.assertIn(f'{STATE} write requires [{low}, {high}]', problems[0])
            self.assertIn('provides 2', problems[0])
        self.provider.write_text(original)
        for plugin in (self.plugin, self.root / 'plugins/other'):
            (plugin / 'runtime').mkdir(parents=True, exist_ok=True)
            (plugin / 'plugin.json').write_text(json.dumps({'name': plugin.name}))
            extra = plugin / 'runtime/extra.py'
            extra.write_text(original)
            with self.assertRaisesRegex(ValueError, 'duplicate provider'):
                inspect_tree(self.root)
            extra.unlink()


class GateTests(unittest.TestCase):
    setUpFixture = fixtures.RepositoryTests.setUp
    tearDown = fixtures.RepositoryTests.tearDown
    git = fixtures.RepositoryTests.git
    write = fixtures.RepositoryTests.write
    commit = fixtures.RepositoryTests.commit
    adapter = fixtures.RepositoryTests.adapter

    def setUp(self):
        self.setUpFixture()
        self.runtime = (self.root / SOURCE).parent
        modules(self.runtime, 1, 1)
        self.write('plugins/agent-pack/plugin.json', {**meta.read_json(self.root / 'plugins/demo/plugin.json'),
                                                      'name': OWNER})
        self.write('plugins/agent-pack/runtime/locale/en.json', {'hello': 'hello'})
        index = meta.read_json(self.root / 'index.json')
        index['skills'].append({'id': OWNER, 'version': '1.0.0'})
        index['plugin']['version'] = '1.1.0'
        self.write('index.json', index)
        self.write('packages/cli/package.json', {'version': '1.1.0'})
        self.write('index.html', '<span>Release 1.1.0 · 更新日期 2026-11-01</span>\n')
        self.assertEqual(meta.main(['--write']), 0)
        self.commit('reviewed registered baseline')
        self.base = 'v1.1.0'
        self.git('tag', self.base)
        self.fragment = 'release/changes/z-native.json'

    def plan(self, overrides=None):
        return workflow.make_plan(self.adapter(), self.base, '2026-12-15', overrides)

    def check(self, ref=None):
        return workflow.check_changes(self.adapter(), ref or self.base)

    def test_only_changed_contracts_once_and_from_their_provider(self):
        for sync, state, expected in ((2, 1, [SYNC]), (1, 2, [STATE]), (2, 2, [SYNC, STATE])):
            modules(self.runtime, sync, state)
            for f in (major(), major(*expected, scope='demo'), major(*expected, scope='suite'),
                      major(*expected, level='minor'), major(*expected, actions=[]),
                      major(*expected, user_action_required=[]), major('agent-pack.unregistered'),
                      major(expected[0], expected[0]), major(*([SYNC, STATE] if len(expected) == 1 else [SYNC])),
                      fixtures.fragment(fixtures.change(OWNER))):
                self.write(self.fragment, f)
                with self.subTest(sync=sync, state=state, fragment=f):
                    self.assertTrue(self.check())
                    with self.assertRaises(ValueError):
                        self.plan()
            self.write(self.fragment, major(*expected))
            self.assertEqual(self.check(), [])
            self.assertTrue(self.plan()['migrations'][0]['breaking'])
        self.write('release/changes/a.json', major(STATE))
        self.assertTrue(self.check())
        with self.assertRaisesRegex(ValueError, 'duplicate contract'):
            self.plan()

    def test_runtime_use_has_its_own_provider_and_migration(self):
        modules(self.runtime)
        self.write(self.fragment, major(SYNC, STATE))
        self.commit('bind native interfaces')
        feature = self.git('rev-parse', 'HEAD')
        modules(self.runtime, use_version=2)
        self.assertTrue(self.check(feature))
        with self.assertRaisesRegex(ValueError, USE):
            self.plan()
        self.write('release/changes/runtime.json', major(USE))
        self.assertEqual(self.check(feature), [])
        self.assertEqual(len(self.plan()['migrations']), 1)
        provider = self.runtime / 'agenthelm_runtime.py'
        provider.write_text(provider.read_text().replace(USE, STATE))
        with self.assertRaisesRegex(ValueError, 'duplicate provider'):
            self.plan()

    def test_malformed_actions_or_duplicate_fields_cannot_borrow_compatible_actions(self):
        modules(self.runtime)
        self.write('release/changes/a.json', fixtures.fragment(fixtures.change(OWNER, actions=['extra'],
                  user_action_required=[{'what': 'extra', 'session': 'new'}])))
        for item in ({'what': 'x'}, {'what': False, 'session': 'new'}, {'what': 'x', 'session': 'later'}):
            self.write(self.fragment, major(SYNC, STATE, user_action_required=[item]))
            self.assertTrue(self.check())
            with self.assertRaises(ValueError):
                self.plan()
        self.write(self.fragment, json.dumps(major(SYNC, STATE)).replace('"contracts":', '"contracts": [], "contracts":'))
        with self.assertRaisesRegex(ValueError, 'duplicate JSON'):
            self.plan()

    def test_unregistered_incomplete_or_reversed_providers_are_rejected(self):
        self.write(self.fragment, major(SYNC, STATE))
        modules(self.runtime)
        target = self.root / SOURCE
        body = target.read_text()
        for bad in (body.split('\n', 1)[1], body.replace(f", ('{SYNC}', 2)", ''),
                    body.replace(f", ('{STATE}', 2)", '')):
            if bad == body:
                continue
            target.write_text(bad)
            self.assertTrue(self.check())
            with self.assertRaises(ValueError):
                self.plan()
        with self.assertRaisesRegex(ValueError, 'decreased'):
            upgrades({SYNC: 2}, {SYNC: 1})
        with self.assertRaisesRegex(ValueError, 'start at 1'):
            upgrades({}, {SYNC: 2})
        self.assertEqual(providers_at(meta, self.base, official=True), {SYNC: 1, STATE: 1, USE: 1})
        target.write_text(body.split('\n', 1)[1])
        self.commit('unregistered')
        with self.assertRaisesRegex(ValueError, 'missing or misplaced provider'):
            providers_at(meta, 'HEAD', official=True)

    def test_compatible_suite_major_and_plugin_override_without_explicit_major(self):
        self.write(self.fragment, fixtures.fragment(fixtures.change(OWNER, actions=['other'],
                   user_action_required=[{'what': 'other', 'session': 'new'}])))
        raised = {'level': 'major', 'reason': 'wider impact'}
        plan = self.plan({'suite': raised})
        self.assertFalse(plan['migrations'][0]['breaking'])
        with self.assertRaisesRegex(ValueError, 'override'):
            self.plan({OWNER: raised})

    def test_fresh_fragment_and_previous_registration_both_matter(self):
        modules(self.runtime)
        self.write(self.fragment, major(SYNC, STATE))
        self.commit('register both interfaces')
        base = self.git('rev-parse', 'HEAD')
        self.write('release/changes/b.json', fixtures.fragment(fixtures.change(OWNER)))
        self.assertEqual(self.check(base), [])
        modules(self.runtime, 3, 2)
        self.assertTrue(any('feature upgrades' in p for p in self.check(base)))
        modules(self.runtime, 1, 1)
        self.assertTrue(self.check(base))

    def test_candidate_and_archived_contracts_are_checked_even_though_migrations_omit_them(self):
        modules(self.runtime)
        self.write(self.fragment, major(SYNC, STATE))
        self.write('release/changes/a.json', fixtures.fragment(fixtures.change(OWNER, actions=['other']),
                                                              summary='A' * 120))
        self.commit('upgrade')
        plan = self.plan()
        entry = plan['migrations'][0]
        self.assertTrue(entry['summary'].startswith(SUMMARY['zh']))
        self.assertTrue(entry['summary_en'].startswith(SUMMARY['en']))
        self.assertEqual(entry['actions'], [ACTION, 'other'])
        self.assertNotIn('contracts', entry)
        for candidate in (True, False):
            workflow.apply_release(self.adapter(), plan, candidate)
            self.assertEqual(workflow.check_release(self.adapter(), self.base), [])
            path = self.fragment if candidate else f'release/history/{plan["suite"]}/changes/z-native.json'
            self.write(path, major(SYNC))
            self.assertTrue(any(STATE in p for p in workflow.check_release(self.adapter(), self.base)))
            self.write(path, major(SYNC, STATE))

    def test_supplement_can_follow_one_primary_without_a_second_upgrade(self):
        modules(self.runtime)
        self.write(self.fragment, major(SYNC, STATE))
        prior = {'zh': '先前允许直接调用。', 'en': 'Direct calls were allowed.'}
        self.write('release/changes/prior.json', fixtures.fragment(fixtures.change(OWNER), summary=prior))
        self.commit('register both contracts')
        feature = self.git('rev-parse', 'HEAD')
        lead = '旧收据请先核实归属，资料或原生记录可能阻止回退。Claude 冲突替换须先预览，再传 --expect-plan 或 expectPlan。常规受管更新不变。'
        self.assertEqual(len(lead), workflow.WINDOW_SUMMARY_MAX - 1)
        ref = dict(contract=SYNC, generation=2, lead=lead, clarifies=prior)
        supplement = major(supplement=ref, actions=['--expect-plan / expectPlan'])
        supplement['summary'] = {'zh': '冲突替换须确认摘要。', 'en': 'Confirm the digest for conflicts.'}
        path = 'release/changes/a.json'
        self.write(path, supplement)
        self.assertEqual(self.check(feature), [])
        self.assertEqual(self.check(), [])
        plan = self.plan()
        migration, = plan['migrations']
        self.assertTrue(migration['breaking'])
        self.assertEqual(plan['suite'], '2.0.0')
        self.assertEqual(migration['actions'], [ACTION, '--expect-plan / expectPlan'])
        self.assertNotIn('supplement', migration)
        self.assertNotIn('contracts', migration)
        for language, field in (('zh', 'summary'), ('en', 'summary_en')):
            for summary in (prior, SUMMARY, supplement['summary']):
                self.assertIn(summary[language], migration[field])
        for text in (migration['summary'], plan['changelog']):
            self.assertIn('此前表述', text)
            self.assertIn(prior['zh'], text)
        outside, _ = workflow.window_migrations([migration], {OWNER: migration['to']})
        self.assertEqual(outside[0]['summary'], lead + '…')
        self.assertEqual(outside[0]['actions'], [])
        self.commit('supplement')
        for candidate in (True, False):
            workflow.apply_release(self.adapter(), plan, candidate)
            self.assertEqual(workflow.check_release(self.adapter(), self.base), [])
            saved = path if candidate else f'release/history/{plan["suite"]}/changes/a.json'
            for invalid in (dict(generation=1), dict(generation=3), dict(contract=USE), dict(contract=STATE)):
                self.write(saved, {**supplement, 'changes': [{**supplement['changes'][0], 'supplement': ref | invalid}]})
                self.assertTrue(workflow.check_release(self.adapter(), self.base))
            self.write(saved, supplement)

    def test_invalid_supplements_cannot_borrow_an_upgrade_or_actions(self):
        modules(self.runtime)
        self.write(self.fragment, major(SYNC, STATE))
        ref = dict(contract=SYNC, generation=2, lead='Review the affected writers.')
        other = 'release/changes/other.json'
        for invalid in (None, {}, 'bad', ref | {'contract': 'unknown'}, ref | {'contract': USE},
                        ref | {'generation': 1}, ref | {'generation': 3}, ref | {'generation': True},
                        ref | {'generation': 2.0}, ref | {'extra': 2}, ref | {'lead': ' '},
                        ref | {'lead': 'A' * 80}, ref | {'clarifies': SUMMARY}, ref | {'clarifies': None}):
            self.write(other, major(supplement=invalid))
            with self.subTest(ref=invalid):
                self.assertTrue(self.check())
                with self.assertRaises(ValueError):
                    self.plan()
        for f in (major(), major(SYNC, supplement=ref), major(supplement=ref, scope='demo'),
                  major(supplement=ref, scope='suite'), major(supplement=ref, level='patch'),
                  major(supplement=ref, actions=[]), major(supplement=ref, actions=[' ']),
                  major(supplement=ref, user_action_required=[])):
            self.write(other, f)
            self.assertTrue(self.check())
            with self.assertRaises(ValueError):
                self.plan()
        prior = {'zh': '先前说明', 'en': 'Earlier wording'}
        self.write(other, major(supplement=ref | {'clarifies': prior}))
        extra = 'release/changes/extra.json'
        self.write(extra, fixtures.fragment(fixtures.change(OWNER, actions=['review']), summary=prior))
        self.assertTrue(self.check())
        self.write(extra, fixtures.fragment(fixtures.change(OWNER), summary=prior))
        self.assertEqual(self.check(), [])
        self.write(other, major(supplement=ref))
        for declaration in (major(STATE), major(supplement=ref), major(SYNC, STATE, actions=[' '])):
            self.write(self.fragment, declaration)
            self.assertTrue(self.check())
            with self.assertRaises(ValueError):
                self.plan({OWNER: {'level': 'major', 'reason': 'override'}})
        self.write(self.fragment, major(SYNC, STATE))
        self.write('release/changes/duplicate.json', major(supplement=ref))
        self.assertTrue(self.check())
        with self.assertRaisesRegex(ValueError, 'duplicate supplement'):
            self.plan()
        self.write('release/changes/duplicate.json', major(supplement=ref | {'contract': STATE, 'lead': 'different'}))
        self.assertTrue(self.check())
        self.write('release/changes/duplicate.json', fixtures.fragment(fixtures.change(OWNER)))
        modules(self.runtime, 1, 1)
        self.assertTrue(self.check())
        with self.assertRaises(ValueError):
            self.plan()
