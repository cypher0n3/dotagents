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

LAYOUT = """agents:
  FleetCaptain:
    purpose: Captains.
    kind: pi
  coder:
    purpose: Codes.
    kind: pi
layout:
  agents_file: "agents/{Name}/AGENTS.md"
  inbox: "agents/{name}/_inbox/"
"""


class LayoutCase(unittest.TestCase):
    def setUp(self) -> None:
        self.enterContext(scrubbed_os_environ())
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.root = self.base / "work"
        (self.root / "agents" / "FleetCaptain").mkdir(parents=True)
        (self.root / "agents" / "coder").mkdir()
        (self.root / "agents" / "FleetCaptain" / "_inbox" / "read").mkdir(parents=True)
        (self.root / "agents" / "coder" / "_inbox" / "read").mkdir(parents=True)
        for name in ("FleetCaptain", "coder"):
            (self.root / "agents" / name / "_inbox" / ".gitignore").write_text("*", encoding="utf-8")
        (self.root / "agents" / "_data").mkdir()
        (self.root / "agents" / "_data" / "todos.yaml").write_text("todos: []\n", encoding="utf-8")
        (self.root / "agents" / "captain").mkdir()
        (self.root / "agents" / "_data" / "decisions.yaml").write_text("", encoding="utf-8")
        (self.root / "agents" / "fleet-config.yaml").write_text(LAYOUT, encoding="utf-8")
        self.env = dict(NO_XDG_ENV)

    def kick(self, argv: list[str], cwd: Path) -> tuple[int, dict, str]:
        code, text, err = call_main(kickoff.main, argv, lambda out, err: kickoff.Io(
            env=self.env, cwd=cwd, herdr=herdr.Herdr(FakeHerdrRun()), git=hygiene.git_runner,
            now=lambda: datetime(2026, 1, 1), out=out, err=err))
        return code, yamlio.plain(yamlio.yaml_lite.loads(text)) if text else {}, err


class KickoffLayoutTests(LayoutCase):
    def test_identity_inbox_and_rules_follow_the_layout(self) -> None:
        (self.root / "agents" / "FleetCaptain" / "_inbox" / "a.md").write_text("x", encoding="utf-8")
        code, doc, err = self.kick(["--captain-name", "FleetCaptain"], self.root / "agents" / "FleetCaptain")
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(doc["kickoff"]["agent"], "FleetCaptain")
        self.assertEqual(doc["kickoff"]["home_agents_md"], "agents/FleetCaptain/AGENTS.md")
        self.assertEqual(doc["inbox"]["path"], "agents/FleetCaptain/_inbox/")
        self.assertEqual(doc["inbox"]["convention"],
                         "drain with python3 ~/.agents/skills/agent-fleet/scripts/agent_mail.py drain, "
                         "which moves each printed item to agents/FleetCaptain/_inbox/read/")
        self.assertEqual(doc["inbox"]["unread"], ["a.md"])
        self.assertIn("agents/FleetCaptain/AGENTS.md", doc["rules"]["task_start_ritual"])
        self.assertEqual(doc["todos"]["source"], "agents/_data/todos.yaml")
        self.assertEqual(doc["evergreen"]["audit"], {"unexplained": [], "documented_exceptions": []})
        self.assertNotIn("warnings", doc)
        self.assertNotIn("decision_log", doc)

    def test_identity_uses_the_folder_spelling(self) -> None:
        code, doc, _ = self.kick([], self.root / "agents" / "FleetCaptain")
        self.assertEqual((code, doc["kickoff"]["agent"], doc["kickoff"]["identity_from"]), (0, "FleetCaptain", "cwd"))

    def test_cwd_outside_a_home_is_refused(self) -> None:
        code, _, err = self.kick([], self.root / "agents")
        self.assertEqual(code, 1)
        self.assertIn("Error: cwd is outside a known agent folder", err)

    @NEEDS_CASE_SENSITIVE
    def test_case_collision_is_an_error(self) -> None:
        (self.root / "agents" / "Coder").mkdir()
        code, _, err = self.kick([], self.root / "agents" / "coder")
        self.assertEqual(code, 1)
        self.assertIn("differ only in case", err)

    def test_config_flag_names_the_file(self) -> None:
        (self.root / "agents" / "fleet-config.yaml").unlink()
        named = self.base / "elsewhere.yaml"
        named.write_text(LAYOUT, encoding="utf-8")
        code, doc, _ = self.kick(["--config", str(named)], self.root / "agents" / "coder")
        self.assertEqual((code, doc["kickoff"]["home_agents_md"]), (0, "agents/coder/AGENTS.md"))

    def test_invalid_config_is_an_error_line(self) -> None:
        (self.root / "agents" / "fleet-config.yaml").write_text('layout:\n  inbox: "{bad}"\n', encoding="utf-8")
        code, _, err = self.kick([], self.root / "agents" / "coder")
        self.assertEqual(code, 1)
        self.assertTrue(err.startswith("Error: ") and "{bad}" in err)

    def test_no_work_root_names_the_config_and_the_root(self) -> None:
        code, _, err = self.kick([], self.base)
        self.assertEqual(code, 1)
        self.assertIn("no fleet-config.yaml or agents/ found above", err)

    def test_missing_root_under_agent_work_root(self) -> None:
        self.env["AGENT_WORK_ROOT"] = str(self.base)
        code, _, err = self.kick([], self.base)
        self.assertEqual((code, err), (1, f"Error: AGENT_WORK_ROOT={self.base} holds no agents/ directory\n"))


class LegacyKickoffTests(LayoutCase):
    def test_legacy_kinds_file_is_refused_with_migration_error(self) -> None:
        (self.root / "agents" / "fleet-config.yaml").unlink()
        (self.root / "agents" / "agent-kinds.yaml").write_text("agent_kinds: {}\n", encoding="utf-8")
        code, document, err = self.kick([], self.root / "agents" / "coder")
        self.assertEqual((code, document), (1, {}))
        self.assertTrue(err.startswith("Error:"), err)
        self.assertIn("move", err)
        self.assertIn("kinds", err)
        self.assertIn("fleet-config.yaml", err)

    def test_legacy_file_never_makes_an_unknown_folder_a_known_agent(self) -> None:
        (self.root / "agents" / "fleet-config.yaml").unlink()
        (self.root / "agents" / "agent-kinds.yaml").write_text("agent_kinds: {}\n", encoding="utf-8")
        stranger = self.root / "agents" / "stranger"
        stranger.mkdir()
        code, _, err = self.kick([], stranger)
        self.assertEqual(code, 1, err)
        self.assertIn("move", err)
        self.assertFalse((stranger / "_inbox").exists())

    def test_both_files_stop_kickoff(self) -> None:
        (self.root / "agents" / "agent-kinds.yaml").write_text("agent_kinds: {}\n", encoding="utf-8")
        code, _, err = self.kick([], self.root / "agents" / "coder")
        self.assertEqual(code, 1)
        self.assertIn("agent-kinds.yaml", err)


class AuditLayoutTests(LayoutCase):
    def test_audit_globs_the_configured_homes(self) -> None:
        (self.root / "agents" / "coder" / "notes.md").write_text("herdr pane run x\n", encoding="utf-8")
        (self.root / "agents" / "_shared").mkdir()
        (self.root / "agents" / "_shared" / "x.md").write_text("send-text\n", encoding="utf-8")
        (self.root / "agents" / "coder" / "_inbox" / "r.md").write_text("send-text\n", encoding="utf-8")
        config = workroot.config_for(self.env, self.root)
        self.assertEqual([hit["path:line"] for hit in audit.raw_herdr_hits(config)["unexplained"]],
                         ["agents/coder/notes.md:1"])


class PolicyLayoutTests(LayoutCase):
    def test_rename_moves_a_legacy_join_form_inbox_under_a_symlinked_work_area(self) -> None:
        link = self.base / "link"
        link.symlink_to(self.root)
        policy = policy_mod.set_key({}, "captains.0.work_area", str(link), self.env)
        policy["captains"][0]["inbox"] = str(link / "agents" / "captain" / "_inbox")
        policy_mod.set_key(policy, "captains.0.name", "FleetCaptain", self.env)
        self.assertEqual(policy["captains"][0]["inbox"], str(self.root / "agents" / "FleetCaptain" / "_inbox"))

    def test_new_captain_inbox_follows_the_layout_and_the_rename(self) -> None:
        policy = policy_mod.set_key({}, "captains.0.work_area", str(self.root), self.env)
        self.assertEqual(policy["captains"][0]["inbox"], str(self.root / "agents" / "captain" / "_inbox"))
        policy_mod.set_key(policy, "captains.0.name", "FleetCaptain", self.env)
        self.assertEqual(policy["captains"][0]["inbox"], str(self.root / "agents" / "FleetCaptain" / "_inbox"))
        policy["captains"][0]["inbox"] = "/chosen"
        policy_mod.set_key(policy, "captains.0.name", "other", self.env)
        self.assertEqual(policy["captains"][0]["inbox"], "/chosen")

    def test_board_defaults_to_the_configured_root(self) -> None:
        (self.root / "agents" / "fleet-config.yaml").write_text("root: agents/data\n" + LAYOUT, encoding="utf-8")
        policy = {"work": {"statuses": [], "assignee_kinds": []}}
        config = workroot.config_for(self.env, self.root)
        self.assertEqual(policy_mod.board_path(policy, config), self.root / "agents" / "data" / "_data" / "todos.yaml")
        policy["work"]["todos"] = "b.yaml"
        self.assertEqual(policy_mod.board_path(policy, config), self.root / "b.yaml")
        self.assertNotIn("todos", policy_mod.DEFAULT_POLICY["work"])

    def test_fleet_log_follows_the_root(self) -> None:
        (self.root / "agents" / "fleet-config.yaml").write_text("root: agents/data\n", encoding="utf-8")
        log = lib("sender").DecisionLog(Path("/d.py"), lambda argv, env: None, self.env)
        self.assertEqual(log.fleet_log(str(self.root)), self.root / "agents" / "data" / "_data" / "decisions.yaml")


if __name__ == "__main__":
    unittest.main()
