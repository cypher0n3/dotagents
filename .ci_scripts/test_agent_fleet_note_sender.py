#!/usr/bin/env python3
"""Tests for who may send an agent note (R-FLEET-164)."""

from __future__ import annotations

import unittest

from agent_fleet_test_support import lib

note_sender = lib("note_sender")
herdr = lib("herdr")
errors = lib("errors")

POLICY = {"leads": [{"name": "Lead", "worker_workspace_id": "w2"}, {"name": "other", "worker_workspace_id": "w3"}]}


def seat(pane: str, name: str, workspace: str = "w1") -> object:
    return herdr.Seat(pane=pane, name=name, kind="claude", state="idle", workspace=workspace, session="")


SEATS = [seat("w1:p1", "lead"), seat("w1:p2", "coord"), seat("w2:p1", "coder", "w2"), seat("w9:p1", "stray", "w9")]


class IdentifyTests(unittest.TestCase):
    def identify(self, pane: str, keys: set[str] | None = None, policy: dict | None = None):
        asked: list[str] = []

        def open_keys(lead: dict) -> set[str]:
            asked.append(lead["name"])
            return keys or set()

        sender = note_sender.identify(pane, SEATS, policy or POLICY, "Coord", open_keys)
        return sender, asked

    def refused(self, pane: str, keys: set[str] | None = None, policy: dict | None = None) -> str:
        with self.assertRaises(errors.FleetError) as caught:
            self.identify(pane, keys, policy)
        self.assertTrue(str(caught.exception).startswith(note_sender.REFUSED), caught.exception)
        return str(caught.exception)

    def test_a_lead_sends_under_its_policy_name(self) -> None:
        sender, asked = self.identify("w1:p1")
        self.assertEqual(sender, note_sender.Sender("Lead", "lead", POLICY["leads"][0]))
        self.assertEqual(asked, [])

    def test_the_coordinator_sends_to_the_first_lead_s_log(self) -> None:
        sender, _ = self.identify("w1:p2")
        self.assertEqual(sender, note_sender.Sender("Coord", "coordinator", POLICY["leads"][0]))

    def test_no_pane_or_an_unknown_pane_is_refused(self) -> None:
        self.assertIn("HERDR_PANE_ID is unset", self.refused(""))
        self.assertIn("pane w5:p5 is not a live agent", self.refused("w5:p5"))

    def test_a_coder_is_refused_while_its_lead_is_fine(self) -> None:
        self.assertIn("its lead Lead missing or hung", self.refused("w2:p1", {"no-idle:other", "lead-missing:x"}))

    def test_a_coder_sends_while_its_lead_is_missing_or_hung(self) -> None:
        for keys, state in (({"lead-missing:Lead"}, "missing"), ({"lead-missing:Lead:2"}, "missing"),
                            ({"no-idle:Lead"}, "hung")):
            with self.subTest(keys=keys):
                sender, asked = self.identify("w2:p1", keys)
                self.assertEqual(sender, note_sender.Sender("coder", "coder", POLICY["leads"][0],
                                                            f"Lead: Lead is {state}"))
                self.assertEqual(asked, ["Lead"])

    def test_a_seat_outside_every_lead_s_workspace_is_refused_in_a_multi_lead_fleet(self) -> None:
        self.assertIn("stray works for no lead", self.refused("w9:p1", {"no-idle:Lead"}))

    def test_in_a_one_lead_fleet_every_other_seat_is_that_lead_s_coder(self) -> None:
        policy = {"leads": [POLICY["leads"][0]]}
        sender, _ = self.identify("w9:p1", {"no-idle:Lead"}, policy)
        self.assertEqual((sender.name, sender.role, sender.lead_line), ("stray", "coder", "Lead: Lead is hung"))


if __name__ == "__main__":
    unittest.main()
