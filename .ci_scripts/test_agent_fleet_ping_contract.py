"""Contract: every headerless line the leader-wake daemon sends passes herdr_send's --no-header rule."""

from __future__ import annotations

import unittest

from agent_fleet_test_support import lib
from herdr_test_support import message

sender = lib("sender")


def headerless(line: str) -> str:
    """Format the line as the daemon's gate sends it: external caller, role leader-wake, no header."""
    return message.format_message(line, sender.ROLE, None, False, True, external=True)


class DaemonPingContractTests(unittest.TestCase):
    """The daemon's ping helpers and herdr's headerless rule agree, so a ping is never refused with exit 2."""

    def test_wake_ping_passes_the_headerless_rule(self) -> None:
        for path, reasons in (("agent_files/_inbox/lead/20261213T120000-wake.md", ["idle"]),
                              ("/home/op/My Fleets/agent_files/_inbox/lead/w.md", ["idle", "stale"])):
            line = sender.wake_ping(path, reasons)
            with self.subTest(line=line):
                self.assertEqual(headerless(line), line)

    def test_report_ping_passes_the_headerless_rule(self) -> None:
        for path in ("/srv/fleet/agent_files/_inbox/coord/no-idle-lead.md", "/home/op/My Fleets/coord inbox/r.md"):
            line = sender.report_ping(path)
            with self.subTest(line=line):
                self.assertEqual(headerless(line), line)


if __name__ == "__main__":
    unittest.main()
