"""Contract: daemon pointers retain the standard agent header."""

from __future__ import annotations

import unittest

from agent_fleet_test_support import lib
from herdr_test_support import message

sender = lib("sender")


def headed(line: str) -> str:
    """Format the line as the daemon's gate sends it: external caller, name fleet-monitor@alpha, standard header."""
    return message.format_message(line, f"{sender.ROLE}@alpha", None, False, False, external=True)


class DaemonPingContractTests(unittest.TestCase):
    """The daemon's ping helpers and herdr's headed rule agree, so a ping is never refused with exit 2."""

    def test_wake_ping_passes_the_headed_rule(self) -> None:
        for path, reasons in (("agents/captain/_inbox/20261213T120000-wake.md", ["idle"]),
                              ("/home/op/My Fleets/agents/captain/_inbox/w.md", ["idle", "stale"])):
            line = sender.wake_ping(path, reasons)
            with self.subTest(line=line):
                self.assertEqual(headed(line), "[agent fleet-monitor@alpha@ext, not operator] " + line)

    def test_report_ping_passes_the_headed_rule(self) -> None:
        for path in ("/srv/fleet/agents/coord/_inbox/no-idle-captain.md", "/home/op/My Fleets/coord inbox/r.md"):
            line = sender.report_ping(path)
            with self.subTest(line=line):
                self.assertEqual(headed(line), "[agent fleet-monitor@alpha@ext, not operator] " + line)


if __name__ == "__main__":
    unittest.main()
