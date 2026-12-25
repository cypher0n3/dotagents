#!/usr/bin/env python3
"""Tests for fleet_agents.py entry rename and the unmapped agent check row (spec: docs/specs/fleet-config.md,
Renaming an Agent; R-FLEET-210 to R-FLEET-212)."""

from __future__ import annotations

import os
import unittest
from pathlib import Path
from unittest import mock

from agent_fleet_test_support import agent, agent_list_json, call_main, lib
from test_fleet_agents_lane import BOARD, FLEET, NOW, LaneCase, fleet_agents, yaml_lite

policy = lib("policy")
paths = lib("paths")
session_move = lib("session_move")
setup_agents = lib("setup_agents")
settings_mod = lib("setup_config")
report_mod = lib("setup_report")


class RenameCase(LaneCase):
    def setUp(self) -> None:
        super().setUp()
        self.board.write_text(BOARD, encoding="utf-8")
        self.watch = self.watch_path()
        self.watch.write_text("captain:\n  - builder\n  - reviewer\nbuilder:\n  - reviewer\n", encoding="utf-8")
        store = policy.PolicyStore(paths.config_dir(self.env, self.home, FLEET))
        self.store = store
        with mock.patch.dict(os.environ, self.env, clear=False):
            store.update("captains.0.work_area", str(self.work), self.env)
            store.update("captains.0.name", "builder", self.env)
            store.update("quartermaster_captain", "builder", self.env)

    def rename(self, *argv: str) -> tuple[int, str, str]:
        def make_io(out, err):
            return fleet_agents.Io(env=self.env, cwd=self.work, home=self.home, now=lambda: NOW,
                                   out=out, err=err, herdr_run=self.herdr)

        with mock.patch.dict(os.environ, self.env, clear=False):
            return call_main(fleet_agents.main, ["entry", "rename", *argv], make_io)


class RenameTests(RenameCase):
    def test_dry_run_prints_the_plan_and_the_relaunch_and_changes_nothing(self) -> None:
        before = self.snapshot()
        code, out, err = self.rename("builder", "maker", "--dry-run")
        self.assertEqual(code, 0, err)
        shown = yaml_lite.loads(out)
        self.assertEqual((shown["agent"], shown["new_name"], shown["dry_run"]), ("builder", "maker", True))
        self.assertEqual(shown["steps"], [
            "move agents/builder to agents/maker", "map: rename builder to maker",
            "map: reviewer captain builder to maker", "policy: captains.0.name builder to maker",
            "policy: quartermaster_captain builder to maker", "board: T1 assignee builder to maker",
            "board: T1.1 assignee builder to maker", "board: T1.1 claimed_by builder to maker",
            "watch: captain builder to maker", "watch: captain list builder to maker"])
        self.assertEqual(shown["relaunch"], "fleet_agents.py agent launch maker")
        self.assertNotIn("sessions", shown)
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(self.log_lines(), [])

    def test_full_rename_moves_map_policy_folders_board_and_watch_list(self) -> None:
        code, out, err = self.rename("builder", "maker")
        self.assertEqual(code, 0, err)
        self.assertFalse(yaml_lite.loads(out)["dry_run"])
        new = self.agents / "maker"
        self.assertFalse((self.agents / "builder").exists())
        self.assertEqual((new / "AGENTS.md").read_text(encoding="utf-8"), "# builder\n")
        self.assertTrue((new / "_inbox" / "20260101T000000Z-captain.md").is_file())
        self.assertTrue((new / "_inbox" / "read" / "20251231T000000Z-captain.md").is_file())
        entries = self.entries()
        self.assertNotIn("builder", entries)
        self.assertEqual((entries["maker"]["role"], entries["reviewer"]["captain"]), ("builder", "maker"))
        saved = self.store.load_valid()
        self.assertEqual((saved["captains"][0]["name"], saved["quartermaster_captain"]), ("maker", "maker"))
        self.assertEqual(Path(saved["captains"][0]["inbox"]).resolve(), (new / "_inbox").resolve())
        todos = yaml_lite.load(self.board)["todos"]
        self.assertEqual((todos[0]["assignee"], todos[0]["subtasks"][0]["claimed_by"]), ("maker", "maker"))
        self.assertEqual((todos[1]["assignee"], todos[1]["claimed_by"]), ("builder", "builder"))
        self.assertEqual(yaml_lite.load(self.watch), {"captain": ["reviewer", "maker"], "maker": ["reviewer"]})
        self.assertTrue(any("agents rename builder policy" in line for line in self.log_lines()))
        before = self.snapshot()
        code, out, err = self.rename("maker", "maker")
        self.assertEqual((code, yaml_lite.loads(out)["steps"]), (0, []), err)
        self.assertEqual(self.snapshot(), before)

    def test_a_start_folder_kind_names_its_session_folders(self) -> None:
        self.config.write_text(self.config.read_text(encoding="utf-8").replace(
            "    purpose: Builds.\n    kind: pi", "    purpose: Builds.\n    kind: claude"), encoding="utf-8")
        code, out, err = self.rename("builder", "maker", "--dry-run")
        self.assertEqual(code, 0, err)
        note = yaml_lite.loads(out)["sessions"]
        projects = self.home / ".claude" / "projects"
        self.assertIn(str(projects / session_move.folder_slug(self.agents / "builder")), note)
        self.assertIn(str(projects / session_move.folder_slug(self.agents / "maker")), note)
        self.assertIn("agent launch moves and copies nothing, so move or link", note)
        self.assertFalse(projects.exists())

    def test_a_lane_peer_keeps_its_lane(self) -> None:
        self.assertEqual(self.command("--from", "builder", "--lane", "builders")[0], 0)
        code, _out, err = self.rename("builder", "b2")
        self.assertEqual(code, 0, err)
        self.assertTrue((self.agents / "+builders" / "b2" / "AGENTS.md").is_file())
        self.assertEqual(self.entries()["b2"]["lane"], "builders")


class RenameRefusalTests(RenameCase):
    def assert_refused(self, message: str, *argv: str) -> None:
        before = self.snapshot()
        code, out, err = self.rename(*argv)
        self.assertEqual((code, out), (1, ""), err)
        self.assertIn(message, err)
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(self.log_lines(), [])

    def test_a_running_agent_is_refused(self) -> None:
        self.herdr.answers.update({
            ("agent", "list"): agent_list_json(agent("p1", "builder")),
            ("pane", "list"): '{"result": {"panes": [{"pane_id": "p1"}]}}',
            ("pane", "process-info"): '{"result": {"process_info": {"shell_pid": 1, '
                                      '"foreground_process_group_id": 2}}}'})
        self.assert_refused("builder is running in pane p1; stop it first", "builder", "maker")

    def test_name_refusals(self) -> None:
        (self.agents / "taken").mkdir()
        cases = {"is already the agent 'reviewer'": "reviewer", "is reserved": "operator1",
                 "must match": "Bad Name", "already exists": "taken"}
        for message, new in cases.items():
            with self.subTest(message=message):
                self.assert_refused(message, "builder", new)
        self.assert_refused("unknown agent 'ghost'", "ghost", "maker")

    def test_a_lane_name_is_refused(self) -> None:
        self.config.write_text(self.config.read_text(encoding="utf-8") + "    lane: crew\n", encoding="utf-8")
        (self.agents / "+crew").mkdir()
        (self.agents / "reviewer").rename(self.agents / "+crew" / "reviewer")
        self.assert_refused("equals a lane name", "builder", "crew")


class UnmappedFolderCheckTests(LaneCase):
    def test_agent_check_reports_an_unmapped_folder_and_keeps_going(self) -> None:
        (self.agents / "ghost" / "_inbox").mkdir(parents=True)

        def make_io(out, err):
            return fleet_agents.Io(env=self.env, cwd=self.work, home=self.home, now=lambda: NOW,
                                   out=out, err=err, herdr_run=self.herdr)

        with mock.patch.dict(os.environ, self.env, clear=False):
            code, out, err = call_main(fleet_agents.main, ["agent", "check"], make_io)
        self.assertEqual(code, 3, err)
        self.assertNotIn("has no map entry", err)
        [row] = yaml_lite.loads(out.rsplit("Summary:", 1)[0])["differences"]
        self.assertEqual((row["name"], row["result"], row["folder"]),
                         ("ghost", "unmapped", str(self.agents / "ghost")))
        self.assertEqual(row["command"], "entry add ghost --purpose TEXT --kind KIND")


class SetupNameQuestionTests(unittest.TestCase):
    def test_the_name_question_says_the_name_is_the_operators_choice(self) -> None:
        settings = settings_mod.Settings("demo", agents={"Ada": {"kind": "codex"}})
        report = report_mod.Report()
        setup_agents.check_names(settings, report)
        step = next(item["step"] for item in report.items if item["id"] == "role-Ada")
        self.assertIn("The name is your choice", step["name_question"])
        self.assertIn("Ada is only a suggestion", step["name_question"])


if __name__ == "__main__":
    unittest.main()
