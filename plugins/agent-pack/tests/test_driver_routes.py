"""The route snapshot must include the selected driver without bypassing the retirement checks."""
import json
import unittest

import test_synthetic_client_guard as synthetic
from test_routes_check import rule
from test_inventory_observe import Fixture
import agent_pack_relocate as relocate


class NonDefaultRoutes(unittest.TestCase):
    def setUp(self):
        case = synthetic.SyntheticClientTests()
        self.addCleanup(case.doCleanups)
        case.setUp()
        self.case = case

    def preview(self):
        case = self.case
        code, out = case.run_tool("agenthelm.py", "relocate", f"skill:foo@{case.client}:user",
                                  "--to", f"{case.client}:project", "--home", str(case.home),
                                  "--project", str(case.project), "--output", "json")
        self.assertFalse((case.project / f".{case.client}").exists())
        return code, json.loads(out)["plan"]

    def test_selected_driver_route_and_unreadable_rules(self):
        rules = self.case.project / "OPINION.md"
        rules.write_text("## User-defined rules\n" + rule("foo"))
        code, plan = self.preview()
        self.assertEqual(code, 0, plan)
        self.assertEqual(plan["routes"][0]["impacts"][0]["skill"], "foo")
        rules.write_bytes(b"\xff")
        code, plan = self.preview()
        self.assertEqual(code, 1)
        self.assertIn("unknown-routes", [item["code"] for item in plan["blocked"]])

    def test_outside_target_still_blocked(self):
        folder = self.case.project / f".{self.case.client}" / "skills"
        folder.parent.mkdir()
        folder.symlink_to(self.case.root)
        code, out = self.case.run_tool("agenthelm.py", "relocate", f"skill:foo@{self.case.client}:user",
                                       "--to", f"{self.case.client}:project", "--home", str(self.case.home),
                                       "--project", str(self.case.project), "--output", "json")
        self.assertEqual(code, 1)
        self.assertIn("unsafe-path", [item["code"] for item in json.loads(out)["plan"]["blocked"]])
        self.assertFalse((self.case.root / "foo").exists())


class ClaimedSkill(Fixture):
    def test_competing_legacy_claims_do_not_authorize_moving_a_user_skill(self):
        self.skill(self.home / ".claude/skills", "demo")
        for name in ("first", "second"):
            self.write(self.home / ".claude/agent-pack/state" / f"{name}.json",
                       {"schema_version": 1, "package": name, "skills": ["demo"]})
        plan, _ctx = relocate.build_plan(self.home, self.project, "skill:demo@claude:user", "claude:project")
        self.assertEqual(plan["status"], "blocked")
