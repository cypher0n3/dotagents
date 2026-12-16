#!/usr/bin/env python3
"""Tests for a lead or coordinator hung before its first delivered wake (R-FLEET-049)."""

from __future__ import annotations

import unittest
from pathlib import Path

from agent_fleet_test_support import agent
from test_agent_fleet_daemon import PENDING_TASK
from test_agent_fleet_noidle import WINDOW, CoordinatorCase, LadderCase, eventlog
from test_agent_fleet_notify import enable

TICK = 60


class LeadHungUnwokenTests(LadderCase):
    def setUp(self) -> None:
        super().setUp()
        self.board([])

    def cards(self, command: str) -> list[list[str]]:
        return [call for call in self.world.calls if call[2:3] == [command] and "no-idle:lead" in call]

    def test_a_lead_hung_before_its_first_wake_gets_one_card(self) -> None:
        self.world.agents[0] = agent("w1:p1", "lead", status="blocked")
        self.tick()
        self.assertNotIn("lead", self.daemon.state.get("outcome_checks", {}))
        self.tick(WINDOW)
        self.tick(WINDOW)
        self.tick(WINDOW)
        [card] = self.cards("add")
        self.assertIn("blocked or unknown for one outcome window before any delivered wake", " ".join(card))
        self.assertEqual(self.events("lead"), ["MISS 1 lead hung-unwoken: operator",
                                               "MISS 2 lead hung-unwoken: operator",
                                               "MISS 3 lead hung-unwoken: operator"])
        self.world.agents[0] = agent("w1:p1", "lead")
        self.board([{**PENDING_TASK, "status": "in_progress"}])
        self.tick(WINDOW)
        self.assertEqual(len(self.cards("close")), 1)
        self.assertNotIn("lead", self.daemon.state["outcome_checks"])

    def test_a_failed_hung_card_is_retried_next_tick_with_one_miss(self) -> None:
        self.world.agents[0] = agent("w1:p1", "lead", status="blocked")
        self.world.proc_codes["add"] = 2
        self.tick()
        self.tick(WINDOW)
        self.assertEqual(self.last()["decision"], "error")
        self.assertEqual(self.daemon.state["outcome_checks"]["lead"]["card"], False)
        del self.world.proc_codes["add"]
        self.tick(TICK)
        self.assertEqual(self.events("lead"), ["MISS 1 lead hung-unwoken: operator"])
        self.assertEqual(len(self.cards("add")), 2)
        self.assertTrue(self.daemon.state["outcome_checks"]["lead"]["card"])
        self.tick(TICK)
        self.assertEqual(len(self.cards("add")), 2)

    def test_a_hung_card_that_keeps_failing_is_retried_each_tick_without_a_miss(self) -> None:
        self.world.agents[0] = agent("w1:p1", "lead", status="blocked")
        self.world.proc_codes["add"] = 2
        self.tick()
        self.tick(WINDOW)
        self.tick(TICK)
        self.tick(TICK)
        self.assertEqual(len(self.cards("add")), 3)
        self.assertEqual(self.events("lead"), ["MISS 1 lead hung-unwoken: operator"])
        self.assertEqual(self.daemon.state["outcome_checks"]["lead"]["card"], False)

    def test_a_retried_hung_card_after_unblocking_keeps_the_hung_text_and_skips_the_coordinator(self) -> None:
        self.policy["leads"][0].update(coordinator="coord", coordinator_inbox=str(Path(self.tmp.name) / "coord_in"))
        self.write_policy()
        self.world.agents[0] = agent("w1:p1", "lead", status="blocked")
        self.world.proc_codes["add"] = 2
        self.tick()
        self.tick(WINDOW)
        del self.world.proc_codes["add"]
        self.world.agents[0] = agent("w1:p1", "lead")
        self.tick(TICK)
        self.assertEqual([line for line in self.events("lead") if line.startswith("MISS")],
                         ["MISS 1 lead hung-unwoken: operator"])
        retry = " ".join(self.cards("add")[-1])
        self.assertIn("before any delivered wake", retry)
        self.assertNotIn("hung-unwoken wake", retry)
        self.assertFalse((Path(self.tmp.name) / "coord_in").exists())
        self.assertTrue(self.daemon.state["outcome_checks"]["lead"]["card"])

    def test_a_retried_hung_card_notifies_with_the_hung_text(self) -> None:
        enable(self)
        self.world.agents[0] = agent("w1:p1", "lead", status="blocked")
        self.world.proc_codes["add"] = 2
        self.tick()
        self.tick(WINDOW)
        del self.world.proc_codes["add"]
        self.tick(TICK)
        [body] = [run[-1] for run in self.notify.runs]
        self.assertIn("its pane is hung before any delivered wake", body)
        self.assertNotIn("hung-unwoken wake", body)

    def test_a_missing_lead_gets_no_hung_card(self) -> None:
        del self.world.agents[0]
        self.tick()
        self.tick(WINDOW)
        self.assertEqual(self.cards("add"), [])


class CoordinatorHungUnwokenTests(CoordinatorCase):
    def test_a_coordinator_hung_before_its_first_duty_wake_reaches_the_operator_once(self) -> None:
        self.world.agents[-1] = agent("w0:p1", "coord", status="unknown")
        self.result()
        self.tick()
        self.assertNotIn("coord", self.daemon.state.get("outcome_checks", {}))
        self.tick(WINDOW)
        self.tick(WINDOW)
        self.assertEqual(self.events("coord"), ["MISS 1 coord hung-unwoken: operator",
                                                "MISS 2 coord duty: operator"])
        [alert] = list(self.operator_inbox.glob("coordinator-alert_coord_*.md"))
        self.assertIn("before any delivered duty wake", alert.read_text(encoding="utf-8"))

    def test_a_failed_hung_unwoken_alert_is_retried_next_tick_with_one_miss(self) -> None:
        self.operator_inbox.write_text("not a directory", encoding="utf-8")
        self.world.agents[-1] = agent("w0:p1", "coord", status="unknown")
        self.result()
        self.tick()
        self.tick(WINDOW)
        self.assertTrue(any(entry["decision"] == "error" and "operator alert not written" in entry["skip_reason"]
                            for entry in self.decisions("coord")))
        self.tick(TICK)
        self.assertEqual(self.events("coord"), ["MISS 1 coord hung-unwoken: operator"])
        self.operator_inbox.unlink()
        self.tick(TICK)
        self.assertEqual(self.events("coord"), ["MISS 1 coord hung-unwoken: operator"])
        [alert] = list(self.operator_inbox.glob("coordinator-alert_coord_*.md"))
        text = alert.read_text(encoding="utf-8")
        self.assertIn("missed 1 outcome windows; its pane hung before any delivered duty wake", text)
        self.assertTrue(self.daemon.state["outcome_checks"]["coord"]["alerted"])
        self.tick(TICK)
        self.assertEqual(len(list(self.operator_inbox.glob("coordinator-alert_coord_*.md"))), 1)

    def test_an_alert_still_owed_at_the_next_window_retries_with_that_window_count(self) -> None:
        self.operator_inbox.write_text("not a directory", encoding="utf-8")
        self.world.agents[-1] = agent("w0:p1", "coord", status="unknown")
        self.result()
        self.tick()
        self.tick(WINDOW)
        self.tick(WINDOW)
        self.assertEqual(self.events("coord"), ["MISS 1 coord hung-unwoken: operator",
                                                "MISS 2 coord duty: operator"])
        self.operator_inbox.unlink()
        self.tick(TICK)
        [alert] = list(self.operator_inbox.glob("coordinator-alert_coord_*.md"))
        self.assertIn("missed 2 outcome windows; its pane hung before any delivered duty wake",
                      alert.read_text(encoding="utf-8"))
        self.assertNotIn("owed_miss", self.daemon.state["outcome_checks"]["coord"])

    def test_the_hung_unwoken_alert_carries_the_logged_miss_count(self) -> None:
        eventlog.append(self.state / eventlog.EVENT_LOG, "MISS 1 coord duty: reprompt", self.world.clock - 1,
                        eventlog.Limits())
        self.world.agents[-1] = agent("w0:p1", "coord", status="unknown")
        self.result()
        self.tick()
        self.tick(WINDOW)
        self.assertEqual(self.events("coord")[-1], "MISS 2 coord hung-unwoken: operator")
        [alert] = list(self.operator_inbox.glob("coordinator-alert_coord_*.md"))
        self.assertIn("missed 2 outcome windows", alert.read_text(encoding="utf-8"))

    def test_two_instances_write_one_hung_unwoken_line(self) -> None:
        self.world.agents[-1] = agent("w0:p1", "coord", status="unknown")
        self.result()
        self.tick()
        self.second = self.live_daemon()
        self.tick_twice(WINDOW)
        self.assertEqual(self.events("coord"), ["MISS 1 coord hung-unwoken: operator"])


if __name__ == "__main__":
    unittest.main()
