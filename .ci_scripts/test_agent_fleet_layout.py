#!/usr/bin/env python3
"""Kickoff, the raw-herdr audit, and the fleet-monitor policy under a configured fleet layout (fleet-config.md)."""

from __future__ import annotations

import tempfile
import unittest
from datetime import datetime
from pathlib import Path

from agent_fleet_test_support import NEEDS_CASE_SENSITIVE, NO_XDG_ENV, FakeHerdrRun, call_main, lib
from git_test_support import scrubbed_os_environ

kickoff = lib("kickoff")
herdr = lib("herdr")
hygiene = lib("hygiene")
audit = lib("audit")
policy_mod = lib("policy")
workroot = lib("workroot")
yamlio = lib("yamlio")

LAYOUT = 'layout:\n  agents_file: "agents/{Name}/AGENTS.md"\n  inbox: "agent_files/_inbox/{name}/"\n'


class LayoutCase(unittest.TestCase):
    def setUp(self) -> None:
        self.enterContext(scrubbed_os_environ())
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.root = self.base / "work"
        (self.root / "agents" / "FleetLead").mkdir(parents=True)
        (self.root / "agents" / "coder").mkdir()
        (self.root / "agent_files" / "_inbox" / "fleetlead" / "read").mkdir(parents=True)
        (self.root / "agent_files" / "_inbox" / "coder").mkdir(parents=True)
        (self.root / "agent_files" / "_todos").mkdir()
        (self.root / "agent_files" / "_todos" / "todos.yaml").write_text("todos: []\n", encoding="utf-8")
        (self.root / "agent_files" / "lead").mkdir()
        (self.root / "agent_files" / "lead" / "decisions.yaml").write_text("", encoding="utf-8")
        (self.root / "fleet-config.yaml").write_text(LAYOUT, encoding="utf-8")
        self.env = dict(NO_XDG_ENV)

    def kick(self, argv: list[str], cwd: Path) -> tuple[int, dict, str]:
        code, text, err = call_main(kickoff.main, argv, lambda out, err: kickoff.Io(
            env=self.env, cwd=cwd, herdr=herdr.Herdr(FakeHerdrRun()), git=hygiene.git_runner,
            now=lambda: datetime(2026, 1, 1), out=out, err=err))
        return code, yamlio.plain(yamlio.yaml_lite.loads(text)) if text else {}, err


class KickoffLayoutTests(LayoutCase):
    def test_identity_inbox_and_rules_follow_the_layout(self) -> None:
        (self.root / "agent_files" / "_inbox" / "fleetlead" / "a.md").write_text("x", encoding="utf-8")
        code, doc, err = self.kick(["--lead-name", "FleetLead"], self.root / "agents" / "FleetLead")
        self.assertEqual((code, err), (0, "Note: defaulted --as to FleetLead\n"))
        self.assertEqual(doc["kickoff"]["agent"], "FleetLead")
        self.assertEqual(doc["kickoff"]["home_agents_md"], "agents/FleetLead/AGENTS.md")
        self.assertEqual(doc["inbox"]["path"], "agent_files/_inbox/fleetlead/")
        self.assertEqual(doc["inbox"]["convention"], "move drained items to agent_files/_inbox/fleetlead/read/")
        self.assertEqual(doc["inbox"]["unread"], ["a.md"])
        self.assertIn("agents/FleetLead/AGENTS.md", doc["rules"]["task_start_ritual"])
        self.assertEqual(doc["todos"]["source"], "agent_files/_todos/todos.yaml")
        self.assertEqual(doc["evergreen"]["audit"], {"unexplained": [], "documented_exceptions": []})
        self.assertNotIn("warnings", doc)
        self.assertNotIn("decision_log", doc)

    def test_as_accepts_any_case(self) -> None:
        code, doc, _ = self.kick(["--as", "FLEETLEAD"], self.root)
        self.assertEqual((code, doc["kickoff"]["agent"], doc["kickoff"]["identity_from"]), (0, "FleetLead", "--as"))

    def test_cwd_outside_a_home_needs_as(self) -> None:
        code, _, err = self.kick([], self.root / "agent_files")
        self.assertEqual(code, 1)
        self.assertIn("error: the following arguments are required: --as\nExample: kickoff.py --as <AGENT>\n", err)

    @NEEDS_CASE_SENSITIVE
    def test_case_collision_is_an_error(self) -> None:
        (self.root / "agents" / "Coder").mkdir()
        code, _, err = self.kick(["--as", "coder"], self.root)
        self.assertEqual(code, 1)
        self.assertIn("differ only in case", err)

    def test_config_flag_names_the_file(self) -> None:
        (self.root / "fleet-config.yaml").unlink()
        named = self.base / "elsewhere.yaml"
        named.write_text(LAYOUT, encoding="utf-8")
        code, doc, _ = self.kick(["--config", str(named)], self.root / "agents" / "coder")
        self.assertEqual((code, doc["kickoff"]["home_agents_md"]), (0, "agents/coder/AGENTS.md"))

    def test_invalid_config_is_an_error_line(self) -> None:
        (self.root / "fleet-config.yaml").write_text('layout:\n  inbox: "{bad}"\n', encoding="utf-8")
        code, _, err = self.kick(["--as", "coder"], self.root)
        self.assertEqual(code, 1)
        self.assertTrue(err.startswith("Error: ") and "{bad}" in err)

    def test_no_work_root_names_the_config_and_the_root(self) -> None:
        code, _, err = self.kick([], self.base)
        self.assertEqual(code, 1)
        self.assertIn("no fleet-config.yaml or agent_files/ found above", err)

    def test_missing_root_under_agent_work_root(self) -> None:
        self.env["AGENT_WORK_ROOT"] = str(self.base)
        code, _, err = self.kick(["--as", "coder"], self.base)
        self.assertEqual((code, err), (1, f"Error: AGENT_WORK_ROOT={self.base} holds no agent_files/ directory\n"))


class LegacyKickoffTests(LayoutCase):
    def test_legacy_kinds_file_warns_under_warnings(self) -> None:
        (self.root / "fleet-config.yaml").unlink()
        (self.root / "agent_files" / "coder").mkdir()
        (self.root / "agent_files" / "agent-kinds.yaml").write_text("agent_kinds: {}\n", encoding="utf-8")
        code, doc, _ = self.kick([], self.root / "agent_files" / "coder")
        self.assertEqual(code, 0)
        self.assertEqual(len(doc["warnings"]), 1)
        self.assertIn("deprecated", doc["warnings"][0])
        self.assertEqual(list(doc)[-2:], ["warnings", "done"])

    def test_both_files_stop_kickoff(self) -> None:
        (self.root / "agent_files" / "agent-kinds.yaml").write_text("agent_kinds: {}\n", encoding="utf-8")
        code, _, err = self.kick(["--as", "coder"], self.root)
        self.assertEqual(code, 1)
        self.assertIn("agent-kinds.yaml", err)


class AuditLayoutTests(LayoutCase):
    def test_audit_globs_the_configured_homes(self) -> None:
        (self.root / "agents" / "coder" / "notes.md").write_text("herdr pane run x\n", encoding="utf-8")
        (self.root / "agents" / "_shared").mkdir()
        (self.root / "agents" / "_shared" / "x.md").write_text("send-text\n", encoding="utf-8")
        (self.root / "agent_files" / "_inbox" / "coder" / "r.md").write_text("send-text\n", encoding="utf-8")
        config = workroot.config_for(self.env, self.root)
        self.assertEqual([hit["path:line"] for hit in audit.raw_herdr_hits(config)["unexplained"]],
                         ["agents/coder/notes.md:1"])


class PolicyLayoutTests(LayoutCase):
    def test_rename_moves_a_legacy_join_form_inbox_under_a_symlinked_work_area(self) -> None:
        link = self.base / "link"
        link.symlink_to(self.root)
        policy = policy_mod.set_key({}, "leads.0.work_area", str(link), self.env)
        policy["leads"][0]["inbox"] = str(link / "agent_files" / "_inbox" / "lead")
        policy_mod.set_key(policy, "leads.0.name", "FleetLead", self.env)
        self.assertEqual(policy["leads"][0]["inbox"], str(self.root / "agent_files" / "_inbox" / "fleetlead"))

    def test_new_lead_inbox_follows_the_layout_and_the_rename(self) -> None:
        policy = policy_mod.set_key({}, "leads.0.work_area", str(self.root), self.env)
        self.assertEqual(policy["leads"][0]["inbox"], str(self.root / "agent_files" / "_inbox" / "lead"))
        policy_mod.set_key(policy, "leads.0.name", "FleetLead", self.env)
        self.assertEqual(policy["leads"][0]["inbox"], str(self.root / "agent_files" / "_inbox" / "fleetlead"))
        policy["leads"][0]["inbox"] = "/chosen"
        policy_mod.set_key(policy, "leads.0.name", "other", self.env)
        self.assertEqual(policy["leads"][0]["inbox"], "/chosen")

    def test_board_defaults_to_the_configured_root(self) -> None:
        (self.root / "fleet-config.yaml").write_text("root: data\n" + LAYOUT, encoding="utf-8")
        policy = {"work": {"statuses": [], "assignee_kinds": []}}
        config = workroot.config_for(self.env, self.root)
        self.assertEqual(policy_mod.board_path(policy, config), self.root / "data" / "_todos" / "todos.yaml")
        policy["work"]["todos"] = "b.yaml"
        self.assertEqual(policy_mod.board_path(policy, config), self.root / "b.yaml")
        self.assertNotIn("todos", policy_mod.DEFAULT_POLICY["work"])

    def test_fleet_log_follows_the_root(self) -> None:
        (self.root / "fleet-config.yaml").write_text("root: data\n", encoding="utf-8")
        log = lib("sender").DecisionLog(Path("/d.py"), lambda argv, env: None, self.env)
        self.assertEqual(log.fleet_log(str(self.root)), self.root / "data" / "lead" / "decisions.yaml")


if __name__ == "__main__":
    unittest.main()
