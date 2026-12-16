"""Confirmed legacy identity does not authorize restoring a manually deleted target."""
import json
import os
import shutil
from unittest import mock

from test_native_upgrade import ReleasedInstall
from test_scope_declaration import FAKE_TOKEN, MCP, SKILL, core, declare, make_project, mcp_server, write_json
from test_sync_preview_parity import snapshot
import agent_pack_native_package as native


class Reinstall(ReleasedInstall):
    def verify(self, *flags):
        self.old_call(*flags)
        self.checked(*flags, "--verify-legacy")
        self.assertEqual(self.state()["project_id"], core.project_id(self.project))
        self.assertIn(MCP, self.state()["unverified_mcps"])
        self.assertIn(SKILL, self.state()["unverified_skills"])

    def deny(self, *flags, command="sync", lang="en"):
        before = snapshot(self.root)
        rc, _, out = self.cli(*flags, "--apply", command=command, lang=lang)
        self.assertEqual(rc, 2, out)
        self.assertEqual(snapshot(self.root), before)
        self.assertNotIn(FAKE_TOKEN, out)
        return out

    def reinstall(self, permission, name, action, *flags):
        other = "--replace-skills" if permission == "--replace-mcp" else "--replace-mcp"
        self.assertIn(permission, self.deny(*flags))
        self.assertIn("重装", self.deny(*flags, other, lang="zh"))
        before = snapshot(self.root)
        rc, plan, out = self.cli(*flags, permission, lang="en")
        self.assertEqual(rc, 0, out)
        self.assertEqual(snapshot(self.root), before)
        self.assertNotIn("conflicts", plan)
        self.assertIn("No digest", out)
        self.assertEqual([i["action"] for i in plan["operations"] if i.get("reinstall")], [action])
        self.assertEqual([(i["name"], i["reason"]) for i in plan["pending"]], [(name, "missing")])
        grant, = plan["management"]
        self.assertEqual(grant["name"], name)
        self.assertTrue(grant["reinstall"] and grant["future_update"] and grant["future_retirement"])
        self.deny(*flags, "--expect-plan", plan["plan_digest"])
        for bad in ("", "0" * 64):
            self.assertIn("--expect-plan", self.deny(*flags, permission, "--expect-plan", bad))
        # Deliberately omit the digest. Permission alone suffices only for a genuine absence.
        rc, result, out = self.cli(*flags, permission, "--apply", command="reconcile", lang="zh")
        self.assertEqual(rc, 0, out)
        self.assertTrue(result["applied"])
        self.assertNotIn("conflicts", result)
        self.assertEqual(result["management"], plan["management"])
        self.assertFalse(result.get("pending"))

    def test_mcp_user_local_and_file_reinstalls_then_update_and_retire(self):
        for store in ("user", "local", "file"):
            with self.subTest(store=store):
                base = self.root / store
                self.project = make_project(base / "proj-a", "proj-a")
                self.home = base / "home"
                self.home.mkdir()
                flags = ["--project-store", "file" if store == "file" else "local"]
                if store != "user":
                    declare(self.project, mcp_scope={MCP: "project"})
                else:
                    # 6.17 could keep an identical personal entry and still list it in the receipt.
                    servers = json.loads((self.project / ".agents/mcp.json").read_bytes())["mcpServers"]
                    write_json(self.home / ".claude.json", {"mcpServers": servers})
                self.verify(*flags)
                path = self.project / ".mcp.json" if store == "file" else self.home / ".claude.json"

                def section(data):
                    return data["projects"][str(self.project)] if store == "local" else data

                data = json.loads(path.read_bytes())
                servers = section(data)["mcpServers"]
                del servers[MCP]
                servers["personal"] = {"command": "keep"}
                data.setdefault("projects", {})[str(self.root / "other")] = {"mcpServers": {MCP: {"command": "other"}}}
                write_json(path, data)
                path.chmod(0o640)
                place = "user" if store == "user" else "project:" + store
                self.assertEqual(self.state()["unverified_mcps"][MCP], place)
                self.reinstall("--replace-mcp", MCP, "add-mcp" if store == "user" else "add-project-mcp", *flags)
                key = f"mcp:{place}:{MCP}"
                self.assertIn(key, self.state()["installation"])
                self.assertNotIn(MCP, self.state().get("unverified_mcps", {}))
                self.assertIn(SKILL, self.state()["unverified_skills"])
                self.assertEqual(section(json.loads(path.read_bytes()))["mcpServers"][MCP]["command"], "python3")
                source = self.project / ".agents/mcp.json"
                write_json(source, {"mcpServers": {MCP: {"type": "stdio", "command": "updated"}}})
                self.assertEqual(self.cli(*flags, "--apply")[0], 0)
                self.assertEqual(section(json.loads(path.read_bytes()))["mcpServers"][MCP]["command"], "updated")
                write_json(source, {"mcpServers": {}})
                self.assertEqual(self.cli(*flags, "--apply")[0], 0)
                self.assertEqual(json.loads(path.read_bytes()), data)
                self.assertEqual(path.stat().st_mode & 0o777, 0o640)
                self.assertNotIn(key, self.state()["installation"])

    def test_skill_user_link_project_link_and_copy_then_update_and_retire(self):
        for mode in ("user", "link", "copy"):
            with self.subTest(mode=mode):
                base = self.root / ("Dropbox" if mode == "copy" else mode)
                self.project = make_project(base / "proj-a", "proj-a")
                self.home = base / "home"
                self.home.mkdir()
                if mode != "user":
                    declare(self.project, skill_scope={SKILL: "project"})
                self.verify()
                target = (self.home if mode == "user" else self.project) / ".claude/skills" / SKILL
                if mode == "copy":
                    shutil.rmtree(target)
                else:
                    target.unlink()
                action = "link-skill" if mode == "user" else mode + "-project-skill"
                self.reinstall("--replace-skills", SKILL, action)
                key = ("user:" if mode == "user" else "project:") + SKILL
                self.assertIn(key, self.state()["installation"])
                self.assertNotIn(SKILL, self.state().get("unverified_skills", {}))
                self.assertIn(MCP, self.state()["unverified_mcps"])
                source = self.project / ".agents/skills" / SKILL / "SKILL.md"
                source.write_text(source.read_text() + "changed")
                self.assertEqual(self.cli("--apply")[0], 0)
                self.assertEqual((target / "SKILL.md").read_bytes(), source.read_bytes())
                self.assertEqual(target.is_symlink(), mode != "copy")
                shutil.rmtree(source.parent)
                self.assertEqual(self.cli("--apply")[0], 0)
                self.assertFalse(os.path.lexists(target))
                self.assertNotIn(key, self.state()["installation"])

    def remove_user_targets(self):
        self.verify()
        path = self.home / ".claude.json"
        data = self.user_config()
        del data["mcpServers"][MCP]
        write_json(path, data)
        link = self.home / ".claude/skills" / SKILL
        link.unlink()
        return path, link

    def test_reappearing_entry_blocks_the_entire_reinstall_in_both_tools(self):
        path, link = self.remove_user_targets()
        args = dict(project=str(self.project), client="claude", home=str(self.home), replace=True)
        for tool in ("agent_pack_sync", "agent_pack_reconcile"):
            write_json(path, {"mcpServers": {}})
            before = snapshot(self.root)
            old = mcp_server._call(tool, args)
            self.assertEqual(snapshot(self.root), before)
            self.assertNotIn("conflicts", old)
            self.assertEqual(sum(bool(op.get("reinstall")) for op in old["operations"]), 2)
            write_json(path, {"mcpServers": {MCP: {"command": "manual", "env": {"API_KEY": FAKE_TOKEN}}}})
            before = snapshot(self.root)
            for extra in ({}, {"expectPlan": old["plan_digest"]}):
                with self.assertRaisesRegex(core.AgentPackError, "expectPlan"):
                    mcp_server._call(tool, dict(args, apply=True, **extra))
                self.assertEqual(snapshot(self.root), before)
            self.assertFalse(os.path.lexists(link))
        fresh = self.review_replacement("--replace")
        rc, result, out = self.cli("--replace", "--expect-plan", fresh, "--apply")
        self.assertEqual(rc, 0, out)
        self.assertEqual(result["conflicts"], {"mcp": 1})
        self.assertEqual([g["name"] for g in result["management"] if g.get("reinstall")], [SKILL])
        self.assertNotIn(FAKE_TOKEN, out)
        self.assertEqual(self.user_config()["mcpServers"][MCP]["env"]["API_KEY"], FAKE_TOKEN)
        self.assertTrue(link.is_symlink())

    def test_null_server_or_dangling_skill_is_still_present(self):
        path, link = self.remove_user_targets()
        rc, old, out = self.cli("--replace")
        self.assertEqual(rc, 0, out)
        write_json(path, {"mcpServers": {MCP: None}})
        self.refuse_unconfirmed("--replace")
        self.deny("--replace", "--expect-plan", old["plan_digest"])
        write_json(path, {"mcpServers": {}})
        link.symlink_to(self.root / "absent")
        self.refuse_unconfirmed("--replace")
        self.deny("--replace", "--expect-plan", old["plan_digest"])
        self.assertEqual(os.readlink(link), str(self.root / "absent"))

    def test_deletion_is_not_retirement_and_tools_restore_only_the_authorized_type(self):
        path, link = self.remove_user_targets()
        source = self.project / ".agents/mcp.json"
        declaration = source.read_bytes()
        write_json(source, {"mcpServers": {}})
        self.assertEqual(self.cli("--only", "mcp", "--apply")[0], 0)
        self.assertIn(MCP, self.state()["unverified_mcps"])
        source.write_bytes(declaration)
        args = dict(project=str(self.project), home=str(self.home), client="claude", apply=True)
        before = snapshot(self.root)
        with self.assertRaisesRegex(core.AgentPackError, "replaceSkills"):
            mcp_server._call("agent_pack_sync", dict(args, replaceMcp=True))
        self.assertEqual(snapshot(self.root), before)
        result = mcp_server._call("agent_pack_sync", dict(args, only=["mcp"], replaceMcp=True))
        self.assertTrue(result["applied"])
        self.assertIn(MCP, self.user_config()["mcpServers"])
        self.assertFalse(os.path.lexists(link))
        self.assertIn(SKILL, self.state()["unverified_skills"])
        config = path.read_bytes()
        result = mcp_server._call("agent_pack_reconcile", dict(args, only=["skills"], replaceSkills=True))
        self.assertTrue(result["applied"])
        self.assertTrue(link.is_symlink())
        self.assertEqual(config, path.read_bytes())

    def test_missing_and_conflicting_servers_in_one_store(self):
        self.verify()
        source = self.project / ".agents/mcp.json"
        data = json.loads(source.read_bytes())
        data["mcpServers"]["other"] = {"command": "new", "type": "stdio"}
        write_json(source, data)
        write_json(self.home / ".claude.json", {"mcpServers": {"other": {"command": "manual"}}})
        digest = self.review_replacement("--replace-mcp")
        rc, result, out = self.cli("--replace-mcp", "--apply", "--expect-plan", digest)
        self.assertEqual(rc, 0, out)
        self.assertEqual(result["conflicts"], {"mcp": 1})
        self.assertEqual({row["name"]: row.get("reinstall", False) for row in result["management"]},
                         {MCP: True, "other": False})
        self.assertEqual({k: v["command"] for k, v in self.user_config()["mcpServers"].items()},
                         {MCP: "python3", "other": "new"})

    def test_unknown_or_aliased_config_cannot_authorize_creation(self):
        path, _ = self.remove_user_targets()
        for content in ("{", " ", '{"mcpServers":null}'):
            path.write_text(content)
            self.deny("--replace")
        write_json(path, {"mcpServers": {}})
        os.link(path, self.root / "other-config")
        self.deny("--replace")
        path.unlink()
        path.symlink_to(self.root / "absent")
        self.deny("--replace")

    def test_zero_byte_project_config_is_empty_but_does_not_grant_reinstall_permission(self):
        declare(self.project, mcp_scope={MCP: "project"})
        self.verify("--project-store", "file")
        path = self.project / ".mcp.json"
        path.write_bytes(b"")  # #134 treats a zero-byte client configuration as an empty object.
        self.reinstall("--replace-mcp", MCP, "add-project-mcp", "--project-store", "file")
        self.assertEqual(json.loads(path.read_bytes())["mcpServers"][MCP]["command"], "python3")

    def test_unreadable_project_store_remains_pending(self):
        declare(self.project, mcp_scope={MCP: "project"})
        self.verify()
        flags = ["--scope", "project", "--only", "mcp", "--replace-mcp"]
        path = self.home / ".claude.json"
        data = self.user_config()
        section = data["projects"][str(self.project)]
        section["mcpServers"][MCP] = None
        write_json(path, data)
        self.refuse_unconfirmed(*flags)
        for invalid in ({"projects": None}, {"projects": {str(self.project): {"mcpServers": None}}}):
            write_json(path, invalid)
            self.assertIn("无法识别", self.deny("--replace-mcp", lang="zh"))
            before = snapshot(self.root)
            rc, result, out = self.cli(*flags, "--apply")
            self.assertEqual(rc, 0, out)
            self.assertFalse(result["applied"])
            self.assertEqual(result["pending"][0]["reason"], "unreadable")
            self.assertEqual(snapshot(self.root), before)

    def test_project_file_alias_or_failed_read_cannot_be_treated_as_missing(self):
        declare(self.project, mcp_scope={MCP: "project"})
        self.verify("--project-store", "file")
        flags = ["--scope", "project", "--only", "mcp", "--project-store", "file", "--replace-mcp"]
        path = self.project / ".mcp.json"
        write_json(path, {"mcpServers": {MCP: None}})
        self.refuse_unconfirmed(*flags)
        write_json(path, {"mcpServers": {}})
        other = self.root / "other-config"
        os.link(path, other)
        before = snapshot(self.root)
        rc, result, out = self.cli(*flags, "--apply")
        self.assertEqual(rc, 0, out)
        self.assertFalse(result["applied"])
        self.assertEqual(result["pending"][0]["reason"], "unreadable")
        self.assertEqual(snapshot(self.root), before)
        path.unlink()
        capture = native.guard.capture

        def deny_read(target, *args, **kwargs):
            if target == path:
                raise PermissionError
            return capture(target, *args, **kwargs)

        before = snapshot(self.root)
        with mock.patch.object(native.guard, "capture", side_effect=deny_read):
            result = native.sync_project(self.project, home=self.home, scope="project", project_store="file",
                                         only=["mcp"], replace_mcp=True, apply=True)
        self.assertFalse(result["applied"])
        self.assertEqual(result["pending"][0]["reason"], "unreadable")
        self.assertEqual(snapshot(self.root), before)

    def test_new_targets_after_planning_block_before_transaction(self):
        path, link = self.remove_user_targets()
        plan = native.plan_project
        for target in (path, link):
            external = {}

            def race(*args, **kwargs):
                result = plan(*args, **kwargs)
                if target == path:
                    write_json(path, {"mcpServers": {MCP: {"command": "manual"}}})
                else:
                    link.symlink_to(self.root / "manual")
                external.update(snapshot(self.root))
                return result

            with mock.patch.object(native, "plan_project", side_effect=race):
                with self.assertRaisesRegex(core.AgentPackError, "changed after planning"):
                    native.sync_project(self.project, home=self.home, replace=True, apply=True,
                                        recovery_root=self.root / "new-recovery")
            self.assertEqual(snapshot(self.root), external)
            write_json(path, {"mcpServers": {}})

    def test_reinstall_readback_failure_restores_absences_and_pending_receipt(self):
        path, link = self.remove_user_targets()
        path.chmod(0o640)
        state = native.state_path(self.home, "proj-a")
        initial = state.read_bytes()
        before = snapshot(self.home), snapshot(self.project)
        validate = native.evidence.validate_receipt
        written = []

        def fail(receipt, root):
            if state.read_bytes() != initial:
                written.append((link.is_symlink(), MCP in self.user_config()["mcpServers"]))
                raise native.guard.Changed("synthetic")
            return validate(receipt, root)

        with mock.patch.object(native.evidence, "validate_receipt", side_effect=fail):
            with self.assertRaisesRegex(core.AgentPackError, "rolled back: Changed"):
                native.sync_project(self.project, home=self.home, replace=True, apply=True, recovery_root=self.recovery)
        self.assertEqual(written, [(True, True)])
        self.assertEqual((snapshot(self.home), snapshot(self.project)), before)
        self.assertEqual(path.stat().st_mode & 0o777, 0o640)

    def nested_pair(self, store="file", *, bind=True):
        """B keeps one legacy entry while replacing another before A binds the top-level receipt."""
        a = self.project
        b = self.root / "other/proj-a"
        flags = ["--scope", "project", "--only", "mcp", "--project-store", store]
        declare(a, mcp_scope={"first": "project", "second": "project"})
        entries = {"first": {"type": "stdio", "command": "old"}, "second": {"type": "stdio", "command": "same"}}
        write_json(a / ".agents/mcp.json", {"mcpServers": entries})
        self.old_call(*flags)
        shutil.copytree(a, b)
        config = self.home / ".claude.json"
        if store == "local":
            # A simultaneous local twin is ambiguous. Only B's section is present during its first update.
            data = self.user_config()
            data["projects"][str(b)] = data["projects"].pop(str(a))
            write_json(config, data)
        write_json(b / ".agents/mcp.json", {"mcpServers": entries | {"first": {"type": "stdio", "command": "B"}}})
        self.checked(*flags, "--replace-mcp", project=b)
        if store == "local":
            data = self.user_config()
            data["projects"][str(a)] = {"mcpServers": entries}
            write_json(config, data)
        if bind:
            self.checked(*flags, "--verify-legacy")
            self.assertEqual(self.state()["project_id"], core.project_id(a))
        self.project = b
        receipt = native.evidence.validate_receipt(self.state(), b)
        self.assertEqual(receipt["unverified_mcps"], {"second": "project:" + store})
        self.assertEqual(set(native.evidence.project_entries(receipt)), {("project:" + store, "first")})
        target = b / ".mcp.json" if store == "file" else config
        data = json.loads(target.read_bytes())
        section = data if store == "file" else data["projects"][str(b)]
        del section["mcpServers"]["second"]
        section["mcpServers"]["personal"] = {"command": "keep"}
        write_json(target, data)
        self.recovery = self.root / "reinstall-recovery"
        return a, target, flags

    def check_nested_reinstall(self, store):
        a, target, flags = self.nested_pair(store)
        top = self.state()
        before = snapshot(a)
        pid = core.project_id(self.project)
        original = top["project_receipts"][pid]
        data = json.loads(target.read_bytes())
        section = data if store == "file" else data["projects"][str(self.project)]
        self.reinstall("--replace-mcp", "second", "add-project-mcp", *flags)
        for command in ("same", "updated", None):
            if command != "same":
                source = self.project / ".agents/mcp.json"
                desired = json.loads(source.read_bytes())
                if command:
                    desired["mcpServers"]["second"]["command"] = command
                else:
                    del desired["mcpServers"]["second"]
                write_json(source, desired)
                rc, result, out = self.cli(*flags, "--apply")
                self.assertEqual(rc, 0, out)
                self.assertTrue(result["applied"])
                self.assertNotIn("conflicts", result)
            current = self.state()
            nested = native.evidence.validate_receipt(current, self.project)
            self.assertEqual(current, top | {"project_receipts": {pid: nested}})
            self.assertEqual(snapshot(a), before)
            self.assertNotIn("second", nested.get("unverified_mcps", {}))
            self.assertNotIn("mcp:second", nested.get("observations", {}))
            key = f"mcp:project:{store}:"
            self.assertEqual(original["installation"][key + "first"], nested["installation"][key + "first"])
            self.assertEqual(key + "second" in nested["installation"], bool(command))
            self.assertFalse(nested["mcps"])
            if command:
                section["mcpServers"]["second"] = {"type": "stdio", "command": command}
            else:
                del section["mcpServers"]["second"]
            self.assertEqual(json.loads(target.read_bytes()), data)
        self.assertFalse(native.package_root(self.home, "proj-a").exists())

    def test_nested_project_file_reinstall_update_and_retirement(self):
        self.check_nested_reinstall("file")

    def test_nested_local_reinstall_update_and_retirement(self):
        self.check_nested_reinstall("local")

    def test_nested_reinstall_cannot_admit_other_creations_or_use_another_store(self):
        _, target, flags = self.nested_pair()
        permission = [*flags, "--replace-mcp"]
        before = snapshot(self.root)
        rc, plan, out = self.cli(*flags[:-1], "local", "--replace-mcp", "--apply")
        self.assertEqual(rc, 0, out)
        self.assertFalse(plan["operations"])
        self.assertEqual(snapshot(self.root), before)
        self.deny("--replace-mcp", "--project-store", "file")
        source = self.project / ".agents/mcp.json"
        declare(self.project, mcp_scope={"first": "project", "second": "project", "new": "project"})
        data = json.loads(source.read_bytes())
        data["mcpServers"]["new"] = {"type": "stdio", "command": "new"}
        write_json(source, data)
        self.assertIn("legacy-selection", self.deny(*permission))
        del data["mcpServers"]["new"]
        write_json(source, data)
        # Deleting a managed entry cannot turn it into the adjacent unresolved reinstall.
        data = json.loads(target.read_bytes())
        del data["mcpServers"]["first"]
        write_json(target, data)
        self.assertIn("legacy-selection", self.deny(*permission))
        self.assertFalse(self.recovery.exists())

    def test_nested_reinstall_checks_location_history_and_physical_file(self):
        _, target, flags = self.nested_pair()
        permission = [*flags, "--replace-mcp"]
        state = native.state_path(self.home, "proj-a")
        original = state.read_bytes()
        pid = core.project_id(self.project)
        write_json(state, self.state() | {"project_id": "invalid"})
        self.deny(*permission)
        for change in ({"unverified_mcps": {"second": "unknown"}}, {"observations": {}}, {"project_id": "invalid"}):
            data = json.loads(original)
            data["project_receipts"][pid].update(change)
            write_json(state, data)
            self.deny(*permission)
        state.write_bytes(original)
        alias = self.root / "alias"
        os.link(target, alias)
        self.deny(*permission)
        target.unlink()
        target.symlink_to(alias)
        self.deny(*permission)
        self.assertFalse(self.recovery.exists())

    def test_nested_missing_entry_cannot_bypass_legacy_review(self):
        a, _, flags = self.nested_pair(bind=False)
        self.assertNotIn("project_id", self.state())
        self.deny(*flags, "--replace-mcp")
        self.deny(*flags, "--verify-legacy")
        self.assertFalse(self.recovery.exists())
        self.checked(*flags, "--verify-legacy", project=a)
        self.assertEqual(self.state()["project_id"], core.project_id(a))
        self.assertEqual(self.cli(*flags, "--replace-mcp", "--apply")[0], 0)

    def test_nested_reappearance_and_mixed_replacement_require_fresh_confirmation(self):
        a, target, flags = self.nested_pair()
        permission = [*flags, "--replace-mcp"]
        original = snapshot(a), self.state()
        rc, plan, out = self.cli(*permission)
        self.assertEqual(rc, 0, out)
        data = json.loads(target.read_bytes())
        for name in ("second", "first"):
            write_json(target, {"mcpServers": data["mcpServers"] | {name: None}})
            self.refuse_unconfirmed(*permission)
            self.deny(*permission, "--expect-plan", plan["plan_digest"])
        digest = self.review_replacement(*permission)
        self.assertFalse(self.recovery.exists())
        rc, result, out = self.cli(*permission, "--apply", "--expect-plan", digest)
        self.assertEqual(rc, 0, out)
        self.assertEqual(result["conflicts"], {"project_mcp": 1})
        self.assertEqual([g["name"] for g in result["management"] if g.get("reinstall")], ["second"])
        self.assertEqual(snapshot(a), original[0])
        self.assertEqual(self.state() | {"project_receipts": {}}, original[1] | {"project_receipts": {}})

    def test_nested_reappearance_after_planning_aborts_before_recovery(self):
        _, target, _ = self.nested_pair()
        original = native.plan_project
        external = {}

        def race(*args, **kwargs):
            plan = original(*args, **kwargs)
            data = json.loads(target.read_bytes())
            data["mcpServers"]["second"] = {"command": "manual"}
            write_json(target, data)
            external.update(snapshot(self.root))
            return plan

        with mock.patch.object(native, "plan_project", side_effect=race):
            with self.assertRaisesRegex(core.AgentPackError, "changed after planning"):
                native.sync_project(self.project, home=self.home, scope="project", project_store="file", only=["mcp"],
                                    apply=True, replace_mcp=True, recovery_root=self.recovery)
        self.assertEqual(snapshot(self.root), external)
        self.assertFalse(self.recovery.exists())
