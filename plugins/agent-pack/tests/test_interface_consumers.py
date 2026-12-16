"""Receipt observations and evidence for native writes have different compatibility boundaries."""
import os
import subprocess
import sys
from unittest import mock

from test_scope_declaration import MCP, SKILL, RUNTIME, ScopeBase, core
from test_sync_preview_parity import snapshot
import agent_pack_inventory as inventory
import agent_pack_mcp_move as move
import agent_pack_native_package as native
import agent_pack_sync_scope as scope


class NativeConsumerTests(ScopeBase):
    def test_both_receipts_support_observation_but_a_legacy_claim_cannot_authorize_removal(self):
        archive = subprocess.check_output(['git', 'archive', 'v6.17.0', 'plugins/agent-pack/runtime'],
                                          cwd=RUNTIME.parents[2])
        subprocess.run(['tar', '-x', '-C', self.root], input=archive, check=True)
        old = self.root / 'plugins/agent-pack/runtime/agent_pack_config.py'
        subprocess.run([sys.executable, old, 'sync', '--project', self.project, '--home', self.home,
                        '--client', 'claude', '--apply'], env=dict(os.environ, HOME=str(self.home)),
                       capture_output=True, check=True)
        for owner in (None, core.project_id(self.project)):
            if owner:
                self.home = self.root / 'current'
                self.home.mkdir()
                # macOS may expose /var via a symlink. Use a real parent for staging.
                with mock.patch.dict(os.environ, TMPDIR=str(self.root)):
                    rc, _, out = self.cli('--apply')
                self.assertEqual(rc, 0, out)
            before = snapshot(self.root)
            self.assertEqual(self.state()['schema_version'], native.STATE_SCHEMA)
            claims = inventory._state_claims(self.home)
            self.assertEqual(claims['skills', SKILL], [('proj-a', owner)])
            self.assertEqual(claims['mcps', MCP], [('proj-a', owner)])
            projects = scope.other_projects(self.home, 'other')
            self.assertIn(MCP, projects[0]['mcps'])
            self.assertIn(SKILL, projects[0]['skills'])
            files = move.inputs(self.home, self.project, 'proj-a', ['user'])
            entry = self.user_config()['mcpServers'][MCP]
            self.assertEqual(move.ownership(files, self.project, 'proj-a', 'user', MCP, entry), bool(owner))
            self.assertEqual(snapshot(self.root), before)


class ActiveCopyTests(ScopeBase):
    def test_mover_drift_between_preview_and_apply_also_blocks_native_dispatch(self):
        import agent_pack_relocate as relocate
        import mcp_server

        args = dict(project=str(self.project), client='claude', home=str(self.home))
        preview = mcp_server._call('agent_pack_sync', args)
        before = snapshot(self.root)
        for obj, name, value in ((move.__spec__, 'origin', str(self.root / 'other.py')),
                                 (move, 'apply_plan', native._apply),
                                 (native, 'evidence', object()),
                                 (native.evidence, 'project_receipt', move.ownership),
                                 (native.evidence, 'publish', move.apply_edits),
                                 (move, 'INTERFACE_REQUIRES', ())):
            with self.subTest(name=name), mock.patch.object(obj, name, value):
                result = relocate.apply_plan({'kind': 'mcp'}, {}, True)
                self.assertEqual(result['reason'], 'native-incompatible')
                self.assertFalse(result['written'])
                for action in ('agent_pack_sync', 'agent_pack_reconcile'):
                    with self.assertRaises(core.NativeInterfaceError):
                        mcp_server._call(action, dict(args, apply=True, expectPlan=preview['plan_digest']))
                self.assertTrue(core.inventory_project(self.project).mcps)
                self.assertEqual(snapshot(self.root), before)

    def test_receipt_publisher_rechecks_write_support_before_transaction(self):
        import agent_pack_native_ownership as ownership

        tx = mock.Mock()
        read = ('agent-pack.native-state', 'read', 2, 2)
        for rows in ((read,), (read, ('agent-pack.native-state', 'write', 1, 1))):
            with mock.patch.object(ownership, 'INTERFACE_REQUIRES', rows):
                with self.assertRaises(core.NativeInterfaceError):
                    ownership.publish(tx, {}, self.project)
                tx.json.assert_not_called()

    def test_stale_provider_loaded_after_preview_disables_cli_and_mcp_writes(self):
        import mcp_server

        args = dict(project=str(self.project), client='claude', home=str(self.home))
        for action in ('agent_pack_sync', 'agent_pack_reconcile'):
            preview = mcp_server._call(action, args)
            before = snapshot(self.root)
            for field, value in (('__file__', str(self.root / 'other.py')),
                                 ('INTERFACE_PROVIDES', (('agent-pack.native-sync', 1),)),
                                 ('INTERFACE_PROVIDES', (('agent-pack.native-sync', True),))):
                with self.subTest(action=action, field=field), mock.patch.object(native, field, value):
                    with self.assertRaises(core.AgentPackError):
                        mcp_server._call(action, dict(args, apply=True, expectPlan=preview['plan_digest']))
                    with self.assertRaises(core.AgentPackError):
                        core.sync_project(self.project, 'claude', home=self.home, apply=True)
                    self.assertFalse(core.doctor(self.project, ['claude'], self.home)['clients']['claude']['compared'])
                    self.assertTrue(core.inventory_project(self.project).mcps)
                    self.assertEqual(snapshot(self.root), before)

    def test_common_write_points_recheck_lost_declarations(self):
        before = snapshot(self.root)
        with mock.patch.object(native, 'INTERFACE_PROVIDES', ()):
            with self.assertRaises(core.AgentPackError):
                native._apply({}, self.root, self.home, self.recovery)
            with self.assertRaises(core.AgentPackError):
                move.apply_edits(self.home, self.project, self.recovery, [], {})
        with mock.patch.object(move, 'INTERFACE_REQUIRES', (('agent-pack.native-state', 'read', 2, 2),)):
            with self.assertRaises(core.AgentPackError):
                move.apply_edits(self.home, self.project, self.recovery, [], {})
        self.assertEqual(snapshot(self.root), before)

    def test_unknown_receipt_does_not_become_an_empty_install(self):
        from test_scope_declaration import write_json
        receipt = native.state_path(self.home, 'proj-a')
        for version in (99, True, 1.0, None):
            write_json(receipt, {'schema_version': version, 'package': 'proj-a',
                                 'project_id': core.project_id(self.project), 'keep': True})
            before = snapshot(self.root)
            for command in (core.sync_project, core.reconcile_project):
                with self.assertRaises(core.AgentPackError):
                    command(self.project, 'claude', home=self.home, apply=True, replace=True)
            with self.assertRaises(ValueError):
                move.inputs(self.home, self.project, 'proj-a', ['user'])
            self.assertEqual(snapshot(self.root), before)

    def test_missing_or_legacy_provider_is_rejected_before_loading_and_inventory_still_runs(self):
        import shutil

        runtime = self.root / 'isolated/runtime'
        shutil.copytree(RUNTIME, runtime, ignore=shutil.ignore_patterns('__pycache__'))
        provider = runtime / 'agent_pack_native_package.py'
        marker = self.root / 'unexpected-load'
        env = {'HOME': str(self.home), 'PATH': '', 'PYTHONDONTWRITEBYTECODE': '1'}
        script = [sys.executable, runtime / 'agent_pack_config.py', '--output', 'json']
        legacy = subprocess.check_output(['git', 'show', 'v6.17.0:plugins/agent-pack/runtime/' + provider.name],
                                         cwd=RUNTIME.parents[2])
        provider.unlink()
        for source in (None, legacy):
            if source:
                provider.write_bytes(source + f'\nopen({str(marker)!r}, "w").close()\n'.encode())
            before = snapshot(self.root)
            for command in ('sync', 'reconcile'):
                proc = subprocess.run([*script, command, '--client', 'claude', '--project', self.project, '--apply'],
                                      env=env, capture_output=True, text=True)
                self.assertEqual(proc.returncode, 2, proc)
                self.assertIn('agent-pack', proc.stdout)
                self.assertNotIn('Traceback', proc.stderr)
            proc = subprocess.run([*script, 'inventory', '--source', self.project], env=env, capture_output=True, text=True)
            self.assertEqual(proc.returncode, 0, proc)
            self.assertFalse(marker.exists())
            self.assertEqual(snapshot(self.root), before)
