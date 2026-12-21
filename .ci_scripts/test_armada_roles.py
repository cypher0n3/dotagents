#!/usr/bin/env python3
"""Armada resource authority and separation of strategic and infrastructure roles."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from agent_fleet_test_support import agent, lib
from fleet_daemon_test_support import QuartermasterCase
from fleet_budget_test_support import CheckinCase

role = lib("quartermaster_role")


class ArmadaRoleTests(unittest.TestCase):
    """The admiral holds the resource duties unless a quartermaster is configured, which then governs resources."""

    def test_admiral_covers_an_absent_quartermaster(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            policy = {"captains": [], "admiral": {"name": "strategy"}}
            self.assertEqual(role.resolve_role_holder(policy, {}, Path(directory)), "strategy")

    def test_quartermaster_has_resource_authority_before_admiral(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            policy = {"captains": [], "quartermaster": {"name": "stores"}, "admiral": {"name": "strategy"}}
            self.assertEqual(role.resolve_role_holder(policy, {}, Path(directory)), "stores")

    def test_without_either_role_no_agent_inherits_resource_authority(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            self.assertIsNone(role.resolve_role_holder({"captains": [{"name": "captain"}]}, {}, Path(directory)))

    def test_admiral_identity_supplies_strategic_escalation_inbox(self) -> None:
        captain = {"name": "captain", "work_area": "/work"}
        target = lib("admiral_role").escalation(
            {"admiral": {"name": "strategy", "inbox": "/strategy/inbox"}}, captain)
        self.assertEqual((target["admiral"], target["admiral_inbox"]), ("strategy", "/strategy/inbox"))
        self.assertNotIn("admiral", captain)

    def test_acting_captain_skips_self_admiral_escalation(self) -> None:
        target = lib("admiral_role").escalation(
            {"admiral": {"name": "STRATEGY", "inbox": "/strategy/inbox"}}, {"name": "strategy"})
        self.assertFalse(target.get("admiral_inbox"))

    def test_operational_ladders_for_one_actor_do_not_reset_each_other(self) -> None:
        log = lib("noidle_log")
        lines = ["2027-01-15T08:00:00Z MISS 2 strategy backlog-review: operator",
                 "2027-01-15T08:00:00Z MISS 1 strategy duty: reprompt",
                 "2027-01-15T08:00:00Z CHECKED strategy admiral-duty: quartermaster-line"]
        self.assertEqual(log.miss_count(lines, "strategy", "backlog-review"), 2)
        self.assertEqual(log.miss_count(lines, "strategy", "duty"), 1)
        self.assertEqual(log.miss_count(lines, "strategy", "admiral-duty"), 0)
        self.assertEqual(len(log.carry(lines, "backup.yaml")), 3)
        self.assertFalse(log.decided_since(lines[:1], "strategy", 0, "duty"))


class ArmadaPolicyTests(QuartermasterCase):
    """Exercise acting captains and independent strategic and resource duty delivery."""

    def admiral(self) -> dict:
        return {"name": "strategy", "inbox": str(self.base / "strategy_inbox"),
                "operator_inbox": str(self.operator_inbox), "urgent_push": []}

    def test_admiral_is_the_captain_when_captains_is_empty(self) -> None:
        policy = lib("policy")
        self.policy["admiral"] = {**self.admiral(), **{
            key: value for key, value in self.policy["captains"][0].items()
            if key not in ("name", "inbox")}}
        self.policy["captains"] = []
        self.write_policy()
        loaded = policy.PolicyStore(self.config).load_valid()
        self.assertEqual(loaded["captains"][0]["name"], "strategy")
        self.assertEqual(loaded["captains"][0]["work_area"], str(self.root))

    def test_acting_captain_and_resource_wakes_keep_independent_outcome_checks(self) -> None:
        self.policy["admiral"] = {**self.policy["captains"][0], **self.admiral()}
        self.policy["captains"] = []
        del self.policy["quartermaster"]
        self.policy["gates"]["min_other_agents_working"] = 1
        self.world.agents[0]["name"] = "strategy"
        self.write_policy()
        self.tick()
        self.assertNotIn("ids", self.daemon.state["outcome_checks"]["strategy"])
        resource = self.daemon.state["quartermaster"]["outcome_checks"]["strategy"]
        self.assertTrue(resource["ids"])
        self.assertEqual(self.daemon.state["outcome_checks"]["strategy"]["reason"], "backlog-review")
        self.tick(600)
        self.tick(600)
        decisions = self.decisions("strategy")
        self.assertTrue(any("no-idle-operator" in entry.get("skip_reason", "") for entry in decisions))
        self.assertFalse(any("no-idle-admiral-ping" in entry.get("skip_reason", "") for entry in decisions))

    def test_old_pending_duty_check_moves_to_resource_role_state(self) -> None:
        yamlio = lib("yamlio")
        self.state.mkdir(parents=True)
        check = {"reason": "duty", "ids": ["old-wake"], "flagged": True, "wake": 1, "due": 9999999999}
        (self.state / "state.yaml").write_text(yamlio.dump_yaml({"outcome_checks": {"coord": check}}),
                                               encoding="utf-8")
        daemon = self.live_daemon()
        self.assertNotIn("coord", daemon.state["outcome_checks"])
        self.assertEqual(daemon.state["quartermaster"]["outcome_checks"]["coord"], check)

    def test_one_agent_cannot_be_configured_as_both_roles(self) -> None:
        self.policy["admiral"] = {**self.admiral(), "name": "COORD"}
        self.assertIn("$.admiral.name: omit quartermaster; the admiral covers its duties",
                      lib("policy").policy_errors(self.policy))

    def test_status_note_and_resource_wakes_go_to_separate_agents_and_records(self) -> None:
        self.policy["admiral"] = self.admiral()
        self.policy["schedule"]["duties"].append({"name": "status-note", "every_minutes": 600,
                                                  "result_file": "status.yaml", "max_age_minutes": 9000})
        self.world.agents.append(agent("w0:p2", "strategy"))
        self.world.tails["w0:p2"] = "strategic output"
        self.write_policy()
        self.tick()
        resource = [entry for entry in self.decisions("coord") if entry["decision"] == "wake"]
        strategic = [entry for entry in self.decisions("strategy") if entry["decision"] == "wake"]
        self.assertEqual(resource[-1]["reasons"], ["duty:hygiene-count"])
        self.assertEqual(strategic[-1]["reasons"], ["duty:status-note"])
        self.assertEqual(set(self.daemon.state["quartermaster"]["duties"]), {"hygiene-count"})
        self.assertEqual(set(self.daemon.state["admiral"]["duties"]), {"status-note"})

    def test_covering_admiral_preserves_each_roles_operator_alert(self) -> None:
        self.policy["admiral"] = self.admiral()
        del self.policy["quartermaster"]
        self.policy["schedule"]["duties"].append({"name": "status-note", "every_minutes": 600,
                                                  "result_file": "status.yaml", "max_age_minutes": 9000})
        self.world.agents.append(agent("w0:p2", "strategy"))
        self.world.tails["w0:p2"] = "strategic output"
        self.write_policy()
        self.tick()
        self.tick(600)
        self.tick(600)
        files = list(self.operator_inbox.glob("*-alert_strategy_*.md"))
        self.assertEqual(len(files), 2)
        wake_ids = []
        for role_name in ("quartermaster", "admiral"):
            state = self.daemon.state[role_name]["outcome_checks"]["strategy"]
            self.assertTrue(state["alerted"])
            wake_ids.append(state["ids"][-1])
            matching = list(self.operator_inbox.glob(f"{role_name}-alert_strategy_*.md"))
            self.assertEqual(len(matching), 1)
            text = matching[0].read_text(encoding="utf-8")
            self.assertIn(state["ids"][-1], text)
            self.assertIn(f"no-idle: {role_name} strategy", text)
        self.assertNotEqual(*wake_ids)

    def test_admiral_executes_resource_duty_without_a_quartermaster(self) -> None:
        self.policy["admiral"] = self.admiral()
        del self.policy["quartermaster"]
        self.world.agents.append(agent("w0:p2", "strategy"))
        self.world.tails["w0:p2"] = "strategic output"
        self.write_policy()
        self.tick()
        wakes = [entry for entry in self.decisions("strategy") if entry["decision"] == "wake"]
        self.assertEqual(wakes[-1]["reasons"], ["duty:hygiene-count"])
        self.assertIn("hygiene-count", self.daemon.state["quartermaster"]["duties"])


class ArmadaGrantTests(CheckinCase):
    """Use the existing real policy writer for the admiral resource audit record."""

    def test_admiral_resource_move_is_recorded_under_its_actual_role(self) -> None:
        yamlio = lib("yamlio")
        data = yamlio.load_yaml(self.policy_path)
        del data["captains"][0]["quartermaster"], data["captains"][0]["quartermaster_inbox"]
        data.pop("quartermaster")
        data["admiral"] = {"name": "boss", "inbox": "/w/admiral", "operator_inbox": "/w/operator",
                           "urgent_push": []}
        self.policy_path.write_text(yamlio.dump_yaml(data), encoding="utf-8")
        self.env["HERDR_PANE_ID"] = "w9:p1"
        code, _, err = self.command("add", "grant", "pro", "5", "--until", "1h", "--quartermaster-call")
        self.assertEqual(code, 0, err)
        saved = yamlio.load_yaml(self.state / "budget-records.yaml")["records"]
        self.assertEqual(saved[0]["set_by"]["role"], "admiral")


if __name__ == "__main__":
    unittest.main()
