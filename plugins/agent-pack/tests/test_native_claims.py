"""A server name alone is not a global claim on every project store."""
import json
import os

from test_scope_declaration import ScopeBase, core, declare, make_project, write_json
from test_sync_preview_parity import snapshot
import agent_pack_native_package as native
import agent_pack_mcp_move as move


class ScopedClaims(ScopeBase):
    def declare(self, root, command):
        declare(root, mcp_scope={"docs": "project"})
        entries = {"docs": {"type": "stdio", "command": command}} if command else {}
        write_json(root / ".agents/mcp.json", {"mcpServers": entries})

    def sync(self, root, store):
        return native.sync_project(root, home=self.home, only=["mcp"], scope="project",
                                   project_store=store, apply=True)

    def pair(self, store, name):
        second = make_project(self.root / "other" / name, name)
        projects = (self.project, second)
        for root in projects:
            self.declare(root, "first")
            self.sync(root, store)

        def contents(root):
            if store == "file":
                return (root / ".mcp.json").read_bytes()
            return json.dumps(self.user_config()["projects"][str(root)]).encode()

        for root, other in (projects, projects[::-1]):
            before = contents(other)
            self.declare(root, "updated")
            self.sync(root, store)
            self.assertIn(b"updated", contents(root))
            self.assertEqual(contents(other), before)
            scope = "project" if store == "file" else "local"
            files = move.inputs(self.home, root, name if root == second else "proj-a", [scope])
            self.assertTrue(move.ownership(files, root, root.name, scope, "docs",
                                           {"type": "stdio", "command": "updated"}))
            self.declare(root, None)
            self.sync(root, store)
            self.assertNotIn(b"docs", contents(root))
            self.assertEqual(contents(other), before)
        self.assertNotIn("docs", self.user_config().get("mcpServers", {}))
        self.assertFalse(native.package_root(self.home, "proj-a").exists())

    def test_local_sections(self):
        self.pair("local", "proj-b")

    def test_project_files(self):
        self.pair("file", "proj-b")

    def test_same_basename_project_only_local(self):
        self.pair("local", "proj-a")

    def test_same_basename_project_only_file(self):
        self.pair("file", "proj-a")

    def test_physical_file_alias_does_not_authorize_an_edit(self):
        other = make_project(self.root / "other", "other")
        self.declare(self.project, "first")
        self.sync(self.project, "file")
        self.declare(other, "second")
        target = other / ".mcp.json"
        os.link(self.project / ".mcp.json", target)
        previous = snapshot(self.root)
        self.assertTrue(self.sync(other, "file")["skipped"])
        self.assertEqual(previous, snapshot(self.root))
        target.unlink()
        target.symlink_to(self.project / ".mcp.json")
        previous = snapshot(self.root)
        self.assertTrue(self.sync(other, "file")["skipped"])
        self.assertEqual(previous, snapshot(self.root))

    def test_other_global_claim_still_blocks_overwrite(self):
        native.sync_project(self.project, home=self.home, apply=True)
        other = make_project(self.root / "other", "other")
        write_json(other / ".agents/mcp.json", {"mcpServers": {"local-check": {"type": "stdio", "command": "second"}}})
        before = snapshot(self.root)
        with self.assertRaises(core.AgentPackError):
            native.sync_project(other, home=self.home, only=["mcp"], apply=True, replace_mcp=True)
        self.assertEqual(before, snapshot(self.root))

    def test_directory_alias_uses_one_canonical_local_section(self):
        self.declare(self.project, "first")
        self.sync(self.project, "local")
        alias = self.root / "alias"
        alias.symlink_to(self.project)
        self.declare(alias, "second")
        self.sync(alias, "local")
        sections = self.user_config()["projects"]
        self.assertEqual(list(sections), [str(self.project)])
        self.assertEqual(sections[str(self.project)]["mcpServers"]["docs"]["command"], "second")

    def test_duplicate_or_unknown_project_claim_is_not_ignored(self):
        self.declare(self.project, "first")
        self.sync(self.project, "local")
        self.declare(self.project, "second")
        for pid in (core.project_id(self.project), "invalid", None):
            write_json(native.state_path(self.home, "other"), self.state() | {"project_id": pid, "package": "other"})
            before = snapshot(self.root)
            with self.assertRaisesRegex(core.AgentPackError, "competing-claim"):
                self.sync(self.project, "local")
            self.assertEqual(before, snapshot(self.root))
