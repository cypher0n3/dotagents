"""Fleet Budget: Event Log Rotation preserves live baselines and fails before changing the log."""

from __future__ import annotations

import io
import os
import unittest
from unittest import mock

from fleet_budget_test_support import NOW, base_policy, fixed_timezone, lib, pool_entry, record_entry as entry
from scratch_env import make_temp_dir

records = lib("budget_records")
eventlog = lib("eventlog")
yamlio = lib("yamlio")


class RotationTests(unittest.TestCase):
    def setUp(self):
        fixed_timezone(self)
        self.base = make_temp_dir(self)
        self.log = self.base / "fleet-monitor" / "alpha" / "event_log.yaml"
        self.store = records.Store(self.base / "quartermaster" / "budget-records.yaml", io.StringIO())
        self.log.parent.mkdir(parents=True)
        self.env = {"HOME": str(self.base), "XDG_CONFIG_HOME": str(self.base / "cfg"),
                    "XDG_STATE_HOME": str(self.base), "TZ": "UTC"}
        patch = mock.patch.dict(os.environ, self.env, clear=True)
        patch.start()
        self.addCleanup(patch.stop)
        self.policy_path = self.base / "cfg" / "agent-fleet" / "fleets" / "alpha" / "policy.yaml"
        self.policy_path.parent.mkdir(parents=True)
        data = base_policy(pool_entry(window_hours=168))
        data["captains"][0]["work_area"] = str(self.base / "work")
        data["quartermaster"] = {"name": "boss", "inbox": "/w/q", "operator_inbox": "/w/o",
                                 "hygiene": {"branch_cap": 3, "worktree_cap": 3}}
        self.policy_path.write_text(yamlio.dump_yaml(data), encoding="utf-8")
        self.board_path = self.base / "work" / "t.yaml"
        self.board_path.parent.mkdir()
        self.board_path.write_text(yamlio.dump_yaml({"todos": [
            {"id": "a", "status": "in_progress", "claimed_by": "worker", "tags": ["notional", "budget:pro"]}
        ]}), encoding="utf-8")
        self.grant = self.store.add(entry("grant", 5, until="2026-12-13T00:00:00Z"), NOW)

    def lines(self):
        return [
            "2026-12-11T23:00:00Z METER pro 2026-12-11T23:00:00Z ok used=20 "
            "start=2026-12-10T00:00:00Z resets=2026-12-17T00:00:00Z",
            "2026-12-12T00:01:00Z METER pro 2026-12-12T00:01:00Z ok used=25 "
            "start=2026-12-10T00:00:00Z resets=2026-12-17T00:00:00Z",
            f"2026-12-12T01:00:00Z GRANT-START pro {self.grant['id']} 2026-12-12T01:00:00Z used=26",
            "2026-12-12T01:00:00Z GRANT-START pro expired 2026-12-12T01:00:00Z used=26",
            "2026-12-12T02:00:00Z NOTIONAL-START pro worker codex small low 2026-12-12T02:00:00Z used=26",
            "2026-12-12T03:00:00Z BURN pro small low 2",
            "2026-12-12T04:00:00Z BURN pro small low 3",
            f"2026-12-12T05:00:00Z BUDGET-ADD {self.grant['id']} grant pro 5 by operator",
            "2026-12-12T06:00:00Z STOP pro used=30 day_target=30 cap=none prompted=worker relays=boss",
            "2026-12-12T07:00:00Z MISS 1 worker duty: ask",
            "2026-12-12T08:00:00Z METER pro 2026-12-12T08:00:00Z ok used=30 "
            "start=2026-12-10T00:00:00Z resets=2026-12-17T00:00:00Z"]

    def test_carries_day_start_active_grant_markers_and_ladder_in_order_once(self):
        lines = self.lines()
        self.log.write_text(yamlio.dump_yaml(lines), encoding="utf-8")
        eventlog.append(self.log, "next", NOW.timestamp(), eventlog.Limits(max_entries=1))
        carried = yamlio.load_yaml(self.log)[:-1]
        expected = [lines[index] for index in (1, 2, 4, 6, 7, 8, 9, 10)]
        self.assertEqual([line.split(" carried-from ")[0] for line in carried], expected)
        eventlog.append(self.log, "again", NOW.timestamp(), eventlog.Limits(max_entries=1))
        self.assertTrue(all(line.count(" carried-from ") == 1 for line in yamlio.load_yaml(self.log)[:-1]))

    def test_carries_the_newest_window_end_of_each_pool(self):
        ends = ["2026-12-05T00:00:00Z WINDOW-END pro used=80 target=100 short=20",
                "2026-12-10T00:00:00Z WINDOW-END pro used=90 target=100 short=10"]
        self.log.write_text(yamlio.dump_yaml([*ends, *self.lines()]), encoding="utf-8")
        eventlog.append(self.log, "next", NOW.timestamp(), eventlog.Limits(max_entries=1))
        carried = [line.split(" carried-from ")[0] for line in yamlio.load_yaml(self.log)[:-1]]
        self.assertIn(ends[1], carried)
        self.assertNotIn(ends[0], carried)

    def test_unreadable_first_line_does_not_lose_readable_day_baseline(self):
        lines = [
            "2026-12-12T00:00:00Z METER pro 2026-12-12T00:00:00Z unreadable: down",
            self.lines()[1], self.lines()[-1]]
        self.log.write_text(yamlio.dump_yaml(lines), encoding="utf-8")
        eventlog.append(self.log, "next", NOW.timestamp(), eventlog.Limits(max_entries=1))
        carried = yamlio.load_yaml(self.log)
        value = lib("budget_history").computed_day([], base_policy(), pool_entry(), NOW, carried, fleet=None)
        self.assertEqual(value, 40)

    def test_carry_preserves_good_nonpending_and_newest_unreadable(self):
        lines = [
            "2026-12-10T01:00:00Z METER pro 2026-12-10T01:00:00Z ok used=1 "
            "start=2026-12-10T00:00:00Z resets=2026-12-17T00:00:00Z",
            "2026-12-11T02:00:00Z METER pro 2026-12-11T02:00:00Z ok used=2 "
            "start=2026-12-10T00:00:00Z resets=2026-12-18T00:00:00Z",
            "2026-12-11T03:00:00Z METER pro 2026-12-11T03:00:00Z ok used=0 "
            "start=2026-12-11T03:00:00Z resets=2026-12-18T03:00:00Z",
            "2026-12-11T04:00:00Z METER pro 2026-12-11T04:00:00Z unreadable: down"]
        self.log.write_text(yamlio.dump_yaml(lines), encoding="utf-8")
        eventlog.append(self.log, "next", NOW.timestamp(), eventlog.Limits(max_entries=1))
        carried = [line.split(" carried-from ")[0] for line in yamlio.load_yaml(self.log)[:-1]]
        self.assertEqual(carried, [lines[0], lines[1], lines[3]])

    def test_removed_pool_still_keeps_window_baselines(self):
        lines = [
            "2026-12-10T01:00:00Z METER old 2026-12-10T01:00:00Z ok used=1 "
            "start=2026-12-10T00:00:00Z resets=2026-12-17T00:00:00Z",
            "2026-12-11T02:00:00Z METER old 2026-12-11T02:00:00Z ok used=2 "
            "start=2026-12-10T00:00:00Z resets=2026-12-18T00:00:00Z",
            "2026-12-11T04:00:00Z METER old 2026-12-11T04:00:00Z unreadable: down"]
        self.log.write_text(yamlio.dump_yaml(lines), encoding="utf-8")
        eventlog.append(self.log, "next", NOW.timestamp(), eventlog.Limits(max_entries=1))
        carried = [line.split(" carried-from ")[0] for line in yamlio.load_yaml(self.log)[:-1]]
        self.assertEqual(carried, lines)

    def test_carry_keeps_only_running_notional_seats_across_fleets(self):
        beta = self.policy_path.parent.parent / "beta" / "policy.yaml"
        beta.parent.mkdir()
        data = base_policy()
        data["captains"][0].update(work_area=str(self.base / "beta"), quartermaster="boss",
                                   quartermaster_inbox="/w/q")
        beta.write_text(yamlio.dump_yaml(data), encoding="utf-8")
        other_board = self.base / "beta" / "t.yaml"
        other_board.parent.mkdir()
        other_board.write_text(yamlio.dump_yaml({"todos": [
            {"id": "b", "status": "in_progress", "assignee": "other", "tags": ["notional"]},
            {"id": "c", "status": "done", "assignee": "finished", "tags": ["notional", "budget:pro"]}
        ]}), encoding="utf-8")
        lines = [f"2026-12-12T02:00:00Z NOTIONAL-START pro {seat} codex small low "
                 "2026-12-12T02:00:00Z used=26" for seat in ("worker", "other", "finished")]
        self.log.write_text(yamlio.dump_yaml(lines), encoding="utf-8")
        eventlog.append(self.log, "next", NOW.timestamp(), eventlog.Limits(max_entries=1))
        carried = [line.split(" carried-from ")[0] for line in yamlio.load_yaml(self.log)[:-1]]
        self.assertEqual(carried, lines[:2])

    def test_unreadable_running_board_leaves_rotation_unchanged(self):
        before = yamlio.dump_yaml(self.lines())
        self.log.write_text(before, encoding="utf-8")
        self.board_path.unlink()
        with self.assertRaises(Exception):
            eventlog.append(self.log, "next", NOW.timestamp(), eventlog.Limits(max_entries=1))
        self.assertEqual(self.log.read_text(encoding="utf-8"), before)
        self.assertEqual(eventlog.backups(self.log), [])

    def test_unreadable_or_ambiguous_store_leaves_log_and_backups_unchanged(self):
        before = yamlio.dump_yaml(self.lines())
        self.log.write_text(before, encoding="utf-8")
        self.store.path.write_text("records: []\nrecords: [other]\n", encoding="utf-8")
        with self.assertRaises(Exception):
            eventlog.append(self.log, "next", NOW.timestamp(), eventlog.Limits(max_entries=1))
        self.assertEqual(self.log.read_text(encoding="utf-8"), before)
        self.assertEqual(eventlog.backups(self.log), [])

    def test_missing_store_leaves_budget_log_unchanged(self):
        before = yamlio.dump_yaml(self.lines())
        self.log.write_text(before, encoding="utf-8")
        self.store.path.unlink()
        with self.assertRaises(Exception):
            eventlog.append(self.log, "next", NOW.timestamp(), eventlog.Limits(max_entries=1))
        self.assertEqual(self.log.read_text(encoding="utf-8"), before)
        self.assertEqual(eventlog.backups(self.log), [])

    def test_write_failure_leaves_log_and_backups_unchanged(self):
        before = yamlio.dump_yaml(self.lines())
        self.log.write_text(before, encoding="utf-8")
        real_write = eventlog.atomic_write

        def fail(path, text):
            if path == self.log:
                raise lib("errors").FleetError("disk full")
            real_write(path, text)

        with mock.patch.object(eventlog, "atomic_write", side_effect=fail), self.assertRaises(Exception):
            eventlog.append(self.log, "next", NOW.timestamp(), eventlog.Limits(max_entries=1))
        self.assertEqual(self.log.read_text(encoding="utf-8"), before)
        self.assertEqual(eventlog.backups(self.log), [])


if __name__ == "__main__":
    unittest.main()
