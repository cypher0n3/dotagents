#!/usr/bin/env python3
"""Tests for who may send an agent note (R-FLEET-164)."""

from __future__ import annotations

import unittest

from agent_fleet_test_support import lib

captain_spaces = lib("captain_spaces")
note_sender = lib("note_sender")
herdr = lib("herdr")
errors = lib("errors")

POLICY = {"captains": [{"name": "Captain", "worker_workspace_id": "w2"}, {"name": "other",
                                                                          "worker_workspace_id": "w3"}]}


def seat(pane: str, name: str, workspace: str = "w1") -> object:
    return herdr.Seat(pane=pane, name=name, kind="claude", state="idle", workspace=workspace, session="")


SEATS = [seat("w1:p1", "captain"), seat("w1:p2", "coord"), seat("w2:p1", "coder", "w2"), seat("w9:p1", "stray", "w9")]


class IdentifyTests(unittest.TestCase):
    def identify(self, pane: str, keys: set[str] | None = None, policy: dict | None = None):
        asked: list[str] = []

        def open_keys(captain: dict) -> set[str]:
            asked.append(captain["name"])
            return keys or set()

        sender = note_sender.identify(pane, SEATS, policy or POLICY, "Coord", open_keys)
        return sender, asked

    def refused(self, pane: str, keys: set[str] | None = None, policy: dict | None = None) -> str:
        with self.assertRaises(errors.FleetError) as caught:
            self.identify(pane, keys, policy)
        self.assertTrue(str(caught.exception).startswith(note_sender.REFUSED), caught.exception)
        return str(caught.exception)

    def test_a_captain_sends_under_its_policy_name(self) -> None:
        sender, asked = self.identify("w1:p1")
        self.assertEqual(sender, note_sender.Sender("Captain", "captain", POLICY["captains"][0]))
        self.assertEqual(asked, [])

    def test_the_quartermaster_sends_to_the_first_captain_s_log(self) -> None:
        sender, _ = self.identify("w1:p2")
        self.assertEqual(sender, note_sender.Sender("Coord", "quartermaster", POLICY["captains"][0]))

    def test_an_admiral_with_no_captain_is_refused_for_want_of_a_fleet_log(self) -> None:
        policy = {"captains": [], "admiral": {"name": "coord"}}
        self.assertIn("no captain whose fleet log", self.refused("w1:p2", policy=policy))

    def test_no_pane_or_an_unknown_pane_is_refused(self) -> None:
        self.assertIn("HERDR_PANE_ID is unset", self.refused(""))
        self.assertIn("pane w5:p5 is not a live agent", self.refused("w5:p5"))

    def test_a_coder_is_refused_while_its_captain_is_fine(self) -> None:
        self.assertIn("its captain Captain missing or hung", self.refused("w2:p1", {"no-idle:other",
                                                                                    "captain-missing:x"}))

    def test_a_coder_sends_while_its_captain_is_missing_or_hung(self) -> None:
        for keys, state in (({"captain-missing:Captain"}, "missing"), ({"captain-missing:Captain:2"}, "missing"),
                            ({"no-idle:Captain"}, "hung")):
            with self.subTest(keys=keys):
                sender, asked = self.identify("w2:p1", keys)
                self.assertEqual(sender, note_sender.Sender("coder", "coder", POLICY["captains"][0],
                                                            f"Captain: Captain is {state}"))
                self.assertEqual(asked, ["Captain"])

    def test_a_seat_outside_every_captain_s_workspace_is_refused_in_a_multi_captain_fleet(self) -> None:
        self.assertIn("stray works for no captain", self.refused("w9:p1", {"no-idle:Captain"}))

    def test_in_a_one_captain_fleet_every_other_seat_is_that_captain_s_coder(self) -> None:
        policy = {"captains": [POLICY["captains"][0]]}
        sender, _ = self.identify("w9:p1", {"no-idle:Captain"}, policy)
        self.assertEqual((sender.name, sender.role, sender.captain_line), ("stray", "coder",
                                                                           "Captain: Captain is hung"))

    def test_a_coder_in_a_label_only_worker_workspace_finds_its_captain(self) -> None:
        policy = {"captains": [{"name": "Captain", "worker_workspace_id": "w2"},
                               {"name": "other", "worker_workspace_id": "w3", "worker_workspace_label": "Crew"}]}
        rows = captain_spaces.Rows(lambda: [{"workspace_id": "w7", "label": "crew"}])
        sender = note_sender.identify("w7:p1", [seat("w7:p1", "helper", "w7")], policy, None,
                                      lambda _captain: {"no-idle:other"}, rows=rows)
        self.assertEqual((sender.role, sender.captain["name"]), ("coder", "other"))

    def test_an_unreadable_workspace_list_refuses_and_says_so(self) -> None:
        def down() -> list[dict]:
            raise herdr.HerdrUnavailable("no workspace list")

        policy = {"captains": [{"name": "Captain", "worker_workspace_id": "w2"},
                               {"name": "other", "worker_workspace_id": "w3", "worker_workspace_label": "Crew"}]}
        with self.assertRaises(errors.FleetError) as caught:
            note_sender.identify("w7:p1", [seat("w7:p1", "helper", "w7")], policy, None, lambda _captain: set(),
                                 rows=captain_spaces.Rows(down))
        self.assertIn("works for no captain", str(caught.exception))
        self.assertIn("herdr workspace list unreadable", str(caught.exception))


if __name__ == "__main__":
    unittest.main()
