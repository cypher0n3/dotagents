"""Configuration checks for the approved agents folder layout draft."""

import io

from agent_fleet_test_support import lib
from fleet_config_test_support import ReaderCase
from yaml_lite_test_support import import_lib

fleet_config = import_lib("fleet_config")


class AgentsConfigTests(ReaderCase):
    def test_default_root_has_no_old_layout_fallback(self):
        (self.work / "agent_files").mkdir()
        self.assertIsNone(self.load().work_root)
        (self.work / "agents" / "coder").mkdir(parents=True)
        config = self.load(self.work / "agents" / "coder")
        self.assertEqual(config.work_root, self.work)
        self.assertEqual(config.root, "agents")
        self.assertEqual(config.home("Coder"), self.work / "agents" / "coder")

    def test_tracked_file_is_under_agents(self):
        path = self.write(self.work / "agents" / "fleet-config.yaml", "root: homes\n")
        config = self.load(path.parent)
        self.assertEqual((config.work_root, config.root), (self.work, "homes"))

    def test_old_layout_config_is_not_discovered(self):
        self.write(self.work / "agent_files" / "fleet-config.yaml", "root: old\n")
        self.assertIsNone(self.load().work_root)

    def test_user_file_wins_whole(self):
        self.user("kinds:\n  mine:\n    command: user\n")
        self.write(self.work / "agents" / "fleet-config.yaml", "root: ignored\nkinds:\n  other:\n    command: x\n")
        config = self.load()
        self.assertEqual(config.root, "agents")
        self.assertEqual(config.kinds, {"mine": {"command": "user"}})

    def test_user_agents_map_is_supported(self):
        self.user("agents:\n  coder:\n    purpose: Writes code.\n    kind: codex\n")
        self.assertIn("coder", self.load().entries)

    def test_both_tracked_names_are_refused(self):
        self.write(self.work / "agents" / "fleet-config.yaml", "")
        self.write(self.work / "agents" / "fleets.yaml", "")
        self.assert_error("fleet-config.yaml", "fleets.yaml")

    def test_both_user_names_are_refused(self):
        self.user("")
        self.write(self.xdg / "agent-fleet" / "fleets.yaml", "")
        self.assert_error("fleet-config.yaml", "fleets.yaml")

    def test_writer_refuses_existing_multi_fleet_file(self):
        path = self.write(self.work / "agents" / "fleets.yaml", "fleets: {}\n")
        config = fleet_config.FleetConfig(self.work)
        with self.assertRaisesRegex(fleet_config.FleetConfigError, "fleets.yaml exists"):
            fleet_config.writable_path(config)
        self.assertEqual(path.read_text(), "fleets: {}\n")
        self.assertFalse(path.with_name("fleet-config.yaml").exists())

    def test_explicit_file_beats_user_file(self):
        self.user("root: user\n")
        path = self.write(self.work / "agents" / "fleet-config.yaml", "root: explicit\n")
        self.assertEqual(self.load(flag=str(path)).root, "explicit")

    def test_explicit_file_skips_unselected_user_fleet_selection(self):
        self.write(self.xdg / "agent-fleet" / "fleets.yaml",
                   "fleets:\n  one:\n    agents: {}\n  two:\n    agents: {}\n")
        path = self.write(self.work / "agents" / "fleet-config.yaml", "root: agents/team\n")
        for selector in ({"flag": str(path)}, {"AGENT_FLEET_CONFIG": str(path)}):
            with self.subTest(selector=selector):
                self.assertEqual(self.load(**selector).root, "agents/team")

    def test_validate_missing_or_unreadable_root_is_a_configuration_error(self):
        self.write(self.work / "agents" / "fleet-config.yaml", "root: agents/team\nagents: {}\n")
        module = lib("fleet_agents")
        root = self.work / "agents" / "team"
        for unreadable in (False, True):
            with self.subTest(unreadable=unreadable):
                out, err = io.StringIO(), io.StringIO()
                edges = module.Io(self.env, self.work, self.base / "home", lambda: 0, out, err)
                if unreadable:
                    root.write_text("not a directory\n")
                code = module.main(["entry", "validate", "--fleet", "alpha"], edges)
                self.assertEqual(code, 1)
                self.assertIn("Error:", err.getvalue())
                self.assertIn(str(root), err.getvalue())
                self.assertNotIn("Traceback", err.getvalue())

    def test_explicit_work_root_matches_the_agent_root_case_insensitively(self):
        self.write(self.work / "Agents" / "fleet-config.yaml", "")
        config = self.load(AGENT_WORK_ROOT=str(self.work))
        self.assertEqual(config.root_dir(), self.work / "Agents")

    def test_agent_named_agents_does_not_become_a_work_root(self):
        self.write(self.work / "agents" / "fleet-config.yaml",
                   "agents:\n  agents:\n    purpose: Works.\n    kind: codex\n")
        home = self.work / "agents" / "agents"
        home.mkdir()
        config = self.load(home)
        self.assertEqual(config.work_root, self.work)
        self.assertEqual(config.infer_agent(home), "agents")

    def test_work_root_named_agents_still_selects_its_config(self):
        work = self.base / "agents"
        path = self.write(work / "agents" / "fleet-config.yaml",
                          "agents:\n  peer:\n    purpose: Works.\n    kind: codex\n")
        home = work / "agents" / "peer"
        home.mkdir()
        config = self.load(home)
        self.assertEqual((config.work_root, config.project_path), (work, path))
