"""Setup uses the shared folder walk and configuration discovery."""

from agent_fleet_test_support import lib
from test_agents_layout_config import fleet_config
from fleet_config_test_support import ReaderCase


class SetupLayoutTests(ReaderCase):
    def test_setup_rejects_duplicate_peer_names_through_shared_walk(self):
        for lane in ("builders", "reviewers"):
            (self.work / "agents" / f"+{lane}" / "peer").mkdir(parents=True)
        with self.assertRaisesRegex(fleet_config.FleetConfigError, "duplicate agent folders"):
            lib("setup_layout").layout_for(self.work)

    def test_shared_places_report_both_names_and_old_paths(self):
        single = self.write(self.work / "agents" / "fleet-config.yaml", "")
        multiple = self.write(self.work / "agents" / "fleets.yaml", "")
        old = self.write(self.work / "fleet-config.yaml", "")
        places = fleet_config.config_places(self.env, self.work)
        self.assertEqual(places.tracked, (single, multiple))
        self.assertEqual(places.old, (old,))
        self.assertEqual(lib("setup_layout").config_places(self.env, self.work), places)

    def test_multi_fleet_file_is_selected_by_name(self):
        path = self.write(self.work / "agents" / "fleets.yaml",
                          "fleets:\n  demo:\n    agents:\n      peer:\n        purpose: Builds.\n"
                          "        kind: codex\n  other:\n    agents: {}\n")
        config = self.load(FLEET_MONITOR_FLEET="demo")
        self.assertEqual(config.project_path, path)
        self.assertIn("peer", config.entries)
        self.assert_error("pass --fleet", "demo", "other")

    def test_user_multi_fleet_wins_over_tracked_single(self):
        self.write(self.xdg / "agent-fleet" / "fleets.yaml", "fleets:\n  demo:\n    kinds: {}\n")
        self.write(self.work / "agents" / "fleet-config.yaml", "root: ignored\n")
        self.assertEqual(self.load().root, "agents")

    def test_root_level_tracked_config_is_not_read(self):
        self.write(self.work / "fleet-config.yaml", "root: old\n")
        self.assertIsNone(self.load().work_root)

    def test_nearest_agent_root_wins_over_a_parent_config(self):
        self.write(self.work / "agents" / "fleet-config.yaml", "")
        inner = self.work / "nested"
        (inner / "agents" / "peer").mkdir(parents=True)
        self.assertEqual(self.load(inner / "agents" / "peer").work_root, inner)

    def test_explicit_fleet_flag_selects_multi_fleet_entries(self):
        import io
        module = lib("fleet_agents")
        self.write(self.work / "agents" / "fleets.yaml",
                   "fleets:\n  demo:\n    agents:\n      peer:\n        purpose: Builds.\n"
                   "        kind: codex\n  other:\n    agents: {}\n")
        out, err = io.StringIO(), io.StringIO()
        edges = module.Io(self.env, self.work, self.base / "home", lambda: 0, out, err)
        code = module.main(["entry", "show", "peer", "--fleet", "demo"], edges)
        self.assertEqual(code, 0, err.getvalue())
        self.assertIn("peer:", out.getvalue())

    def test_setup_uses_the_same_document_schema_as_the_loader(self):
        import io
        config = lib("setup_config")
        report = lib("setup_report").Report()
        self.write(self.work / "agents" / "fleet-config.yaml",
                   'root: agents\nlayout:\n  inbox: "{root}/{name}/_inbox/"\nagents: {}\n')
        config.check_config(self.env, self.work, named=None, fleet=None, report=report, err=io.StringIO())
        self.assertFalse(any(item["id"] == "schema" for item in report.items), report.items)

    def test_setup_reports_invalid_agent_entry_fields(self):
        import io
        config = lib("setup_config")
        report = lib("setup_report").Report()
        self.write(self.work / "agents" / "fleet-config.yaml",
                   "agents:\n  peer:\n    purpose: Builds.\n    kind: codex\n    count: 2\n")
        config.check_config(self.env, self.work, named=None, fleet=None, report=report, err=io.StringIO())
        self.assertTrue(any(item["id"] == "schema" for item in report.items), report.items)

    def test_multi_fleet_mutation_preserves_other_fleets_and_creates_no_counterpart(self):
        import io
        from yaml_lite_test_support import import_lib
        yaml_lite = import_lib("yaml_lite")
        module = lib("fleet_agents")
        path = self.write(self.work / "agents" / "fleets.yaml",
                          "fleets:\n  demo:\n    agents:\n      peer:\n        purpose: Builds.\n"
                          "        kind: codex\n  other:\n    agents: {}\n")
        (self.work / "agents" / "peer").mkdir()
        before = yaml_lite.load(path)["fleets"]["other"]
        out, err = io.StringIO(), io.StringIO()
        edges = module.Io(self.env, self.work, self.base / "home", lambda: 0, out, err)
        code = module.main(["entry", "set", "peer", "purpose", "Updated.", "--fleet", "demo"], edges)
        self.assertEqual(code, 0, err.getvalue())
        document = yaml_lite.load(path)
        self.assertEqual(document["fleets"]["demo"]["agents"]["peer"]["purpose"], "Updated.")
        self.assertEqual(document["fleets"]["other"], before)
        self.assertFalse(path.with_name("fleet-config.yaml").exists())
