#!/usr/bin/env python3
"""Backend Capacity, Seats With No Entry: which fleet holds a live seat that no fleet names (R-FLEET-220)."""

from __future__ import annotations

import unittest

from agent_fleet_test_support import lib

herdr = lib("herdr")
seat_owner = lib("seat_owner")


def seat(pane: str, name: str) -> object:
    """Return a live idle pi seat in the workspace its pane names."""
    return herdr.Seat(pane=pane, name=name, kind="pi", state="idle", workspace=pane.split(":")[0], session="")


def facts(name: str, names: tuple[str, ...] = (), panes: tuple[str, ...] = ()) -> object:
    """Return one fleet's names and scoped panes."""
    return seat_owner.FleetFacts(name, frozenset(names), frozenset(panes))


class PlaceTests(unittest.TestCase):
    def test_named_or_scoped_seats_are_never_placed(self) -> None:
        live = [seat("w1:p1", "Coder"), seat("w2:p1", "watched")]
        found = seat_owner.place([facts("alpha", ("coder",), ("w2:p1",)), facts("beta")], live)
        self.assertEqual((found.placed, found.unattributed), ({}, []))

    def test_the_only_fleet_holds_every_unnamed_seat(self) -> None:
        live = [seat("w9:p1", "temp")]
        found = seat_owner.place([facts("alpha")], live)
        self.assertEqual([item.name for item in found.placed["alpha"]], ["temp"])
        self.assertEqual(found.unattributed, [])

    def test_the_fleet_of_the_workspace_neighbours_holds_the_seat(self) -> None:
        live = [seat("w3:p1", "lead"), seat("w3:p2", "temp"), seat("w4:p1", "scoped"), seat("w4:p2", "temp2")]
        found = seat_owner.place([facts("alpha", ("lead",)), facts("beta", panes=("w4:p1",))], live)
        self.assertEqual({fleet: [item.name for item in seats] for fleet, seats in found.placed.items()},
                         {"alpha": ["temp"], "beta": ["temp2"]})

    def test_no_or_several_neighbour_fleets_leave_the_seat_unattributed(self) -> None:
        live = [seat("w5:p1", "alone"), seat("w6:p1", "lead-a"), seat("w6:p2", "lead-b"), seat("w6:p3", "temp")]
        found = seat_owner.place([facts("alpha", ("lead-a",)), facts("beta", ("lead-b",))], live)
        self.assertEqual(found.placed, {})
        self.assertEqual([item.name for item in found.unattributed], ["alone", "temp"])

    def test_no_fleet_leaves_every_seat_unattributed(self) -> None:
        found = seat_owner.place([], [seat("w1:p1", "temp")])
        self.assertEqual([item.name for item in found.unattributed], ["temp"])


if __name__ == "__main__":
    unittest.main()
