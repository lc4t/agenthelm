"""Native lifecycle across processes, including receipts emitted by the released runtime."""
import json
import shutil
from pathlib import Path

import test_native_upgrade as old
from test_scope_declaration import ScopeBase, SKILL, core, declare, make_project, write_json
from test_sync_preview_parity import snapshot
import agent_pack_mcp_move as move
import agent_pack_native_package as native


class Lifecycle(ScopeBase):
    setUpClass = classmethod(old.Upgrade.setUpClass.__func__)
    old_call = old.Upgrade.old_call
    checked = old.Upgrade.checked
    project_server = old.Upgrade.project_server
    server_at = old.Upgrade.server_at
    anchored = old.Upgrade.anchored
    change_skill = old.Upgrade.change_skill

    def flags(self, store):
        return ["--scope", "project", "--only", "mcp", "--project-store", store]

    def source(self, **commands):
        write_json(self.project / ".agents/mcp.json", {"mcpServers": {
            k: {"type": "stdio", "command": v} for k, v in commands.items()}})

    def test_kept_launcher_is_carrier_evidence_only(self):
        self.anchored()
        first = self.old_call()
        self.assertIn("add-mcp", [i["action"] for i in first["operations"] if i["name"] == "search"])
        old = self.state()
        exact = self.user_config()["mcpServers"]["search"]
        self.home.rename(self.root / "original")
        self.home.mkdir()
        config = self.home / ".claude.json"
        write_json(config, {"mcpServers": {"search": exact}})
        second = self.old_call()
        self.assertIn("keep-mcp", [i["action"] for i in second["operations"] if i["name"] == "search"])
        self.assertIn("add-mcp", [i["action"] for i in second["operations"] if i["name"] == "docs"])
        self.assertEqual(old | {"updated_at": None}, self.state() | {"updated_at": None})
        data = self.user_config()
        data["mcpServers"]["private"] = {"command": "mine", "env": {"API_KEY": "fixture-secret"}}
        write_json(config, data)
        config.chmod(0o640)
        token = native.guard.capture(config)
        runtime = {path: Path(path).read_bytes() for path in (exact["args"][0], exact["args"][4])}
        self.checked("--only", "skills")
        self.assertEqual(self.state()["project_id"], core.project_id(self.project))
        self.source(docs="docs")
        for flags in ([], ["--replace-mcp"]):
            result = self.checked(*flags)
            self.assertFalse(result["complete"])
            self.assertEqual(result["pending"][0]["reason"], "retire")
            self.assertEqual(self.state()["unverified_mcps"]["search"], "user")
            self.assertNotIn("mcp:user:search", self.state()["installation"])
            self.assertNotIn("search", self.state()["mcps"])
            self.assertEqual(runtime, {p: Path(p).read_bytes() for p in runtime})
            token.check()
        self.source(docs="docs", search="new")
        result = self.checked("--replace-mcp")
        self.assertTrue(result["management"][0]["future_retirement"])
        self.assertIn("mcp:user:search", self.state()["installation"])
        self.source(docs="docs")
        self.checked()
        del data["mcpServers"]["search"]
        self.assertEqual(data, self.user_config())
        self.assertEqual(config.stat().st_mode & 0o777, 0o640)

    def mixed(self, first, second):
        declare(self.project, mcp_scope={"local": "project", "file": "project"})
        commands = {"local": "one", "file": "one"}
        for store in commands:
            self.source(**{store: "one"})
            self.old_call(*self.flags(store))
        files = {"local": self.home / ".claude.json", "file": self.project / ".mcp.json"}
        data = self.user_config()
        auth = {"env": {"API_KEY": "fixture-secret"}, "headers": {"Authorization": "fixture-secret"}}
        data["projects"][str(self.project)]["mcpServers"]["local"].update(auth)
        data["mcpServers"] = {"mine": {"command": "private", **auth}}
        write_json(files["local"], data)
        files["local"].chmod(0o640)
        files["file"].chmod(0o644)
        for version in ("two", "three"):
            for store, other in ((first, second), (second, first)):
                untouched = native.guard.capture(files[other])
                commands[store] = version
                self.source(**commands)
                args = ["--replace-mcp"] if version == "two" else []
                result = self.checked(*self.flags(store), *args)
                self.assertTrue(result["applied"])
                self.assertEqual([i["name"] for i in result["operations"]], [store])
                self.assertNotIn("fixture-secret", json.dumps(result))
                untouched.check()
                self.assertEqual(self.user_config()["mcpServers"], data["mcpServers"])
                local = self.user_config()["projects"][str(self.project)]["mcpServers"]
                shared = json.loads(files["file"].read_bytes())["mcpServers"]
                self.assertEqual(local, {"local": {"command": commands["local"], "type": "stdio", **auth}})
                self.assertEqual(shared, {"file": {"command": commands["file"], "type": "stdio"}})
                self.assertEqual([p.stat().st_mode & 0o777 for p in files.values()], [0o640, 0o644])
            if version == "two":
                self.checked(*self.flags(first), "--verify-legacy")

        self.source(**{second: commands[second]})
        untouched = native.guard.capture(files[second])
        self.checked(*self.flags(first))
        self.checked(*self.flags(first))
        untouched.check()
        self.assertEqual(set(native.evidence.project_entries(self.state())), {("project:" + second, second)})

    def test_file_first_mixed(self):
        self.mixed("file", "local")

    def test_local_first_mixed(self):
        self.mixed("local", "file")

    def test_bound_local_and_later_same_slug_section(self):
        flags = self.flags("local")
        self.project_server(self.project, "one")
        self.old_call(*flags)
        self.project_server(self.project, "two")
        self.checked(*flags, "--replace-mcp")
        other = make_project(self.root / "other/proj-a", "proj-a")
        self.project_server(other, "private")
        config = self.home / ".claude.json"
        data = self.user_config()
        section = {"mcpServers": {"docs": {"type": "stdio", "command": "private",
                                            "env": {"API_KEY": "fixture-secret"}}}}
        data["projects"][str(other)] = section
        write_json(config, data)
        config.chmod(0o640)
        self.project_server(self.project, "three")
        self.checked(*flags)
        self.assertEqual(self.server_at(self.project, "local")["command"], "three")
        self.assertEqual(self.user_config()["projects"][str(other)], section)
        self.assertEqual(config.stat().st_mode & 0o777, 0o640)
        before = snapshot(self.root)
        self.assertEqual(self.cli(*flags, "--replace-mcp", "--apply", project=other)[0], 2)
        self.assertEqual(snapshot(self.root), before)

    def replace_file(self, *, twin=False, full=False):
        self.project_server(self.project, "one")
        flags = self.flags("file")
        self.old_call(*(["--project-store", "file"] if full else flags))
        roots = [self.project]
        if twin:
            other = self.root / "other/proj-a"
            shutil.copytree(self.project, other)
            roots.append(other)
        for root in roots:
            self.project_server(root, "two")
            self.checked(*flags, "--replace-mcp", project=root)
            self.assertTrue(self.owned(root, "project"))
        return roots[-1]

    def owned(self, root, scope):
        raw, problem = move.read_entry(self.home, root, scope, "docs")
        self.assertIsNone(problem)
        files = move.inputs(self.home, root, "proj-a", [scope])
        return move.ownership(files, root, "proj-a", scope, "docs", raw)

    def transfer(self, root, target="local", *, keep=False):
        plan, ctx = move.build_plan(self.home, root, "mcp:docs@claude:project", "claude:" + target,
                                    True, keep, recovery_override=self.recovery)
        return plan, move.apply_plan(plan, ctx, True)

    def test_nested_cannot_borrow_top_level_identity(self):
        other = self.replace_file(twin=True)
        self.checked(*self.flags("file"), "--verify-legacy")
        prior = self.state()
        self.assertEqual(prior["project_id"], core.project_id(self.project))
        self.assertTrue(self.owned(other, "project"))
        before = snapshot(self.root)
        for keep in (True, False):
            plan, result = self.transfer(other, "user", keep=keep)
            self.assertEqual((plan["status"], result["status"]), ("blocked", "refused"))
            self.assertIn("ownership-unknown", str(plan["blocked"]))
            self.assertEqual(before, snapshot(self.root))
        other_file = native.guard.capture(other / ".mcp.json")
        self.assertEqual(self.transfer(self.project, "user")[1]["status"], "applied")
        self.assertTrue(self.owned(self.project, "user"))
        self.assertEqual(prior["project_receipts"], self.state()["project_receipts"])
        other_file.check()
        top = self.state()
        self.assertEqual(self.transfer(other)[1]["status"], "applied")
        self.assertTrue(self.owned(other, "local"))
        self.assertTrue(self.owned(self.project, "user"))
        self.assertEqual(top | {"project_receipts": {}}, self.state() | {"project_receipts": {}})
        self.assertEqual(native.evidence.validate_receipt(self.state(), other)["mcps"], {})

    def test_invalid_transition_rejected_before_client_write(self):
        from unittest import mock
        self.replace_file()
        original = move.state_after
        def invalid(*args, **kwargs):
            after = original(*args, **kwargs)
            after["mcps"]["docs"] = "illegal"
            return after

        originals = [native.guard.capture(path) for path in (
            self.project / ".mcp.json", native.state_path(self.home, "proj-a"), self.home / ".claude.json")]
        with mock.patch.object(move, "state_after", side_effect=invalid):
            result = self.transfer(self.project)[1]
        self.assertEqual(result["status"], "rolled-back")
        self.assertEqual(result["restored"], [])
        for item in originals:
            item.check()

    def test_semantic_readback_failure_restores_stores_and_receipt(self):
        from unittest import mock
        self.replace_file()
        config = self.home / ".claude.json"
        write_json(config, {"private": "fixture-secret"})
        config.chmod(0o640)
        files = [self.project / ".mcp.json", native.state_path(self.home, "proj-a"), config]
        originals = [(p.read_bytes(), p.stat().st_mode) for p in files]
        validate = native.evidence.validate_receipt
        def fail_readback(state, root):
            if files[1].read_bytes() != originals[1][0]:
                raise native.guard.Changed("synthetic")
            return validate(state, root)

        with mock.patch.object(native.evidence, "validate_receipt", side_effect=fail_readback):
            result = self.transfer(self.project)[1]
            self.assertEqual(result["status"], "rolled-back")
            self.assertEqual(set(result["restored"]), {"state", "project", "config"})
            self.assertEqual(result["unrestored"], [])
            self.assertEqual(originals, [(p.read_bytes(), p.stat().st_mode) for p in files])
            self.source()
            with self.assertRaisesRegex(core.AgentPackError, "rolled back"):
                native.sync_project(self.project, home=self.home, scope="project", only=["mcp"],
                                    project_store="file", apply=True, recovery_root=self.recovery)
        self.assertEqual(originals, [(p.read_bytes(), p.stat().st_mode) for p in files])
        self.assertTrue(self.owned(self.project, "project"))

    def test_review_before_and_after_move_or_retirement(self):
        for first in (True, False):
            for action in ("retire", "move"):
                with self.subTest(verify_first=first, action=action):
                    base = self.root / action / str(first)
                    self.project = make_project(base / "proj-a", "proj-a")
                    self.home = base / "home"
                    self.home.mkdir()
                    self.replace_file()
                    flags = self.flags("file")
                    if first:
                        self.checked(*flags, "--verify-legacy")
                    if action == "move":
                        self.assertEqual(self.transfer(self.project)[1]["status"], "applied")
                        flags = self.flags("local")
                    else:
                        self.source()
                        self.checked(*flags)
                    self.assertNotIn("docs", json.loads((self.project / ".mcp.json").read_bytes())["mcpServers"])
                    if not first:
                        tokens = [native.guard.capture(path) for path in (self.home / ".claude.json",
                                                                         self.project / ".mcp.json")]
                        self.checked(*flags, "--verify-legacy")
                        for token in tokens:
                            token.check()
                    self.assertNotIn("project_receipts", self.state())
                    if action == "move":
                        self.assertTrue(self.owned(self.project, "local"))
                        self.project_server(self.project, "next")
                        self.checked(*flags)
                        self.assertEqual(self.server_at(self.project, "local")["command"], "next")
                    else:
                        self.assertFalse(native.evidence.project_entries(self.state()))

    def test_release_rechecks_history_old_store_and_destination(self):
        self.replace_file(full=True)
        self.source()
        self.checked(*self.flags("file"))
        state_path = native.state_path(self.home, "proj-a")
        shared = self.project / ".mcp.json"
        flags = ["--project-store", "file", "--verify-legacy"]
        for fault in ("recreated", "missing", "receipt"):
            with self.subTest(fault=fault):
                old = shared.read_bytes()
                state = state_path.read_bytes()
                if fault == "missing":
                    shared.unlink()
                elif fault == "recreated":
                    write_json(shared, {"mcpServers": {"docs": {"type": "stdio", "command": "two"}}})
                else:
                    data = self.state()
                    data["scopes"]["project_hashes"]["docs"] = "0" * 64
                    write_json(state_path, data)
                before = snapshot(self.root)
                self.assertEqual(self.cli(*flags)[0], 2)
                self.assertEqual(snapshot(self.root), before)
                shared.write_bytes(old)
                state_path.write_bytes(state)
        self.checked(*flags)
        self.assertNotIn("docs", self.state()["scopes"]["mcps"])

    def test_changed_move_destination_blocks_review(self):
        self.replace_file()
        self.assertEqual(self.transfer(self.project)[1]["status"], "applied")
        data = self.user_config()
        data["projects"][str(self.project)]["mcpServers"]["docs"]["command"] = "private"
        write_json(self.home / ".claude.json", data)
        before = snapshot(self.root)
        self.assertEqual(self.cli(*self.flags("local"), "--verify-legacy")[0], 2)
        self.assertEqual(snapshot(self.root), before)

    def test_manual_deletion_is_not_a_release(self):
        self.replace_file()
        self.source()
        write_json(self.project / ".mcp.json", {"mcpServers": {}})
        before = snapshot(self.root)
        self.assertEqual(self.cli(*self.flags("file"), "--verify-legacy")[0], 2)
        self.assertEqual(snapshot(self.root), before)

    def test_nested_dedupe_retires_only_the_selected_copy(self):
        other = self.replace_file(twin=True)
        self.checked(*self.flags("file"), "--verify-legacy")
        self.assertTrue(self.owned(other, "project"))
        kept = self.server_at(other, "file")
        top = self.state()
        untouched = native.guard.capture(self.project / ".mcp.json")
        config = self.home / ".claude.json"
        write_json(config, {"projects": {str(other): {"mcpServers": {"docs": kept}}},
                            "mcpServers": {"private": {"command": "mine"}}})
        config.chmod(0o640)
        token = native.guard.capture(config)
        files = move.inputs(self.home, other, "proj-a", ["project"])
        self.recovery.mkdir(exist_ok=True)
        move.retire_group(self.home, other, self.recovery, files,
                          [{"name": "docs", "scope": "project", "entry": kept}],
                          {"op": "set", "scope": "local", "name": "docs", "entry": kept})
        self.assertEqual(top | {"project_receipts": {}}, self.state() | {"project_receipts": {}})
        self.assertTrue(self.owned(self.project, "project"))
        self.assertFalse(self.owned(other, "local"))
        self.assertFalse(native.evidence.project_entries(native.evidence.validate_receipt(self.state(), other)))
        self.assertNotIn("docs", json.loads((other / ".mcp.json").read_bytes())["mcpServers"])
        untouched.check()
        token.check()

    def test_post_write_interference_reports_only_unrestored_state(self):
        from unittest import mock
        self.replace_file()
        receipt = native.state_path(self.home, "proj-a")
        original = receipt.read_bytes()
        shared = self.project / ".mcp.json"
        before = (shared.read_bytes(), shared.stat().st_mode)
        validate = native.evidence.validate_receipt

        def interfere(state, root):
            if receipt.read_bytes() != original:
                write_json(receipt, {"external": "preserve"})
            return validate(state, root)

        with mock.patch.object(native.evidence, "validate_receipt", side_effect=interfere):
            result = self.transfer(self.project)[1]
        self.assertEqual(result["status"], "partial")
        self.assertEqual(result["unrestored"], ["state"])
        self.assertEqual(set(result["restored"]), {"project", "config"})
        self.assertFalse((self.home / ".claude.json").exists())
        self.assertEqual((shared.read_bytes(), shared.stat().st_mode), before)
        self.assertEqual(self.state(), {"external": "preserve"})
        self.assertEqual(next(self.recovery.glob("*-relocate-mcp-docs/state.json.before")).read_bytes(), original)

    def assert_view(self, result):
        receipt = native.evidence.validate_receipt(self.state(), self.project)
        for key in ("unverified_mcps", "unverified_skills"):
            self.assertEqual(result.get(key, {}), receipt.get(key, {}))
        for row in result.get("pending", []):
            if row["reason"] != "carrier-update":
                self.assertEqual(receipt["unverified_" + row["kind"] + "s"][row["name"]], row["store"])

    def test_tools_and_independent_processes_report_the_committed_view(self):
        from test_scope_declaration import mcp_server
        for command, store, scope in (("sync", "file", "project"), ("reconcile", "local", "all")):
            base = self.root / command
            self.project = make_project(base / "proj-a", "proj-a")
            self.home = base / "home"
            self.home.mkdir()
            self.project_server(self.project, "one")
            self.old_call("--project-store", store)
            self.project_server(self.project, "two")
            args = dict(project=str(self.project), home=str(self.home), client="claude", replaceMcp=True,
                        scope=scope, only=["mcp"], projectStore=store)
            tool = "agent_pack_" + command
            preview = mcp_server._call(tool, args)
            self.assertEqual(preview["unverified_mcps"], {"docs": "project:" + store})
            result = mcp_server._call(tool, dict(args, apply=True, expectPlan=preview["plan_digest"]))
            self.assert_view(result)
            self.assertTrue(result["applied"])
            self.assertEqual(result["complete"], scope == "project")
            self.assertEqual(result["unverified_mcps"], {})
            self.assertEqual(result["pending"], [])
            self.assertEqual(self.server_at(self.project, store)["command"], "two")
            before = snapshot(self.root)
            flags = ["--scope", scope, "--project-store", store, "--only", "mcp"]
            for lang in ("zh", "en"):
                code, reread, out = self.cli(*flags, command=command, lang=lang)
                self.assertEqual(code, 0, out)
                self.assert_view(reread)
                self.assertEqual(reread["complete"], result["complete"])
                code, _, out = self.cli(*flags, command=command, lang=lang, output="text")
                self.assertEqual(code, 0, out)
                self.assertIn("complete: " + str(result["complete"]).lower(), out)
                self.assertNotIn("MCP docs [", out)
            self.assertEqual(snapshot(self.root), before)

    def test_unselected_observations_survive_selected_replacements(self):
        self.project = make_project(self.root / "Dropbox/proj-a", "proj-a")
        self.project_server(self.project, "one")
        declare(self.project, skill_scope={SKILL: "project"})
        self.old_call()
        self.change_skill()
        self.project_server(self.project, "two")
        self.checked("--verify-legacy")
        skill = self.project / ".claude/skills" / SKILL
        before = native.guard.tree(skill)
        result = self.checked("--only", "mcp", "--replace-mcp")
        self.assert_view(result)
        self.assertTrue(result["applied"])
        self.assertFalse(result["complete"])
        self.assertEqual([row["name"] for row in result["pending"]], [SKILL])
        self.assertEqual(native.guard.tree(skill), before)
        config = native.guard.capture(self.home / ".claude.json")
        for lang, word in (("en", "unverified Skill"), ("zh", "归属待核实 Skill")):
            code, _, out = self.cli("--only", "skills", "--replace-skills", lang=lang, output="text")
            self.assertEqual(code, 0, out)
            self.assertIn(word + " " + SKILL, out)
        result = self.checked("--only", "skills", "--replace-skills")
        self.assert_view(result)
        self.assertTrue(result["complete"])
        self.assertEqual(result["unverified_skills"], {})
        self.assertEqual(result["pending"], [])
        config.check()
        self.assert_view(self.checked("--only", "skills"))

    def test_doctor_uses_file_without_requiring_another_projects_identity(self):
        other = make_project(self.root / "other", "other")
        for root in (self.project, other):
            self.project_server(root, "old")
            declare(root, skill_scope={SKILL: "project"})
            self.old_call("--project-store", "file", project=root)
        self.project_server(self.project, "new")
        flags = ["--project-store", "file"]
        self.checked(*flags, "--verify-legacy")
        self.checked(*flags, "--replace-mcp")
        before = snapshot(self.root)
        report = core.client_drift(self.project, "claude", self.home)
        self.assertTrue(report["in_sync"], report)
        self.assertEqual(self.cli("--project-store", "local")[0], 2)
        self.assertEqual(self.cli()[0], 2)
        self.assertTrue(all(op["action"].startswith("keep-") for op in self.cli(*flags)[1]["operations"]))
        self.assertEqual(snapshot(self.root), before)
        self.checked(*flags, "--verify-legacy", project=other)
        self.assertEqual(report, core.client_drift(self.project, "claude", self.home))
        self.assertIn("add-project-mcp", [op["action"] for op in self.cli()[1]["operations"]])
        # A copied claim on the same physical entry is a real conflict, including on keep.
        shutil.copy2(native.state_path(self.home, "proj-a"), native.state_path(self.home, "duplicate"))
        self.assertEqual(native.drift(self.project, self.home)["ownership_conflict"], "competing-claim")

    def test_partial_version_is_distinct_from_outdated_package_content(self):
        self.anchored()
        self.old_call()
        self.checked("--verify-legacy")
        self.change_skill()
        result = self.checked("--only", "skills")
        self.assertTrue(result["complete"])
        report = native.drift(self.project, self.home)
        self.assertEqual(report["package_difference"], "version-only")
        self.assertEqual(len(report["different"]), 1)
        self.assertIn("plugin.json", report["different"][0])
        self.source(docs="another")
        report = native.drift(self.project, self.home)
        self.assertNotIn("package_difference", report)
        self.assertFalse(report["in_sync"])
        self.assertIn("package proj-a", report["different"])
