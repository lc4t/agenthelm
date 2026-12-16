"""Independent CLI processes must agree on the selected targets and the reviewed bytes."""
import json
import os
import subprocess
import sys
from pathlib import Path

from test_scope_declaration import (ScopeBase, SKILL, MCP, FAKE_TOKEN, RUNTIME, core, declare,
                                    make_project, mcp_server, write_json)
from test_sync_preview_parity import snapshot


class ChangeReview(ScopeBase):
    def test_conflict_message_follows_language_without_changing_the_target(self):
        path = self.home / ".claude.json"
        write_json(path, {"mcpServers": {MCP: {"command": "manual"}}})
        before = snapshot(self.root)
        for lang, message in (("zh", "Claude 客户端已有同名内容"), ("en", "Claude client already has different content")):
            for output in ("text", "json"):
                with self.subTest(lang=lang, output=output):
                    rc, payload, out = self.cli("--only", "mcp", lang=lang, output=output)
                    self.assertEqual(rc, 2, out)
                    self.assertEqual(snapshot(self.root), before)
                    if output == "json":
                        self.assertEqual(payload, {"ok": False, "error": payload["error"]})
                        out = payload["error"]
                    self.assertIn(message, out)
                    self.assertIn(f"mcp {MCP}: {path}", out)
                    self.assertRegex(out, r"--replace(?!-)")
                    for flag in ("--replace-mcp", "--replace-skills", "--apply --expect-plan DIGEST"):
                        self.assertIn(flag, out)

    def review(self, *flags, command="sync"):
        before = snapshot(self.root)
        rc, plan, out = self.cli(*flags, command=command, lang="zh")
        self.assertEqual(rc, 0, out)
        self.assertEqual(snapshot(self.root), before)
        self.assertRegex(plan["plan_digest"], "^[a-f0-9]{64}$")
        return plan["plan_digest"]

    def reject(self, digest, *flags, command="sync"):
        before = snapshot(self.root)
        rc, _, out = self.cli(*flags, "--apply", "--expect-plan", digest, command=command, lang="en")
        self.assertEqual(rc, 2, out)
        self.assertIn("--expect-plan", out)
        self.assertEqual(snapshot(self.root), before)

    def test_late_new_mcp_conflict_and_content_change(self):
        path = self.home / ".claude.json"
        flags = ["--replace-mcp", "--only", "mcp"]
        original = self.review(*flags)
        write_json(path, {"mcpServers": {MCP: {"command": "old"}}})
        self.refuse_unconfirmed(*flags)
        self.reject(original, *flags)
        first = self.review(*flags)
        write_json(path, {"mcpServers": {MCP: {"command": "modified"}}})
        self.reject(first, *flags)
        fresh = self.review(*flags)
        self.reject(fresh, *flags, "--scope", "user")
        self.reject(fresh, *flags, "--project-store", "file")
        self.reject(fresh, *flags, "--reset-overrides")
        rc, result, out = self.cli(*flags, "--apply", "--expect-plan", fresh, lang="en")
        self.assertEqual(rc, 0, out)
        self.assertTrue(result["applied"])
        self.assertEqual(self.user_config()["mcpServers"][MCP]["command"], "python3")

    def test_skill_conflict_replaced_or_created_after_reconcile_preview(self):
        path = self.home / ".claude/skills" / SKILL
        flags = ["--only", "skills", "--replace-skills"]
        original = self.review(*flags, command="reconcile")
        path.mkdir(parents=True)
        (path / "manual").write_text("one")
        self.refuse_unconfirmed(*flags, command="reconcile")
        self.reject(original, *flags, command="reconcile")
        first = self.review(*flags, command="reconcile")
        (path / "manual").write_text("two")
        self.reject(first, *flags, command="reconcile")
        second = self.review(*flags, command="reconcile")
        path.rename(path.parent / "old")
        path.mkdir()
        (path / "manual").write_text("two")
        self.reject(second, *flags, command="reconcile")

    def test_tool_rejects_stale_confirmation_for_both_commands(self):
        path = self.home / ".claude.json"
        args = dict(project=str(self.project), home=str(self.home), client="claude", replaceMcp=True)
        for name in ("agent_pack_sync", "agent_pack_reconcile"):
            write_json(path, {"mcpServers": {MCP: {"command": "old"}}})
            preview = mcp_server._call(name, args)
            write_json(path, {"mcpServers": {MCP: {"command": "modified"}}})
            before = snapshot(self.root)
            with self.assertRaises(core.AgentPackError):
                mcp_server._call(name, dict(args, apply=True, expectPlan=preview["plan_digest"]))
            self.assertEqual(snapshot(self.root), before)

    def test_null_or_invalid_confirmation_must_not_fall_back_to_direct_replacement(self):
        path = self.home / ".claude.json"
        write_json(path, {"mcpServers": {MCP: {"command": "private"}}})
        before = snapshot(self.root)
        for bad in (None, False, "", [], "invalid", "0" * 64):
            for name in ("agent_pack_sync", "agent_pack_reconcile"):
                args = dict(project=str(self.project), home=str(self.home), client="claude",
                            replaceMcp=True, apply=True, expectPlan=bad)
                with self.subTest(bad=bad, name=name), self.assertRaises(core.AgentPackError):
                    mcp_server._call(name, args)
                self.assertEqual(snapshot(self.root), before)
        for values in ([], [""], ["wrong"]):
            rc, _, out = self.cli("--apply", "--replace-mcp", "--expect-plan", *values)
            self.assertEqual(rc, 2, out)
            self.assertNotIn("private", out)
            self.assertEqual(snapshot(self.root), before)

    def test_project_source_and_selection_are_bound_without_storing_the_preview(self):
        flags = ["--replace-mcp"]
        first = self.review(*flags)
        other = make_project(self.root / "other/proj-a", "proj-a")
        before = snapshot(self.root)
        self.assertEqual(self.cli(*flags, "--apply", "--expect-plan", first, project=other)[0], 2)
        self.assertEqual(before, snapshot(self.root))
        self.reject(first, *flags, "--only", "mcp")
        self.reject(first, "--replace")
        skill = self.project / ".agents/skills" / SKILL / "SKILL.md"
        skill.write_text(skill.read_text() + "changed")
        self.reject(first, *flags)
        digest = self.review(*flags)
        rc, _, out = self.cli(*flags, output="text")
        self.assertEqual(rc, 0, out)
        self.assertIn("--apply --expect-plan " + digest, out)

    def test_one_step_after_an_earlier_preview_requires_the_reviewed_conflict(self):
        path = self.home / ".claude.json"
        write_json(path, {"mcpServers": {MCP: {"command": "first"}}})
        original = self.review("--replace-mcp")
        write_json(path, {"mcpServers": {MCP: {"command": "second"}}})
        self.reject(original, "--replace-mcp")
        digest = self.review_replacement("--replace-mcp")
        rc, result, out = self.cli("--replace-mcp", "--apply", "--expect-plan", digest)
        self.assertEqual(rc, 0, out)
        saved = Path(result["recovery"]) / "replaced-mcp.json"
        self.assertEqual(json.loads(saved.read_bytes())["mcpServers"][MCP]["command"], "second")
        self.assertNotIn("second", out)

    def test_new_project_conflict_blocks_the_entire_previously_clean_reconcile(self):
        declare(self.project, default_scope="project")
        other = make_project(self.root / "other", "other")
        declare(other, default_scope="project")
        flags = ["--replace-mcp", "--scope", "project"]
        # Control: exactly the same options can install without a digest.
        rc, clean, out = self.cli(*flags, "--apply", project=other, command="reconcile")
        self.assertEqual(rc, 0, out)
        self.assertNotIn("conflicts", clean)
        before = snapshot(self.root)
        rc, plan, out = self.cli(*flags, command="reconcile")
        self.assertEqual(rc, 0, out)
        self.assertEqual(snapshot(self.root), before)
        self.assertNotIn("conflicts", plan)
        self.assertEqual({op["action"] for op in plan["operations"]}, {"add-project-mcp", "link-project-skill"})
        path = self.home / ".claude.json"
        config = self.user_config()
        other_section = config["projects"][str(other)]
        other_state = self.home / ".claude/agent-pack/state/other.json"
        receipt = other_state.read_bytes()
        config["projects"][str(self.project)] = {"mcpServers": {MCP: {"command": "manual"}}}
        write_json(path, config)
        self.refuse_unconfirmed(*flags, command="reconcile")
        self.reject(plan["plan_digest"], *flags, command="reconcile")
        digest = self.review(*flags, command="reconcile")
        before = snapshot(self.root)
        rc, _, out = self.cli("--scope", "project", "--apply", "--expect-plan", digest, command="reconcile")
        self.assertEqual(rc, 2, out)
        self.assertIn("project-mcp " + MCP, out)
        self.assertEqual(snapshot(self.root), before)
        rc, result, out = self.cli(*flags, "--apply", "--expect-plan", digest, command="reconcile")
        self.assertEqual(rc, 0, out)
        self.assertTrue(result["applied"])
        self.assertTrue((self.project / ".claude/skills" / SKILL).is_symlink())
        self.assertEqual(self.user_config()["projects"][str(self.project)]["mcpServers"][MCP]["command"], "python3")
        self.assertEqual(self.user_config()["projects"][str(other)], other_section)
        self.assertEqual(other_state.read_bytes(), receipt)

    def test_help_and_confirmation_distinguish_a_reviewed_plan_from_a_direct_call(self):
        write_json(self.home / ".claude.json", {"mcpServers": {MCP: {"command": "mine", "env": {"KEY": FAKE_TOKEN}}}})
        for command in ("sync", "reconcile"):
            for lang in ("zh", "en"):
                rc, _, help_text = self.cli("--help", command=command, lang=lang, output="text")
                self.assertEqual(rc, 0, help_text)
                self.assertIn("无冲突" if lang == "zh" else "Conflict-free", help_text)
                self.assertIn("plan_digest", help_text)
                for output in ("text", "json"):
                    out = self.refuse_unconfirmed("--replace-mcp", command=command, lang=lang, output=output)
                    self.assertIn("已核对这份计划" if lang == "zh" else "already reviewed", out)
                    self.assertIn("--apply --expect-plan DIGEST", out)
                    self.assertIn("apply=false", out)
                    self.assertNotIn(FAKE_TOKEN, out)
                self.assertFalse(self.recovery.exists())

    def test_hand_edited_copy_and_unselected_conflicts(self):
        self.project = make_project(self.root / "Dropbox/proj-a", "proj-a")
        declare(self.project, skill_scope={SKILL: "project"})
        source = self.project / ".agents/skills" / SKILL / "SKILL.md"
        copy = self.project / ".claude/skills" / SKILL / "SKILL.md"
        flags = ["--scope", "project", "--only", "skills", "--replace-skills"]
        for change, action in (("install", "copy-project-skill"), ("update", "refresh-project-skill")):
            source.write_text(source.read_text() + change)
            rc, result, out = self.cli(*flags, "--apply")
            self.assertEqual(rc, 0, out)
            self.assertEqual([op["action"] for op in result["operations"]], [action])
            self.assertEqual(copy.read_bytes(), source.read_bytes())
        copy.write_text("hand edit")
        for selection in (["--scope", "user"], ["--only", "mcp"]):
            rc, result, out = self.cli(*selection, "--replace", "--apply")
            self.assertEqual(rc, 0, out)
            self.assertNotIn("conflicts", result)
            self.assertEqual(copy.read_text(), "hand edit")
        digest = self.review_replacement(*flags)
        source.write_text(source.read_text() + "changed")
        self.reject(digest, *flags)
        fresh = self.review(*flags)
        self.reject(fresh, "--only", "skills", "--replace-skills")
        rc, applied, out = self.cli(*flags, "--apply", "--expect-plan", fresh)
        self.assertEqual(rc, 0, out)
        self.assertEqual(copy.read_bytes(), source.read_bytes())
        saved = Path(applied["recovery"]) / "replaced-project-skills" / SKILL / "SKILL.md"
        self.assertEqual(saved.read_text(), "hand edit")

    def test_two_managed_stores_require_review_only_for_the_edited_one(self):
        declare(self.project, mcp_scope={MCP: "project"})
        flags = ["--scope", "project", "--only", "mcp", "--replace-mcp", "--project-store"]
        for store in ("local", "file"):
            rc, _, out = self.cli(*flags, store, "--apply")
            self.assertEqual(rc, 0, out)
        shared = self.project / ".mcp.json"
        write_json(shared, {"mcpServers": {MCP: {"command": "mine"}}})
        before = shared.read_bytes()
        write_json(self.project / ".agents/mcp.json", {"mcpServers": {MCP: {"type": "stdio", "command": "next"}}})
        self.refuse_unconfirmed(*flags, "file")
        rc, result, out = self.cli(*flags, "local", "--apply")
        self.assertEqual(rc, 0, out)
        self.assertEqual(result["operations"][0]["action"], "update-project-mcp")
        self.assertEqual(shared.read_bytes(), before)
        local = (self.home / ".claude.json").read_bytes()
        digest = self.review_replacement(*flags, "file")
        self.reject(digest, *flags, "local")
        rc, result, out = self.cli(*flags, "file", "--apply", "--expect-plan", digest)
        self.assertEqual(rc, 0, out)
        self.assertEqual(result["management"][0]["store"], "project-file")
        self.assertEqual(json.loads(shared.read_bytes())["mcpServers"][MCP]["command"], "next")
        self.assertEqual((self.home / ".claude.json").read_bytes(), local)
        self.assertEqual(set(self.state()["scopes"]["project_entries"]), {"project:local", "project:file"})


class ToolReview(ScopeBase):
    """Run a new stdio server for each request, including rejected applies."""

    def request(self, tool, args, *, lang="en", error=False):
        before = snapshot(self.root)
        message = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": tool, "arguments": args}}
        process = subprocess.run([sys.executable, RUNTIME / "mcp_server.py"], input=json.dumps(message) + "\n",
                                 env=dict(os.environ, HOME=str(self.home), AGENTHELM_LANG=lang),
                                 capture_output=True, text=True, check=True)
        self.assertNotIn(FAKE_TOKEN, process.stdout + process.stderr)
        result = json.loads(process.stdout)["result"]
        self.assertIs(result["isError"], error, result)
        payload = result["structuredContent"]
        self.assertEqual(json.loads(result["content"][0]["text"]), payload)
        if error or not args.get("apply"):
            self.assertEqual(snapshot(self.root), before)
        return payload

    def test_raw_native_arguments_follow_each_tools_schema_and_keep_request_metadata(self):
        args = dict(project=str(self.project), home=str(self.home), client="claude", apply=True)
        before = snapshot(self.root)
        for tool in ("agent_pack_sync", "agent_pack_reconcile"):
            for key in ("expect_plan", "plan_digest", "expectplan", FAKE_TOKEN):
                with self.subTest(tool=tool, key=key), self.assertRaisesRegex(core.AgentPackError, "expectPlan") as err:
                    mcp_server._call(tool, args | {key: FAKE_TOKEN})
                self.assertNotIn(FAKE_TOKEN, str(err.exception))
                self.assertEqual(snapshot(self.root), before)
        meta = {"io.modelcontextprotocol/protocolVersion": mcp_server.PROTOCOL_VERSION, "progressToken": 3}
        params = {"name": "agent_pack_sync", "_meta": meta,
                  "arguments": dict(args, retireOnly=False, retireSkills=[], retirePlugins=[])}
        request = {"jsonrpc": "2.0", "method": "tools/call", "id": 7, "params": params}
        self.assertTrue(mcp_server.handle_message(request)["result"]["isError"])
        self.assertEqual(snapshot(self.root), before)
        params["name"] = "agent_pack_reconcile"
        result = mcp_server.handle_message(request)["result"]
        self.assertEqual(result["resultType"], "complete")
        self.assertTrue(result["structuredContent"]["applied"])

    def test_managed_updates_never_silently_discard_a_misspelled_digest(self):
        args = dict(project=str(self.project), home=str(self.home), client="claude", only=["mcp"],
                    recoveryRoot=str(self.recovery))
        self.assertTrue(self.request("agent_pack_sync", dict(args, apply=True))["applied"])
        for tool in ("agent_pack_sync", "agent_pack_reconcile"):
            def edit(command):
                write_json(self.project / ".agents/mcp.json", {"mcpServers": {MCP: {
                    "type": "stdio", "command": command}}})

            edit(tool + "-reviewed")
            preview = self.request(tool, args)
            self.assertIn("update-mcp", [op["action"] for op in preview["operations"]])
            old = preview["plan_digest"]
            edit(tool + "-later")
            current = self.request(tool, args)["plan_digest"]
            self.assertNotEqual(old, current)
            for key in ("expect_plan", "plan_digest"):
                for extra, lang in (({}, "en"), ({"expectPlan": current}, "zh")):
                    bad = dict(args, apply=True, **extra) | {key: old}
                    message = self.request(tool, bad, lang=lang, error=True)["error"]
                    self.assertIn("expectPlan", message)
                    self.assertIn("未声明" if lang == "zh" else "undeclared", message)
                    self.assertNotIn(old, message)
                    self.assertNotIn(current, message)
            for bad in (old, None, "", FAKE_TOKEN):
                error = self.request(tool, dict(args, apply=True, expectPlan=bad), error=True)
                self.assertIn("expectPlan", error["error"])
            self.assertTrue(self.request(tool, dict(args, apply=True, expectPlan=current))["applied"])
            self.assertEqual(self.user_config()["mcpServers"][MCP]["command"], tool + "-later")
            edit(tool + "-direct")
            self.assertTrue(self.request(tool, dict(args, apply=True))["applied"])
            self.assertEqual(self.user_config()["mcpServers"][MCP]["command"], tool + "-direct")

    def test_cli_and_tool_review_the_same_project_link_and_cannot_skip_each_others_checks(self):
        declare(self.project, skill_scope={SKILL: "project"})
        target = self.project / ".claude/skills" / SKILL
        target.parent.mkdir(parents=True)
        target.symlink_to(self.root / "personal")
        flags = ["--scope", "project", "--only", "skills", "--replace-skills"]
        args = dict(project=str(self.project), home=str(self.home), client="claude", scope="project",
                    only=["skills"], replaceSkills=True, recoveryRoot=str(self.recovery))
        tool = "agent_pack_reconcile"
        preview = self.request(tool, args)
        self.assertEqual(preview["conflicts"], {"project_skills": 1})
        self.refuse_unconfirmed(*flags, command="reconcile")
        rc, plan, out = self.cli(*flags, command="reconcile")
        self.assertEqual(rc, 0, out)
        self.assertEqual(preview["plan_digest"], plan["plan_digest"])
        target.unlink()
        target.symlink_to(self.root / "changed")
        self.request(tool, dict(args, apply=True), error=True)
        self.request(tool, dict(args, apply=True, expectPlan=plan["plan_digest"]), error=True)
        self.assertFalse(self.recovery.exists())
        fresh = self.review_replacement(*flags, command="reconcile")
        applied = self.request(tool, dict(args, apply=True, expectPlan=fresh))
        self.assertEqual(target.resolve(), self.project / ".agents/skills" / SKILL)
        self.assertEqual(os.readlink(Path(applied["recovery"]) / "replaced-project-skills" / SKILL),
                         str(self.root / "changed"))

    def test_both_tools_require_permission_and_review_only_for_actual_conflicts(self):
        for command, scope in (("sync", "user"), ("reconcile", "project")):
            with self.subTest(command=command):
                base = self.root / command
                self.project = make_project(base / "proj-a", "proj-a")
                self.home = base / "home"
                self.home.mkdir()
                declare(self.project, mcp_scope={MCP: scope})
                tool = "agent_pack_" + command
                schema = next(t["inputSchema"] for t in mcp_server.TOOLS if t["name"] == tool)
                hint = schema["properties"]["expectPlan"]["description"]
                self.assertIn("plan_digest", hint)
                self.assertIn("conflicts", hint)
                args = dict(project=str(self.project), home=str(self.home), client="claude", scope=scope,
                            projectStore="file", only=["mcp"], recoveryRoot=str(base / "recovery"))
                target = self.home / ".claude.json" if scope == "user" else self.project / ".mcp.json"
                auth = dict(args, replaceMcp=True)
                clean = self.request(tool, auth)
                self.assertNotIn("conflicts", clean)
                write_json(target, {"mcpServers": {MCP: {"command": "manual", "env": {"API_KEY": FAKE_TOKEN}}}})
                for lang in ("zh", "en"):
                    message = self.request(tool, dict(auth, apply=True), lang=lang, error=True)["error"]
                    self.assertIn("已核对这份计划" if lang == "zh" else "already reviewed", message)
                    self.assertIn("apply=false", message)
                    self.assertIn("expectPlan", message)
                stale = self.request(tool, dict(auth, apply=True, expectPlan=clean["plan_digest"]), error=True)
                self.assertIn("expectPlan", stale["error"])
                plan = self.request(tool, auth, lang="zh")
                grant, = plan["management"]
                self.assertEqual((grant["scope"], grant["name"], grant["to"]), (scope, MCP, str(target)))
                self.assertTrue(grant["future_update"] and grant["future_retirement"])
                self.assertIn("expectPlan", " ".join(plan["warnings"]))
                confirmed = dict(args, apply=True, expectPlan=plan["plan_digest"])
                for extra in ({}, {"replaceSkills": True}, {"replaceMcp": "false"}, {"replaceMcp": 1}):
                    self.request(tool, confirmed | extra, error=True)
                self.assertFalse((base / "recovery").exists())
                applied = self.request(tool, dict(confirmed, replaceMcp=True))
                self.assertEqual(plan["operations"], applied["operations"])
                self.assertTrue(applied["applied"])
                entry = json.loads(target.read_bytes())["mcpServers"][MCP]
                self.assertEqual(entry["command"], "python3")
                self.assertEqual("env" in entry, scope == "user")
                for flag, updated in (({}, "two"), ({"replace": True}, "three")):
                    write_json(self.project / ".agents/mcp.json", {"mcpServers": {
                        MCP: {"type": "stdio", "command": updated}}})
                    update = self.request(tool, dict(args, apply=True, **flag))
                    self.assertTrue(update["applied"])
                    self.assertNotIn("conflicts", update)
                    self.assertEqual(json.loads(target.read_bytes())["mcpServers"][MCP]["command"], updated)
                self.request(tool, dict(auth, apply=True, expectPlan=""), error=True)
                before = snapshot(self.root)
                kept = self.request(tool, dict(auth, apply=True))
                self.assertNotIn("recovery", kept)
                self.assertEqual(snapshot(self.root), before)
