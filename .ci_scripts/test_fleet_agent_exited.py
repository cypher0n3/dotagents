#!/usr/bin/env python3
"""Native foreground proof takes precedence over cached agent-kind rows."""

from __future__ import annotations

import json
import time
from io import StringIO

from agent_fleet_test_support import lib
from fleet_agent_real_support import NOW, RealRunCase, fleet_agents

agent_live = lib("agent_live")
herdr = lib("herdr")


class ExitedAgentTests(RealRunCase):
    """Arrange actual exits and disappearing panes between genuine dependency reads."""

    def coder(self) -> str:
        """Start and observe the inert native Codex fixture before changing it."""
        pane = self.start(kind="codex", name="Coder", session="native-session")
        self.refresh_stub("codex")
        return pane

    def lookup(self, run=None):
        """Run the production lookup, forwarding actual replies from the private server."""
        io = fleet_agents.Io(env=self.env, cwd=self.work, home=self.home, now=lambda: NOW,
                             out=StringIO(), err=StringIO(), herdr_run=run or self.real_herdr)
        return agent_live.seats(io, {})

    def test_a_known_kind_that_exits_after_the_list_is_down(self) -> None:
        pane = self.coder()
        exited = []

        def exit_after_list(argv):
            result = self.real_herdr(argv)
            if argv == ["agent", "list"] and not exited:
                row = next(row for row in json.loads(result)["result"]["agents"] if row["pane_id"] == pane)
                self.assertEqual(row["agent"], "codex")
                self.session.command(["pane", "send-text", pane, "/quit"])
                self.session.command(["pane", "send-keys", pane, "Enter"])
                deadline = time.monotonic() + 5
                while True:
                    process = json.loads(self.session.command(
                        ["pane", "process-info", "--pane", pane]))["result"]["process_info"]
                    if process["shell_pid"] == process["foreground_process_group_id"]:
                        exited.append(process)
                        break
                    self.assertLess(time.monotonic(), deadline)
                    time.sleep(0.05)
                # Forward the unchanged real row after a real between-reads exit; no metadata is fabricated.
            return result

        found = self.lookup(exit_after_list)
        self.assertTrue(exited)
        self.assertFalse(any(seat.pane == pane for seat in found))

    def test_a_known_kind_with_an_actual_foreground_process_stays_live(self) -> None:
        pane = self.coder()
        process = json.loads(self.session.command(
            ["pane", "process-info", "--pane", pane]))["result"]["process_info"]
        self.assertNotEqual(process["shell_pid"], process["foreground_process_group_id"])
        self.assertTrue(any(seat.pane == pane and seat.kind == "codex" for seat in self.lookup()))

    def test_a_real_process_read_failure_keeps_the_reported_seat(self) -> None:
        pane = self.coder()
        closed, unreadable = [], []

        def close_after_panes(argv):
            try:
                result = self.real_herdr(argv)
            except herdr.HerdrUnavailable:
                if argv == ["pane", "process-info", "--pane", pane]:
                    unreadable.append(pane)
                raise
            if argv == ["pane", "list"] and not closed:
                self.assertTrue(any(row["pane_id"] == pane for row in json.loads(result)["result"]["panes"]))
                self.session.command(["pane", "close", pane])
                closed.append(pane)
                # Keep the actual pane-list snapshot while the next real process-info fails on the closed pane.
            return result

        found = self.lookup(close_after_panes)
        self.assertEqual(closed, [pane])
        self.assertEqual(unreadable, [pane])
        self.assertTrue(any(seat.pane == pane and seat.kind == "codex" for seat in found))
        self.assertFalse(any(row["pane_id"] == pane for row in self.rows("pane")))
