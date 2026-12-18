"""Agent-only case-insensitive validation and opaque identifier preservation (R-PEER-012)."""

import copy
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from agent_fleet_test_support import agent, lib
from test_agent_fleet_seat_watch import Fleet
from test_fleet_config import ReaderCase


class PolicyAgentNameTests(ReaderCase):
    def policy(self):
        module = lib("policy")
        data = copy.deepcopy(module.DEFAULT_POLICY)
        captain = module.new_captain("work_area", str(self.work), self.env)
        captain.update(name="Captain", workspace_id="Main", worker_workspace_id="Workers")
        data["captains"] = [captain]
        return data

    def test_policy_accepts_agent_names_and_references_in_any_case(self):
        data = self.policy()
        data["captains"][0].update(quartermaster="CoOrD", quartermaster_inbox=str(self.base / "coord"))
        data["quartermaster"] = {"name": "COORD", "inbox": str(self.base / "coord"),
                                 "operator_inbox": str(self.base / "operator"), "urgent_push": [],
                                 "hygiene": {"branch_cap": 20, "worktree_cap": 20}}
        data["quartermaster_captain"] = "cApTaIn"
        self.assertEqual(lib("policy").policy_errors(data), [])
        with self.assertRaises(lib("errors").FleetError):
            lib("names").require_fleet("ALPHA", self.env)
        self.assertFalse(lib("names").is_safe_name("UpperBackendPoolOrDuty"))

    def test_policy_case_colliding_captain_definitions_name_both(self):
        data = self.policy()
        second = {**data["captains"][0], "name": "CAPTAIN", "worker_workspace_id": "Workers2"}
        data["captains"].append(second)
        errors = lib("policy").policy_errors(data)
        self.assertTrue(any("unique" in error and "Captain" in error and "CAPTAIN" in error
                            for error in errors), errors)

    def test_policy_workspace_ids_remain_case_sensitive(self):
        data = self.policy()
        data["captains"][0]["name"] = "captain"
        data["captains"].append({**data["captains"][0], "name": "other", "worker_workspace_id": "workers"})
        self.assertEqual(lib("policy").policy_errors(data), [])


class SeatWatchNameTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.fleet = Fleet(Path(temporary.name))

    def watcher(self):
        return lib("seat_watch").Watcher("alpha", self.fleet.io())

    def test_live_watch_accepts_uppercase_agents_and_excludes_reserved_aliases(self):
        self.fleet.policy["quartermaster"] = {"name": "coord", "inbox": "/c", "operator_inbox": "/o",
                                              "urgent_push": [], "hygiene": {"branch_cap": 20, "worktree_cap": 20}}
        self.fleet.write_policy()
        self.fleet.listings = [[agent("w1:p1", "CAPTAIN"), agent("w1:p2", "JuNiPeR"), agent("w1:p3", "COORD")]]
        self.assertEqual(set(self.watcher().live()), {"JuNiPeR"})

    def test_watch_does_not_report_a_case_only_rename_as_a_new_seat(self):
        self.fleet.listings = [[agent("w1:p2", "Juniper")], [agent("w1:p2", "JUNIPER")]]
        watcher = self.watcher()
        watcher.diff()
        watcher.diff()
        self.assertEqual(self.fleet.watch(), {"captain": ["Juniper"]})
        self.assertEqual(len(self.fleet.events()), 1)
        self.assertEqual(watcher.misses, {})

    def test_watch_removes_a_differently_cased_gone_name(self):
        path = self.fleet.config / "hang_watch.yaml"
        path.write_text("captain:\n  - Juniper\n")
        self.watcher().seat_gone("JUNIPER")
        self.assertEqual(self.fleet.watch(), {})

    def test_watch_refuses_case_colliding_live_names(self):
        self.fleet.listings = [[agent("w1:p1", "Juniper"), agent("w1:p2", "JUNIPER")]]
        with self.assertRaises(lib("errors").FleetError) as caught:
            self.watcher().live()
        self.assertIn("Juniper", str(caught.exception))
        self.assertIn("JUNIPER", str(caught.exception))


class TrackingNameTests(unittest.TestCase):
    def test_tracking_label_keeps_an_uppercase_agent_name(self):
        self.assertEqual(lib("tracking").label("JuNiPeR", "w1:p1"), "JuNiPeR")

    def test_tracking_carries_same_name_state_to_a_new_pane_without_case(self):
        seat = lib("herdr").Seat("w1:p1", "juniper", "codex", "idle", "w1", "")
        saved = {"Juniper": {"pane": "w1:p0", "since": 1}}
        carried, tracked = lib("tracking").track(saved, [seat], set, set())
        self.assertEqual(carried["juniper"]["since"], 1)
        self.assertEqual(carried["juniper"]["pane"], "w1:p1")
        self.assertEqual(tracked[0].key, "juniper")

    def test_tracking_pane_fallback_keys_remain_opaque(self):
        seat = lib("herdr").Seat("w1:p0", "", "codex", "idle", "w1", "")
        saved = {"pane:w1:P0": {"pane": "w1:P0", "since": 1}}
        carried, _ = lib("tracking").track(saved, [seat], set, set())
        self.assertNotIn("since", carried["pane:w1:p0"])

    def test_tracking_refuses_case_colliding_live_names(self):
        seats = [lib("herdr").Seat(f"w1:p{number}", name, "codex", "idle", "w1", "")
                 for number, name in enumerate(("Juniper", "JUNIPER"), 1)]
        with self.assertRaises(lib("errors").FleetError) as caught:
            lib("tracking").track({}, seats, set, set())
        self.assertIn("Juniper", str(caught.exception))
        self.assertIn("JUNIPER", str(caught.exception))

    def test_role_guard_does_not_stringify_an_invalid_pane_identifier(self):
        client = mock.Mock()
        client.agents.return_value = [{"name": "coord", "pane_id": 1}]
        with self.assertRaises(lib("errors").FleetError):
            lib("quartermaster_role").check_pane_caller({"HERDR_PANE_ID": "1"}, client, "coord", "refused")
