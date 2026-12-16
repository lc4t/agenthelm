"""#238. The only executable is a stub. Release data, HOME and CODEX_HOME are synthetic."""
from __future__ import annotations

import io
import json
import os
from contextlib import redirect_stdout
from unittest import mock

from test_agenthelm_reporting import Base, LATEST, agenthelm, write


class MarketplacePin(Base):
    def setUp(self):
        super().setUp()
        self.client = self.root / "custom home"
        self.enterContext(mock.patch.dict(os.environ, {
            "HOME": str(self.home), "CODEX_HOME": str(self.client), "PATH": str(self.bin),
            "AGENTHELM_LANG": "zh",
        }, clear=True))
        self.latest = {**LATEST, "repository": "https://github.com/lc4t/agenthelm",
                       "release": {"tag": "v6.16.0"}}
        self.origin = {"source": agenthelm.DEFAULT_LATEST_URLS[0], "cached": False}
        self.enterContext(mock.patch.object(agenthelm, "load_latest", return_value=(self.latest, self.origin)))
        self.meta = self.client / ".tmp/marketplaces/agenthelm/.codex-marketplace-install.json"
        self.data = {"source_type": "git", "source": self.latest["repository"] + ".git",
                     "ref_name": "v6.15.0", "revision": "a" * 40, "sparse_paths": []}
        write(self.meta, self.data)
        self.config_path = self.client / "config.toml"
        write(self.config_path, f'[marketplaces.agenthelm]\nsource_type = "git"\nsource = "{self.data["source"]}"\n'
              f'ref = "v6.15.0"\nlast_revision = "{self.data["revision"]}"\n')
        self.cache = self.client / "plugins/cache/agenthelm"
        write(self.cache / "agent-pack/1.0.0/plugin.json", {"name": "agent-pack", "version": "1.0.0"})
        self.stub("codex")

    def invoke(self, *args, fmt="json", client="codex"):
        with redirect_stdout(io.StringIO()) as out:
            code = agenthelm.main([*args, "--no-project", "--client", client, "--output", fmt])
        return code, json.loads(out.getvalue()) if fmt == "json" else out.getvalue()

    def test_old_tag(self):
        _, check = self.invoke("check")
        _, preview = self.invoke("update")
        self.assertFalse(self.called())
        code, result = self.invoke("update", "--apply")
        step = result["steps"][0]
        self.assertEqual((code, result["ok"], step["exit_code"], step["status"], step["before"], step["after"]),
                         (1, False, 0, "unchanged", "1.0.0", "1.0.0"))
        pin = check["install_state"]["clients"]["codex"]["market_pin"]
        self.assertIsNotNone(pin)
        self.assertEqual(pin, preview["steps"][0]["market_pin"])
        self.assertEqual(pin, step["market_pin"])
        self.assertEqual((pin["scope"], pin["ref"], pin["target"]), ("user", "v6.15.0", "v6.16.0"))
        self.assertEqual(pin["plugins"], [{"plugin": "agent-pack", "installed": "1.0.0", "target": "2.0.0"}])
        self.assertEqual(step["ref_after"], pin["ref"])
        self.assertEqual(check["summary"], result["summary"])
        self.assertEqual(self.invoke("check", "--strict")[0], 1)

    def test_default_home_and_no_difference(self):
        self.client.rename(self.home / ".codex")
        os.environ.pop("CODEX_HOME")
        check = self.invoke("check")[1]
        self.assertEqual(check["install_state"]["clients"]["codex"]["market_pin"]["ref"], "v6.15.0")
        with mock.patch.dict(self.latest, plugins={"agent-pack": {"version": "1.0.0"}}):
            before = self.invoke("check")
            (self.home / ".codex/.tmp").rename(self.root / "unused")
            self.assertEqual(before, self.invoke("check"))
            self.assertEqual(self.invoke("update", "--apply")[1]["steps"], [])
            self.assertFalse(self.called())

    def change_to(self, version, exit_code=0):
        self.stub("codex", f"""from pathlib import Path
p = Path({str(self.cache)!r}) / 'agent-pack/{version}'
p.mkdir(parents=True, exist_ok=True)
(p / 'plugin.json').write_text('{{"name":"agent-pack","version":"{version}"}}')
sys.exit({exit_code})""")

    def test_moved_but_still_behind(self):
        self.change_to("1.5.0")
        code, result = self.invoke("update", "--apply")
        self.assertEqual((code, result["ok"], result["steps"][0]["status"]), (1, False, "failed"))

    def tree(self):
        return {p.relative_to(self.root): (p.lstat().st_mode, os.readlink(p) if p.is_symlink()
                                         else p.read_bytes() if p.is_file() else None)
                for p in self.root.rglob("*") if p != self.calls}

    def assert_unknown(self, *args):
        before = self.tree()
        for command in ("check", "update"):
            code, data = self.invoke(command, *args)
            self.assertEqual(code, 0)
            if command == "check":
                self.assertIsNone(data["install_state"]["clients"]["codex"]["market_pin"])
            else:
                self.assertFalse(any("market_pin" in row for row in data["steps"]))
            self.assertNotIn("PRIVATE", json.dumps(data))
        self.assertEqual(before, self.tree())
        self.assertFalse(self.called())

    def test_read_only_repeatable_and_localized(self):
        write(self.meta, {**self.data, "token": "PRIVATE"})
        write(self.config_path, 'other = "PRIVATE"\n' + self.config_path.read_text())
        before = self.tree()
        for lang, marker in (("zh", "用户级"), ("en", "user-level")):
            os.environ["AGENTHELM_LANG"] = lang
            for args in (("check",), ("update",), ("update", "--apply")):
                code, text = self.invoke(*args, fmt="text")
                self.assertEqual(code, int("--apply" in args))
                for value in ("v6.15.0", "v6.16.0", "agent-pack", "1.0.0", "2.0.0", marker, "marketplace list"):
                    self.assertIn(value, text)
                self.assertNotIn("marketplace remove", text)
                self.assertNotIn("PRIVATE", text)
                if lang == "en":
                    self.assertNotRegex(text, "[一-鿿]")
                self.assertEqual((code, text), self.invoke(*args, fmt="text"))
                self.assertNotIn("PRIVATE", json.dumps(self.invoke(*args)[1]))
        self.assertEqual(before, self.tree())
        self.assertEqual(self.called(), ["codex plugin marketplace upgrade agenthelm"] * 6)

    def test_snapshot_is_not_the_config(self):
        original = self.config_path.read_text()
        for config in ("", "{", 'marketplaces = []', original.replace("v6.15.0", "main"),
                       original.replace("a" * 40, "b" * 40), original.replace("lc4t", "fork"),
                       original.split("last_revision")[0], original + 'sparse_paths = ["some/path"]'):
            with self.subTest(config=config):
                write(self.config_path, config)
                self.assert_unknown()

    def test_invalid_or_incomplete_snapshot(self):
        invalid = [b"", b"\xff", b"{", b"[]", b"[" * 2000, b" " * 20000 + json.dumps(self.data).encode(),
                   ('{"ref_name":"main",' + json.dumps(self.data)[1:]).encode()]
        invalid.extend(json.dumps({k: v for k, v in self.data.items() if k != key}).encode() for key in self.data)
        for raw in invalid:
            with self.subTest(size=len(raw)):
                self.meta.write_bytes(raw)
                self.assert_unknown()
        self.meta.unlink()
        self.assert_unknown()

    def test_not_a_stable_older_release(self):
        original = self.config_path.read_text()
        for ref in ("main", "a" * 40, "release/v6.15.0", "v6.16.0", "v6.17.0", "v6.15.0-rc.1", "v06.1.2",
                    "v6.1.2+local", "v6.1.2\nPRIVATE", "../PRIVATE", "v" + "1" * 5000 + ".0.0", None, {}):
            with self.subTest(ref=str(ref)[:20]):
                write(self.config_path, original.replace("v6.15.0", str(ref)))
                write(self.meta, {**self.data, "ref_name": ref})
                self.assert_unknown()

    def test_other_market_sources(self):
        for fields in ({"source": "https://PRIVATE@github.com/lc4t/agenthelm.git"},
                       {"source": "https://github.com/other/agenthelm.git"},
                       {"source_type": "local"}, {"sparse_paths": ["../PRIVATE"]}, {"revision": "bad"}):
            write(self.meta, {**self.data, **fields})
            self.assert_unknown()

    def test_links_and_escape(self):
        import agenthelm_marketplace as market
        for path in (self.meta, self.meta.parent, self.client / ".tmp", self.config_path,
                     self.cache / "agent-pack/1.0.0/plugin.json", self.client):
            with self.subTest(path=path.name):
                outside = self.root / "outside"
                path.rename(outside)
                path.symlink_to(outside)
                try:
                    self.assert_unknown()
                finally:
                    path.unlink()
                    outside.rename(path)
        os.link(self.meta, self.root / "hardlink")
        self.assert_unknown()
        with self.assertRaises(ValueError):
            market._read(self.client, "../hardlink", 16384)

    def test_source_and_selection_boundaries(self):
        import agenthelm_marketplace as market
        with mock.patch.object(market, "pinned_ref", side_effect=AssertionError("unexpected read")):
            self.assert_unknown("--source", str(self.root))
            self.assertIsNone(self.invoke("check", "--offline")[1]["install_state"]["clients"]["codex"]["market_pin"])
            for args in (("check",), ("update",)):
                self.invoke(*args, client="claude")
            self.invoke("update", "--only", "content")
            with redirect_stdout(io.StringIO()):
                agenthelm.main(["doctor", "--no-project"])
                agenthelm.main(["check", "--hook", "--no-project", "--client", "codex"])
            for origin in ({"source": "https://mirror.invalid/latest.json"}, {"source": str(self.latest_file)},
                           {**self.origin, "cached": True, "stale": True}):
                with mock.patch.dict(self.origin, origin):
                    self.assert_unknown()
            for fields in ({"release": {}}, {"release": {"tag": "v6.16.0-rc.1"}}, {"release": {"tag": 9}},
                           {"repository": "https://github.com/fork/agenthelm"}, {"marketplace": "other"}):
                with mock.patch.dict(self.latest, fields):
                    self.assert_unknown()
        self.assertFalse(self.called())

    def test_current_ahead_and_candidate_plugins(self):
        for version in ("1.0.0", "0.9.0", "2.0.0-rc.1"):
            with mock.patch.dict(self.latest, plugins={"agent-pack": {"version": version}}):
                self.assert_unknown()
        self.cache.rename(self.cache.parent / "other")
        self.assert_unknown()

    def test_unchanged_with_stale_data_never_suggests_removal(self):
        self.origin.update(cached=True, stale=True)
        self.latest["release"]["tag"] = "v6.16.0;PRIVATE"
        code, data = self.invoke("update", "--apply")
        self.assertEqual(code, 1)
        step = data["steps"][0]
        self.assertNotIn("market_pin", step)
        self.assertNotIn("PRIVATE", json.dumps(data))
        self.assertNotIn("marketplace remove", step["next"])

    def test_partial_readback(self):
        write(self.cache / "project-orchestrator/1.1.0/plugin.json", {"name": "project-orchestrator", "version": "1.1.0"})
        self.latest["plugins"] = {**self.latest["plugins"], "project-orchestrator": {"version": "1.2.0"}}
        self.change_to("2.0.0")
        code, result = self.invoke("update", "--apply")
        step = result["steps"][0]
        self.assertEqual((code, result["ok"], step["status"]), (1, False, "failed"))
        self.assertEqual([x["after"] for x in step["changes"]], ["2.0.0", "1.1.0"])
        self.assertIn("部分", step["reason"])

    def test_failure_still_reads_back(self):
        self.change_to("2.0.0", 7)
        code, result = self.invoke("update", "--apply")
        step = result["steps"][0]
        self.assertEqual((code, result["ok"], step["status"], step["exit_code"], step["after"]),
                         (1, False, "failed", 7, "2.0.0"))

    def test_reached_target_and_second_run(self):
        self.change_to("2.0.0")
        code, result = self.invoke("update", "--apply")
        step = result["steps"][0]
        self.assertEqual((code, result["ok"], step["status"], step["after"]), (0, True, "applied", "2.0.0"))
        self.assertEqual(self.invoke("update", "--apply")[1]["steps"], [])
        self.assertEqual(len(self.called()), 1)

    def test_snapshot_removed_by_stub_is_unknown_afterwards(self):
        self.stub("codex", f"from pathlib import Path\nPath({str(self.meta)!r}).unlink()")
        code, result = self.invoke("update", "--apply")
        step = result["steps"][0]
        self.assertEqual((code, step["market_pin"]["ref"], step["ref_after"]), (1, "v6.15.0", None))

    def test_linked_target_does_not_prove_success(self):
        write(self.root / "outside/plugin.json", {"name": "agent-pack", "version": "2.0.0"})
        self.stub("codex", f"""from pathlib import Path
Path({str(self.cache / 'agent-pack/2.0.0')!r}).symlink_to({str(self.root / 'outside')!r})""")
        code, result = self.invoke("update", "--apply")
        step = result["steps"][0]
        self.assertEqual((code, step["status"], step["after"]), (1, "failed", None))
