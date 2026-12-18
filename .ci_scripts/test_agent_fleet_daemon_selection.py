"""Daemon fleet selection regressions (fleet-config.md, Discovery and Precedence)."""

import copy

from agent_fleet_test_support import agent
from test_agent_fleet_daemon import DaemonCase, yamlio


class FleetSelectionTests(DaemonCase):
    def multiple_fleets(self, names=("alpha", "beta")):
        """Install distinct per-user fleet layouts and return the file and original mappings."""
        path = self.registry_file.parent / "fleets.yaml"
        fleets = {name: {"root": f"agents/{name}", "agents": {"captain": {"purpose": "Leads.", "kind": "pi"}}}
                  for name in names}
        path.write_text(yamlio.dump_yaml({"fleets": fleets}), encoding="utf-8")
        data = self.root / "agents/alpha/_data"
        data.mkdir(parents=True, exist_ok=True)
        (data / "todos.yaml").write_text("todos: []\n", encoding="utf-8")
        self.world.agents.append(agent("w1:p3", "Juniper"))
        self.world.tails["w1:p3"] = "ready"
        return path, copy.deepcopy(fleets)

    def test_flag_selects_registration_and_paths_with_absent_or_conflicting_env(self):
        for selector in (None, "beta"):
            with self.subTest(selector=selector):
                path, original = self.multiple_fleets()
                if selector is None:
                    self.world.env.pop("FLEET_MONITOR_FLEET", None)
                else:
                    self.world.env["FLEET_MONITOR_FLEET"] = selector
                code, err = self.run_ticks()
                self.assertEqual(code, 0, err)
                fleets = yamlio.plain(yamlio.load_mapping(path))["fleets"]
                self.assertIn("Juniper", fleets["alpha"]["agents"])
                self.assertEqual(fleets["beta"], original["beta"])
                self.assertTrue((self.root / "agents/alpha/juniper/_inbox/read").is_dir())
                self.assertFalse((self.root / "agents/beta").exists())
                self.assertFalse(any(entry["decision"] == "error" for entry in self.log()), self.log())

    def test_unselectable_multi_fleet_config_is_an_error(self):
        path, original = self.multiple_fleets(("beta", "gamma"))
        code, err = self.run_ticks()
        self.assertNotEqual(code, 0)
        self.assertIn("Error:", err)
        self.assertIn("alpha", err)
        self.assertEqual(yamlio.plain(yamlio.load_mapping(path))["fleets"], original)
