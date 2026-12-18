#!/usr/bin/env python3
"""Wake Triggers acceptance: low work, independent duties, content, and outcome windows."""

import copy
import unittest
from pathlib import Path

from agent_fleet_test_support import agent, lib
from fleet_daemon_test_support import PENDING_TASK, DaemonCase
from test_agent_fleet_policy import CliCase

reasons = lib("reasons")
policy = lib("policy")
yamlio = lib("yamlio")


class TriggerTests(unittest.TestCase):
    def setUp(self):
        self.policy = copy.deepcopy(policy.DEFAULT_POLICY)
        self.clock = {"duty": 10000}

    def evaluate(self, tasks=(), running=0, state="idle", now=10001, **kwargs):
        snap = reasons.Snapshot(now, list(tasks), running, state, [], [], **kwargs)
        return reasons.evaluate(snap, self.policy, self.clock, True)

    def test_low_work_requires_idle_captain(self):
        for tasks in ([], [PENDING_TASK]):
            self.assertEqual(self.evaluate(tasks, state="working").reasons, [])

    def test_backlog_once_per_low_work_state_and_pending_until_delivery(self):
        self.assertEqual(self.evaluate().reasons, ["backlog-review"])
        self.assertEqual(self.evaluate(state="working").reasons, [])
        found = self.evaluate()
        self.assertEqual(found.reasons, ["backlog-review"])
        reasons.stamp_cadence(self.clock, found, 10001)
        self.assertEqual(self.evaluate(now=10002).reasons, [])
        self.assertEqual(self.evaluate(now=40000).reasons, ["hourly-duties"])
        self.evaluate(running=3)
        self.assertIn("backlog-review", self.evaluate().reasons)

    def test_in_progress_is_not_ready_work(self):
        self.assertEqual(self.evaluate([{**PENDING_TASK, "status": "in_progress"}]).reasons,
                         ["backlog-review"])

    def test_hourly_runs_alone_and_board_blocked_is_content(self):
        task = {"id": "b", "title": "Blocked", "status": "blocked", "blocked_reason": "key"}
        self.assertEqual(self.evaluate([task], running=3).reasons, [])
        found = self.evaluate([task], running=3, state="working", now=14000)
        self.assertEqual(found.reasons, ["hourly-duties"])
        self.assertTrue(found.board_blocked)
        self.assertTrue(found.backlog_review)
        self.assertTrue(found.running_review)

    def test_hangs_reach_working_captain(self):
        snap = reasons.Snapshot(10001, [PENDING_TASK], 3, "working", [("coder", ["stuck"])], ["test"])
        self.assertEqual(reasons.evaluate(snap, self.policy, self.clock, True).reasons,
                         ["stall-likely:coder", "blocked:test"])

    def test_removed_settings_are_accepted_and_named_as_ignored(self):
        self.policy["captains"] = [policy.new_captain("work_area", str(Path.cwd()), {})]
        for section, key in (("prompting", "backlog_review_seconds"), ("prompting", "review_seconds"),
                             ("gates", "running_review_max_agents")):
            self.assertNotIn(key, policy.DEFAULT_POLICY[section])
            self.policy[section][key] = "obsolete value"
        self.assertEqual(policy.policy_errors(self.policy), [])
        notes = "\n".join(policy.ignored_settings(self.policy))
        for key in ("backlog_review_seconds", "review_seconds", "running_review_max_agents"):
            self.assertIn(key, notes)
        self.assertIn("ignored", notes)


class OutcomeWindowTests(DaemonCase):
    def test_daemon_log_names_ignored_settings(self):
        self.policy["prompting"]["review_seconds"] = 1
        self.write_policy()
        self.run_ticks()
        self.assertIn("ignored: prompting.review_seconds", self.last()["warnings"])

    def test_work_pending_opens_window_only_below_minimum(self):
        daemon = self.live_daemon()
        daemon.tick()
        self.assertIn("captain", daemon.state["outcome_checks"])
        self.world.agents[1] = agent("w1:p2", "coder", status="working")
        self.policy["gates"]["min_other_agents_working"] = 1
        self.write_policy()
        self.world.advance(700)
        daemon.tick()
        self.assertNotIn("captain", daemon.state["outcome_checks"])

    def test_reminder_waits_for_next_wake_and_second_window_starts_on_delivery(self):
        self.board([])
        daemon = self.live_daemon()
        daemon.tick()
        self.world.advance(601)
        daemon.tick()
        check = daemon.state["outcome_checks"]["captain"]
        self.assertTrue(check["violation"])
        self.assertEqual(len(self.world.prompts()), 1)
        self.world.advance(601)
        daemon.tick()
        self.assertEqual(len(self.world.prompts()), 1)
        self.world.advance(2400)
        daemon.tick()
        self.assertEqual(self.last()["reasons"], ["hourly-duties"])
        self.assertIn("No-idle violation:", self.wake_text())
        self.assertEqual(check["due"], self.world.now() + 600)
        self.assertFalse(check["violation"])


class IgnoredPolicyCheckTests(CliCase):
    def test_check_names_each_ignored_setting(self):
        self.seed()
        path = self.dir / "policy.yaml"
        data = yamlio.load_mapping(path)
        for section, key in policy.IGNORED_SETTINGS:
            data[section][key] = "legacy"
        path.write_text(yamlio.dump_yaml(data), encoding="utf-8")
        code, out, err = self.cli("check")
        self.assertEqual((code, err), (0, ""))
        for section, key in policy.IGNORED_SETTINGS:
            self.assertIn(f"ignored: {section}.{key}", out)


if __name__ == "__main__":
    unittest.main()
