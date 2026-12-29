#!/usr/bin/env python3
"""With a pane, the shared caller resolver may confirm the seat but never swap or widen its identity."""

import io as stringio
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from agent_fleet_test_support import lib


class PermitSourceTests(unittest.TestCase):
    """AGENT_FLEET_AGENT and the agent folder must agree with the pane's seat, or the action is refused."""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.work = self.home / "work"
        for name in ("captain", "coder"):
            (self.work / "agents" / name).mkdir(parents=True)
        (self.work / "agents" / "fleet-config.yaml").write_text(
            "agents:\n  captain:\n    purpose: Captains.\n    kind: pi\n"
            "  coder:\n    purpose: Code.\n    kind: pi\n", encoding="utf-8")
        self.cwd = self.home / "elsewhere"
        self.cwd.mkdir()

    def io(self, cwd: Path | None = None, **env: str) -> SimpleNamespace:
        """Return a caller with the fleet work root, a pane, and the extra environment given."""
        return SimpleNamespace(
            env={"XDG_CONFIG_HOME": str(self.home / "cfg"), "AGENT_WORK_ROOT": str(self.work),
                 "HERDR_PANE_ID": "w1:p1", **env},
            cwd=cwd or self.cwd, home=self.home)

    def test_env_naming_another_agent_than_the_seat_is_refused(self) -> None:
        seat = SimpleNamespace(name="captain", pane="w1:p1")
        target = SimpleNamespace(name="coder", entry={})
        with self.assertRaises(lib("errors").FleetError) as caught:
            lib("agent_permit").caller(self.io(AGENT_FLEET_AGENT="coder"), target, [seat], "alpha", action="stop")
        message = str(caught.exception)
        self.assertIn("the caller sources disagree", message)
        self.assertIn("AGENT_FLEET_AGENT: coder", message)
        self.assertIn("herdr pane w1:p1: captain", message)

    def test_the_agent_folder_naming_another_agent_than_the_seat_is_refused(self) -> None:
        seat = SimpleNamespace(name="captain", pane="w1:p1")
        target = SimpleNamespace(name="captain", entry={})
        io = self.io(cwd=self.work / "agents" / "coder")
        with self.assertRaises(lib("errors").FleetError) as caught:
            lib("agent_permit").caller(io, target, [seat], "alpha", action="stop")
        message = str(caught.exception)
        self.assertIn("the caller sources disagree", message)
        self.assertIn("agent folder: coder", message)
        self.assertIn("herdr pane w1:p1: captain", message)

    def test_env_agreeing_with_the_seat_keeps_the_seat(self) -> None:
        seat = SimpleNamespace(name="captain", pane="w1:p1")
        actor = lib("agent_permit").authorized(self.io(AGENT_FLEET_AGENT="Captain"), [seat], "alpha", "coder",
                                               action="stop", captains_allowed=lambda captains: ["captain"])
        self.assertEqual(actor, "captain")

    def test_env_cannot_stand_in_for_a_seat_missing_from_the_agents_map(self) -> None:
        seat = SimpleNamespace(name="stranger", pane="w1:p1")
        with self.assertRaises(lib("errors").FleetError) as caught:
            lib("agent_permit").authorized(self.io(AGENT_FLEET_AGENT="captain"), [seat], "alpha", "coder",
                                           action="stop", captains_allowed=lambda captains: ["captain"])
        message = str(caught.exception)
        self.assertIn("caller pane is seat 'stranger'", message)
        self.assertIn("AGENT_FLEET_AGENT names 'captain'", message)

    def test_a_skipped_source_leaves_a_note_and_the_seat_acts(self) -> None:
        seat = SimpleNamespace(name="captain", pane="w1:p1")
        caller_io = self.io(AGENT_FLEET_AGENT="ghost")
        caller_io.err = stringio.StringIO()
        actor = lib("agent_permit").authorized(caller_io, [seat], "alpha", "coder", action="stop",
                                               captains_allowed=lambda captains: ["captain"])
        self.assertEqual(actor, "captain")
        self.assertIn("AGENT_FLEET_AGENT names 'ghost', which is not in the agents map; skipped",
                      caller_io.err.getvalue())

    def test_no_pane_is_still_the_operator(self) -> None:
        io = self.io(AGENT_FLEET_AGENT="coder")
        io.env.pop("HERDR_PANE_ID")
        seat = SimpleNamespace(name="captain", pane="w1:p1")
        target = SimpleNamespace(name="coder", entry={})
        self.assertEqual(lib("agent_permit").caller(io, target, [seat], "alpha", action="stop"), "operator")


if __name__ == "__main__":
    unittest.main()
