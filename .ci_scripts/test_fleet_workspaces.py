"""A fleet lists several herdr workspaces by label (R-FLEET-253, R-FLEET-254, R-FLEET-255)."""

import io
import json
import os
import unittest
from unittest import mock

from agent_fleet_test_support import FakeHerdrRun, agent, agent_list_json, lib
from agent_fleet_setup_support import CONFIG as SETUP_CONFIG, World, item
from fleet_config_test_support import ReaderCase
from herdr_lib import checks
from herdr_lib.errors import SendError
from herdr_test_support import FakeHerdr
from scratch_env import make_temp_dir
from yaml_lite_test_support import import_lib

yaml_lite = import_lib("yaml_lite")
fleet_config = import_lib("fleet_config")

SPACES = [{"workspace_id": "w1", "label": "demo"}, {"workspace_id": "w2", "label": "demo-workers"}]
LABELS = {"w1": "demo", "w2": "demo-workers"}


def detected(name, workspace, kind="codex"):
    """Return one live Herdr record in a workspace."""
    return {"name": name, "agent": kind, "workspace_id": workspace, "pane_id": f"{workspace}:p2"}


def workspace_list(*pairs):
    """Return a `herdr workspace list` answer for (id, label) pairs."""
    return json.dumps({"result": {"workspaces": [{"workspace_id": ident, "label": label} for ident, label in pairs]}})


class WorkspaceKeyTests(ReaderCase):
    def workspaces(self, text):
        self.write(self.work / "agents" / "fleet-config.yaml", text)
        return self.load().workspaces

    def test_absent_key_lists_none_so_the_fleet_name_applies(self):
        self.assertEqual(self.workspaces("agents: {}\n"), ())

    def test_a_single_label_as_a_string_or_a_list_is_one_label(self):
        self.assertEqual(self.workspaces("workspaces: Demo\n"), ("Demo",))
        self.assertEqual(self.workspaces("workspaces: [Demo]\n"), ("Demo",))

    def test_several_labels_keep_their_order_and_fold_repeats(self):
        self.assertEqual(self.workspaces("workspaces: [demo, Workers, DEMO]\n"), ("demo", "Workers"))

    def test_each_fleet_of_a_fleets_file_has_its_own_list(self):
        self.write(self.work / "agents" / "fleets.yaml",
                   "fleets:\n  one:\n    workspaces: [a, b]\n  two:\n    agents: {}\n")
        self.assertEqual(self.load(FLEET_MONITOR_FLEET="one").workspaces, ("a", "b"))
        self.assertEqual(self.load(FLEET_MONITOR_FLEET="two").workspaces, ())

    def test_an_empty_list_or_a_non_string_label_is_a_configuration_error(self):
        for text in ("workspaces: []\n", "workspaces: [3]\n", "workspaces: ''\n", "workspaces: {a: b}\n"):
            with self.subTest(text=text):
                self.write(self.work / "agents" / "fleet-config.yaml", text)
                self.assert_error("workspaces")


class RegistrationAcrossWorkspacesTests(ReaderCase):
    def setUp(self):
        super().setUp()
        self.path = self.write(self.work / "agents" / "fleet-config.yaml",
                               "workspaces: [demo, demo-workers]\nagents:\n  Coder:\n    purpose: Builds.\n"
                               "    kind: codex\n")
        self.notes = io.StringIO()

    def register(self, rows, scope=None):
        return lib("detected_agents").register_in(self.load(), rows, LABELS if scope is None else scope, self.notes)

    def test_agents_of_every_listed_workspace_are_registered(self):
        config = self.register([detected("Juniper", "w1"), detected("Oak", "w2")])
        self.assertTrue({"Juniper", "Oak"} <= set(config.entries))
        self.assertEqual(set(yaml_lite.load(self.path)["agents"]), {"Coder", "Juniper", "Oak"})

    def test_an_agent_of_an_unlisted_workspace_is_ignored(self):
        self.register([detected("Juniper", "w1"), detected("Stray", "w3")])
        self.assertEqual(set(yaml_lite.load(self.path)["agents"]), {"Coder", "Juniper"})

    def test_a_name_in_two_listed_workspaces_is_refused_naming_both_and_writes_nothing(self):
        before = self.path.read_bytes()
        with self.assertRaisesRegex(fleet_config.FleetConfigError, "Juniper.*demo.*demo-workers"):
            self.register([detected("Juniper", "w1"), detected("Juniper", "w2")])
        self.assertEqual(self.path.read_bytes(), before)
        self.assertFalse((self.work / "agents" / "juniper").exists())

    def test_a_registered_name_in_two_listed_workspaces_is_refused_too(self):
        with self.assertRaisesRegex(fleet_config.FleetConfigError, "Coder.*demo.*demo-workers"):
            self.register([detected("Coder", "w1"), detected("Coder", "w2")])

    def test_an_ephemeral_name_in_two_listed_workspaces_is_refused_too(self):
        with self.assertRaisesRegex(fleet_config.DuplicateSeatError, "codex-u1.*demo.*demo-workers"):
            self.register([detected("codex-u1", "w1"), detected("codex-u1", "w2")])

    def test_the_same_name_in_an_unlisted_workspace_is_no_clash(self):
        self.register([detected("Juniper", "w1"), detected("Juniper", "w3")])
        self.assertIn("Juniper", yaml_lite.load(self.path)["agents"])


class FleetWorkspacesTests(ReaderCase):
    def resolve(self, text, ids, fleet="demo", env=None, notes=None):
        self.write(self.work / "agents" / "fleet-config.yaml", text)
        client = mock.Mock()
        client.workspaces.return_value = ids
        return lib("detected_agents").fleet_workspaces(
            self.load(), env=env or self.env, fleet=fleet, herdr=client, notes=notes or io.StringIO())

    def test_every_listed_label_resolves_case_insensitively(self):
        found = self.resolve("workspaces: [Demo, DEMO-workers]\n", SPACES)
        self.assertEqual(found, {"w1": "Demo", "w2": "DEMO-workers"})

    def test_no_key_resolves_the_fleet_name_as_before(self):
        self.assertEqual(self.resolve("agents: {}\n", SPACES), {"w1": "demo"})

    def test_an_unresolved_label_is_named_and_the_others_still_resolve(self):
        notes = io.StringIO()
        found = self.resolve("workspaces: [demo, gone]\n", SPACES, notes=notes)
        self.assertEqual(found, {"w1": "demo"})
        self.assertEqual(notes.getvalue(), "Note: herdr workspace gone not found\n")

    def test_an_unresolved_default_label_registers_nothing_silently_and_does_not_fall_back_to_the_caller(self):
        notes = io.StringIO()
        found = self.resolve("agents: {}\n", [{"workspace_id": "w9", "label": "other"}],
                             env={**self.env, "HERDR_WORKSPACE_ID": "w9"}, notes=notes)
        self.assertEqual(found, {})
        self.assertEqual(notes.getvalue(), "")

    def test_a_single_unresolved_listed_label_is_noted(self):
        notes = io.StringIO()
        self.assertEqual(self.resolve("workspaces: gone\n", SPACES, notes=notes), {})
        self.assertEqual(notes.getvalue(), "Note: herdr workspace gone not found\n")

    def test_the_callers_workspace_counts_only_with_no_fleet_and_no_list(self):
        found = self.resolve("agents: {}\n", SPACES, fleet=None, env={**self.env, "HERDR_WORKSPACE_ID": "w2"})
        self.assertEqual(found, {"w2": "w2"})


class SetupAndCheckAcrossWorkspacesTests(unittest.TestCase):
    def setUp(self):
        self.world = World(make_temp_dir(self))
        path = self.world.write_config("workspaces: [demo, demo-workers]\n" + SETUP_CONFIG)
        self.config = path
        self.world.herdr.answers[("workspace", "list")] = workspace_list(
            ("w1", "demo"), ("w2", "demo-workers"), ("w3", "elsewhere"))

    def answer(self, *rows):
        self.world.herdr.answers[("agent", "list")] = agent_list_json(*rows)

    def test_setup_registers_detected_agents_of_every_listed_workspace(self):
        self.answer(agent("w1:p1", "captain", "claude"), agent("w1:p2", "Juniper", "codex"),
                    agent("w2:p1", "Oak", "codex"), agent("w3:p1", "Stray", "codex"))
        code, document, _, err = self.world.run("--fleet", "demo")
        self.assertEqual(code, 3, err)
        self.assertTrue({"Juniper", "Oak"} <= set(yaml_lite.load(self.config)["agents"]))
        self.assertNotIn("Stray", yaml_lite.load(self.config)["agents"])
        self.assertIn("1 seats in other workspaces (w3)", item(document, "herdr", "other-workspaces")["detail"])

    def test_setup_refuses_a_name_in_two_listed_workspaces(self):
        self.answer(agent("w1:p1", "Juniper", "codex"), agent("w2:p1", "Juniper", "codex"))
        before = self.config.read_bytes()
        code, _, lines, err = self.world.run("--fleet", "demo")
        self.assertEqual(code, 2)
        self.assertRegex(err + "\n".join(lines), "Juniper.*demo.*demo-workers")
        self.assertEqual(self.config.read_bytes(), before)

    def check(self, *rows):
        module = lib("fleet_agents")
        run = FakeHerdrRun({("agent", "list"): agent_list_json(*rows),
                            ("workspace", "list"): workspace_list(("w1", "demo"), ("w2", "demo-workers"))})
        out, err = io.StringIO(), io.StringIO()
        edges = module.Io(self.world.env, self.world.root, self.world.base / "home", lambda: 0, out, err,
                          herdr_run=run)
        with mock.patch.object(lib("agent_live"), "seats", return_value=[]):
            return module.main(["agent", "check", "--fleet", "demo"], edges), err.getvalue()

    def test_agent_check_refuses_a_name_in_two_listed_workspaces(self):
        path = self.world.root / "agents" / "fleet-config.yaml"
        path.write_text("workspaces: [demo, demo-workers]\nagents: {}\n", encoding="utf-8")
        code, err = self.check(detected("Juniper", "w1"), detected("Juniper", "w2"))
        self.assertEqual(code, 2, err)
        self.assertRegex(err, "Juniper.*demo.*demo-workers")
        self.assertEqual(path.read_text(encoding="utf-8"), "workspaces: [demo, demo-workers]\nagents: {}\n")

    def test_agent_check_registers_from_every_listed_workspace(self):
        path = self.world.root / "agents" / "fleet-config.yaml"
        path.write_text("workspaces: [demo, demo-workers]\nagents: {}\n", encoding="utf-8")
        module = lib("fleet_agents")
        run = FakeHerdrRun({("agent", "list"): agent_list_json(detected("Juniper", "w1"), detected("Oak", "w2")),
                            ("workspace", "list"): workspace_list(("w1", "demo"), ("w2", "demo-workers"))})
        out, err = io.StringIO(), io.StringIO()
        edges = module.Io(self.world.env, self.world.root, self.world.base / "home", lambda: 0, out, err,
                          herdr_run=run)
        with mock.patch.object(lib("agent_live"), "seats", return_value=[]):
            module.main(["agent", "check", "--fleet", "demo"], edges)
        self.assertEqual(set(yaml_lite.load(path)["agents"]), {"Juniper", "Oak"})


class SendAcrossWorkspacesTests(ReaderCase):
    def setUp(self):
        super().setUp()
        self.write(self.work / "agents" / "fleet-config.yaml",
                   "fleet: home\nworkspaces: [home, home-workers]\nagents:\n  Ada:\n    purpose: Builds.\n"
                   "    kind: codex\n")
        (self.work / "agents" / "ada").mkdir()
        environment = mock.patch.dict(os.environ, {**self.env, "AGENT_WORK_ROOT": str(self.work),
                                                   "HERDR_ENV": "1", "HERDR_PANE_ID": "w1:p9"}, clear=True)
        environment.start()
        self.addCleanup(environment.stop)

    def herdr(self, *rows):
        herdr = FakeHerdr(agents=list(rows))
        herdr.workspaces = [{"workspace_id": "w1", "label": "home"}, {"workspace_id": "w2", "label": "home-workers"},
                            {"workspace_id": "w3", "label": "elsewhere"}]
        return herdr

    @staticmethod
    def seat(workspace, name="Ada", cwd=None, pane="p1"):
        return {"pane_id": f"{workspace}:{pane}", "name": name, "agent": "codex", "cwd": cwd or f"/work/{workspace}"}

    def resolve(self, herdr, target="Ada"):
        return checks.resolve_target(herdr, target, None, "w1:p9", dry_run=True)

    def test_a_qualified_name_is_found_in_any_listed_workspace(self):
        self.assertEqual(self.resolve(self.herdr(self.seat("w2")), "Ada@home"), ("w2:p1", "Ada", "codex"))

    def test_an_unlisted_workspace_is_not_part_of_the_fleet_address(self):
        with self.assertRaises(SendError) as caught:
            self.resolve(self.herdr(self.seat("w3")), "Ada@home")
        self.assertEqual(caught.exception.reason, "target_missing")

    def test_a_name_in_two_listed_workspaces_is_a_usage_error_naming_both(self):
        home = str(self.load().home("Ada"))
        for cwd in (None, home):
            herdr = self.herdr(self.seat("w1", cwd=cwd), self.seat("w2"))
            for target in ("Ada", "Ada@home"):
                with self.subTest(target=target, in_home=cwd is not None):
                    with self.assertRaises(SendError) as caught:
                        self.resolve(herdr, target)
                    self.assertEqual(caught.exception.exit_code, 2)
                    self.assertRegex(caught.exception.message, "home.*home-workers")

    def test_a_duplicate_in_the_listed_workspaces_is_not_hidden_by_another_fleet_address(self):
        herdr = self.herdr(self.seat("w1"), self.seat("w2"), self.seat("w3"))
        self.assertEqual(self.resolve(herdr, "Ada@elsewhere"), ("w3:p1", "Ada", "codex"))

    def test_one_listed_match_wins_over_namesakes_elsewhere_with_a_note(self):
        herdr = self.herdr(self.seat("w2"), self.seat("w3"))
        with mock.patch("sys.stderr", new_callable=io.StringIO) as err:
            self.assertEqual(self.resolve(herdr), ("w2:p1", "Ada", "codex"))
        self.assertIn("Note: sent to Ada in home-workers; passed over Ada in elsewhere\n", err.getvalue())

    def test_namesakes_among_unlisted_workspaces_stay_the_existing_ambiguity(self):
        herdr = self.herdr(self.seat("w3"), self.seat("w4"))
        with self.assertRaises(SendError) as caught:
            self.resolve(herdr)
        self.assertEqual(caught.exception.exit_code, 13)
        self.assertIn("be more specific", caught.exception.message)

    def test_two_seats_with_the_name_in_one_listed_workspace_are_a_usage_error(self):
        herdr = self.herdr(self.seat("w1"), self.seat("w1", pane="p2"))
        for target in ("Ada", "Ada@home"):
            with self.subTest(target=target), self.assertRaises(SendError) as caught:
                self.resolve(herdr, target)
            self.assertEqual(caught.exception.exit_code, 2)
            self.assertIn("workspace home", caught.exception.message)

    def test_a_case_variant_namesake_elsewhere_is_passed_over_not_an_error(self):
        herdr = self.herdr(self.seat("w1"), self.seat("w3", "ADA"))
        with mock.patch("sys.stderr", new_callable=io.StringIO) as err:
            self.assertEqual(self.resolve(herdr), ("w1:p1", "Ada", "codex"))
        self.assertIn("Note: sent to Ada in home; passed over ADA in elsewhere\n", err.getvalue())

    def test_a_single_match_prints_no_note(self):
        with mock.patch("sys.stderr", new_callable=io.StringIO) as err:
            self.assertEqual(self.resolve(self.herdr(self.seat("w1"))), ("w1:p1", "Ada", "codex"))
        self.assertNotIn("passed over", err.getvalue())


class BareLaneTests(ReaderCase):
    def test_a_bare_lane_name_is_refused_before_any_herdr_call(self):
        self.write(self.work / "agents" / "fleet-config.yaml",
                   "agents:\n  peer:\n    purpose: Builds.\n    kind: codex\n    lane: builders\n")
        herdr = FakeHerdr(agents=[])
        with mock.patch.dict(os.environ, {**self.env, "AGENT_WORK_ROOT": str(self.work)}, clear=True):
            with self.assertRaisesRegex(SendError, "lane 'builders' is not a message address"):
                checks.resolve_target(herdr, "builders", None, "w1:p9", dry_run=True)
        self.assertEqual(herdr.calls, [])


if __name__ == "__main__":
    unittest.main()
