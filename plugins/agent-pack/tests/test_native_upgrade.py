"""Exercise released native installs in isolated homes across processes."""
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

from test_scope_declaration import ScopeBase, SKILL, MCP, RUNTIME, core, declare, make_project, write_json
from test_sync_preview_parity import snapshot
import agent_pack_native_package as native


class ReleasedInstall(ScopeBase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        archive = subprocess.check_output(["git", "archive", "v6.17.0", "plugins/agent-pack/runtime"],
                                          cwd=RUNTIME.parents[2])
        subprocess.run(["tar", "-x", "-C", tmp.name], input=archive, check=True)
        cls.old = Path(tmp.name) / "plugins/agent-pack/runtime/agent_pack_config.py"

    def old_call(self, *args, project=None, client="claude", bootstrap=None, apply=True):
        action = ["bootstrap", "--plugin", bootstrap] if bootstrap else ["sync", "--project", project or self.project]
        cmd = [sys.executable, self.old, "--output", "json", *action, "--home", self.home, "--client", client, *args]
        proc = subprocess.run(cmd + (["--apply"] if apply else []), env=dict(os.environ, HOME=str(self.home)),
                              capture_output=True, text=True, check=True)
        return json.loads(proc.stdout)

    def checked(self, *flags, project=None):
        before = snapshot(self.root)
        rc, preview, out = self.cli(*flags, project=project)
        self.assertEqual(rc, 0, out)
        self.assertEqual(snapshot(self.root), before)
        rc, result, out = self.cli(*flags, "--apply", "--expect-plan", preview["plan_digest"], project=project)
        self.assertEqual(rc, 0, out)
        return result


class Upgrade(ReleasedInstall):
    def anchored(self):
        env = self.project / ".env.local"
        env.write_text("SEARCH_API_KEY=placeholder\n")
        env.chmod(0o600)
        declare(self.project, credential_env_file=".env.local")
        write_json(self.project / ".agents/mcp.json", {"mcpServers": {
            "search": {"type": "stdio", "command": "search", "env": {"API_KEY": "${SEARCH_API_KEY}"}},
            "docs": {"type": "stdio", "command": "docs"}}})

    def test_anchored_install_and_identical_personal_server(self):
        self.anchored()
        personal = {"type": "stdio", "command": "docs"}
        write_json(self.home / ".claude.json", {"mcpServers": {"docs": personal}})
        self.old_call()
        self.assertIn("docs", self.state()["mcps"])  # Historical keep recorded an identical personal entry.
        before = snapshot(self.root)
        rc, plan, out = self.cli()
        self.assertEqual(rc, 0, out)
        self.assertEqual(snapshot(self.root), before)
        rc, _, out = self.cli("--apply", "--expect-plan", plan["plan_digest"])
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.state()["project_id"], core.project_id(self.project))
        self.assertNotIn("search", self.state()["mcps"])
        self.assertEqual(self.state()["unverified_mcps"]["search"], "user")
        self.assertNotIn("docs", self.state()["mcps"])
        self.assertTrue(native.drift(self.project, self.home)["in_sync"])
        write_json(self.project / ".agents/mcp.json", {"mcpServers": {}})
        self.assertEqual(self.cli("--apply")[0], 0)
        self.assertEqual(self.user_config()["mcpServers"]["docs"], personal)
        self.assertEqual(set(self.user_config()["mcpServers"]), {"search", "docs"})

    def test_released_external_bootstrap_migrates_without_editing_its_source(self):
        self.anchored()
        self.old_call(client="codex")
        external = self.home / ".agents/plugins/plugins/proj-a"
        self.old_call(bootstrap=external)
        before = snapshot(external)
        rc, result, out = self.cli("--apply")
        self.assertEqual(rc, 0, out)
        self.assertEqual(result["migrated_from"], str(external))
        self.assertEqual(before, snapshot(external))
        self.assertTrue(native.drift(self.project, self.home)["in_sync"])
        self.assertNotIn("docs", self.state()["mcps"])

    def test_twin_and_modified_external_link_cannot_migrate(self):
        self.anchored()
        self.old_call(client="codex")
        external = self.home / ".agents/plugins/plugins/proj-a"
        self.old_call(bootstrap=external)
        import shutil
        other = self.root / "other/proj-a"
        shutil.copytree(self.project, other)
        before = snapshot(self.root)
        self.assertEqual(self.cli("--replace", "--apply", project=other)[0], 2)
        self.assertEqual(snapshot(self.root), before)
        link = self.home / ".claude/skills" / SKILL
        link.unlink()
        link.symlink_to(self.project)
        before = snapshot(self.root)
        self.assertEqual(self.cli("--replace", "--apply")[0], 2)
        self.assertEqual(snapshot(self.root), before)

    def test_partial_sync_and_intermediate_project_id(self):
        self.old_call("--only", "skills")
        before = snapshot(self.root)
        rc, result, out = self.cli("--only", "skills")
        self.assertEqual(rc, 0, out)
        self.assertTrue(result["content_matches"])
        self.assertEqual(self.cli("--only", "skills", "--apply")[0], 0)
        self.assertEqual(snapshot(self.root), before)
        state = native.state_path(self.home, "proj-a")
        write_json(state, self.state() | {"project_id": core.project_id(self.project)})
        rc, _, out = self.cli("--only", "skills", "--apply")
        self.assertEqual(rc, 0, out)
        self.assertIn("package", self.state()["installation"])
        self.assertFalse((self.home / ".claude.json").exists())
        source = self.project / ".agents/skills" / SKILL / "SKILL.md"
        source.write_text(source.read_text() + "evolved")
        self.assertEqual(self.cli("--only", "skills", "--apply")[0], 0)
        self.assertEqual(source.read_bytes(), (self.home / ".claude/skills" / SKILL / "SKILL.md").read_bytes())

    def test_mixed_stores_keep_original_selections_permissions_and_credentials(self):
        # A second real 6.17 install shares the client config. No real client is run.
        other = make_project(self.root / "other", "other")
        declare(other, mcp_scope={MCP: "project"})
        self.old_call("--scope", "project", "--only", "mcp", project=other)
        declare(self.project, mcp_scope={"local": "project", "file": "project"})
        for name, store in (("local", "local"), ("file", "file")):
            write_json(self.project / ".agents/mcp.json", {"mcpServers": {
                name: {"type": "stdio", "command": "docs"}}})
            self.old_call("--scope", "project", "--only", "mcp", "--project-store", store)
        # Restore the matching source revision for each stored declaration.
        write_json(self.project / ".agents/mcp.json", {"mcpServers": {
            key: {"type": "stdio", "command": "docs"} for key in ("local", "file")}})
        config, shared = self.home / ".claude.json", self.project / ".mcp.json"
        data = self.user_config()
        marker = "fixture-" + "sentinel"
        data["mcpServers"] = {"mine": {"command": "personal", "env": {"API_KEY": marker}}}
        data["projects"][str(self.project)]["mcpServers"]["local"].update(
            env={"API_KEY": marker}, headers={"Authorization": marker})
        write_json(config, data)
        config.chmod(0o640)
        shared.chmod(0o644)
        initial = [(p.read_bytes(), p.stat().st_mode) for p in (config, shared, native.state_path(self.home, "other"))]
        flags = ["--scope", "project", "--only", "mcp", "--project-store", "file", "--verify-legacy"]
        before = snapshot(self.root)
        for lang in ("zh", "en"):
            rc, review, out = self.cli(*flags, lang=lang)
            self.assertNotIn(marker, out)
            self.assertEqual(rc, 0, out)
            self.assertEqual(before, snapshot(self.root))
            self.assertEqual(self.cli(*flags, "--apply", lang=lang)[0], 2)
        rc, _, out = self.cli(*flags, "--apply", "--expect-plan", review["plan_digest"])
        self.assertNotIn(marker, out)
        self.assertEqual(rc, 0, out)
        self.assertEqual(initial, [(p.read_bytes(), p.stat().st_mode)
                                   for p in (config, shared, native.state_path(self.home, "other"))])
        self.assertNotIn(marker, json.dumps(self.state()))
        self.assertFalse(native.package_root(self.home, "proj-a").exists())
        self.assertEqual(self.state()["mcps"], {})

    def test_no_anchor_no_silent_binding_or_widening(self):
        declare(self.project, mcp_scope={MCP: "project"})
        self.old_call("--project-store", "file")
        before = snapshot(self.root)
        self.assertEqual(self.cli("--apply")[0], 2)
        flags = ["--project-store", "file", "--verify-legacy"]
        rc, result, out = self.cli(*flags)
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.cli("--apply", "--project-store", "file")[0], 0)
        self.assertEqual(snapshot(self.root), before)
        self.assertEqual(self.cli(*flags, "--apply", "--expect-plan", result["plan_digest"])[0], 0)
        self.assertNotIn(MCP, self.user_config().get("projects", {}).get(str(self.project), {}).get("mcpServers", {}))
        self.assertEqual(self.state()["project_id"], core.project_id(self.project))

    def test_617_unbound_apply_replaces_the_new_conflict_but_current_requires_review(self):
        path = self.home / ".claude.json"
        for client in (self.old_call, None):
            write_json(path, {"mcpServers": {MCP: {"command": "old"}}})
            if client:
                self.old_call("--replace-mcp", apply=False)
            else:
                rc, initial, out = self.cli("--replace-mcp")
                self.assertEqual(rc, 0, out)
            write_json(path, {"mcpServers": {MCP: {"command": "later"}}})
            if client:
                result = self.old_call("--replace-mcp")
            else:
                before = snapshot(self.root)
                self.assertEqual(self.cli("--apply", "--replace-mcp", "--expect-plan", initial["plan_digest"])[0], 2)
                self.assertEqual(snapshot(self.root), before)
                digest = self.review_replacement("--replace-mcp")
                rc, result, out = self.cli("--apply", "--replace-mcp", "--expect-plan", digest)
                self.assertEqual(rc, 0, out)
            saved = Path(result["recovery"]) / "replaced-mcp.json"
            self.assertEqual(json.loads(saved.read_bytes())["mcpServers"][MCP]["command"], "later")
            if client:
                self.home = self.root / "clean-home"
                self.home.mkdir()
                path = self.home / ".claude.json"

    def test_expanded_project_path_requires_review_and_does_not_claim_a_personal_entry(self):
        write_json(self.project / ".agents/mcp.json", {"mcpServers": {
            "docs": {"type": "stdio", "command": "run", "args": ["__REPO_ROOT__/tool"]}}})
        self.old_call()
        rc, result, out = self.cli("--apply")
        self.assertEqual(rc, 0, out)
        self.assertEqual(result["upgrade"], "review")
        self.assertNotIn("project_id", self.state())
        self.checked("--verify-legacy")
        self.assertNotIn("docs", self.state()["mcps"])
        self.assertEqual(self.state()["project_id"], core.project_id(self.project))

    def test_old_entry_cannot_be_silently_reassigned_by_a_twin_or_by_credentials(self):
        self.anchored()
        self.old_call()
        import shutil
        other = self.root / "other/proj-a"
        shutil.copytree(self.project, other)
        before = snapshot(self.root)
        for flags in ([], ["--verify-legacy"], ["--replace"]):
            self.assertEqual(self.cli("--apply", *flags, project=other)[0], 2)
        self.assertEqual(snapshot(self.root), before)
        data = self.user_config()
        data["mcpServers"]["search"]["command"] = "manual"
        write_json(self.home / ".claude.json", data)
        before = snapshot(self.root)
        self.assertEqual(self.cli("--apply", "--replace")[0], 2)
        self.assertEqual(snapshot(self.root), before)

    def test_user_credentials_and_unrelated_entries_survive_review_and_targeted_replacement(self):
        self.old_call()
        config = self.home / ".claude.json"
        data = self.user_config()
        marker = "private-" + "sentinel"
        data["mcpServers"][MCP].update(headers={"Authorization": marker}, env={"API_KEY": marker})
        data["mcpServers"]["manual"] = {"command": "other"}
        data["projects"] = {str(self.root / "other"): {"mcpServers": {"mine": {"command": "mine"}}}}
        write_json(config, data)
        config.chmod(0o640)
        old_bytes = config.read_bytes()
        original = native.state_path(self.home, "proj-a").read_bytes()
        rc, preview, out = self.cli("--verify-legacy", lang="zh")
        self.assertEqual(rc, 0, out)
        self.assertNotIn(marker, out)
        rc, applied, out = self.cli("--verify-legacy", "--apply", "--expect-plan", preview["plan_digest"], lang="en")
        self.assertEqual(rc, 0, out)
        self.assertNotIn(marker, out)
        self.assertEqual((Path(applied["recovery"]) / "state.json.before").read_bytes(), original)
        self.assertEqual(config.read_bytes(), old_bytes)
        self.assertNotIn(MCP, self.state()["mcps"])
        write_json(self.project / ".agents/mcp.json", {"mcpServers": {MCP: {"type": "stdio", "command": "new"}}})
        self.assertEqual(self.cli("--apply")[0], 2)
        flags = ["--only", "mcp", "--scope", "user", "--replace-mcp"]
        rc, plan, out = self.cli(*flags)
        self.assertEqual(rc, 0, out)
        self.assertNotIn(marker, out)
        self.assertNotIn(marker, self.refuse_unconfirmed(*flags))
        rc, _, out = self.cli(*flags, "--apply", "--expect-plan", plan["plan_digest"])
        self.assertEqual(rc, 0, out)
        self.assertNotIn(marker, out)
        data["mcpServers"][MCP]["command"] = "new"
        del data["mcpServers"][MCP]["args"]
        self.assertEqual(self.user_config(), data)
        self.assertEqual(config.stat().st_mode & 0o777, 0o640)

    def test_legacy_review_binds_the_exact_state_and_locations(self):
        self.old_call()
        flags = ["--verify-legacy"]
        rc, review, out = self.cli(*flags)
        self.assertEqual(rc, 0, out)
        record = native.state_path(self.home, "proj-a")
        record.write_bytes(record.read_bytes() + b" ")
        before = snapshot(self.root)
        self.assertEqual(self.cli(*flags, "--apply", "--expect-plan", review["plan_digest"])[0], 2)
        self.assertEqual(snapshot(self.root), before)
        other = make_project(self.root / "other", "other")
        write_json(native.state_path(self.home, "other"),
                   self.state() | {"package": "other", "project_id": core.project_id(other)})
        before = snapshot(self.root)
        self.assertEqual(self.cli(*flags)[0], 2)
        self.assertEqual(snapshot(self.root), before)

    def test_pending_mcp_survives_restarts_and_partial_sync(self):
        self.anchored()
        self.old_call()
        self.checked()
        config = self.home / ".claude.json"
        original = config.read_bytes()
        source = self.project / ".agents/mcp.json"
        data = json.loads(source.read_bytes())
        data["mcpServers"].pop("docs")
        write_json(source, data)
        before = snapshot(self.root)
        for _ in range(2):
            report = native.drift(self.project, self.home)
            self.assertFalse(report["in_sync"])
            self.assertEqual(report["pending"][0]["reason"], "retire")
            rc, plan, out = self.cli("--only", "skills")
            self.assertEqual(rc, 0, out)
            self.assertEqual(plan["pending"][0]["store"], "user")
            self.assertEqual(snapshot(self.root), before)
        result = self.checked("--replace-mcp")
        self.assertFalse(result["complete"])
        self.assertEqual(config.read_bytes(), original)
        self.assertIn("docs", self.state()["unverified_mcps"])
        self.assertFalse(native.drift(self.project, self.home)["in_sync"])
        self.assertFalse(self.checked()["applied"])
        data["mcpServers"]["docs"] = {"type": "stdio", "command": "modified"}
        write_json(source, data)
        self.assertEqual(native.drift(self.project, self.home)["pending"][0]["reason"], "update")
        self.assertEqual(self.cli("--apply")[0], 2)
        self.checked("--only", "mcp", "--replace-mcp")
        self.assertEqual(self.user_config()["mcpServers"]["docs"]["command"], "modified")
        self.assertNotIn("docs", self.state().get("unverified_mcps", {}))
        self.assertIn("docs", self.state()["mcps"])

    def test_pending_file_mcp_cannot_be_recreated_at_a_different_scope(self):
        declare(self.project, mcp_scope={MCP: "project"})
        self.old_call("--project-store", "file")
        self.checked("--project-store", "file", "--verify-legacy")
        file = self.project / ".mcp.json"
        original = file.read_bytes()
        source = self.project / ".agents/mcp.json"
        write_json(source, {"mcpServers": {MCP: {"type": "stdio", "command": "modified"}}})
        for scope in ("project", "user"):
            declare(self.project, mcp_scope={MCP: scope})
            result = self.checked("--only", "mcp", "--replace-mcp")
            self.assertFalse(result["complete"])
            self.assertEqual(result["pending"][0]["store"], "project:file")
            self.assertFalse(native.drift(self.project, self.home)["in_sync"])
            self.assertEqual(file.read_bytes(), original)
            self.assertNotIn(MCP, self.user_config().get("mcpServers", {}))
            self.assertNotIn("projects", self.user_config())
        declare(self.project, mcp_scope={MCP: "project"})
        self.checked("--only", "mcp", "--scope", "project", "--project-store", "file", "--replace-mcp")
        self.assertEqual(json.loads(file.read_bytes())["mcpServers"][MCP]["command"], "modified")

    def setup_copy(self, personal):
        import shutil
        self.project = make_project(self.root / "Dropbox/proj-a", "proj-a")
        self.anchored()
        declare(self.project, skill_scope={SKILL: "project"})
        source = self.project / ".agents/skills" / SKILL
        target = self.project / ".claude/skills" / SKILL
        if personal:
            shutil.copytree(source, target)
        self.old_call()
        self.assertEqual(self.state()["scopes"]["skills"][SKILL], "project:copy")
        return source, target

    def check_old_copy(self, personal, *flags):
        import shutil
        source, target = self.setup_copy(personal)
        token = native.guard.tree(target)
        self.checked(*flags)
        self.assertNotIn("project:" + SKILL, self.state()["installation"])
        self.assertNotIn(SKILL, self.state()["scopes"]["skills"])
        self.assertEqual(self.state()["unverified_skills"][SKILL], "project:copy")
        path = source / "SKILL.md"
        path.write_bytes(path.read_bytes() + b"modified")
        self.assertEqual(self.cli("--apply")[0], 2)
        self.assertEqual(native.guard.tree(target), token)
        shutil.rmtree(source)
        for options in (["--only", "mcp"], ["--replace-skills"], []):
            result = self.checked(*options)
            self.assertFalse(result["complete"])
            self.assertEqual(result["pending"][0]["reason"], "retire")
            self.assertEqual(native.guard.tree(target), token)
            self.assertFalse(native.drift(self.project, self.home)["in_sync"])

    def test_identical_personal_sync_folder_directory_is_never_claimed(self):
        self.check_old_copy(True)

    def test_verifying_the_carrier_does_not_claim_a_personal_directory(self):
        self.check_old_copy(True, "--verify-legacy")

    def test_created_copy_without_creation_evidence_has_the_same_boundary(self):
        self.check_old_copy(False)

    def test_deliberate_copy_replacement_is_backed_up_and_can_be_retired(self):
        import shutil
        source, target = self.setup_copy(True)
        self.checked()
        (source / "SKILL.md").write_bytes((source / "SKILL.md").read_bytes() + b"modified")
        old = native.guard.tree(target)
        result = self.checked("--scope", "project", "--only", "skills", "--replace-skills")
        saved = Path(result["recovery"]) / "replaced-project-skills" / SKILL
        old.check(saved, moved=True)
        self.assertIn("project:" + SKILL, self.state()["installation"])
        self.assertNotIn(SKILL, self.state().get("unverified_skills", {}))
        shutil.rmtree(source)
        self.checked()
        self.assertFalse(target.exists())

    def test_617_creation_and_keep_have_indistinguishable_receipts(self):
        import shutil
        for kind in ("skills", "mcp"):
            records = []
            for personal in (True, False):
                self.home = self.root / kind / str(personal)
                self.home.mkdir(parents=True)
                self.project = make_project(self.home.parent / str(int(personal)) / "Dropbox/proj-a", "proj-a")
                if kind == "skills":
                    declare(self.project, skill_scope={SKILL: "project"})
                    if personal:
                        shutil.copytree(self.project / ".agents/skills" / SKILL, self.project / ".claude/skills" / SKILL)
                    result = self.old_call("--only", kind)  # Install the carrier even on keep.
                else:
                    if personal:
                        data = json.loads((self.project / ".agents/mcp.json").read_bytes())
                        write_json(self.home / ".claude.json", data)
                    result = self.old_call("--only", kind)
                actions = [item["action"] for item in result["operations"]]
                if kind == "skills":
                    self.assertIn("keep-project-skill" if personal else "copy-project-skill", actions)
                else:
                    self.assertIn("keep-mcp" if personal else "add-mcp", actions)
                records.append({k: v for k, v in self.state().items() if k != "updated_at"})
            self.assertEqual(*records)

    def project_server(self, root, command):
        declare(root, mcp_scope={"docs": "project"})
        write_json(root / ".agents/mcp.json", {"mcpServers": {"docs": {"type": "stdio", "command": command}}})

    def server_at(self, root, store):
        if store == "file":
            return json.loads((root / ".mcp.json").read_bytes())["mcpServers"]["docs"]
        return self.user_config()["projects"][str(root)]["mcpServers"]["docs"]

    def check_two_old_stores(self, store):
        roots = [self.project, make_project(self.root / "other", "other")]
        flags = ["--scope", "project", "--only", "mcp", "--project-store", store]
        for root in roots:
            self.project_server(root, "original")
            self.old_call(*flags, project=root)
        for root, other in (roots, roots[::-1]):
            def untouched():
                if store == "file":
                    return (other / ".mcp.json").read_bytes()
                return self.user_config()["projects"][str(other)]

            unrelated = untouched()
            receipt = native.state_path(self.home, other.name)
            other_bytes = receipt.read_bytes()
            self.project_server(root, "new")
            before = snapshot(self.root)
            self.assertEqual(self.cli(*flags, "--apply", project=root)[0], 2)
            self.assertEqual(before, snapshot(self.root))
            self.refuse_unconfirmed(*flags, "--replace-mcp", project=root)
            result = self.checked(*flags, "--replace-mcp", project=root)
            self.assertTrue(result["applied"])
            self.assertEqual(self.server_at(root, store)["command"], "new")
            self.assertEqual(untouched(), unrelated)
            self.assertEqual(receipt.read_bytes(), other_bytes)
            self.assertFalse(native.package_root(self.home, root.name).exists())
            self.assertNotIn("project_id", self.state(root.name))
            self.project_server(root, "next")
            self.checked(*flags, project=root)
            self.assertEqual(self.server_at(root, store)["command"], "next")
            self.assertEqual(receipt.read_bytes(), other_bytes)
            write_json(root / ".agents/mcp.json", {"mcpServers": {}})
            result = self.checked(*flags, project=root)
            self.assertTrue(result["applied"])
            self.assertIn("remove-project-mcp", [op["action"] for op in result["operations"]])
            self.assertEqual(receipt.read_bytes(), other_bytes)
            self.assertEqual(untouched(), unrelated)

    def test_two_old_local_stores_allow_only_selected_replacements(self):
        self.check_two_old_stores("local")

    def test_two_old_project_files_allow_only_selected_replacements(self):
        self.check_two_old_stores("file")

    def test_partial_project_change_does_not_bind_the_old_user_package(self):
        self.project_server(self.project, "original")
        self.old_call()
        carrier = native.package_root(self.home, "proj-a")
        token = native.guard.tree(carrier)
        config = self.home / ".claude.json"
        data = self.user_config()
        marker = "temp-" + "sentinel"
        local = data["projects"][str(self.project)]["mcpServers"]["docs"]
        local.update(headers={"Authorization": marker}, env={"API_KEY": marker})
        data["mcpServers"] = {"personal": {"command": "mine"}}
        write_json(config, data)
        config.chmod(0o640)
        self.project_server(self.project, "next")
        flags = ["--only", "mcp", "--scope", "project", "--replace-mcp"]
        rc, plan, out = self.cli(*flags)
        self.assertEqual(rc, 0, out)
        self.assertNotIn(marker, out)
        result = self.checked(*flags)
        self.assertNotIn(marker, json.dumps(result))
        self.assertNotIn(marker, json.dumps(self.state()))
        local["command"] = "next"
        self.assertEqual(self.user_config(), data)
        self.assertEqual(config.stat().st_mode & 0o777, 0o640)
        self.assertEqual(native.guard.tree(carrier), token)
        self.assertNotIn("project_id", self.state())
        self.assertTrue(all(op["scope"] == "project" for op in plan["operations"]))
        self.assertEqual(self.cli(*flags)[0], 0)

    def test_selected_update_is_not_permission_to_replace_a_changed_target_or_another_store(self):
        self.project_server(self.project, "original")
        flags = ["--scope", "project", "--only", "mcp"]
        self.old_call(*flags)
        self.project_server(self.project, "next")
        before = snapshot(self.root)
        self.assertEqual(self.cli(*flags, "--project-store", "file", "--replace-mcp", "--apply")[0], 2)
        self.assertEqual(snapshot(self.root), before)
        rc, plan, out = self.cli(*flags, "--replace-mcp")
        self.assertEqual(rc, 0, out)
        config = self.home / ".claude.json"
        data = self.user_config()
        data["projects"][str(self.project)]["mcpServers"]["docs"]["command"] = "manual"
        write_json(config, data)
        before = snapshot(self.root)
        for more in ([], ["--expect-plan", plan["plan_digest"]]):
            self.assertEqual(self.cli(*flags, "--replace-mcp", "--apply", *more)[0], 2)
            self.assertEqual(snapshot(self.root), before)

    def change_skill(self):
        path = self.project / ".agents/skills" / SKILL / "SKILL.md"
        path.write_bytes(path.read_bytes() + b"new declaration")
        return path

    def test_full_receipt_can_upgrade_only_skills_after_source_changes(self):
        self.anchored()
        self.old_call()
        config = self.home / ".claude.json"
        original = config.read_bytes()
        source = self.change_skill()
        target = self.home / ".claude/skills" / SKILL / "SKILL.md"
        self.assertNotEqual(source.read_bytes(), target.read_bytes())
        result = self.checked("--only", "skills")
        self.assertTrue(result["applied"])
        self.assertEqual(source.read_bytes(), target.read_bytes())
        self.assertEqual(config.read_bytes(), original)
        self.assertNotIn("search", self.state()["mcps"])
        self.assertEqual(self.state()["unverified_mcps"]["search"], "user")
        self.assertNotIn("docs", self.state()["mcps"])

    def test_full_receipt_can_replace_only_the_changed_mcp(self):
        self.anchored()
        self.old_call()
        skills = native.package_root(self.home, "proj-a") / "skills"
        old = snapshot(skills)
        link = self.home / ".claude/skills" / SKILL
        token = native.guard.tree(link)
        self.change_skill()  # Unselected. Do not publish this change.
        source = self.project / ".agents/mcp.json"
        data = json.loads(source.read_bytes())
        data["mcpServers"]["docs"]["command"] = "new"
        write_json(source, data)
        before = snapshot(self.root)
        self.assertEqual(self.cli("--only", "mcp", "--apply")[0], 2)
        self.assertEqual(snapshot(self.root), before)
        result = self.checked("--only", "mcp", "--replace-mcp")
        self.assertTrue(result["applied"])
        self.assertEqual(snapshot(skills), old)
        self.assertEqual(native.guard.tree(link), token)
        self.assertEqual(self.user_config()["mcpServers"]["docs"]["command"], "new")
        self.assertIn("docs", self.state()["mcps"])
        self.assertNotIn("search", self.state()["mcps"])
        self.assertEqual(self.state()["unverified_mcps"]["search"], "user")
        self.checked("--only", "skills")
        self.assertNotEqual(snapshot(skills), old)

    def test_full_receipt_partial_review_keeps_unselected_types_and_requires_explicit_binding(self):
        self.old_call()
        carrier = native.package_root(self.home, "proj-a")
        installed = native.guard.tree(carrier)
        config = self.home / ".claude.json"
        original = config.read_bytes()
        self.change_skill()
        source = self.project / ".agents/mcp.json"
        write_json(source, {"mcpServers": {MCP: {"type": "stdio", "command": "next"}}})
        before = snapshot(self.root)
        for flags in (["--only", "mcp", "--replace-mcp"], ["--only", "skills", "--replace-skills"]):
            self.assertEqual(self.cli(*flags, "--apply")[0], 2)
            self.assertEqual(snapshot(self.root), before)
        result = self.checked("--only", "mcp", "--verify-legacy")
        self.assertEqual([item["action"] for item in result["operations"]], ["upgrade-state"])
        self.assertFalse(result["content_matches"])
        self.assertEqual(native.guard.tree(carrier), installed)
        self.assertEqual(config.read_bytes(), original)
        skills = snapshot(carrier / "skills")
        self.checked("--only", "mcp", "--replace-mcp")
        self.assertEqual(self.user_config()["mcpServers"][MCP]["command"], "next")
        self.assertEqual(skills, snapshot(carrier / "skills"))
        config_after = config.read_bytes()
        self.checked("--only", "skills")
        self.assertEqual(config.read_bytes(), config_after)
        self.assertNotEqual(skills, snapshot(carrier / "skills"))

    def test_modified_old_carrier_is_not_a_source_revision(self):
        self.anchored()
        self.old_call()
        self.change_skill()
        target = native.package_root(self.home, "proj-a") / "skills" / SKILL / "SKILL.md"
        target.write_bytes(target.read_bytes() + b"manual")
        before = snapshot(self.root)
        for flags in ([], ["--replace-skills"], ["--verify-legacy"]):
            self.assertEqual(self.cli("--only", "skills", *flags, "--apply")[0], 2)
            self.assertEqual(self.cli("--only", "skills", *flags)[0], 2)
            self.assertEqual(snapshot(self.root), before)

    def test_identical_private_copy_is_protected_on_the_first_source_change(self):
        source, target = self.setup_copy(True)
        old = native.guard.tree(target)
        self.change_skill()
        self.assertEqual(self.cli("--only", "skills", "--apply")[0], 2)
        self.checked("--only", "skills", "--verify-legacy")
        self.assertEqual(native.guard.tree(target), old)
        self.assertNotIn("project:" + SKILL, self.state()["installation"])
        self.assertEqual(self.cli("--only", "skills", "--apply")[0], 2)
        self.checked("--scope", "project", "--only", "skills", "--replace-skills")
        self.assertEqual(snapshot(source), snapshot(target))

    def test_original_link_remains_verifiable_on_a_first_partial_upgrade(self):
        self.anchored()
        declare(self.project, skill_scope={SKILL: "project"})
        self.old_call()
        link = self.project / ".claude/skills" / SKILL
        token = native.guard.tree(link)
        self.change_skill()
        self.checked("--only", "skills")
        self.assertEqual(native.guard.tree(link), token)
        self.assertNotIn("project:" + SKILL, self.state()["installation"])
        self.assertEqual(self.state()["unverified_skills"][SKILL], "project:link")

    def test_targeted_update_still_exposes_a_later_removal_to_doctor(self):
        flags = ["--scope", "project", "--only", "mcp", "--project-store", "file"]
        self.project_server(self.project, "first")
        self.old_call(*flags)
        self.project_server(self.project, "updated")
        self.checked(*flags, "--replace-mcp")
        write_json(self.project / ".agents/mcp.json", {"mcpServers": {}})
        before = snapshot(self.root)
        for _ in range(2):
            report = native.drift(self.project, self.home)
            self.assertFalse(report["in_sync"])
            self.assertEqual(report["pending"][0]["reason"], "retire")
            self.assertEqual(report["pending"][0]["store"], "project:file")
        self.assertEqual(before, snapshot(self.root))

    def test_manual_deletion_of_an_unverified_target_is_not_permission_to_reinstall(self):
        self.anchored()
        self.old_call()
        self.checked()
        path = self.home / ".claude.json"
        data = self.user_config()
        del data["mcpServers"]["docs"]
        write_json(path, data)
        before = snapshot(self.root)
        self.assertEqual(native.drift(self.project, self.home)["pending"][0]["reason"], "missing")
        self.assertEqual(self.cli("--apply")[0], 2)
        self.assertEqual(before, snapshot(self.root))
        # The missing entry needs permission to reinstall, but no live content is replaced.
        rc, result, out = self.cli("--replace-mcp", "--apply")
        self.assertEqual(rc, 0, out)
        self.assertNotIn("conflicts", result)
        self.assertTrue(result["management"][0]["reinstall"])
        self.assertEqual(result["management"][0]["name"], "docs")
        self.assertIn("docs", self.user_config()["mcpServers"])

    def check_legacy_twin(self, store, anchored):
        import shutil
        self.project_server(self.project, "original")
        if anchored:
            self.anchored()
        self.old_call("--project-store", store)
        other = self.root / "other/proj-a"
        shutil.copytree(self.project, other)
        if store == "local":
            data = self.user_config()
            data["projects"][str(other)] = data["projects"][str(self.project)]
            write_json(self.home / ".claude.json", data)
        source = other / ".agents/mcp.json"
        data = json.loads(source.read_bytes())
        data["mcpServers"]["docs"]["command"] = "modified"
        write_json(source, data)
        before = snapshot(self.root)
        flags = ["--project-store", store, "--scope", "project", "--only", "mcp", "--replace-mcp"]
        if store == "local":
            self.assertEqual(self.cli(*flags, "--apply", project=other)[0], 2)
            self.assertEqual(before, snapshot(self.root))
        else:
            original = snapshot(self.project)
            package = native.package_root(self.home, "proj-a")
            token = native.guard.tree(package)
            path = self.home / ".claude.json"
            config = path.read_bytes() if path.exists() else None
            self.checked(*flags, project=other)
            self.assertEqual(self.server_at(other, store)["command"], "modified")
            self.assertEqual(original, snapshot(self.project))
            self.assertEqual(token, native.guard.tree(package))
            self.assertEqual(config, path.read_bytes() if path.exists() else None)
            self.assertNotIn("project_id", self.state())
            self.assertEqual(self.cli("--replace", "--apply", project=other)[0], 2)
        self.assertEqual(self.cli("--project-store", store)[0], 0)

    def test_legacy_local_twin_with_matching_personal_section(self):
        self.check_legacy_twin("local", False)

    def test_legacy_file_twin_cannot_attach_itself_to_a_foreign_carrier(self):
        self.check_legacy_twin("file", True)

    def test_copied_file_can_be_replaced_without_attaching_a_user_package(self):
        self.check_legacy_twin("file", False)

    def test_global_unbound_file_can_be_reviewed_without_reverting_source(self):
        self.project_server(self.project, "original")
        self.old_call("--project-store", "file")
        self.project_server(self.project, "next")
        before = (self.project / ".mcp.json").read_bytes()
        result = self.checked("--only", "mcp", "--project-store", "file", "--verify-legacy")
        self.assertFalse(result["content_matches"])
        self.assertEqual((self.project / ".mcp.json").read_bytes(), before)
        self.checked("--only", "mcp", "--scope", "project", "--project-store", "file", "--replace-mcp")
        self.assertEqual(self.server_at(self.project, "file")["command"], "next")

    def test_same_slug_independent_project_files_have_separate_update_evidence(self):
        import shutil
        flags = ["--project-store", "file", "--scope", "project", "--only", "mcp"]
        self.project_server(self.project, "first")
        self.old_call(*flags)
        other = self.root / "other/proj-a"
        shutil.copytree(self.project, other)
        for target, untouched in ((other, self.project), (self.project, other)):
            before = snapshot(untouched)
            self.project_server(target, "next")
            self.checked(*flags, "--replace-mcp", project=target)
            self.assertEqual(self.server_at(target, "file")["command"], "next")
            self.assertEqual(snapshot(untouched), before)
        self.assertEqual(set(self.state()["project_receipts"]), {core.project_id(p) for p in (self.project, other)})
        self.assertNotIn("project_id", self.state())

    def test_path_proven_carrier_allows_a_targeted_project_file_update(self):
        self.project_server(self.project, "original")
        self.anchored()
        self.old_call("--project-store", "file")
        source = self.project / ".agents/mcp.json"
        data = json.loads(source.read_bytes())
        data["mcpServers"]["docs"]["command"] = "new"
        write_json(source, data)
        package = native.package_root(self.home, "proj-a")
        token = native.guard.tree(package)
        original = (self.home / ".claude.json").read_bytes()
        self.checked("--scope", "project", "--only", "mcp", "--project-store", "file", "--replace-mcp")
        self.assertEqual(self.server_at(self.project, "file")["command"], "new")
        self.assertEqual(native.guard.tree(package), token)
        self.assertEqual((self.home / ".claude.json").read_bytes(), original)

    def test_existing_replace_mcp_authority_updates_only_verified_local_targets(self):
        self.project_server(self.project, "first")
        self.old_call()
        package = native.package_root(self.home, "proj-a")
        original = native.guard.tree(package)
        link = native.guard.tree(self.home / ".claude/skills" / SKILL)
        for flags, command in (([], "second"), (["--only", "mcp"], "third")):
            self.project_server(self.project, command)
            if command == "second":  # The first targeted write replaces a legacy observation.
                self.refuse_unconfirmed(*flags, "--project-store", "local", "--replace-mcp")
            result = self.checked(*flags, "--project-store", "local", "--replace-mcp")
            self.assertTrue(result["applied"])
            self.assertFalse(result["complete"])
            unchanged = snapshot(self.root)
            again = self.checked(*flags, "--project-store", "local", "--replace-mcp")
            self.assertFalse(again["applied"])
            self.assertEqual(unchanged, snapshot(self.root))
            self.assertTrue(all(item["scope"] == "project" for item in result["operations"]))
            self.assertEqual(self.server_at(self.project, "local")["command"], command)
            self.assertEqual(native.guard.tree(package), original)
            self.assertEqual(native.guard.tree(self.home / ".claude/skills" / SKILL), link)
            self.assertNotIn("project_id", self.state())

    def test_two_full_unbound_packages_can_review_independent_files_before_replacement(self):
        import shutil
        roots = [self.project, make_project(self.root / "other", "other")]
        flags = ["--project-store", "file"]
        for root in roots:
            shutil.rmtree(root / ".agents/skills" / SKILL)
            self.project_server(root, "first")
            self.old_call(*flags, project=root)
            self.project_server(root, "second")
        for root in roots:
            before = [(p / ".mcp.json").read_bytes() for p in roots]
            self.checked(*flags, "--verify-legacy", project=root)
            self.assertEqual(before, [(p / ".mcp.json").read_bytes() for p in roots])
        for root, other in (roots, roots[::-1]):
            before = (other / ".mcp.json").read_bytes()
            self.checked(*flags, "--only", "mcp", "--scope", "project", "--replace-mcp", project=root)
            self.assertEqual(self.server_at(root, "file")["command"], "second")
            self.assertEqual((other / ".mcp.json").read_bytes(), before)
