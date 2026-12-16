"""Replay the reviewed release in a private home. No candidate plugin imports."""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
import release_interfaces as interfaces
import release_meta as meta


class ReleasedNativeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if meta.git('rev-parse', '--verify', 'refs/tags/v6.17.0^{commit}') is None:
            if os.environ.get('AGENTHELM_REQUIRE_TAGS') == '1':
                raise AssertionError('requires v6.17.0')
            raise unittest.SkipTest('requires v6.17.0')
        if meta.git('rev-parse', 'v6.17.0^{commit}').strip() != interfaces.V617:
            raise AssertionError('unexpected v6.17.0 tag')
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.root = Path(tmp.name).resolve()
        archive = subprocess.check_output(['git', 'archive', interfaces.V617, 'plugins/agent-pack/runtime',
                                           'plugins/project-orchestrator/runtime'], cwd=ROOT)
        subprocess.run(['tar', '-x', '-C', str(cls.root)], input=archive, check=True)
        cls.runtime = cls.root / 'plugins/agent-pack/runtime'

    def test_only_the_reviewed_commit_has_a_pre_registration_mapping(self):
        self.assertEqual(interfaces.historical_providers(meta, 'v6.17.0'),
                         {'agent-pack.native-sync': 1, 'agent-pack.native-state': 1, 'agent-pack.runtime-use': 1})
        for ref in ('v6.17.0^', 'v6.17.0-rc.2', 'missing-baseline'):
            self.assertIsNone(interfaces.historical_providers(meta, ref))
        source = (self.runtime / 'agent_pack_native_package.py').read_text(encoding='utf-8')
        self.assertNotIn('INTERFACE_PROVIDES', source)
        self.assertNotIn('INTERFACE_PROVIDES', (self.runtime / 'agenthelm_runtime.py').read_text(encoding='utf-8'))

    def project(self, case):
        project = self.root / case / 'old-project'
        agents = project / '.agents'
        profile = agents / 'moe.sakanano.agent-pack/project.json'
        profile.parent.mkdir(parents=True)
        profile.write_text(json.dumps({'schema_version': '1.0', 'project': {'name': 'old-project'},
                                       'runtime': {'manager': 'agent-pack'},
                                       'capabilities': {'plugin_roots': ['.agents'], 'mcp_sources': ['.agents/mcp.json']}}))
        (project / 'AGENTS.md').write_text('# Test\n')
        (agents / 'plugin.json').write_text(json.dumps({'name': 'old-project', 'version': '1.0.0',
            '$schema': 'https://agent-plugins.org/schemas/1.0.0/plugin.schema.json'}))
        (agents / 'mcp.json').write_text(json.dumps({'mcpServers': {'demo': {'type': 'stdio', 'command': 'demo'}},
            '$schema': 'https://agent-plugins.org/schemas/1.0.0/mcp.schema.json'}))
        return project

    def test_old_writer_can_replace_even_an_unknown_receipt_format(self):
        home = self.root / 'old-home'
        project = self.project('cli')
        receipt = home / '.claude/agent-pack/state/old-project.json'
        receipt.parent.mkdir(parents=True)
        receipt.write_text('{"schema_version":99,"preserve":true}')
        before = receipt.read_bytes()

        def run(command, *flags):
            return subprocess.run([sys.executable, self.runtime / 'agent_pack_config.py', '--output', 'json',
                                   command, '--project', project, '--client', 'claude', '--home', home, *flags],
                                  cwd=self.root, env={'HOME': str(home), 'PATH': ''}, capture_output=True, text=True)

        for command in ('sync', 'reconcile'):
            result = run(command)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            preview = json.loads(result.stdout)
            self.assertTrue(preview['ok'] and preview['operations'])
            self.assertTrue({'plan_digest', 'pending', 'complete', 'ownership_conflict'}.isdisjoint(preview))
            self.assertNotEqual(run(command, '--expect-plan', 'reviewed').returncode, 0)
            self.assertEqual(receipt.read_bytes(), before)
        result = run('sync', '--apply')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertTrue(json.loads(result.stdout)['applied'])
        state = json.loads(receipt.read_bytes())
        self.assertEqual(state['schema_version'], 1)
        self.assertIn('demo', state['mcps'])
        self.assertTrue({'preserve', 'project_id', 'installation'}.isdisjoint(state))

    def test_old_mcp_ignores_the_new_confirmation_argument(self):
        for command in ('sync', 'reconcile'):
            for runtime in (self.runtime, ROOT / 'plugins/agent-pack/runtime'):
                old = runtime == self.runtime
                with self.subTest(old=old, command=command):
                    project = self.project(f'{command}-{old}')
                    home = project.parent / 'home'
                    home.mkdir()
                    arguments = dict(project=str(project), home=str(home), client='claude',
                                     apply=True, expectPlan='not-reviewed')
                    name = 'agent_pack_' + command
                    requests = [dict(jsonrpc='2.0', id=1, method='tools/list'),
                                dict(jsonrpc='2.0', id=2, method='tools/call',
                                     params=dict(name=name, arguments=arguments))]
                    proc = subprocess.run([sys.executable, runtime / 'mcp_server.py'], text=True,
                                          input=''.join(json.dumps(row) + '\n' for row in requests),
                                          env={'HOME': str(home), 'PATH': '', 'PYTHONDONTWRITEBYTECODE': '1'},
                                          cwd=project.parent, capture_output=True, check=True)
                    listing, reply = [json.loads(line)['result'] for line in proc.stdout.splitlines()]
                    tool = next(tool for tool in listing['tools'] if tool['name'] == name)
                    self.assertEqual('expectPlan' in tool['inputSchema']['properties'], not old)
                    self.assertEqual(reply['isError'], not old)
                    if old:
                        payload = reply['structuredContent']
                        self.assertTrue(payload['applied'])
                        self.assertNotIn('complete', payload)
                        config = json.loads((home / '.claude.json').read_bytes())
                        self.assertEqual(config['mcpServers']['demo']['command'], 'demo')
                    else:
                        self.assertEqual(list(home.iterdir()), [])

    def test_upgrade_notice_reaches_old_check_and_offline_project_preview(self):
        import release_model as model
        import release_workflow as workflow
        from release_interfaces import OWNER, STATE, SYNC, USE
        from test_release_workflow import change, fragment

        base = workflow.bom_at(meta, 'v6.17.0')
        source, = (ROOT / 'release').glob('**/changes/245-legacy-entry-authority.json')
        authority = meta.read_json(source)
        use_source, = (ROOT / 'release').glob('**/changes/244-runtime-use.json')
        rollback = meta.read_json(use_source)
        guard_source, = (ROOT / 'release').glob('**/changes/244-runtime-native-rollback.json')
        guard = meta.read_json(guard_source)
        protection, = guard['changes']
        self.assertEqual(protection['contracts'], [])
        self.assertTrue(protection['actions'])
        switch, = rollback['changes']
        self.assertEqual(switch['contracts'], [USE])
        self.assertEqual(switch['level'], 'major')
        self.assertTrue(switch['actions'] and switch['user_action_required'])
        declaration, = authority['changes']
        self.assertCountEqual(declaration['contracts'], (SYNC, STATE))
        self.assertTrue(declaration['actions'] and declaration['user_action_required'])
        plan = model.plan(base, [('a', fragment(change(OWNER), summary='A' * 120)),
                                 (source.name, authority), (use_source.name, rollback),
                                 (guard_source.name, guard)], base, '2026-12-15')
        migration, = plan['migrations']
        old = meta.json_at('v6.17.0', 'latest.json')
        for case, lang in (('recent', 'zh'), ('recent', 'en'), ('restored', 'zh'), ('gap', 'en')):
            with self.subTest(case=case, lang=lang):
                folder = self.root / (case + lang)
                folder.mkdir()
                floor = {} if case == 'recent' else {OWNER: migration['to']}
                rows, window = workflow.window_migrations([migration], floor)
                latest = {**old, 'plugins': plan['plugins'], 'migrations': rows, 'migrations_window': window}
                (folder / 'latest.json').write_text(json.dumps(latest))
                if case == 'restored':
                    (folder / 'release').mkdir()
                    (folder / 'release/migrations.json').write_text(json.dumps([migration]))
                home = folder / 'home'
                version = migration['from']
                path = home / f'.claude/plugins/cache/agenthelm/{OWNER}/{version}'
                path.mkdir(parents=True)
                (path / 'plugin.json').write_text(json.dumps({'name': OWNER, 'version': version}))
                (home / '.claude/plugins/installed_plugins.json').write_text(json.dumps({'version': 2, 'plugins': {
                    f'{OWNER}@agenthelm': [{'scope': 'user', 'installPath': str(path), 'version': version}]}}))
                result = subprocess.run([sys.executable, '-I', '-c', CHECK, self.root, folder / 'latest.json'],
                                        cwd=folder, env={'HOME': str(home), 'PATH': '', 'AGENTHELM_LANG': lang},
                                        text=True, capture_output=True)
                self.assertEqual(result.returncode, 0, result.stderr)
                text, report, preview = json.loads(result.stdout)
                finding, = report['plugins']
                self.assertTrue(finding['breaking'] and preview['breaking'])
                self.assertEqual(finding['status'], 'behind')
                for visible in (text, finding['steps'][0]['summary'], '\n'.join(preview['changes'])):
                    self.assertIn(authority['summary']['zh'], visible)
                    self.assertIn(rollback['summary']['zh'], visible)
                self.assertEqual(bool(finding['steps'][-1].get('gap')), case == 'gap')
                self.assertNotIn('user_action_required', finding['steps'][0])
                for visible in (text, '\n'.join(finding['steps'][0]['actions']), '\n'.join(preview['changes'])):
                    for action in declaration['actions'] + switch['actions'] + protection['actions']:
                        self.assertEqual(action in visible, case != 'gap')


# Only the pinned release runs. Neither clients nor a remote migration source are available.
CHECK = r"""
import contextlib, io, json, sys
from pathlib import Path
from types import SimpleNamespace
root = Path(sys.argv[1])
sys.path[:0] = [str(root / 'plugins' / name / 'runtime') for name in ('agent-pack', 'project-orchestrator')]
import agenthelm, project_maintain
agenthelm.known_cli_locations = lambda *args: []
agenthelm.DEFAULT_LATEST_URLS = ()
agenthelm.github_release = lambda *args, **kwargs: {}
def check(fmt):
    output = io.StringIO()
    with contextlib.redirect_stdout(output):
        rc = agenthelm.main(['check', '--refresh', '--no-project', '--latest', sys.argv[2], '--output', fmt])
    assert rc == 0, output.getvalue()
    return output.getvalue()
text = check('text')
report = json.loads(check('json'))
provider = SimpleNamespace(host=agenthelm, offline=True, _report={**report, '_latest': json.loads(Path(sys.argv[2]).read_bytes())})
step = project_maintain._plan_step(provider, 'update-plugins', {})
print(json.dumps([text, report, step]))
"""
