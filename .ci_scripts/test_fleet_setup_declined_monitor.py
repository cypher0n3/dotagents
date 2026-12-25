#!/usr/bin/env python3
"""Tests for the setup check's declined fleet monitor (R-SETUP-012)."""

from __future__ import annotations

import unittest

from agent_fleet_setup_support import CONFIG, World, findings, item
from scratch_env import make_temp_dir


class DeclinedMonitorTests(unittest.TestCase):
    def setUp(self) -> None:
        self.world = World(make_temp_dir(self))

    def test_declined_monitor_is_not_reported_until_the_setting_is_removed(self) -> None:
        self.world.units = {"is-enabled": "disabled", "is-active": "inactive", "verify": "Found ordering cycle on x"}
        self.world.write_config(CONFIG + "setup:\n  fleet_monitor: declined\n")
        code, document, _, _ = self.world.run("--fleet", "demo")
        self.assertEqual((code, findings(document)), (0, []))
        self.assertIn("declined", item(document, "daemon", "fleet-monitor")["detail"])
        self.world.write_config(CONFIG)
        code, document, _, _ = self.world.run("--fleet", "demo")
        entry = item(document, "daemon", "fleet-monitor")
        self.assertEqual((code, entry["status"]), (3, "missing"))
        self.assertIn("setup.fleet_monitor: declined", entry["step"]["options"]["C"])


if __name__ == "__main__":
    unittest.main()
