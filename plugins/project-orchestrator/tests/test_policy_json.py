"""All policy readers must reject ambiguity before accessing candidate files."""
import contextlib
import io
import json
import os
from pathlib import Path
from unittest import mock

from test_asset_privacy import intercept
from test_assets import AssetTestCase, assets, write
import asset_policy
import case
import memory
import private_paths
import project_base
import project_cli
import project_real
import search_state
import sop


class PolicyJSON(AssetTestCase):
    def setUp(self):
        super().setUp()
        self.root = self.root.resolve()
        self.enterContext(mock.patch.dict(os.environ, {
            "HOME": str(self.root.parent / "home"), "XDG_CACHE_HOME": str(self.cache),
            "AGENTHELM_LANG": "zh", "PATH": ""}, clear=True))
        self.enterContext(mock.patch("subprocess.Popen", side_effect=AssertionError))
        self.profile_path = self.root / assets.PROFILE
        self.start = '{"work":{"mode":"case-workspace","assets":{"roots":["docs"]}}'
        write(self.profile_path, self.start + '}')
        self.candidate = write(self.root / "docs/Canary.md", "# Canary")
        self.project_obj = self.project()
        self.provider = project_real.RealProvider(self.root, True)
        self.args = memory.build_parser().parse_args(["check", "--project", str(self.root), "--startup-only"])

    def test_duplicate_keys_never_reach_readers(self):
        deny = '"forbidden_default_reads":["docs/Canary.md"]'
        for declaration in ('"privacy":{' + deny + '},"privacy":{}',
                            '"privacy":{' + deny + ',"forbidden_default_reads":[]}',
                            '"memory":{"root":"docs","provider":"project","provider":"project-orchestrator"}',
                            '"privacy":{' + deny + ',"forbidden_default_\\u0072eads":[]}'):
            with self.subTest(declaration=declaration), intercept(self.candidate):
                write(self.profile_path, self.start + ',' + declaration + '}')
                with self.assertRaises(assets.AssetError):
                    self.project()
                with self.assertRaises(project_base.EntryError):
                    project_real.RealProvider(self.root, True)
                with self.assertRaises(memory.EntryError):
                    memory.run(self.args)
                with self.assertRaises(ValueError):
                    private_paths.declared(self.root)
                with self.assertRaises(case.CaseError):
                    case.Project(self.root)
                with self.assertRaises(sop.SopError):
                    sop.read_profile(self.root)
                self.assertIsNone(self.provider.overview()["graph"]["total"])

    def test_duplicate_policy_before_startup_or_graph_reads(self):
        write(self.profile_path, self.start + ',"memory":{"policy":"policy.json"}}')
        write(self.root / "policy.json", '{"startup_bundle":{},"startup_bundle":{"files":["docs/Canary.md"]}}')
        with intercept(self.candidate), self.assertRaises(memory.EntryError):
            memory.run(self.args)

    def test_duplicate_choice_cannot_revive_cached_authorization(self):
        p = self.project_obj
        assets.rebuild(p, private_mode="include")
        search_state.search(p, ["Canary"])
        choice = Path.home() / ".local/state/agenthelm/assets" / (asset_policy.key(self.root) + ".json")
        original = choice.read_bytes()
        write(choice, '{"private_mode":"exclude","private_mode":"include"}')
        with intercept(self.candidate):
            with self.assertRaises(assets.AssetError):
                assets.graph_snapshot(p, include_private=True, refresh=False)
            self.assertIsNone(self.provider.overview()["index"]["file_count"])
            self.assertFalse(search_state.load_last(p))
            with self.assertRaises(assets.AssetError):
                assets.rebuild(p)
        write(choice, original)
        self.assertFalse(search_state.load_last(p))
        write(choice, '{"private_mode":"include","private_mode":"exclude"}')
        self.assertEqual(assets.rebuild(p, private_mode="exclude")["private_mode"], "exclude")

    def test_read_only_rejection_survives_choice_repair(self):
        p = self.project_obj
        assets.rebuild(p, private_mode="include")
        search_state.search(p, ["Canary"])
        choice = Path.home() / ".local/state/agenthelm/assets" / (asset_policy.key(self.root) + ".json")
        original = choice.read_bytes()
        write(choice, '{"private_mode":"exclude","private_mode":"include"}')
        self.assertIsNone(self.provider.overview()["graph"]["total"])
        write(choice, original)
        self.assertFalse(search_state.load_last(p))

    def test_ambiguous_summary_policy_does_not_reopen_through_dashboard(self):
        write(self.profile_path, self.start + ',"memory":{"policy":"policy.json"}}')
        write(self.root / "policy.json", '{"chat_summary":{"path":"docs/Canary.md"},"chat_summary":{}}')
        assets.rebuild(self.project_obj)
        with intercept(self.candidate):
            self.assertIsNone(self.provider.overview()["graph"]["total"])

    def test_bilingual_errors_do_not_echo_fields(self):
        write(self.profile_path, '{"Canary":1,"Canary":2}')
        for language, word in (("zh", "重复"), ("en", "duplicate")):
            with mock.patch.dict(os.environ, {"AGENTHELM_LANG": language}), contextlib.redirect_stdout(io.StringIO()) as out:
                self.assertEqual(project_cli.main(["--project", str(self.root), "--output=json"]), 4)
                self.assertIn(word, json.loads(out.getvalue())["error"]["message"].lower())
                self.assertNotIn("Canary", out.getvalue())
