#!/usr/bin/env python3
"""Tests for fleet_agents.py entry lane (spec: docs/specs/agent-fleet.md, Turning an Agent Into a Lane)."""

from __future__ import annotations

import importlib
import os
import unittest
from pathlib import Path
from unittest import mock

from agent_fleet_test_support import FakeHerdrRun, agent, agent_list_json, call_main, lib, make_work_root
from scratch_env import make_temp_dir

fleet_agents = lib("fleet_agents")
eventlog = lib("eventlog")
paths = lib("paths")
policy = lib("policy")
yaml_lite = importlib.import_module("yaml_lite")

NOW = 1_800_000_000.0
FLEET = "alpha"
MAP = """\
agents:
  captain:
    purpose: Dispatches the fleet.
    kind: pi
  builder:
    purpose: Builds.
    kind: pi
    captain: captain
    role: builder
  reviewer:
    purpose: Reviews.
    kind: pi
    captain: builder
"""
BOARD = """\
todos:
  - id: T1
    title: Open work
    status: pending
    assignee: builder
    subtasks:
      - id: T1.1
        title: Open subtask
        status: blocked
        assignee: {kind: agent, agent_type: builder}
        claimed_by: builder
  - id: T2
    title: Closed work
    status: done
    assignee: builder
    claimed_by: builder
  - id: T3
    title: Someone else's
    status: in_progress
    assignee: reviewer
    claimed_by: reviewer
"""
IDLE = agent_list_json()


class LaneCase(unittest.TestCase):
    def setUp(self) -> None:
        self.base = make_temp_dir(self)
        self.work = make_work_root(self.base, ("captain", "builder", "reviewer"))
        self.home = self.base / "home"
        self.env = {"HOME": str(self.home), "XDG_CONFIG_HOME": str(self.base / "cfg"),
                    "XDG_STATE_HOME": str(self.base / "state"), "FLEET_MONITOR_FLEET": FLEET}
        self.agents = self.work / "agents"
        self.config = self.agents / "fleet-config.yaml"
        self.config.write_text(MAP, encoding="utf-8")
        self.board = self.agents / "_data" / "todos.yaml"
        self.herdr = FakeHerdrRun({("agent", "list"): IDLE})
        inbox = self.agents / "builder" / "_inbox"
        (inbox / "20260101T000000Z-captain.md").write_text("unread\n", encoding="utf-8")
        (inbox / "read" / "20251231T000000Z-captain.md").write_text("old\n", encoding="utf-8")
        (self.agents / "builder" / "AGENTS.md").write_text("# builder\n", encoding="utf-8")

    def command(self, *argv: str) -> tuple[int, str, str]:
        def make_io(out, err):
            return fleet_agents.Io(env=self.env, cwd=self.work, home=self.home, now=lambda: NOW,
                                   out=out, err=err, herdr_run=self.herdr)

        with mock.patch.dict(os.environ, self.env, clear=False):
            return call_main(fleet_agents.main, ["entry", "lane", *argv], make_io)

    def entries(self) -> dict:
        return yaml_lite.load(self.config)["agents"]

    def watch_path(self) -> Path:
        directory = paths.config_dir(self.env, self.home, FLEET)
        directory.mkdir(parents=True, exist_ok=True)
        return policy.PolicyStore(directory).hang_watch_path()

    def snapshot(self) -> dict:
        return {str(path.relative_to(self.base)): path.read_bytes() if path.is_file() else None
                for path in sorted(self.base.rglob("*"))
                if "state" not in path.relative_to(self.base).parts and path.suffix != ".lock"}

    def log_lines(self) -> list[str]:
        path = self.base / "state" / "fleet-monitor" / FLEET / eventlog.EVENT_LOG
        return eventlog.entries(path.read_text(encoding="utf-8")) if path.is_file() else []

    def steps(self, out: str) -> list:
        return yaml_lite.loads(out)["steps"]


class MoveTests(LaneCase):
    def test_dry_run_prints_the_plan_and_changes_nothing(self) -> None:
        before = self.snapshot()
        code, out, err = self.command("--from", "builder", "--lane", "builders", "--add", "1", "--dry-run")
        self.assertEqual(code, 0, err)
        shown = yaml_lite.loads(out)
        self.assertTrue(shown["dry_run"])
        self.assertEqual(shown["steps"], ["move agents/builder to agents/+builders/builder",
                                          "map: set builder lane builders",
                                          "map: add peer builder1 with its home and inbox"])
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(self.log_lines(), [])

    def test_moves_folder_and_whole_inbox_then_a_repeat_has_nothing_to_do(self) -> None:
        old = self.agents / "builder"
        files = {path.relative_to(old): path.read_bytes() for path in old.rglob("*") if path.is_file()}
        code, out, err = self.command("--from", "builder", "--lane", "builders")
        self.assertEqual(code, 0, err)
        self.assertFalse(yaml_lite.loads(out)["dry_run"])
        new = self.agents / "+builders" / "builder"
        self.assertFalse(old.exists())
        self.assertEqual({path.relative_to(new): path.read_bytes() for path in new.rglob("*") if path.is_file()},
                         files)
        self.assertIn(Path("_inbox/.gitignore"), files)
        entry = self.entries()["builder"]
        self.assertEqual((entry["lane"], entry["role"], entry["captain"]), ("builders", "builder", "captain"))
        self.assertIn("agents/+builders/AGENTS.md", err)
        self.assertTrue(any("agents lane builder moved" in line for line in self.log_lines()))
        before = self.snapshot()
        code, out, _err = self.command("--from", "builder", "--lane", "builders")
        self.assertEqual((code, self.steps(out)), (0, []))
        self.assertEqual(self.snapshot(), before)

    def test_add_scaffolds_peers_that_copy_role_and_captain_once(self) -> None:
        code, out, err = self.command("--from", "builder", "--lane", "builders", "--add", "2")
        self.assertEqual(code, 0, err)
        self.assertIn("map: add peer builder2 with its home and inbox", self.steps(out))
        entries = self.entries()
        for name in ("builder1", "builder2"):
            self.assertEqual((entries[name]["lane"], entries[name]["role"], entries[name]["captain"]),
                             ("builders", "builder", "captain"))
            inbox = self.agents / "+builders" / name / "_inbox"
            self.assertEqual((inbox / ".gitignore").read_text(encoding="utf-8"), "*\n")
            self.assertTrue((inbox / "read").is_dir())
        code, out, _err = self.command("--from", "builder", "--lane", "builders", "--add", "2")
        self.assertEqual((code, self.steps(out)), (0, []))

    def test_an_inbox_outside_the_home_moves_whole(self) -> None:
        self.config.write_text('layout:\n  inbox: "{root}/_mail/{name}/"\n' + MAP, encoding="utf-8")
        old = self.agents / "_mail" / "builder"
        (old / "read").mkdir(parents=True)
        (old / "1.md").write_text("unread\n", encoding="utf-8")
        (old / "read" / "0.md").write_text("old\n", encoding="utf-8")
        code, _out, err = self.command("--from", "builder", "--lane", "builders")
        self.assertEqual(code, 0, err)
        new = self.agents / "_mail" / "+builders" / "builder"
        self.assertFalse(old.exists())
        self.assertEqual(((new / "1.md").read_text(encoding="utf-8"), (new / "read" / "0.md").read_text(
            encoding="utf-8")), ("unread\n", "old\n"))

    def test_lane_note_is_left_out_when_the_lane_has_instructions(self) -> None:
        (self.agents / "+builders").mkdir()
        (self.agents / "+builders" / "AGENTS.md").write_text("# lane\n", encoding="utf-8")
        code, _out, err = self.command("--from", "builder", "--lane", "builders", "--dry-run")
        self.assertEqual(code, 0, err)
        self.assertNotIn("Note:", err)

    def test_a_failed_map_write_puts_the_folder_back(self) -> None:
        before = self.snapshot()
        with mock.patch.object(yaml_lite, "dump_checked", side_effect=lib("errors").FleetError("disk full")):
            code, _out, err = self.command("--from", "builder", "--lane", "builders")
        self.assertEqual(code, 1)
        self.assertIn("disk full", err)
        self.assertEqual(self.snapshot(), before)


class RenameTests(LaneCase):
    def setUp(self) -> None:
        super().setUp()
        self.board.write_text(BOARD, encoding="utf-8")
        self.watch = self.watch_path()
        self.watch.write_text("captain:\n  - builder\n  - reviewer\n", encoding="utf-8")

    def test_peer_rename_updates_map_open_tasks_and_watch_list(self) -> None:
        code, out, err = self.command("--from", "builder", "--lane", "builders", "--peer", "b1")
        self.assertEqual(code, 0, err)
        self.assertIn("watch: captain builder to b1", self.steps(out))
        self.assertTrue((self.agents / "+builders" / "b1" / "_inbox" / "20260101T000000Z-captain.md").is_file())
        entries = self.entries()
        self.assertNotIn("builder", entries)
        self.assertEqual((entries["b1"]["lane"], entries["reviewer"]["captain"]), ("builders", "b1"))
        todos = yaml_lite.load(self.board)["todos"]
        self.assertEqual(todos[0]["assignee"], "b1")
        self.assertEqual(todos[0]["subtasks"][0]["assignee"]["agent_type"], "b1")
        self.assertEqual(todos[0]["subtasks"][0]["claimed_by"], "b1")
        self.assertEqual((todos[1]["assignee"], todos[1]["claimed_by"]), ("builder", "builder"))
        self.assertEqual(yaml_lite.load(self.watch), {"captain": ["reviewer", "b1"]})
        self.assertTrue(list(self.watch.parent.glob(self.watch.name + ".bak-*")))
        before = self.snapshot()
        code, out, err = self.command("--from", "builder", "--lane", "builders", "--peer", "b1")
        self.assertEqual((code, self.steps(out)), (0, []), err)
        self.assertEqual(self.snapshot(), before)

    def test_a_repeat_finishes_references_left_by_an_interrupted_run(self) -> None:
        with mock.patch.object(lib("lane_entry"), "_rewrite_board", side_effect=lib("errors").FleetError("killed")):
            code, _out, _err = self.command("--from", "builder", "--lane", "builders", "--peer", "b1")
        self.assertEqual(code, 1)
        code, out, err = self.command("--from", "builder", "--lane", "builders", "--peer", "b1")
        self.assertEqual(code, 0, err)
        self.assertEqual(self.steps(out), ["board: T1 assignee builder to b1", "board: T1.1 assignee builder to b1",
                                           "board: T1.1 claimed_by builder to b1",
                                           "watch: captain builder to b1"])
        self.assertEqual(yaml_lite.load(self.board)["todos"][0]["assignee"], "b1")


class RefusalTests(LaneCase):
    def assert_refused(self, message: str, *argv: str) -> None:
        before = self.snapshot()
        code, out, err = self.command(*argv)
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
        self.assert_refused("builder is running in pane p1", "--from", "builder", "--lane", "builders",
                            "--dry-run")

    def test_unreadable_herdr_is_refused(self) -> None:
        self.herdr.answers.clear()
        self.assert_refused("cannot confirm builder is stopped", "--from", "builder", "--lane", "builders")

    def test_name_refusals(self) -> None:
        cases = {
            "equals agent name 'reviewer'": ("--lane", "reviewer"),
            "equals agent name 'builder'": ("--lane", "builder"),
            "is already the agent 'reviewer'": ("--lane", "builders", "--peer", "reviewer"),
            "is reserved": ("--lane", "builders", "--peer", "operator1"),
            "must match": ("--lane", "Bad Lane"),
            "--add must be 0 or more": ("--lane", "builders", "--add", "-1"),
            "unknown agent 'ghost'": ("--lane", "builders", "--peer", "ghost"),
        }
        for message, argv in cases.items():
            with self.subTest(message=message):
                source = "ghost" if "ghost" in message else "builder"
                self.assert_refused(message, "--from", source, *argv)

    def test_an_in_progress_claim_blocks_a_rename(self) -> None:
        self.board.write_text(BOARD.replace("status: blocked", "status: in_progress"), encoding="utf-8")
        self.assert_refused("T1.1 is in_progress and claimed by builder", "--from", "builder", "--lane",
                            "builders", "--peer", "b1")

    def test_an_existing_peer_folder_is_refused(self) -> None:
        (self.agents / "+builders" / "b1").mkdir(parents=True)
        self.config.write_text(MAP + "  b1:\n    purpose: Builds.\n    kind: pi\n    lane: builders\n"
                               "    captain: captain\n    role: builder\n", encoding="utf-8")
        self.assert_refused("already the agent 'b1'", "--from", "builder", "--lane", "builders", "--peer", "B1")
        self.config.write_text(MAP, encoding="utf-8")
        self.assert_refused("already exists", "--from", "builder", "--lane", "builders", "--peer", "b1")

    def test_a_lane_with_another_captain_is_refused(self) -> None:
        (self.agents / "+builders" / "other").mkdir(parents=True)
        self.config.write_text(MAP + "  other:\n    purpose: Builds.\n    kind: pi\n    captain: reviewer\n"
                               "    role: builder\n    lane: builders\n", encoding="utf-8")
        self.assert_refused("peers must share a captain", "--from", "builder", "--lane", "builders")


if __name__ == "__main__":
    unittest.main()
