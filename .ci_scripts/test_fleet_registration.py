"""Detected persistent agents are registered only in the selected fleet (R-FLEET-172)."""

import importlib
import io
import json
import unittest
from types import SimpleNamespace
from unittest import mock

from agent_fleet_test_support import FakeHerdrRun, agent, agent_list_json, lib
from agent_fleet_setup_support import World, item
from fleet_daemon_test_support import DaemonCase
from fleet_config_test_support import ReaderCase
from yaml_lite_test_support import import_lib
from scratch_env import make_temp_dir

yaml_lite = import_lib("yaml_lite")
fleet_config = import_lib("fleet_config")


def detected(name="Juniper", kind="codex", workspace="w1"):
    """Return one live Herdr record without relying on a local server."""
    return {"name": name, "agent": kind, "workspace_id": workspace, "pane_id": "w1:p2"}


class RegistrationTests(ReaderCase):
    def setUp(self):
        super().setUp()
        self.path = self.write(self.work / "agents" / "fleet-config.yaml",
                               "agents:\n  Coder:\n    purpose: Builds.\n    kind: codex\n")
        self.notes = io.StringIO()

    def register(self, rows, config=None, dry_run=False):
        module = importlib.import_module("fleet_config.registration")
        return module.register(config or self.load(), rows, {"w1"}, self.notes, dry_run=dry_run)

    def test_named_agent_is_added_and_its_paths_are_completed(self):
        config = self.register([detected()])
        entry = yaml_lite.load(self.path)["agents"]["Juniper"]
        self.assertEqual(entry, {"purpose": "Detected codex agent.", "kind": "codex", "lifetime": "persistent"})
        self.assertNotIn("role", entry)
        inbox = self.work / "agents" / "juniper" / "_inbox"
        self.assertTrue((inbox / "read").is_dir())
        self.assertEqual((inbox / ".gitignore").read_text(), "*\n")
        self.assertIn("Juniper", config.entries)
        self.assertIn("Note: added detected agent Juniper", self.notes.getvalue())

    def test_empty_selected_configuration_accepts_registration(self):
        self.path.write_text("")
        self.register([detected()])
        self.assertIn("Juniper", yaml_lite.load(self.path)["agents"])

    def test_missing_custom_root_is_created_for_a_new_known_agent(self):
        self.path.write_text("root: agents/team\nagents: {}\n")
        config = self.register([detected()])
        inbox = self.work / "agents" / "team" / "juniper" / "_inbox"
        self.assertTrue((inbox / "read").is_dir())
        self.assertEqual((inbox / ".gitignore").read_text(), "*\n")
        self.assertEqual(config.root, "agents/team")

    def test_non_directory_custom_root_is_refused_before_map_write(self):
        self.path.write_text("root: agents/team\nagents: {}\n")
        root = self.work / "agents" / "team"
        root.write_text("not a directory\n")
        before = self.path.read_bytes()
        with self.assertRaises(fleet_config.FleetConfigError):
            self.register([detected()])
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(root.read_text(), "not a directory\n")

    def test_registration_accepts_a_declared_lane_peer_with_no_home(self):
        self.path.write_text("agents:\n  peer:\n    purpose: Builds.\n    kind: codex\n    lane: builders\n")
        before = self.path.read_bytes()
        self.register([detected()], dry_run=True)
        self.assertEqual(self.path.read_bytes(), before)
        self.assertFalse((self.work / "agents" / "+builders").exists())
        self.assertFalse((self.work / "agents" / "juniper").exists())
        config = self.register([detected()])
        self.assertIn("Juniper", config.entries)
        self.assertTrue((self.work / "agents" / "juniper" / "_inbox" / "read").is_dir())

    def test_uncreated_declared_lane_still_refuses_a_colliding_new_name(self):
        self.path.write_text("agents:\n  peer:\n    purpose: Builds.\n    kind: codex\n    lane: builders\n")
        before = self.path.read_bytes()
        for dry_run in (True, False):
            with self.subTest(dry_run=dry_run), self.assertRaisesRegex(
                    fleet_config.FleetConfigError, "lane 'builders'.*agent 'builders'"):
                self.register([detected("builders")], dry_run=dry_run)
            self.assertEqual(self.path.read_bytes(), before)
            self.assertFalse((self.work / "agents" / "builders").exists())
            self.assertFalse((self.work / "agents" / "+builders").exists())

    def test_uncreated_declared_lane_still_checks_dispatcher_and_role_groups(self):
        for key, first, second in (("captain", "captain", "other"), ("role", "builder", "reviewer")):
            with self.subTest(key=key):
                self.path.write_text(yaml_lite.dumps({"agents": {
                    "peer": {"purpose": "Builds.", "kind": "codex", "lane": "builders", key: first},
                    "other": {"purpose": "Builds.", "kind": "codex", "lane": "BUILDERS", key: second}}}))
                before = self.path.read_bytes()
                with self.assertRaisesRegex(fleet_config.FleetConfigError, f"peers must share the same {key}"):
                    self.register([detected()])
                self.assertEqual(self.path.read_bytes(), before)
                self.assertFalse((self.work / "agents" / "juniper").exists())

    def test_existing_case_variant_is_not_added_or_changed(self):
        before = self.path.read_bytes()
        self.register([detected("cOdEr")])
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(self.notes.getvalue(), "")

    def test_ephemeral_pattern_and_workspace_are_closed(self):
        rows = [detected("codex-t42"), detected("CODEX-Unit_2-a"), detected("codex-" + "u" * 50),
                detected("outside", workspace="w2"),
                detected(""), detected("coder-t42")]
        self.register(rows)
        self.assertEqual(set(yaml_lite.load(self.path)["agents"]), {"Coder", "coder-t42"})
        self.assertFalse((self.work / "agents" / "codex-t42").exists())
        self.assertFalse((self.work / "agents" / "outside").exists())

    def test_absent_selected_file_creates_nothing(self):
        self.path.unlink()
        config = self.load()
        before = set(self.work.rglob("*"))
        self.register([detected()], config)
        self.assertEqual(set(self.work.rglob("*")), before)
        self.assertEqual(self.notes.getvalue(), "")

    def test_dry_run_creates_nothing(self):
        before = self.path.read_bytes()
        config = self.register([detected()], dry_run=True)
        self.assertEqual(self.path.read_bytes(), before)
        self.assertNotIn("Juniper", config.entries)
        self.assertFalse((self.work / "agents" / "juniper").exists())
        self.assertIn("Note: would add detected agent Juniper", self.notes.getvalue())

    def test_multi_fleet_write_keeps_other_fleet_and_selected_user_file(self):
        user = self.write(self.xdg / "agent-fleet" / "fleets.yaml",
                          "fleets:\n  one:\n    agents: {}\n  two:\n    root: agents/team\n    agents: {}\n")
        before = self.path.read_bytes()
        config = self.load(FLEET_MONITOR_FLEET="one")
        other = yaml_lite.load(user)["fleets"]["two"]
        self.register([detected()], config)
        data = yaml_lite.load(user)
        self.assertIn("Juniper", data["fleets"]["one"]["agents"])
        self.assertEqual(data["fleets"]["two"], other)
        self.assertEqual(self.path.read_bytes(), before)

    def test_stale_configuration_keeps_another_registration(self):
        stale = self.load()
        self.register([detected("Juniper")], stale)
        self.register([detected("Oak")], stale)
        self.assertEqual(set(yaml_lite.load(self.path)["agents"]), {"Coder", "Juniper", "Oak"})

    def test_invalid_selected_configuration_is_refused_without_repair_writes(self):
        stale = self.load()
        self.path.write_text("agents: [\n")
        before = self.path.read_bytes()
        with self.assertRaises(fleet_config.FleetConfigError):
            self.register([detected()], stale)
        self.assertEqual(self.path.read_bytes(), before)
        self.assertFalse((self.work / "agents" / "juniper").exists())

    def test_escaping_detected_home_is_refused_before_the_map_write(self):
        outside = self.base / "outside"
        outside.mkdir()
        (self.work / "agents" / "juniper").symlink_to(outside, target_is_directory=True)
        before = self.path.read_bytes()
        with self.assertRaisesRegex(fleet_config.FleetConfigError, "outside"):
            self.register([detected()])
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(list(outside.iterdir()), [])

    def test_workspace_label_resolution_is_case_insensitive(self):
        client = mock.Mock()
        client.workspaces.return_value = [{"workspace_id": "w1", "label": "demo"}]
        module = lib("detected_agents")
        config = module.sync(self.load(), [detected()], env=self.env, fleet="DEMO", herdr=client,
                             notes=self.notes)
        self.assertIn("Juniper", config.entries)

    def test_selected_fleet_ignores_another_fleets_caller_workspace(self):
        self.path.unlink()
        path = self.write(self.work / "agents" / "fleets.yaml",
                          "fleets:\n  one:\n    agents: {}\n  two:\n    agents: {}\n")
        config = self.load(FLEET_MONITOR_FLEET="two")
        client = mock.Mock()
        client.workspaces.return_value = [{"workspace_id": "w1", "label": "one"},
                                          {"workspace_id": "w2", "label": "two"}]
        rows = [detected("WrongFleet", workspace="w1"), detected("RightFleet", workspace="w2")]
        lib("detected_agents").sync(config, rows, env={**self.env, "HERDR_WORKSPACE_ID": "w1"},
                                    fleet="two", herdr=client, notes=self.notes)
        agents = yaml_lite.load(path)["fleets"]["two"]["agents"]
        self.assertEqual(set(agents), {"RightFleet"})
        self.assertEqual(yaml_lite.load(path)["fleets"]["one"]["agents"], {})
        self.assertFalse((self.work / "agents" / "wrongfleet").exists())

    def test_lane_name_collision_is_refused_before_map_or_home_creation(self):
        self.path.write_text("agents:\n  peer:\n    purpose: Builds.\n    kind: codex\n")
        (self.work / "agents" / "+builders" / "peer").mkdir(parents=True)
        before = self.path.read_bytes()
        for dry_run in (True, False):
            with self.subTest(dry_run=dry_run), self.assertRaisesRegex(
                    fleet_config.FleetConfigError, "lane 'builders'.*agent 'builders'"):
                self.register([detected("builders")], dry_run=dry_run)
            self.assertEqual(self.path.read_bytes(), before)
            self.assertFalse((self.work / "agents" / "builders").exists())

    def test_ephemeral_live_names_still_refuse_case_collisions(self):
        before = self.path.read_bytes()
        rows = [detected("codex-u1"), detected("CODEX-U1")]
        with self.assertRaisesRegex(fleet_config.FleetConfigError, "codex-u1.*CODEX-U1"):
            self.register(rows)
        self.assertEqual(self.path.read_bytes(), before)
        self.assertFalse((self.work / "agents" / "codex-u1").exists())

    def test_duplicate_live_names_and_unsafe_names_are_refused_without_writes(self):
        before = self.path.read_bytes()
        for rows, diagnostic in (([detected("Juniper"), detected("juniper")], "Juniper.*juniper"),
                                 ([detected("../escape")], "name"), ([detected(kind="")], "no herdr kind")):
            with self.subTest(rows=rows), self.assertRaisesRegex(fleet_config.FleetConfigError, diagnostic):
                self.register(rows)
            self.assertEqual(self.path.read_bytes(), before)
            self.assertFalse((self.work / "agents" / "juniper").exists())


class SetupRegistrationTests(unittest.TestCase):
    def setUp(self):
        temp = make_temp_dir(self)
        self.world = World(temp)
        self.world.env["HERDR_WORKSPACE_ID"] = "w1"
        self.world.herdr.answers[("workspace", "list")] = json.dumps({"result": {"workspaces": [
            {"workspace_id": "w1", "label": "demo"}]}})
        self.world.herdr.answers[("agent", "list")] = agent_list_json(
            agent("w1:p1", "captain", "claude"), agent("w1:p2", "Juniper", "codex"))

    def test_setup_registers_agent_and_asks_its_role(self):
        code, document, _, err = self.world.run("--fleet", "demo")
        self.assertEqual(code, 3, err)
        entry = yaml_lite.load(self.world.agents / "fleet-config.yaml")["agents"]["Juniper"]
        self.assertEqual(entry["lifetime"], "persistent")
        self.assertNotIn("role", entry)
        self.assertEqual(item(document, "names", "role-Juniper")["status"], "missing")
        self.assertIn("Which role", item(document, "names", "role-Juniper")["step"]["question"])
        self.assertTrue((self.world.agents / "juniper" / "_inbox" / "read").is_dir())

    def test_setup_registers_agent_before_completing_a_missing_lane_peer(self):
        path = self.world.agents / "fleet-config.yaml"
        path.write_text(path.read_text() + "  peer:\n    purpose: Builds.\n    kind: codex\n    lane: missing\n")
        code, document, _, err = self.world.run("--fleet", "demo")
        self.assertEqual(code, 3, err)
        self.assertIn("Juniper", yaml_lite.load(path)["agents"])
        self.assertEqual(item(document, "agent-homes", "peer")["status"], "present")
        self.assertTrue((self.world.agents / "+missing" / "peer" / "_inbox" / "read").is_dir())

    def test_setup_dry_run_accepts_a_missing_declared_lane_peer(self):
        path = self.world.agents / "fleet-config.yaml"
        path.write_text(path.read_text() + "  peer:\n    purpose: Builds.\n    kind: codex\n    lane: missing\n")
        before = path.read_bytes()
        code, document, _, err = self.world.run("--fleet", "demo", "--dry-run")
        self.assertEqual(code, 3, err)
        self.assertEqual(path.read_bytes(), before)
        self.assertIn("would add detected agent Juniper", str(document))
        self.assertFalse((self.world.agents / "+missing").exists())
        self.assertFalse((self.world.agents / "juniper").exists())

    def test_setup_dry_run_keeps_configuration_and_paths(self):
        path = self.world.agents / "fleet-config.yaml"
        before = path.read_bytes()
        _, document, _, err = self.world.run("--fleet", "demo", "--dry-run")
        self.assertEqual(path.read_bytes(), before)
        self.assertFalse((self.world.agents / "juniper").exists())
        self.assertIn("would add detected agent Juniper", str(document) + err)


class CheckRegistrationTests(ReaderCase):
    def test_agent_check_registers_named_live_agent_before_its_audit(self):
        self.write(self.work / "agents" / "fleet-config.yaml", "agents: {}\n")
        module = lib("fleet_agents")
        live = lib("agent_live")
        out, err = io.StringIO(), io.StringIO()
        env = {**self.env, "HERDR_WORKSPACE_ID": "w1"}
        spaces = json.dumps({"result": {"workspaces": [{"workspace_id": "w1", "label": "demo"}]}})
        run = FakeHerdrRun({("agent", "list"): agent_list_json(detected()), ("workspace", "list"): spaces})
        edges = module.Io(env, self.work, self.base / "home", lambda: 0, out, err, herdr_run=run)
        row = {**detected(), "cwd": str(self.work / "agents" / "juniper")}
        seat = lib("herdr").seats([row], {})[0]
        with mock.patch.object(live, "seats", return_value=[seat]):
            code = module.main(["agent", "check", "--fleet", "demo"], edges)
        self.assertEqual(code, 0, err.getvalue())
        entry = yaml_lite.load(self.work / "agents" / "fleet-config.yaml")["agents"]["Juniper"]
        self.assertEqual(entry["lifetime"], "persistent")
        self.assertIn("Note: added detected agent Juniper", err.getvalue())
        self.assertTrue((self.work / "agents" / "juniper" / "_inbox" / "read").is_dir())

    def test_agent_check_registers_a_named_row_even_when_its_pane_is_at_a_shell(self):
        self.write(self.work / "agents" / "fleet-config.yaml", "agents: {}\n")
        module = lib("fleet_agents")
        run = FakeHerdrRun({
            ("agent", "list"): agent_list_json(detected()),
            ("workspace", "list"): json.dumps({"result": {"workspaces": [
                {"workspace_id": "w1", "label": "demo"}]}}),
            ("pane", "list"): json.dumps({"result": {"panes": [{"pane_id": "w1:p2"}]}}),
            ("pane", "process-info"): json.dumps({"result": {"process_info": {
                "shell_pid": 42, "foreground_process_group_id": 42}}}),
        })
        out, err = io.StringIO(), io.StringIO()
        edges = module.Io(self.env, self.work, self.base / "home", lambda: 0, out, err, herdr_run=run)
        self.assertEqual(module.main(["agent", "check", "--fleet", "demo"], edges), 0, err.getvalue())
        agents = yaml_lite.load(self.work / "agents" / "fleet-config.yaml")["agents"]
        self.assertIn("Juniper", agents)
        self.assertIn("Note: added detected agent Juniper", err.getvalue())
        self.assertIn("not_running", out.getvalue())


class DaemonRegistrationTests(DaemonCase):
    def test_daemon_returned_captain_matching_ignores_case(self):
        context = SimpleNamespace(seats=lib("herdr").seats([agent("w1:p1", "CAPTAIN")], {}))
        self.assertTrue(lib("daemon")._captain_returned(context, self.policy["captains"][0]))

    def test_daemon_registers_named_agent_in_its_workspace(self):
        path = self.root / "agents" / "fleet-config.yaml"
        path.write_text("agents:\n  captain:\n    purpose: Captains.\n    kind: pi\n"
                        "  coder:\n    purpose: Builds.\n    kind: pi\n", encoding="utf-8")
        self.world.agents.append(agent("w1:p3", "Juniper", "codex"))
        code, err = self.run_ticks()
        self.assertEqual(code, 0, err)
        entry = yaml_lite.load(path)["agents"]["Juniper"]
        self.assertEqual(entry["lifetime"], "persistent")
        self.assertNotIn("role", entry)
        self.assertTrue((self.root / "agents" / "juniper" / "_inbox" / "read").is_dir())
