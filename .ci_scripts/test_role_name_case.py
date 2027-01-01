"""Case-insensitive agent identities in role resolution and guards (R-PEER-012)."""

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from agent_fleet_test_support import lib
from fleet_budget_test_support import base_policy, pool_entry
from test_agent_fleet_policy import CliCase


class RoleNameCaseTests(unittest.TestCase):
    def test_live_name_precedes_a_remembered_anchor_without_case(self):
        module = lib("captain_find")
        live = SimpleNamespace(name="CAPTAIN", workspace="w1", pane="w1:p1")
        old = SimpleNamespace(name="other", workspace="w1", pane="w1:p2")
        ctx = SimpleNamespace(seats=[live])
        with (mock.patch.object(module, "captain_workspaces", return_value=({"w1": "w1"}, [])),
              mock.patch.object(module, "refreshed_anchor", return_value={"pane_id": live.pane}),
              mock.patch.object(module, "_anchored", return_value=module.CaptainLookup(old, []))):
            found = module.find_captain(ctx, {"name": "Captain"})
        self.assertIs(found.seat, live)

    def test_captain_lookup_refuses_case_colliding_live_names(self):
        module = lib("captain_find")
        ctx = SimpleNamespace(seats=[SimpleNamespace(name=name, workspace="w1", pane=f"w1:p{index}")
                                     for index, name in enumerate(("Captain", "CAPTAIN"), 1)])
        with (mock.patch.object(module, "captain_workspaces", return_value=({"w1": "w1"}, [])),
              mock.patch.object(module, "refreshed_anchor", return_value={}),
              self.assertRaises(lib("errors").FleetError) as caught):
            module.find_captain(ctx, {"name": "Captain"})
        self.assertIn("Captain", str(caught.exception))
        self.assertIn("CAPTAIN", str(caught.exception))

    def test_shared_quartermaster_references_ignore_case(self):
        policy = {"captains": [{"quartermaster": "Boss"}, {"quartermaster": "BOSS"}]}
        self.assertEqual(lib("quartermaster_role").policy_quartermaster_name(policy), "Boss")

    def test_host_quartermaster_references_ignore_case(self):
        module = lib("quartermaster_role")
        stores = [SimpleNamespace(load_valid=lambda: {"quartermaster": {"name": "Boss"}}),
                  SimpleNamespace(load_valid=lambda: {"quartermaster": {"name": "BOSS"}})]
        fleets = [("alpha", Path("/a")), ("beta", Path("/b"))]
        with (mock.patch.object(module, "configured_fleets", return_value=fleets),
              mock.patch.object(module, "PolicyStore", side_effect=stores)):
            self.assertEqual(module.host_quartermaster_name({}, Path("/unused")), "Boss")

    def client(self, *names):
        client = mock.Mock()
        client.agents.return_value = [{"name": name, "pane_id": f"w1:p{index}"}
                                      for index, name in enumerate(names, 1)]
        client.agent.side_effect = lib("herdr").HerdrUnavailable("native name match is case-sensitive")
        return client

    def test_role_guard_matches_live_name_but_keeps_pane_ids_opaque(self):
        module = lib("quartermaster_role")
        client = self.client("BOSS")
        actor = module.check_pane_caller({"HERDR_PANE_ID": "w1:p1"}, client, "boss", "refused")
        self.assertEqual(actor.name, "boss")
        with self.assertRaises(lib("errors").FleetError):
            module.check_pane_caller({"HERDR_PANE_ID": "w1:P1"}, client, "boss", "refused")

    def test_role_guard_names_case_colliding_live_agents(self):
        with self.assertRaises(lib("errors").FleetError) as caught:
            lib("quartermaster_role").check_pane_caller(
                {"HERDR_PANE_ID": "w1:p1"}, self.client("Boss", "BOSS"), "boss", "refused")
        self.assertIn("Boss", str(caught.exception))
        self.assertIn("BOSS", str(caught.exception))

    def test_budget_guard_matches_quartermaster_without_case(self):
        policy = base_policy(pool_entry())
        policy["quartermaster"] = {"name": "boss"}
        actor = lib("grant_cli").guard(policy, "pro", {"HERDR_PANE_ID": "w1:p1"}, self.client("BOSS"), Path("/unused"))
        self.assertEqual(actor, {"role": "quartermaster", "name": "boss", "pane": "w1:p1"})

    def test_agent_action_refuses_a_captain_when_the_policy_is_invalid(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            env = {"XDG_CONFIG_HOME": str(home / "cfg"), "HERDR_PANE_ID": "w1:p1"}
            store = lib("policy").PolicyStore(lib("paths").config_dir(env, home, "alpha"))
            store.directory.mkdir(parents=True)
            store.policy_path.write_text("captains:\n  - name: boss\nquartermaster: 5\n", encoding="utf-8")
            io = SimpleNamespace(env=env, home=home)
            target = SimpleNamespace(name="coder", entry={})
            seat = SimpleNamespace(name="boss", pane="w1:p1")
            with self.assertRaises(lib("errors").FleetError) as caught:
                lib("agent_permit").caller(io, target, [seat], "alpha", action="stop")
            self.assertIn("invalid", str(caught.exception))


class WatchCliNameCaseTests(CliCase):
    def test_watch_cli_matches_agent_and_captain_names_without_case(self):
        self.seed()
        code, _, err = self.cli("watch", "add", "CAPTAIN", "JUNIPER")
        self.assertEqual(code, 0, err)
        code, out, err = self.cli("watch", "remove", "CaPtAiN", "juniper")
        self.assertEqual(code, 0, err)
        self.assertEqual(out.strip(), "{}")
