"""Native lifecycle across processes, including receipts emitted by the released runtime."""
import json
import os
import shutil
import subprocess
from pathlib import Path

import test_native_upgrade as old
from test_scope_declaration import ScopeBase, SKILL, core, declare, make_project, write_json
from test_sync_preview_parity import snapshot
import agent_pack_mcp_move as move
import agent_pack_native_package as native


class Targets(ScopeBase):
    setUpClass = classmethod(old.Upgrade.setUpClass.__func__)
    old_call = old.Upgrade.old_call
    checked = old.Upgrade.checked
    project_server = old.Upgrade.project_server
    server_at = old.Upgrade.server_at
    anchored = old.Upgrade.anchored
    change_skill = old.Upgrade.change_skill

    def dual(self, first, second):
        def flags(store):
            return ["--scope", "project", "--only", "mcp", "--project-store", store]

        def file(store):
            return self.project / ".mcp.json" if store == "file" else self.home / ".claude.json"

        def check(store, other, command):
            untouched = (file(other).read_bytes(), file(other).stat().st_mode) if file(other).exists() else None
            self.checked(*flags(store))
            if untouched:
                self.assertEqual((file(other).read_bytes(), file(other).stat().st_mode), untouched)
            servers = json.loads(file(store).read_bytes())
            if store == "local":
                servers = servers["projects"][str(self.project)]
            if command:
                raw = self.server_at(self.project, store)
                self.assertEqual(raw["command"], command)
                scope = "project" if store == "file" else "local"
                inputs = move.inputs(self.home, self.project, "proj-a", [scope])
                self.assertTrue(move.ownership(inputs, self.project, "proj-a", scope, "docs", raw))
            else:
                self.assertNotIn("docs", servers["mcpServers"])

        self.project_server(self.project, "one")
        check(first, second, "one")
        check(second, first, "one")
        self.assertEqual(set(self.state()["scopes"]["project_entries"]), {"project:file", "project:local"})
        self.project_server(self.project, "two")
        check(first, second, "two")
        self.assertTrue(any("docs" in row for row in native.drift(self.project, self.home)["different"]))
        check(second, first, "two")
        self.assertFalse(any("docs" in row for row in native.drift(self.project, self.home)["different"]))
        self.old_call(*flags(first), apply=False)
        write_json(self.project / ".agents/mcp.json", {"mcpServers": {}})
        check(second, first, None)
        check(first, second, None)

    def test_file_then_local(self):
        self.dual("file", "local")

    def test_local_then_file(self):
        self.dual("local", "file")

    def test_nested_paths_are_not_identity(self):
        nested = make_project(self.project / "sub/proj-a", "proj-a")
        for root, tail in ((self.project, "sub/proj-a/tool"), (nested, "tool")):
            write_json(root / ".agents/mcp.json", {"mcpServers": {
                "docs": {"type": "stdio", "command": "run", "args": ["__REPO_ROOT__/" + tail]}}})
        self.old_call()
        before = snapshot(self.root)
        for project in (nested, self.project):
            rc, result, out = self.cli("--apply", project=project)
            self.assertEqual(rc, 0, out)
            self.assertEqual(result["upgrade"], "review")
            self.assertEqual(snapshot(self.root), before)
            self.assertEqual(self.cli("--replace", "--apply", project=project)[0], 2)
        self.assertEqual(snapshot(self.root), before)
        self.checked("--verify-legacy")
        self.assertEqual(self.state()["project_id"], core.project_id(self.project))
        self.assertEqual(self.cli("--apply", project=nested)[0], 2)

    def test_created_and_preexisting_relative_links_are_indistinguishable(self):
        self.anchored()
        declare(self.project, skill_scope={SKILL: "project"})
        target = self.project / ".claude/skills" / SKILL
        source = self.project / ".agents/skills" / SKILL
        records = []
        for personal in (False, True):
            if personal:
                target.unlink()
                target.symlink_to(os.path.relpath(source, target.parent))
                self.home.rename(self.root / "first")
                self.home.mkdir()
            old_plan = self.old_call()
            action = "keep-project-skill" if personal else "link-project-skill"
            self.assertIn(action, [item["action"] for item in old_plan["operations"]])
            records.append({k: v for k, v in self.state().items() if k != "updated_at"})
        self.assertEqual(*records)
        token = native.guard.tree(target)
        self.checked("--verify-legacy")
        self.assertNotIn("project:" + SKILL, self.state()["installation"])
        self.assertEqual(self.state()["unverified_skills"][SKILL], "project:link")
        self.checked()
        shutil.rmtree(source)
        for flags in ([], ["--only", "skills", "--replace-skills"]):
            self.assertFalse(self.checked(*flags)["complete"])
            self.assertEqual(native.guard.tree(target), token)
            self.assertEqual(native.drift(self.project, self.home)["pending"][0]["reason"], "retire")

    def test_personal_and_new_project_targets_have_different_retirement_rights(self):
        for mode, folder in (("copy", "Dropbox"), ("link", "ordinary")):
            for personal in (False, True):
                self.project = make_project(self.root / folder / str(personal) / "proj-a", "proj-a")
                self.home = self.project.parent / "home"
                self.home.mkdir()
                self.project_server(self.project, "one")
                declare(self.project, skill_scope={SKILL: "project"})
                source = self.project / ".agents/skills" / SKILL
                target = self.project / ".claude/skills" / SKILL
                if personal:
                    target.parent.mkdir(parents=True)
                    if mode == "copy":
                        shutil.copytree(source, target)
                    else:
                        target.symlink_to(os.path.relpath(source, target.parent))
                    write_json(self.project / ".mcp.json", json.loads((self.project / ".agents/mcp.json").read_bytes()))
                flags = ["--project-store", "file"]  # Create a carrier even when both entries are kept.
                self.checked(*flags)
                token = native.guard.tree(target)
                self.assertEqual("project:" + SKILL in self.state()["installation"], not personal)
                self.assertEqual("docs" in self.state()["scopes"]["mcps"], not personal)
                self.checked(*flags, "--replace")
                shutil.rmtree(source)
                write_json(self.project / ".agents/mcp.json", {"mcpServers": {}})
                self.checked(*flags)
                self.assertEqual(native.guard.tree(target), token if personal else None)
                self.assertEqual("docs" in json.loads((self.project / ".mcp.json").read_bytes())["mcpServers"], personal)

    def test_keep_old_user_link_and_payload_after_removal(self):
        self.anchored()
        self.old_call()
        target = self.home / ".claude/skills" / SKILL
        link = native.guard.tree(target)
        payload = snapshot(target.resolve())
        self.checked()
        self.assertNotIn(SKILL, self.state()["skills"])
        shutil.rmtree(self.project / ".agents/skills" / SKILL)
        result = self.checked("--replace-skills")
        self.assertFalse(result["complete"])
        self.assertEqual(native.guard.tree(target), link)
        self.assertEqual(snapshot(target.resolve()), payload)

    def test_partial_skills_without_mcp_can_be_reviewed_after_change(self):
        flags = ["--only", "skills"]
        self.old_call(*flags)
        package = native.package_root(self.home, "proj-a")
        self.assertFalse((package / "mcp.json").exists())
        self.change_skill()
        self.checked(*flags, "--verify-legacy")
        self.checked(*flags)
        self.assertFalse((package / "mcp.json").exists())
        self.assertEqual(snapshot(package / "skills"), snapshot(self.project / ".agents/skills"))

    def test_targeted_replacement_has_a_second_and_third_update(self):
        flags = ["--scope", "project", "--only", "mcp"]
        self.project_server(self.project, "old")
        self.old_call(*flags)
        self.project_server(self.project, "new")
        self.refuse_unconfirmed(*flags, "--replace-mcp")
        for lang in ("zh", "en"):
            rc, plan, out = self.cli(*flags, "--replace-mcp", lang=lang)
            self.assertEqual(rc, 0, out)
            self.assertEqual(len(plan["management"]), 1)
            grant = plan["management"][0]
            self.assertEqual(grant["name"], "docs")
            self.assertIn(str(self.project), grant["to"])
            self.assertTrue(grant["future_update"] and grant["future_retirement"])
            self.assertIn("自动更新和退役" if lang == "zh" else "updates and retirement", out)
        self.checked(*flags, "--replace-mcp")
        self.project_server(self.project, "second")
        self.checked(*flags)
        self.checked(*flags, "--verify-legacy")
        self.project_server(self.project, "third")
        self.checked(*flags)
        self.assertEqual(self.server_at(self.project, "local")["command"], "third")
        self.project_server(self.project, "fourth")
        rc, update, out = self.cli(*flags, "--apply")
        self.assertEqual(rc, 0, out)
        self.assertTrue(update["applied"])
        self.assertEqual([op["action"] for op in update["operations"]], ["update-project-mcp"])
        self.assertEqual(self.server_at(self.project, "local")["command"], "fourth")
        self.assertFalse(native.package_root(self.home, "proj-a").exists())

    def test_launcher_pending_is_independent_of_unchanged_client_entry(self):
        self.check_launcher(self.checked)

    def test_legacy_launcher_pending(self):
        self.check_launcher(self.old_call)

    def check_launcher(self, install):
        self.anchored()
        declare(self.project, mcp_scope={"search": "project"})
        install()
        source = self.project / ".agents/mcp.json"
        data = json.loads(source.read_bytes())
        data["mcpServers"]["search"]["command"] = "updated"
        write_json(source, data)
        before = snapshot(self.root)
        result = self.checked("--scope", "project", "--only", "mcp")
        self.assertFalse(result["applied"])
        self.assertFalse(result["complete"])
        self.assertEqual(result["pending"][0]["reason"], "carrier-update")
        self.assertNotIn("placeholder", json.dumps(result))
        self.assertEqual(before, snapshot(self.root))
        self.checked("--only", "mcp")
        self.assertNotIn("pending", self.checked("--scope", "project", "--only", "mcp"))

    def test_unbound_file_does_not_require_global_verification(self):
        flags = ["--project-store", "file"]
        self.project_server(self.project, "old")
        self.old_call(*flags)
        self.project_server(self.project, "new")
        package = native.package_root(self.home, "proj-a")
        before = native.guard.tree(package)
        self.checked(*flags, "--scope", "project", "--only", "mcp", "--replace-mcp")
        self.assertNotIn("project_id", self.state())
        self.assertEqual(native.guard.tree(package), before)
        self.assertEqual(self.server_at(self.project, "file")["command"], "new")

    def test_scoped_skill_replacements_do_not_manage_the_carrier(self):
        for mode, folder in (("copy", "Dropbox"), ("link", "ordinary")):
            self.project = make_project(self.root / folder / "proj-a", "proj-a")
            self.home = self.project.parent / "home"
            self.home.mkdir()
            declare(self.project, skill_scope={SKILL: "project"})
            target = self.project / ".claude/skills" / SKILL
            source = self.project / ".agents/skills" / SKILL
            self.old_call("--only", "skills")
            package = native.package_root(self.home, "proj-a")
            token = native.guard.tree(package)
            if mode == "link":
                folder = self.project / ".agents/other"
                folder.mkdir()
                shutil.move(source, folder / SKILL)
                source = folder / SKILL
                declare(self.project, skill_roots=[".agents/other"])
            else:
                self.change_skill()
            before = native.guard.tree(target)
            flags = ["--scope", "project", "--only", "skills"]
            self.assertEqual(self.cli(*flags, "--apply")[0], 2)
            self.refuse_unconfirmed(*flags, "--replace-skills")
            result = self.checked(*flags, "--replace-skills")
            self.assertEqual(result["management"][0]["to"], str(target))
            before.check(Path(result["recovery"]) / "replaced-project-skills" / SKILL, moved=True)
            self.assertNotIn("project_id", self.state())
            self.assertEqual(snapshot(target.resolve()), snapshot(source))
            if mode == "copy":
                self.change_skill()
                self.checked(*flags)
                self.assertEqual(snapshot(target), snapshot(source))
            shutil.rmtree(source)
            self.checked(*flags)
            self.assertIsNone(native.guard.tree(target))
            self.assertEqual(token, native.guard.tree(package))

    def test_unselected_project_skill_does_not_block_replacement_or_become_managed(self):
        self.project_server(self.project, "old")
        declare(self.project, skill_scope={SKILL: "project"})
        self.old_call()
        link = self.project / ".claude/skills" / SKILL
        token = native.guard.tree(link)
        self.project_server(self.project, "new")
        self.assertFalse(self.checked("--replace-mcp")["complete"])
        self.project_server(self.project, "second")
        self.assertFalse(self.checked()["complete"])
        self.assertEqual(self.server_at(self.project, "local")["command"], "second")
        self.checked("--verify-legacy")
        self.assertNotIn("project:" + SKILL, self.state()["installation"])
        self.assertEqual(native.guard.tree(link), token)
        self.project_server(self.project, "third")
        self.checked("--only", "mcp")
        self.assertEqual(self.server_at(self.project, "local")["command"], "third")

    def test_review_does_not_make_maintenance_depend_on_an_unrelated_old_receipt(self):
        for store in ("local", "file"):
            self.home = self.root / store / "home"
            self.home.mkdir(parents=True)
            flags = ["--scope", "project", "--only", "mcp", "--project-store", store]
            self.project = make_project(self.home.parent / "proj-a", "proj-a")
            other = make_project(self.home.parent / "other", "other")
            for root in (self.project, other):
                self.project_server(root, "one")
                self.old_call(*flags, project=root)
            receipt = native.state_path(self.home, "other")
            before = receipt.read_bytes()
            self.project_server(self.project, "two")
            self.checked(*flags, "--replace-mcp")
            self.checked(*flags, "--verify-legacy")
            self.project_server(self.project, "three")
            self.checked(*flags)
            self.assertEqual(self.server_at(self.project, store)["command"], "three")
            write_json(self.project / ".agents/mcp.json", {"mcpServers": {}})
            self.checked(*flags)
            self.assertEqual(self.server_at(other, store)["command"], "one")
            self.assertEqual(receipt.read_bytes(), before)

    def test_old_writer_loses_evidence_and_cannot_prove_new_authority(self):
        self.project_server(self.project, "first")
        flags = ["--scope", "project", "--only", "mcp", "--project-store"]
        for store in ("local", "file"):
            self.checked(*flags, store)
        original = snapshot(self.root)
        self.old_call(*flags, "file", apply=False)
        self.assertEqual(snapshot(self.root), original)
        self.project_server(self.project, "second")
        # The old reader sees only local in the projection. File is a conflict.
        before = snapshot(self.root)
        with self.assertRaises(subprocess.CalledProcessError) as error:
            self.old_call(*flags, "file")
        self.assertEqual(error.exception.returncode, 2)
        self.assertIn("--replace-mcp", error.exception.stdout)
        self.assertEqual(snapshot(self.root), before)
        self.old_call(*flags, "file", "--replace-mcp")
        self.assertNotIn("installation", self.state())
        self.assertNotIn("project_entries", self.state()["scopes"])
        self.assertEqual(self.server_at(self.project, "local")["command"], "first")
        self.project_server(self.project, "third")
        before = snapshot(self.root)
        self.assertEqual(self.cli(*flags, "file", "--apply")[0], 2)
        self.assertEqual(before, snapshot(self.root))

    def test_project_receipt_cross_process_change_and_alias_rejected(self):
        self.project_server(self.project, "first")
        flags = ["--scope", "project", "--only", "mcp", "--project-store", "file"]
        self.old_call(*flags)
        self.project_server(self.project, "second")
        self.checked(*flags, "--replace-mcp")
        self.project_server(self.project, "third")
        rc, result, out = self.cli(*flags)
        self.assertEqual(rc, 0, out)
        path = self.project / ".mcp.json"
        os.link(path, self.root / "shared")
        before = snapshot(self.root)
        for options in (["--replace-mcp"], ["--expect-plan", result["plan_digest"]]):
            self.assertEqual(self.cli(*flags, *options, "--apply")[0], 2)
            self.assertEqual(before, snapshot(self.root))

    def test_replacing_a_verified_user_link_does_not_grant_access_to_the_other_package(self):
        self.checked()
        target = self.home / ".claude/skills" / SKILL
        token = native.guard.tree(target)
        first = native.package_root(self.home, "proj-a")
        package = native.guard.tree(first)
        other = make_project(self.root / "other", "other")
        self.assertEqual(self.cli("--only", "skills", "--apply", project=other)[0], 2)
        duplicate = native.state_path(self.home, "duplicate")
        shutil.copy2(native.state_path(self.home, "proj-a"), duplicate)
        before = snapshot(self.root)
        self.assertEqual(self.cli("--only", "skills", "--replace-skills", "--apply", project=other)[0], 2)
        self.assertEqual(before, snapshot(self.root))
        duplicate.rename(self.root / "preserved-duplicate")
        self.refuse_unconfirmed("--only", "skills", "--replace-skills", project=other)
        result = self.checked("--only", "skills", "--replace-skills", project=other)
        self.assertEqual(result["management"][0]["to"], str(target))
        token.check(Path(result["recovery"]) / "replaced-skills" / SKILL, moved=True)
        self.assertEqual(native.guard.tree(first), package)
        self.assertEqual(target.resolve(), native.package_root(self.home, "other") / "skills" / SKILL)
        shutil.rmtree(self.project / ".agents/skills" / SKILL)
        before = snapshot(self.root)
        self.assertEqual(self.cli("--only", "skills", "--apply")[0], 2)
        self.assertEqual(snapshot(self.root), before)
        shutil.rmtree(other / ".agents/skills" / SKILL)
        self.checked("--only", "skills", project=other)
        self.assertFalse(target.is_symlink())
        self.assertEqual(native.guard.tree(first), package)
