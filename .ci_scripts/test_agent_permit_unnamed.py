"""An unnamed caller seat is told how to name itself, not refused as the wrong agent."""

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from agent_fleet_test_support import lib


class UnnamedCallerTests(unittest.TestCase):
    """The permit guard names the fix when it cannot identify the caller."""

    def test_an_unnamed_caller_gets_the_rename_command(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            env = {"XDG_CONFIG_HOME": str(home / "cfg"), "HERDR_PANE_ID": "w1:p1"}
            io = SimpleNamespace(env=env, home=home)
            target = SimpleNamespace(name="coder", entry={})
            seat = SimpleNamespace(name="", pane="w1:p1")
            with self.assertRaises(lib("errors").FleetError) as caught:
                lib("agent_permit").caller(io, target, [seat], "alpha", action="relaunch")
            message = str(caught.exception)
            self.assertIn("caller pane w1:p1 has no herdr agent name", message)
            self.assertIn("herdr agent rename w1:p1 <your agent name>", message)
            self.assertNotIn("only", message)


if __name__ == "__main__":
    unittest.main()
