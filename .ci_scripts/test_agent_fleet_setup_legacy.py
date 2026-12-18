"""Setup legacy discovery regressions (R-FLEET-071)."""

import tempfile
import unittest
from pathlib import Path

from test_agent_fleet_setup_check import CONFIG, World


class LegacyDiscoveryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.world = World(Path(self.temp.name))

    def test_discovered_legacy_files_are_refused_before_repairs_or_registration(self) -> None:
        for root, legacy in (("agents", "agent-kinds.yaml"),
                             ("agents", "agents/agent-kinds.yaml"),
                             ("agents/team", "agents/team/agent-kinds.yaml")):
            for flags in ((), ("--dry-run",)):
                with self.subTest(root=root, legacy=legacy, flags=flags):
                    config = self.world.write_config(CONFIG + f"root: {root}\n")
                    old = self.world.write_config("agent_kinds: {}\n", legacy)
                    before = {path: path.read_bytes() if path.is_file() else None
                              for path in self.world.base.rglob("*")}
                    code, document, _, err = self.world.run("--fleet", "demo", *flags)
                    self.assertEqual((code, document), (1, {}), err)
                    self.assertIn("Error: legacy", err)
                    self.assertIn(str(old), err)
                    self.assertIn("move its agent_kinds map into kinds in fleet-config.yaml", err)
                    self.assertEqual({path: path.read_bytes() if path.is_file() else None
                                      for path in self.world.base.rglob("*")}, before)
                    old.unlink()
                    config.write_text(CONFIG, encoding="utf-8")
