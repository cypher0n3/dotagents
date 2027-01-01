#!/usr/bin/env python3
"""The backend, budget, note-sender and rename views count label-only worker workspaces (R-FLEET-256)."""

from __future__ import annotations

import unittest
from unittest import mock

from agent_fleet_test_support import agent, lib
from scratch_env import make_temp_dir
from test_agent_fleet_seat_watch import Fleet

backend_seats = lib("backend_seats")
backend_start = lib("backend_start")
captain_spaces = lib("captain_spaces")
errors = lib("errors")
herdr_mod = lib("herdr")
kinds_mod = lib("kinds")
policy_mod = lib("policy")

CREW = [{"workspace_id": "w5", "label": "crew"}]


def unreadable() -> list[dict]:
    raise herdr_mod.HerdrUnavailable("no workspace list")


class SeatViewTests(unittest.TestCase):
    def setUp(self) -> None:
        self.fleet = Fleet(make_temp_dir(self))
        self.fleet.policy["captains"][0].update(worker_workspace_id=["w9"], worker_workspace_label=["Crew"])
        self.fleet.write_policy()
        (self.fleet.base / "work" / "agents" / "fleet-config.yaml").write_text("agents: {}\n", encoding="utf-8")
        self.store = policy_mod.PolicyStore(self.fleet.config)
        self.live = herdr_mod.seats([agent("w1:p1", "captain"), agent("w5:p1", "helper")], kinds_mod.load_kinds(None))

    def view(self, read) -> tuple[list[str], list[str]]:
        notes = captain_spaces.Notes()
        seats, _assigned = backend_seats.fleet_view(
            self.fleet.env, self.store, self.store.load_valid(), self.live, registry=[], records=[], fleet="alpha",
            rows=captain_spaces.Rows(read), notes=notes)
        return [seat.name for seat in seats], notes

    def test_a_label_only_worker_workspace_is_counted(self) -> None:
        self.assertEqual(self.view(lambda: CREW), (["helper"], []))

    def test_an_unreadable_list_counts_no_label_only_worker_and_says_so(self) -> None:
        names, notes = self.view(unreadable)
        self.assertEqual(names, [])
        self.assertEqual(len(notes), 1)
        self.assertIn("herdr workspace list unreadable", notes[0])

    def test_an_unresolved_label_is_noted(self) -> None:
        names, notes = self.view(list)
        self.assertEqual(names, [])
        self.assertIn("worker workspace label Crew not in herdr workspace list", notes[0])

    def test_counts_carry_the_label_only_worker_and_warn_of_what_did_not_resolve(self) -> None:
        home = self.fleet.base
        counted = backend_seats.counts(self.fleet.env, home, self.live, [], [], rows=captain_spaces.Rows(lambda: CREW))
        self.assertEqual(counted["alpha"], {None: 1})
        warned: list[str] = []
        backend_seats.counts(self.fleet.env, home, self.live, [], [], warn=warned.append,
                             rows=captain_spaces.Rows(list))
        self.assertEqual(len(warned), 1)
        self.assertIn("worker workspace label Crew not in herdr workspace list", warned[0])

    def test_counts_with_a_warning_channel_still_refuse_an_unreadable_list(self) -> None:
        warned: list[str] = []
        with self.assertRaises(errors.FleetError) as caught:
            backend_seats.counts(self.fleet.env, self.fleet.base, self.live, [], [], warn=warned.append,
                                 rows=captain_spaces.Rows(unreadable))
        self.assertIn("herdr workspace list unreadable", str(caught.exception))
        self.assertEqual(warned, [])

    def test_counts_without_a_warning_channel_refuse_rather_than_count_fewer(self) -> None:
        with self.assertRaises(errors.FleetError) as caught:
            backend_seats.counts(self.fleet.env, self.fleet.base, self.live, [], [],
                                 rows=captain_spaces.Rows(unreadable))
        self.assertIn("herdr workspace list unreadable", str(caught.exception))

    def test_counts_without_a_warning_channel_only_note_a_label_herdr_does_not_list(self) -> None:
        found = backend_seats.counts(self.fleet.env, self.fleet.base, self.live, [], [],
                                     rows=captain_spaces.Rows(lambda: []))
        self.assertEqual(list(found), ["alpha"])

    def test_the_chooser_without_a_warning_channel_refuses_an_unreadable_list_even_when_unchecked(self) -> None:
        with self.assertRaises(errors.FleetError) as caught:
            backend_start.select(self.fleet.env, self.fleet.base, {}, "alpha", {"helper": {}}, name="helper",
                                 registry=[], live=self.live, records=[], rows=captain_spaces.Rows(unreadable))
        self.assertIn("herdr workspace list unreadable", str(caught.exception))

    def test_the_seat_start_chooser_passes_its_workspace_reader_to_the_counter(self) -> None:
        rows = captain_spaces.Rows(lambda: CREW)
        with mock.patch.object(backend_seats, "counts", return_value={}) as counted:
            backend_start.select(self.fleet.env, self.fleet.base, {}, "alpha", {"helper": {}}, name="helper",
                                 registry=[], live=self.live, records=[], rows=rows)
        self.assertIs(counted.call_args.kwargs["rows"], rows)

    def choose(self, *, limited: bool, override: bool = False) -> tuple[str | None, list[str]]:
        """Run the chooser for one seat whose worker labels cannot be read."""
        backend = {"name": "gpu", "type": "local", "lanes": 4, "status": "available", "endpoint": "http://gpu",
                   "models": ["m"], "load": {"kind": "ollama_ps", "path": "/api/ps"}}
        if limited:
            backend["lane_limits"] = [{"holder": "alpha", "lanes": 2, "ruling": "log:1"}]
        warned: list[str] = []
        chosen = backend_start.select(self.fleet.env, self.fleet.base, {}, "alpha", {"helper": {"backend": "gpu"}},
                                      name="helper", registry=[backend], live=self.live, records=[],
                                      override=override, warn=warned.append,
                                      rows=captain_spaces.Rows(unreadable))
        return chosen, warned

    def test_the_chooser_refuses_a_limited_backend_when_the_workspace_list_is_unreadable(self) -> None:
        with self.assertRaises(errors.FleetError) as caught:
            self.choose(limited=True)
        self.assertIn("herdr workspace list unreadable", str(caught.exception))

    def test_the_chooser_on_an_unlimited_backend_shows_the_note_and_does_not_count_zero(self) -> None:
        chosen, warned = self.choose(limited=False)
        self.assertEqual(chosen, "gpu")
        self.assertEqual(len(warned), 1)
        self.assertIn("live counts unknown", warned[0])
        self.assertIn("herdr workspace list unreadable", warned[0])


if __name__ == "__main__":
    unittest.main()
