"""Inspect shipped declarations from the outside. Build only in a private, remote-free copy."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
from release_interfaces import OWNER, ROLES, inspect_tree, range_problems


class DistributionTests(unittest.TestCase):
    def test_offline_archive_standalone_plugin_installed_runtime_and_npm(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp).resolve()
            home = work / 'home'
            home.mkdir()
            env = dict(os.environ, HOME=str(home), XDG_DATA_HOME=str(home / 'data'), TMPDIR=str(work),
                       npm_config_offline='true', npm_config_audit='false', npm_config_update_notifier='false',
                       npm_config_cache=str(home / 'npm-cache'))
            tree = work / 'repo'
            tree.mkdir()

            def run(*args, cwd=tree):
                result = subprocess.run(args, env=env, cwd=cwd, capture_output=True, text=True)
                self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
                return result.stdout

            for path in ('LICENSE', 'index.json'):
                shutil.copy2(ROOT / path, tree)
            ignore = shutil.ignore_patterns('__pycache__', 'node_modules', '*.pyc', '.DS_Store')
            shutil.copytree(ROOT / 'plugins', tree / 'plugins', ignore=ignore)
            cli = tree / 'packages/cli'
            shutil.copytree(ROOT / 'packages/cli', cli, ignore=shutil.ignore_patterns('runtime', 'node_modules'))
            run('git', 'init', '-q')
            run('git', 'add', '-A')
            tree_id = run('git', 'write-tree').strip()
            archive = work / 'offline.tar.gz'
            run('git', 'archive', '--format=tar.gz', '--prefix=agenthelm-fixture/', '-o', archive, tree_id)
            run('tar', 'xzf', archive, '-C', work)
            unpacked = work / 'agenthelm-fixture'
            solo = work / 'standalone'
            shutil.copytree(unpacked / 'plugins' / OWNER, solo)
            # Invoke the trusted source install command. No installed plugin is loaded for inspection.
            installer = ROOT / 'plugins/agent-pack/runtime/agenthelm.py'
            run(sys.executable, installer, 'runtime', 'install', '--source', archive, '--home', home, '--apply')
            installed = (home / 'data/agenthelm/current').resolve(strict=True)
            copies = [unpacked, solo, installed]
            if shutil.which('node'):
                run('node', 'scripts/sync-runtime.mjs', cwd=cli)
                copies.append(cli / 'runtime')
                if shutil.which('npm'):
                    packed = json.loads(run('npm', 'pack', '--offline', '--ignore-scripts', '--json', cwd=cli))
                    run('tar', 'xzf', cli / packed[0]['filename'], '-C', work)
                    copies.append(work / 'package/runtime')
                # Compare the entire user runtime with the actual npm selection, including executable bits.
                npm = copies[-1]

                def inventory(root):
                    return {p.relative_to(root): (hashlib.sha256(p.read_bytes()).digest(), bool(p.stat().st_mode & 0o111))
                            for p in (root / 'plugins').rglob('*') if p.is_file()}

                expected_files = inventory(npm)
                env['XDG_DATA_HOME'] = str(home / 'second')
                run(sys.executable, installer, 'runtime', 'install', '--source', npm, '--apply')
                # Each direction must keep the current link, installed contents and original manifest.
                for directory, source in (('data', npm), ('second', archive)):
                    env['XDG_DATA_HOME'] = str(home / directory)
                    link = home / directory / 'agenthelm/current'
                    self.assertEqual(inventory(link.resolve()), expected_files)
                    self.assertEqual((link / 'index.json').read_bytes(), (npm / 'index.json').read_bytes())
                    receipt = link / 'runtime.json'
                    before = (link.lstat().st_ino, receipt.stat().st_ino, receipt.read_bytes())
                    for action in ('install', 'update'):
                        for flags in ((), ('--apply',)):
                            result = json.loads(run(sys.executable, installer, 'runtime', action, '--source', source,
                                                    '--output=json', *flags))
                            self.assertEqual(result['plan']['action'], 'none')
                            self.assertFalse(result['plan']['writes'] or result['applied'])
                            self.assertEqual((link.lstat().st_ino, receipt.stat().st_ino, receipt.read_bytes()), before)
                    self.assertEqual(inventory(link.resolve()), expected_files)
            expected = inspect_tree(ROOT)
            for copy in copies:
                with self.subTest(copy=copy.name):
                    self.assertFalse((copy / 'release').exists())
                    self.assertFalse((copy / '.git').exists())
                    actual = inspect_tree(copy)
                    self.assertEqual(actual, expected)
                    self.assertEqual(range_problems(*actual), range_problems(*expected))
                    target = copy if copy == solo else copy / 'plugins' / OWNER
                    for name in ROLES:
                        path = Path('runtime') / f'{name}.py'
                        self.assertEqual((target / path).read_bytes(), (ROOT / 'plugins' / OWNER / path).read_bytes())
