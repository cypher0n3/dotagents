#!/usr/bin/env python3
"""Tests for the seat name restore after a lost herdr name or a herdr restart (R-FLEET-213)."""

from __future__ import annotations

import unittest

from agent_fleet_test_support import agent, lib
from test_agent_fleet_captain_order import INSTANCE, InstanceCase

eventlog = lib("eventlog")
yamlio = lib("yamlio")

RESTARTED = "5151:7"


def seat(pane: str, name: str, cwd: str, terminal: str = "term_1", kind: str = "claude") -> dict:
    """Return a herdr agent record with the anchor fields of R-FLEET-064."""
    return agent(pane, name, kind=kind, terminal_id=terminal, cwd=cwd, agent_session={"value": "s1"})


class SeatNameCase(InstanceCase):
    def setUp(self) -> None:
        super().setUp()
        self.world.agents = [seat("w1:p1", "captain", "/home/captain"), seat("w1:p2", "coder", "/home/coder")]
        self.world.tails["w1:p1"] = "out\n"

    def restart(self, *agents: dict) -> None:
        """Replace the listing as a herdr restart leaves it: a new server, new ids, and no names."""
        self.instance = RESTARTED
        self.world.agents = list(agents)
        for record in agents:
            self.world.tails.setdefault(record["pane_id"], "out\n")

    def renames(self) -> list[list[str]]:
        return [call for call in self.world.herdr_calls if call[:2] == ["agent", "rename"] and len(call) == 4]

    def warnings(self) -> list[str]:
        """Return the warnings of every captain entry of the latest tick."""
        latest = self.last()["time"]
        return [warning for entry in self.decisions() if entry["time"] == latest
                for warning in entry.get("warnings", [])]

    def event_lines(self) -> list[str]:
        path = self.state / eventlog.EVENT_LOG
        return eventlog.entries(path.read_text(encoding="utf-8")) if path.is_file() else []


class RestoreTests(SeatNameCase):
    def test_every_seat_found_by_name_is_anchored(self) -> None:
        self.tick()
        anchors = self.daemon.state["seat_anchor"]
        self.assertEqual(anchors["coder"], {"server_instance": INSTANCE, "pane_id": "w1:p2", "terminal_id": "term_1",
                                            "kind": "claude", "cwd": "/home/coder", "session": "s1"})
        self.assertEqual(anchors["captain"]["pane_id"], "w1:p1")

    def test_a_lost_name_on_the_same_server_is_restored_by_the_anchor(self) -> None:
        self.tick()
        self.world.agents[1] = seat("w1:p2", "", "/home/coder")
        self.tick(4000)
        self.assertEqual(self.renames(), [["agent", "rename", "w1:p2", "coder"]])
        self.assertEqual(self.world.agents[1]["name"], "coder")
        self.assertIn("seat-name-restored: coder on w1:p2 by anchor", self.warnings())

    def test_a_new_session_on_the_captain_anchor_is_logged(self) -> None:
        self.tick()
        self.world.agents[0] = agent("w1:p1", "", kind="claude", terminal_id="term_1", cwd="/home/captain",
                                     agent_session={"value": "s2"})
        self.tick(4000)
        self.assertIn("seat-name-restored: captain on w1:p1 by anchor", self.warnings())
        self.assertIn("captain-session-changed: captain: s1 -> s2", self.warnings())

    def test_every_name_comes_back_after_a_herdr_restart(self) -> None:
        self.tick()
        self.restart(seat("w1:p8", "", "/home/coder", "term_9"), seat("w1:p6", "", "/home/captain", "term_8"))
        self.tick(4000)
        self.assertEqual(sorted(self.renames()), [["agent", "rename", "w1:p6", "captain"],
                                                  ["agent", "rename", "w1:p8", "coder"]])
        self.assertIn("seat-name-restored: coder on w1:p8 by kind and cwd", self.warnings())
        self.assertEqual(self.last()["decision"], "wake")
        self.assertNotIn("not exact agent name", self.wake_text())

    def test_a_restored_name_is_anchored_again_on_the_new_server(self) -> None:
        self.tick()
        self.restart(seat("w1:p8", "", "/home/coder", "term_9"), seat("w1:p6", "", "/home/captain", "term_8"))
        self.tick(4000)
        self.tick(4000)
        self.assertEqual(self.daemon.state["seat_anchor"]["coder"]["server_instance"], RESTARTED)
        self.assertEqual(self.daemon.state["seat_anchor"]["coder"]["pane_id"], "w1:p8")

    def test_a_named_pane_is_never_renamed(self) -> None:
        self.tick()
        self.restart(seat("w1:p6", "captain", "/home/captain"), seat("w1:p8", "other", "/home/coder"))
        self.tick(4000)
        self.assertEqual(self.renames(), [])
        self.assertIn("seat-name-unrestored: coder: no unnamed pane matches", self.warnings())


class UnrestoredTests(SeatNameCase):
    def test_a_tie_is_broken_by_the_recorded_pane_id(self) -> None:
        self.tick()
        self.restart(seat("w1:p6", "captain", "/home/captain"), seat("w1:p9", "", "/home/coder", "term_2"),
                     seat("w1:p2", "", "/home/coder", "term_7"))
        self.tick(4000)
        self.assertEqual(self.renames(), [["agent", "rename", "w1:p2", "coder"]])
        self.assertIn("seat-name-restored: coder on w1:p2 by kind, cwd, and pane id", self.warnings())

    def test_a_tie_no_recorded_pane_id_breaks_is_reported_and_not_guessed(self) -> None:
        self.tick()
        self.restart(seat("w1:p6", "captain", "/home/captain"), seat("w1:p8", "", "/home/coder"),
                     seat("w1:p9", "", "/home/coder", "term_2"))
        self.tick(4000)
        self.assertEqual(self.renames(), [])
        self.assertIn("seat-name-unrestored: coder: 2 unnamed panes match", self.warnings())
        self.assertTrue(any("seat-name-unrestored: coder: 2 unnamed panes match" in line
                            for line in self.event_lines()))

    def test_a_pane_two_names_claim_is_reported_for_both(self) -> None:
        self.world.agents.append(seat("w1:p3", "tester", "/home/coder", "term_3"))
        self.watch_names("tester")
        self.tick()
        self.restart(seat("w1:p6", "captain", "/home/captain"), seat("w1:p8", "", "/home/coder"))
        self.tick(4000)
        self.assertEqual(self.renames(), [])
        for name in ("coder", "tester"):
            self.assertIn(f"seat-name-unrestored: {name}: w1:p8 also matches another seat", self.warnings())

    def test_no_match_is_reported_once_per_episode(self) -> None:
        self.tick()
        self.restart(seat("w1:p6", "captain", "/home/captain"))
        self.tick(4000)
        reported = "seat-name-unrestored: coder: no unnamed pane matches"
        self.assertIn(reported, self.warnings())
        self.tick(4000)
        self.assertNotIn(reported, self.warnings())
        self.assertEqual(sum(reported in line for line in self.event_lines()), 1)
        self.world.agents.append(seat("w1:p8", "coder", "/home/coder"))
        self.tick(4000)
        self.world.agents.pop()
        self.tick(4000)
        self.assertIn(reported, self.warnings())

    def test_a_failed_rename_is_reported(self) -> None:
        self.tick()
        self.world.rename_error = "rename refused"
        self.world.agents[1] = seat("w1:p2", "", "/home/coder")
        self.tick(4000)
        self.assertIn("seat-name-unrestored: coder: rename of w1:p2 failed: rename refused", self.warnings())

    def test_a_herdr_without_rename_is_reported(self) -> None:
        self.world.rename_ok = False
        self.tick()
        self.world.agents[1] = seat("w1:p2", "", "/home/coder")
        self.tick(4000)
        self.assertEqual(self.renames(), [])
        self.assertIn("seat-name-unrestored: coder: herdr agent rename is not available", self.warnings())

    def test_a_seat_never_seen_by_name_is_not_reported(self) -> None:
        self.world.agents = [seat("w1:p1", "captain", "/home/captain")]
        self.tick()
        self.tick(4000)
        self.assertFalse(any("seat-name" in warning for warning in self.warnings()))

    def watch_names(self, *names: str) -> None:
        self.config.joinpath("hang_watch.yaml").write_text(yamlio.dump_yaml({"captain": list(names)}),
                                                           encoding="utf-8")


class ExitedSeatTests(SeatNameCase):
    def stop_coder(self) -> None:
        """Leave the coder's pane as agent stop does: out of the agent listing, holding only its shell."""
        self.world.agents = self.world.agents[:1]
        self.world.panes = {"w1:p1", "w1:p2"}
        self.world.shells = {"w1:p2"}

    def test_a_stopped_seat_whose_shell_pane_remains_loses_its_anchor(self) -> None:
        self.tick()
        self.stop_coder()
        self.tick(4000)
        self.assertNotIn("coder", self.daemon.state["seat_anchor"])
        self.assertIn("captain", self.daemon.state["seat_anchor"])
        self.assertFalse(any(warning.startswith("seat-name-unrestored") for warning in self.warnings()))

    def test_an_unlisted_seat_whose_shell_pane_remains_loses_its_anchor(self) -> None:
        self.tick()
        self.daemon.state["seat_anchor"]["helper"] = {**self.daemon.state["seat_anchor"]["coder"], "pane_id": "w1:p3"}
        self.world.panes = {"w1:p1", "w1:p2", "w1:p3"}
        self.world.shells = {"w1:p3"}
        self.tick(4000)
        self.assertNotIn("helper", self.daemon.state["seat_anchor"])

    def test_an_anchor_from_another_server_is_kept(self) -> None:
        self.tick()
        self.stop_coder()
        self.instance = RESTARTED
        self.tick(4000)
        self.assertIn("coder", self.daemon.state["seat_anchor"])

    def test_an_anchored_pane_not_at_its_shell_keeps_the_anchor(self) -> None:
        self.tick()
        self.world.agents = self.world.agents[:1]
        self.world.panes = {"w1:p1", "w1:p2"}
        self.tick(4000)
        self.assertIn("coder", self.daemon.state["seat_anchor"])


class MigrationTests(SeatNameCase):
    def test_a_saved_captain_anchor_map_is_read_as_seat_anchor(self) -> None:
        anchor = {"server_instance": INSTANCE, "pane_id": "w1:p2", "terminal_id": "term_1", "kind": "claude",
                  "cwd": "/home/coder", "session": "s1"}
        self.state.mkdir(parents=True, exist_ok=True)
        (self.state / "state.yaml").write_text(yamlio.dump_yaml({"captain_anchor": {"coder": anchor}}),
                                               encoding="utf-8")
        self.world.agents[1] = seat("w1:p2", "", "/home/coder")
        self.tick()
        self.assertEqual(self.renames(), [["agent", "rename", "w1:p2", "coder"]])
        self.assertNotIn("captain_anchor", self.daemon.state)


if __name__ == "__main__":
    unittest.main()
