#!/usr/bin/env python3
"""Tests for safe board and state writes and the unparsable-board episode (R-FLEET-066)."""

from __future__ import annotations

import unittest
from unittest import mock

from agent_fleet_test_support import lib
from fleet_daemon_test_support import PENDING_TASK, DaemonCase
from test_agent_fleet_notify import enable, notify_lines

yamlio = lib("yamlio")
board = lib("board")
TOOL = yamlio.yaml_lite.Tool("task-management", "todos.py")

DEGRADED = "degraded: board unparsable, using last good copy"
KEY = "board-unparsable:captain"


class BoardEpisodeCase(DaemonCase):
    def board_path(self):
        return self.root / "agents" / "_data" / "todos.yaml"

    def corrupt(self) -> None:
        self.board_path().write_text("todos: [unclosed\n", encoding="utf-8")

    def keep_good(self) -> None:
        yamlio.yaml_lite.dump_checked({"todos": [PENDING_TASK]}, self.board_path(), TOOL)
        yamlio.yaml_lite.dump_checked({"todos": [PENDING_TASK]}, self.board_path(), TOOL)

    def card_calls(self, command: str) -> list[list[str]]:
        return [call for call in self.world.calls if call[2:3] == [command] and KEY in call]


class UnparsableBoardTests(BoardEpisodeCase):
    def test_a_corrupt_board_uses_the_last_good_copy_and_raises_one_card(self) -> None:
        enable(self)
        self.keep_good()
        self.corrupt()
        self.run_ticks(3)
        wakes = [entry for entry in self.decisions() if entry["decision"] == "wake"]
        self.assertTrue(wakes)
        self.assertTrue(all(DEGRADED in entry["warnings"] for entry in wakes))
        self.assertIn(DEGRADED, self.wake_text())
        self.assertEqual(len(self.card_calls("add")), 1)
        self.assertEqual(notify_lines(self), [f"NOTIFY {KEY} sent"])

    def test_the_episode_ends_with_a_recovery_note_when_the_board_parses(self) -> None:
        enable(self)
        self.keep_good()
        self.corrupt()
        self.run_ticks()
        self.board([PENDING_TASK])
        self.run_ticks(2)
        self.assertEqual(len(self.card_calls("close")), 1)
        self.assertEqual(notify_lines(self), [f"NOTIFY {KEY} sent", f"NOTIFY {KEY} sent"])
        self.assertEqual(self.notify.runs[0][-2], "alpha: task board does not parse")
        self.assertIn("Repair the board, or restore its last good copy.", self.notify.runs[0][-1])
        self.assertEqual(self.notify.runs[-1][-2], "alpha: task board parses again")
        self.assertIn("captain's task board parses again. No action is needed.", self.notify.runs[-1][-1])

    def test_without_a_good_copy_the_tick_is_a_skip_and_the_card_is_still_raised(self) -> None:
        self.corrupt()
        self.run_ticks(2)
        self.assertEqual(self.last()["skip_reason"], "board-unparsable")
        self.assertEqual(self.world.prompts(), [])
        self.assertEqual(len(self.card_calls("add")), 1)

    def test_a_failed_card_is_retried_next_tick(self) -> None:
        self.corrupt()
        self.world.proc_codes["add"] = 1
        self.run_ticks()
        self.world.proc_codes["add"] = 0
        self.run_ticks()
        self.assertEqual(len(self.card_calls("add")), 2)

    def test_a_missing_board_is_an_error_and_not_an_episode(self) -> None:
        self.board_path().unlink()
        self.run_ticks()
        self.assertEqual(self.last()["decision"], "error")
        self.assertEqual(self.card_calls("add"), [])


class NewestGoodCopyTests(BoardEpisodeCase):
    def test_degraded_mode_uses_the_newest_write(self) -> None:
        done = {**PENDING_TASK, "status": "done"}
        yamlio.yaml_lite.dump_checked({"todos": [PENDING_TASK]}, self.board_path(), TOOL)
        yamlio.yaml_lite.dump_checked({"todos": [done]}, self.board_path(), TOOL)
        self.corrupt()
        self.assertEqual(board.load_board_or_good(self.board_path())[0], [done])


class LoadTests(BoardEpisodeCase):
    def test_a_legacy_good_copy_beside_the_board_is_read_until_the_next_good_write(self) -> None:
        legacy = self.board_path().with_name("todos.yaml.good")
        self.board_path().parent.mkdir(parents=True, exist_ok=True)
        legacy.write_text(yamlio.yaml_lite.dumps({"todos": [PENDING_TASK]}), encoding="utf-8")
        self.corrupt()
        self.assertEqual(board.load_board_or_good(self.board_path())[0], [PENDING_TASK])
        yamlio.yaml_lite.dump_checked({"todos": []}, self.board_path(), TOOL)
        self.assertFalse(legacy.exists())
        self.assertEqual(yamlio.yaml_lite.load(board.good_path(self.board_path())), {"todos": []})

    def test_load_with_good_copy_reports_whether_it_fell_back(self) -> None:
        self.keep_good()
        self.assertEqual(board.load_board_or_good(self.board_path()), ([PENDING_TASK], ""))
        self.board_path().write_text("todos: 3\n", encoding="utf-8")
        tasks, why = board.load_board_or_good(self.board_path())
        self.assertEqual(tasks, [PENDING_TASK])
        self.assertIn("must be a list of mappings", why)
        board.good_path(self.board_path()).write_text("todos: [x\n", encoding="utf-8")
        with self.assertRaises(board.BoardUnparsable):
            board.load_board_or_good(self.board_path())


class StateWriteTests(DaemonCase):
    def test_state_is_written_through_the_checked_writer_with_a_good_copy(self) -> None:
        self.run_ticks(2)
        state = self.state / "state.yaml"
        self.assertIn("captains", yamlio.load_mapping(state))
        self.assertIn("captains", yamlio.load_mapping(board.good_path(state)))
        self.assertFalse(state.with_name("state.yaml.good").exists())

    def test_a_state_write_that_does_not_parse_back_keeps_the_old_state(self) -> None:
        self.run_ticks()
        state = self.state / "state.yaml"
        before = state.read_text(encoding="utf-8")
        daemon = self.live_daemon()
        with mock.patch.object(yamlio.yaml_lite.checked, "loads", return_value={}):
            with self.assertRaises(yamlio.FleetError):
                daemon.tick()
        self.assertEqual(state.read_text(encoding="utf-8"), before)


if __name__ == "__main__":
    unittest.main()
