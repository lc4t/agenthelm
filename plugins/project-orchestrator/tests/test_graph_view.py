"""#244. Inspect the real page bytes and exercise publication races with synthetic projects."""
from __future__ import annotations

import base64
import contextlib
import hashlib
import io
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
from unittest import mock

from test_assets import AssetTestCase, assets, case_record, write
from test_asset_privacy import intercept
import graph_view as view
import project_cli

HOST = Path(__file__).resolve().parents[2] / "agent-pack/runtime/agenthelm.py"


def embedded(page):
    return json.loads(page.split('<script type="application/json" id="data">')[1].split("</script>")[0])


class GraphView(AssetTestCase):
    def setUp(self):
        super().setUp()
        self.root = self.root.resolve()
        base = self.root.parent
        self.marker = base / "executed"
        for name in ("git", "open", "xdg-open", "case-tool", "list-items", "browser"):
            write(base / "bin" / name, f'#!/bin/sh\necho {name} >> "{self.marker}"\n').chmod(0o700)
        env = mock.patch.dict(os.environ, {"HOME": str(base / "home"), "PATH": str(base / "bin"),
                              "XDG_CACHE_HOME": str(self.cache), "XDG_STATE_HOME": str(base / "state"),
                              "BROWSER": "browser", "TMPDIR": str(base), "AGENTHELM_LANG": "zh",
                              "PYTHONDONTWRITEBYTECODE": "1"}, clear=True)
        env.start()
        self.addCleanup(env.stop)
        self.config = self.root / assets.PROFILE
        self.configure(["cases/Denied"])
        self.p = self.project()
        self.target = self.p.state_dir() / assets.GRAPH_EXPORT_NAME

    def tearDown(self):
        self.assertFalse(self.marker.exists())

    def configure(self, deny):
        write(self.config, json.dumps({"name": "Studio", "work": {"case": {"command": ["case-tool"]}},
              "entry": {"items": {"command": ["list-items"]}}, "privacy": {"forbidden_default_reads": deny}}))

    def call(self, *flags, code=0, machine=True):
        result = subprocess.run([sys.executable, HOST, "project", "graph", "view", *flags,
                                 *(["--output=json"] if machine else [])], cwd=self.root, capture_output=True,
                                text=True, timeout=20)
        self.assertEqual(result.returncode, code, (result.stdout, result.stderr))
        self.assertEqual(result.stderr, "")
        return json.loads(result.stdout) if machine else result.stdout

    def seed(self):
        case_record(self.root, "Denied", "Forbidden")
        case_record(self.root, "Vault", "SealedTitle", sensitivity="private", files={
            "docs/SealedName.md": "---\naliases: [SealedAlias]\nsummary: SealedSummary\n---\n# SealedDoc"})
        case_record(self.root, "A", "AlphaFixture", files={
            "docs/a.md": "---\ntitle: </script><img src=x onerror=alert(1)>\nsummary: token=Secret1234\n---\n"
                         "[a](cases/Vault/docs/SealedName.md) [b](b.md#password=EvidenceSecret)\n",
            "docs/b.md": "# Shared\n[broken](docs/absent.md)"})
        write(self.root / "memory/MEM-1.md", "---\nid: MEM-1\ntitle: Insight\nsensitivity: shared\n"
              "created: 2024-03-01\nreview_after: 2025-01-01\nsources: [A]\n---\nInvisibleBody")
        assets.rebuild(self.p, private_mode="include")

    def test_host_default_explicit_redaction_and_no_private_or_output_override(self):
        self.seed()
        def tree():
            return {p: p.read_bytes() for p in self.root.rglob("*") if p.is_file()}

        before = tree()
        for options in ([], ["--redact-private"]):
            result = self.call(*options)["data"]
            self.assertEqual(result["operation"], "view")
            self.assertFalse(result["opened"] or result["truncated"])
            self.assertEqual(Path(result["path"]), self.target)
            self.assertEqual(result["cache_key"], assets.graph_snapshot(self.p)["cache_key"])
            self.assertEqual(result["redacted_count"], 2)
            self.assertEqual(result["due_count"], 1)
            self.assertEqual(result["broken_count"], 1)
            self.assertEqual(stat.S_IMODE(self.target.stat().st_mode), 0o600)
        self.assertIn("离线图", self.call(machine=False))
        os.environ["AGENTHELM_LANG"] = "en"
        self.assertIn("Offline graph", self.call(machine=False))
        self.assertEqual(embedded(self.target.read_text())["lang"], "en")
        for flag in ("--include-private", "--output-file=SealedName", "--limit=1", "--no-refresh"):
            self.assertNotIn("Sealed", str(self.call(flag, code=2)))
        self.assertEqual(before, tree())
        self.assertFalse((self.target.parent / assets.LAST_NAME).exists())

    def test_bilingual_display_vocabulary_covers_the_ledger_and_both_edge_directions(self):
        evidence = set(assets.asset_graph.RELATIONS) | {
            "directory", "tags", "sources", "supported_by", "conflicts_with", "supersedes", "relates_to", "sop"}
        roles = set(assets.ROLE_SCORE) | {"data", "work-item", "script", "project-file", "other"}
        required = {
            "status": set(assets.STATUS_ORDER) | {"draft", "retired", "closed", "archived", "stale", "expired", "superseded"},
            "provider": {"builtin:assets", "builtin:memory", "builtin:sop"},
            "subtype.container": {"case", "project"}, "subtype.document": roles,
            "subtype.topic": {"tag"}, "subtype.memory": {"reference", "project", "assumption", "conflict"},
            "confidence": {"high", "medium", "low"}, "review_status": {"verified", "expired", "overdue", "stale"},
            "out": view.graph_query.RELATIONS, "in": view.graph_query.RELATIONS,
            "origin": {"declared", "deterministic"}, "evidence": evidence,
        }
        for lang in ("zh", "en"):
            os.environ["AGENTHELM_LANG"] = lang
            view.export(self.p)
            labels = embedded(self.target.read_text())["labels"]
            for field, codes in required.items():
                for code in codes:
                    with self.subTest(lang=lang, field=field, code=code):
                        value = labels[field + "." + code]
                        self.assertTrue(value and "_" not in value and "builtin:" not in value)
                        self.assertEqual(value.isascii(), lang == "en")
            self.assertNotEqual(labels["out.supported_by"], labels["in.supported_by"])
            self.assertNotEqual(labels["degree"], labels["allDegree"])
            self.assertNotEqual(labels["matches"], labels["shown"])

    def test_display_language_does_not_change_snapshot_values_or_cli_fields(self):
        self.seed()
        results = []
        for lang in ("en", "zh"):
            os.environ["AGENTHELM_LANG"] = lang
            result = view.export(self.p)
            result.pop("generated_at")
            page = embedded(self.target.read_text())
            results.append((result, page["nodes"], page["edges"]))
            case = next(n for n in page["nodes"] if n["node_id"] == "case:A")
            self.assertEqual((case["title"], case["status"], case["source_path"]),
                             ("AlphaFixture", "active", "cases/A/CASE.md"))
            self.assertEqual(result["node_count"], len(page["nodes"]))
            self.assertEqual(result["edge_count"], len(page["edges"]))
        self.assertEqual(results[0], results[1])

    def test_only_default_snapshot_safe_json_script_and_evidence(self):
        self.seed()
        with intercept(self.root / "cases/Denied", self.root / "private"), \
                mock.patch("subprocess.Popen", side_effect=AssertionError):
            assets.rebuild(self.p, force=True)
            with mock.patch.object(assets, "graph_snapshot", wraps=assets.graph_snapshot) as read:
                view.export(self.p)
            for call in read.call_args_list:
                self.assertEqual(call.args, (self.p,))
                self.assertLessEqual(set(call.kwargs), {"refresh", "count_broken"})
        raw = self.target.read_text()
        for secret in ("Sealed", "Vault", "EvidenceSecret", "Secret1234", "InvisibleBody", "Forbidden", "Denied",
                       str(self.root), "evidence_raw", "</script><img", "innerHTML", "eval(", "fetch(", "http://", "https://"):
            self.assertNotIn(secret, raw)
        script = raw.split("<script>")[1].split("</script>")[0]
        self.assertIn("sha256-" + base64.b64encode(hashlib.sha256(script.encode()).digest()).decode(), raw)
        data = embedded(raw)
        self.assertIn("</script><img", str(data))
        hidden = {i for i, n in enumerate(data["nodes"]) if n["sensitivity"] == "private"}
        self.assertTrue(any(e["dst"] in hidden for e in data["edges"]))
        for index in hidden:
            item = data["nodes"][index]
            self.assertEqual(set(item), {"node_id", "kind", "sensitivity"})
            self.assertRegex(item["node_id"], "^private:[a-f0-9]{24}$")
        assets.rebuild(self.p, private_mode="exclude")
        self.assertFalse(self.target.exists())
        result = view.export(self.p)
        self.assertEqual(result["redacted_count"], 0)
        data = embedded(self.target.read_text())
        self.assertTrue(all(n["sensitivity"] == "shared" for n in data["nodes"]))
        self.assertTrue(all(max(e["src"], e["dst"]) < len(data["nodes"]) for e in data["edges"]))

    def test_open_is_opt_in_only_local_file_and_failure_is_reported(self):
        with mock.patch.object(subprocess, "run", return_value=mock.Mock(returncode=0)) as launch:
            self.assertFalse(view.export(self.p)["opened"])
            launch.assert_not_called()
            self.assertTrue(view.export(self.p, open_browser=True)["opened"])
            command = launch.call_args.args[0]
            self.assertIn(command[0], ["/usr/bin/open", "/usr/bin/xdg-open"])
            self.assertEqual(command[1:], [self.target.as_uri()])
            self.assertFalse(launch.call_args.kwargs["env"]["BROWSER"])
            launch.side_effect = PermissionError("Sealed")
            result = view.export(self.p, open_browser=True)
            self.assertEqual(result["outcome"], "open_failed")
            self.assertFalse(result["opened"])
            self.assertNotIn("Sealed", str(result))
        self.assertEqual(embedded(self.target.read_text())["nodes"], [])

    def test_open_cli_dispatch_and_json_without_launching_a_real_browser(self):
        for opened, expected in ((True, 0), (False, 1)):
            with mock.patch.object(view, "_open", return_value=opened) as launch, \
                    contextlib.redirect_stdout(io.StringIO()) as output:
                code = project_cli.main(["graph", "view", "--project", str(self.root), "--open", "--output=json"])
            self.assertEqual(code, expected)
            launch.assert_called_once_with(self.target)
            data = json.loads(output.getvalue())["data"]
            self.assertEqual((data["opened"], data["outcome"]), (opened, "ok" if opened else "open_failed"))

    def test_invalid_snapshots_and_stale_page_are_never_reused(self):
        self.seed()
        graph = assets.graph_snapshot(self.p, count_broken=True)
        for changed in ({"visibility": "private"}, {"cache_key": "forged:default"}, {"truncated": True},
                        {"fingerprint": "0"*64, "cache_key": "0"*64 + ":default"}, {"private_mode": "exclude"}):
            view.export(self.p)
            with mock.patch.object(assets, "graph_snapshot", return_value={**graph, **changed}), \
                    mock.patch.object(view, "_open", side_effect=AssertionError) as launch, \
                    self.assertRaises(assets.AssetError) as error:
                view.export(self.p, open_browser=True)
            launch.assert_not_called()
            self.assertNotIn("Sealed", str(error.exception))
            self.assertFalse(self.target.exists())
        with self.assertRaises(assets.AssetError):
            view.export(self.p, redact_private=False)
        write(self.target, "SealedPriorExport").chmod(0o600)
        with self.assertRaises(assets.AssetError):
            view.export(self.p)
        self.assertEqual(self.target.read_text(), "SealedPriorExport")
        self.target.rename(self.target.with_name("user-copy"))
        view.export(self.p)
        self.assertNotIn("Sealed", self.target.read_text())

    def test_profile_and_rebuild_failures_invalidate_managed_page(self):
        self.seed()
        view.export(self.p)
        self.configure(["cases/Denied", "cases/A"])
        with mock.patch.object(assets, "_write_database", side_effect=OSError("Sealed")):
            with self.assertRaises(assets.AssetError) as error:
                view.export(self.p)
        self.assertNotIn("Sealed", str(error.exception))
        self.assertFalse(self.target.exists())
        view.export(self.p)
        self.assertNotIn("AlphaFixture", self.target.read_text())
        write(self.config, "{Sealed")
        self.assertNotIn("Sealed", str(self.call(code=4)))
        self.assertFalse(self.target.exists())

    def test_reject_symlink_hardlink_and_cache_in_project_or_git(self):
        view.export(self.p)
        sentinel = write(self.root / "keep", "safe")
        for link in (os.link, os.symlink):
            self.target.unlink(missing_ok=True)
            link(sentinel, self.target)
            with self.assertRaises(assets.AssetError):
                view.export(self.p)
            self.assertEqual(sentinel.read_text(), "safe")
        other = self.root.parent / "checkout"
        (other / ".git").mkdir(parents=True)
        for root in (other, self.root):
            with mock.patch.dict(os.environ, {"XDG_CACHE_HOME": str(root / "cache")}):
                with self.assertRaises(assets.AssetError):
                    view.export(self.p)
                self.assertFalse((root / "cache").exists())

    def test_in_project_cache_under_forbidden_root_is_not_probed(self):
        private = self.root / "private"
        with intercept(private), mock.patch.dict(os.environ, {"XDG_CACHE_HOME": str(private)}):
            with self.assertRaises(assets.AssetError) as error:
                view.export(self.p)
        self.assertNotIsInstance(error.exception.__context__, AssertionError)

    def test_tighten_policy_swap_or_truncate_during_publish(self):
        self.seed()
        replace = os.replace
        sentinel = write(self.root / "keep", "safe")
        for action in ("policy", "truncate", "swap", "link", "error"):
            self.configure(["cases/Denied"])
            self.target.unlink(missing_ok=True)
            view.export(self.p)
            def race(src, dst, **kwargs):
                if dst != view.EXPORT:
                    return replace(src, dst, **kwargs)
                if action == "error":
                    raise PermissionError("Sealed")
                replace(src, dst, **kwargs)
                if action == "policy":
                    self.configure(["cases/Denied", "cases/A"])
                elif action == "truncate":
                    self.target.write_bytes(b"short")
                else:
                    self.target.unlink()
                    if action == "swap":
                        write(self.target, "Sealed")
                    else:
                        self.target.symlink_to(sentinel)
            with mock.patch.object(os, "replace", side_effect=race), mock.patch.object(view, "_open") as launch:
                with self.assertRaises(assets.AssetError) as error:
                    view.export(self.p, open_browser=True)
                launch.assert_not_called()
            self.assertNotIn("Sealed", str(error.exception))
            if action in ("swap", "truncate"):
                self.assertEqual(self.target.read_text(), "Sealed" if action == "swap" else "short")
            else:
                self.assertFalse(self.target.exists() and not self.target.is_symlink())
            self.assertEqual(sentinel.read_text(), "safe")
            self.assertFalse(list(self.target.parent.glob(".graph-*")))

    def test_full_unbounded_data_private_paths_and_frontmatter(self):
        self.seed()
        with mock.patch.object(view.graph_query, "MAX_NODES", 1), mock.patch.object(view, "HTML_AGGREGATE_THRESHOLD", 3):
            result = view.export(self.p)
        self.assertTrue(result["aggregated"])
        data = embedded(self.target.read_text())
        graph = assets.graph_snapshot(self.p)
        self.assertEqual(len(data["nodes"]), len(graph["nodes"]))
        self.assertEqual(len(data["edges"]), len(graph["edges"]))
        memory = next(n for n in data["nodes"] if n["kind"] == "memory")
        self.assertEqual(memory["recorded_at"], "2024-03-01")
        self.assertTrue(memory["due"])
        for bad in ("/tmp/file", "a/../x", "a/%2e%2e/x", "a\\b", "file:///etc", "javascript:alert(1)",
                    "docs/key?token=secret", "docs/line\nbreak", "C:/docs/x"):
            self.assertEqual(view._path(bad), "")
