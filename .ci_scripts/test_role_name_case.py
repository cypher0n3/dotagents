"""Case-insensitive agent identities in role resolution and guards (R-PEER-012)."""

import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from agent_fleet_test_support import lib
from test_agent_fleet_budget import base_policy, pool_entry
from test_agent_fleet_policy import CliCase


class RoleNameCaseTests(unittest.TestCase):
    def test_live_name_precedes_a_remembered_anchor_without_case(self):
        module = lib("lead_find")
        live = SimpleNamespace(name="CAPTAIN", workspace="w1", pane="w1:p1")
        old = SimpleNamespace(name="other", workspace="w1", pane="w1:p2")
        ctx = SimpleNamespace(seats=[live])
        with (mock.patch.object(module, "lead_workspace", return_value=("w1", [])),
              mock.patch.object(module, "_refreshed_anchor", return_value={"pane_id": live.pane}),
              mock.patch.object(module, "_anchored", return_value=module.LeadLookup(old, []))):
            found = module.find_lead(ctx, {"name": "Captain"})
        self.assertIs(found.seat, live)

    def test_lead_lookup_refuses_case_colliding_live_names(self):
        module = lib("lead_find")
        ctx = SimpleNamespace(seats=[SimpleNamespace(name=name, workspace="w1", pane=f"w1:p{index}")
                                     for index, name in enumerate(("Captain", "CAPTAIN"), 1)])
        with (mock.patch.object(module, "lead_workspace", return_value=("w1", [])),
              mock.patch.object(module, "_refreshed_anchor", return_value={}),
              self.assertRaises(lib("errors").FleetError) as caught):
            module.find_lead(ctx, {"name": "Captain"})
        self.assertIn("Captain", str(caught.exception))
        self.assertIn("CAPTAIN", str(caught.exception))

    def test_shared_coordinator_references_ignore_case(self):
        policy = {"leads": [{"coordinator": "Boss"}, {"coordinator": "BOSS"}]}
        self.assertEqual(lib("coordinator_role").policy_coordinator_name(policy), "Boss")

    def test_host_coordinator_references_ignore_case(self):
        module = lib("coordinator_role")
        stores = [SimpleNamespace(load_valid=lambda: {"coordinator": {"name": "Boss"}}),
                  SimpleNamespace(load_valid=lambda: {"coordinator": {"name": "BOSS"}})]
        fleets = [("alpha", Path("/a")), ("beta", Path("/b"))]
        with (mock.patch.object(module, "configured_fleets", return_value=fleets),
              mock.patch.object(module, "PolicyStore", side_effect=stores)):
            self.assertEqual(module.host_coordinator_name({}, Path("/unused")), "Boss")

    def client(self, *names):
        client = mock.Mock()
        client.agents.return_value = [{"name": name, "pane_id": f"w1:p{index}"}
                                      for index, name in enumerate(names, 1)]
        client.agent.side_effect = lib("herdr").HerdrUnavailable("native name match is case-sensitive")
        return client

    def test_role_guard_matches_live_name_but_keeps_pane_ids_opaque(self):
        module = lib("coordinator_role")
        client = self.client("BOSS")
        actor = module.check_pane_caller({"HERDR_PANE_ID": "w1:p1"}, client, "boss", "refused")
        self.assertEqual(actor.name, "boss")
        with self.assertRaises(lib("errors").FleetError):
            module.check_pane_caller({"HERDR_PANE_ID": "w1:P1"}, client, "boss", "refused")

    def test_role_guard_names_case_colliding_live_agents(self):
        with self.assertRaises(lib("errors").FleetError) as caught:
            lib("coordinator_role").check_pane_caller(
                {"HERDR_PANE_ID": "w1:p1"}, self.client("Boss", "BOSS"), "boss", "refused")
        self.assertIn("Boss", str(caught.exception))
        self.assertIn("BOSS", str(caught.exception))

    def test_budget_guard_matches_coordinator_without_case(self):
        policy = base_policy(pool_entry())
        policy["coordinator"] = {"name": "boss"}
        actor = lib("grant_cli").guard(policy, "pro", {"HERDR_PANE_ID": "w1:p1"}, self.client("BOSS"))
        self.assertEqual(actor, {"role": "coordinator", "name": "boss", "pane": "w1:p1"})


class WatchCliNameCaseTests(CliCase):
    def test_watch_cli_matches_agent_and_lead_names_without_case(self):
        self.seed()
        code, _, err = self.cli("watch", "add", "LEAD", "JUNIPER")
        self.assertEqual(code, 0, err)
        code, out, err = self.cli("watch", "remove", "LeAd", "juniper")
        self.assertEqual(code, 0, err)
        self.assertEqual(out.strip(), "{}")
