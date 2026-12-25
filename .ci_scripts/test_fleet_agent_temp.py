#!/usr/bin/env python3
"""`fleet_agents.py agent temp`: temporary-agent records (R-FLEET-221; spec: Backend Capacity, Seats With No Entry)."""

from __future__ import annotations

import contextlib
import copy
import io
import json
import os
import unittest
from unittest import mock

from agent_fleet_test_support import agent, call_main, lib
from test_fleet_agents import MAP, NOW, EntryCase

fleet_agents = lib("fleet_agents")
herdr = lib("herdr")
seat_owner = lib("seat_owner")
temp_agents = lib("temp_agents")
yamlio = lib("yamlio")


class TempCommandTests(EntryCase):
    def setUp(self) -> None:
        super().setUp()
        self.write_config(MAP)
        self.live = [agent("w1:p1", "FleetCaptain"), agent("w2:p1", "codex-u1", kind="codex"),
                     agent("w1:p2", "Implementer")]

    def herdr_run(self, argv: list[str]) -> str:
        if argv[:2] == ["agent", "list"]:
            return json.dumps({"result": {"agents": self.live}})
        raise herdr.HerdrUnavailable("unexpected")

    def temp(self, name: str, pane: str = "") -> tuple[int, str, str]:
        env = {**self.env, **({"HERDR_PANE_ID": pane} if pane else {})}

        def make_io(out, err):
            return fleet_agents.Io(env=env, cwd=self.work, home=self.home, now=lambda: NOW, out=out, err=err,
                                   herdr_run=self.herdr_run)

        with mock.patch.dict(os.environ, env, clear=False):
            return call_main(fleet_agents.main, ["agent", "temp", name], make_io)

    def rows(self) -> list[dict]:
        path = temp_agents.record_path(self.env, self.home)
        return yamlio.plain(yamlio.load_mapping(path))["seats"] if path.is_file() else []

    def test_the_operator_records_a_live_seat_in_local_state(self) -> None:
        code, out, err = self.temp("CODEX-U1")
        self.assertEqual(code, 0, err)
        row = {"fleet": "alpha", "agent": "codex-u1", "pane": "w2:p1", "started_at": "2027-01-15T08:00:00Z"}
        self.assertEqual(self.shown(out), {"action": "temp", **row})
        self.assertEqual(self.rows(), [row])
        self.assertEqual(temp_agents.record_path(self.env, self.home).parent,
                         self.state / "quartermaster")
        self.assertNotIn("codex-u1", self.path.read_text(encoding="utf-8"))

    def test_a_seat_with_an_entry_or_not_live_is_refused(self) -> None:
        code, _out, err = self.temp("Implementer")
        self.assertEqual(code, 1)
        self.assertIn("has an entry", err)
        code, _out, err = self.temp("ghost")
        self.assertEqual(code, 1)
        self.assertIn("not a live seat", err)
        self.assertEqual(self.rows(), [])

    def test_only_a_launching_caller_records_and_never_itself(self) -> None:
        code, _out, err = self.temp("codex-u1", pane="w1:p2")
        self.assertEqual(code, 1)
        self.assertIn("only", err)
        code, _out, err = self.temp("codex-u1", pane="w2:p1")
        self.assertEqual(code, 1)
        self.assertIn("itself", err)
        self.assertIn("the operator to record a temporary agent named codex-u1", err)
        self.assertEqual(self.rows(), [])

    def write_policy(self) -> None:
        data = copy.deepcopy(lib("policy").DEFAULT_POLICY)
        data["captains"] = [{"name": "FleetCaptain", "work_area": str(self.work), "inbox": "/work/inbox",
                             "workspace_id": "w1", "worker_workspace_id": "w1"}]
        data["quartermaster"] = {"name": "Quartermaster", "inbox": "/q", "operator_inbox": "/q", "urgent_push": [],
                                 "hygiene": {"branch_cap": 20, "worktree_cap": 20}}
        directory = self.config_home / "agent-fleet" / "fleets" / "alpha"
        directory.mkdir(parents=True, exist_ok=True)
        (directory / "policy.yaml").write_text(yamlio.dump_yaml(data), encoding="utf-8")

    def test_a_seat_recorded_for_another_fleet_moves_only_by_quartermaster_or_operator(self) -> None:
        self.write_policy()
        self.live.append(agent("w9:p1", "Quartermaster"))
        live = [seat("w2:p1", "codex-u1")]
        temp_agents.record(self.env, self.home, "beta", "codex-u1", pane="w2:p1", live=live, now=NOW)
        code, _out, err = self.temp("codex-u1", pane="w1:p1")
        self.assertEqual(code, 1)
        self.assertIn("recorded for fleet beta", err)
        self.assertEqual([row["fleet"] for row in self.rows()], ["beta"])
        code, _out, err = self.temp("codex-u1", pane="w9:p1")
        self.assertEqual(code, 0, err)
        self.assertEqual([row["fleet"] for row in self.rows()], ["alpha"])
        temp_agents.record(self.env, self.home, "beta", "codex-u1", pane="w2:p1", live=live, now=NOW,
                           allow_move=True)
        code, _out, err = self.temp("codex-u1")
        self.assertEqual(code, 0, err)
        code, _out, err = self.temp("codex-u1", pane="w1:p1")
        self.assertEqual(code, 0, err)

    def test_help_shows_a_block_yaml_example(self) -> None:
        shown = io.StringIO()
        with contextlib.redirect_stdout(shown), self.assertRaises(SystemExit) as raised:
            fleet_agents.main(["agent", "temp", "--help"], None)
        self.assertEqual(raised.exception.code, 0)
        self.assertIn('agent:\n    temp:\n      fleet: "alpha"\n      name: "codex-u12"', shown.getvalue())


def seat(pane: str, name: str) -> object:
    return herdr.Seat(pane=pane, name=name, kind="pi", state="idle", workspace=pane.split(":")[0], session="")


class TempRecordTests(EntryCase):
    def test_rows_whose_seat_is_gone_are_pruned_on_disk_and_a_reused_name_is_not_held(self) -> None:
        path = temp_agents.record_path(self.env, self.home)
        temp_agents.record(self.env, self.home, "alpha", "codex-u1", pane="w2:p1",
                           live=[seat("w2:p1", "codex-u1")], now=NOW)
        temp_agents.record(self.env, self.home, "beta", "codex-u1", pane="w2:p1",
                           live=[seat("w2:p1", "codex-u1")], now=NOW, allow_move=True)
        self.assertEqual([row["fleet"] for row in temp_agents.read(path, None)], ["beta"])
        self.assertEqual(temp_agents.reading(self.env, self.home, [seat("w1:p1", "other")]), [])
        self.assertEqual(temp_agents.read(path, None), [])
        temp_agents.record(self.env, self.home, "alpha", "codex-u1", pane="w2:p1",
                           live=[seat("w2:p1", "codex-u1")], now=NOW)
        reopened = [seat("w3:p1", "lead-b"), seat("w3:p2", "codex-u1")]
        self.assertEqual(temp_agents.reading(self.env, self.home, reopened), [])
        self.assertEqual(temp_agents.read(path, None), [])
        fleets = [seat_owner.FleetFacts("alpha", frozenset(), frozenset()),
                  seat_owner.FleetFacts("beta", frozenset({"lead-b"}), frozenset())]
        found = seat_owner.place(fleets, reopened, {})
        self.assertEqual([item.name for item in found.placed["beta"]], ["codex-u1"])
        self.assertNotIn("alpha", found.placed)

    def test_record_refuses_another_fleets_live_seat_under_its_lock_unless_moving(self) -> None:
        live = [seat("w2:p1", "codex-u1")]
        temp_agents.record(self.env, self.home, "alpha", "codex-u1", pane="w2:p1", live=live, now=NOW)
        with self.assertRaises(lib("errors").FleetError) as raised:
            temp_agents.record(self.env, self.home, "beta", "codex-u1", pane="w2:p1", live=live, now=NOW)
        self.assertIn("recorded for fleet alpha", str(raised.exception))
        path = temp_agents.record_path(self.env, self.home)
        self.assertEqual([row["fleet"] for row in temp_agents.read(path, None)], ["alpha"])
        temp_agents.record(self.env, self.home, "alpha", "codex-u1", pane="w2:p1", live=live, now=NOW)
        temp_agents.record(self.env, self.home, "beta", "codex-u1", pane="w2:p1", live=live, now=NOW,
                           allow_move=True)
        self.assertEqual([row["fleet"] for row in temp_agents.read(path, None)], ["beta"])

    def test_a_record_beats_scope_and_workspace(self) -> None:
        live = [seat("w1:p1", "lead-a"), seat("w1:p2", "temp")]
        fleets = [seat_owner.FleetFacts("alpha", frozenset({"lead-a"}), frozenset({"w1:p2"})),
                  seat_owner.FleetFacts("beta", frozenset(), frozenset())]
        found = seat_owner.place(fleets, live, {"temp": "beta"})
        self.assertEqual([item.name for item in found.placed["beta"]], ["temp"])
        self.assertEqual(found.claimed, {"w1:p2": "beta"})
        self.assertEqual([item.name for item in found.visible(live, "alpha")], ["lead-a"])

    def test_a_record_for_a_named_seat_or_unknown_fleet_is_ignored(self) -> None:
        live = [seat("w1:p1", "lead-a")]
        fleets = [seat_owner.FleetFacts("alpha", frozenset({"lead-a"}), frozenset())]
        found = seat_owner.place(fleets, live, {"lead-a": "alpha"})
        self.assertEqual((found.placed, found.claimed), ({}, {}))
        found = seat_owner.place(fleets, [seat("w9:p1", "t")], {"t": "gone"})
        self.assertEqual(found.claimed, {})
        self.assertEqual([item.name for item in found.placed["alpha"]], ["t"])


if __name__ == "__main__":
    unittest.main()
