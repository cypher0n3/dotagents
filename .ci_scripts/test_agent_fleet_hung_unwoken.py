#!/usr/bin/env python3
"""Tests for a captain or quartermaster hung before its first delivered wake (R-FLEET-049)."""

from __future__ import annotations

import time
import unittest
import unittest.mock
from pathlib import Path
from types import SimpleNamespace

from agent_fleet_test_support import RULE, agent, lib
from test_agent_fleet_daemon import PENDING_TASK
from test_agent_fleet_noidle import WINDOW, QuartermasterCase, LadderCase, eventlog
from test_agent_fleet_notify import enable

TICK = 60
noidle_captain = lib("noidle_captain")


class HungMessageTests(unittest.TestCase):
    def test_long_names_and_paths_keep_the_action_and_complete_card_location(self) -> None:
        name = "control-alpha-captain"
        action = f"Check its pane, or run fleet_agents.py agent relaunch {name}"
        key = f"no-idle:{name}"
        ctx = SimpleNamespace(pane_bad={name: 0}, now=1200, policy={})
        for extra in ("", "/" + "project/" * 14):
            where = ("/home/operator/projects/github/dotagents_fleet-batch-wip" + extra
                     + f"/agents/{name}/decisions.yaml")
            with self.subTest(where=where), \
                    unittest.mock.patch.object(noidle_captain, "last_output", return_value="working " * 15):
                notice = noidle_captain.hung_notice(ctx, name)
                _, body = noidle_captain.notify.message("alpha", notice, where, key)
            self.assertLessEqual(len(body), 400)
            self.assertIn(action, body)
            self.assertTrue(body.endswith(f"Card {key} in {where}."), body)
            if extra:
                self.assertNotIn("last output", body)
            else:
                self.assertIn("last output", body)


class CaptainHungUnwokenTests(LadderCase):
    def setUp(self) -> None:
        super().setUp()
        self.board([])

    def cards(self, command: str) -> list[list[str]]:
        return [call for call in self.world.calls if call[2:3] == [command] and "no-idle:captain" in call]

    def test_a_captain_hung_before_its_first_wake_gets_one_card(self) -> None:
        self.world.agents[0] = agent("w1:p1", "captain", status="blocked")
        self.tick()
        self.assertNotIn("captain", self.daemon.state.get("outcome_checks", {}))
        self.tick(WINDOW)
        self.tick(WINDOW)
        self.tick(WINDOW)
        [card] = self.cards("add")
        self.assertIn("blocked or unknown for one outcome window before any delivered wake", " ".join(card))
        self.assertEqual(self.events("captain"), ["MISS 1 captain hung-unwoken: operator",
                                                  "MISS 2 captain hung-unwoken: operator",
                                                  "MISS 3 captain hung-unwoken: operator"])
        self.world.agents[0] = agent("w1:p1", "captain")
        self.board([{**PENDING_TASK, "status": "in_progress"}])
        self.tick(WINDOW)
        self.assertEqual(len(self.cards("close")), 1)
        self.assertNotIn("captain", self.daemon.state["outcome_checks"])

    def test_a_failed_hung_card_is_retried_next_tick_with_one_miss(self) -> None:
        self.world.agents[0] = agent("w1:p1", "captain", status="blocked")
        self.world.proc_codes["add"] = 2
        self.tick()
        self.tick(WINDOW)
        self.assertEqual(self.last()["decision"], "error")
        self.assertEqual(self.daemon.state["outcome_checks"]["captain"]["card"], False)
        del self.world.proc_codes["add"]
        self.tick(TICK)
        self.assertEqual(self.events("captain"), ["MISS 1 captain hung-unwoken: operator"])
        self.assertEqual(len(self.cards("add")), 2)
        self.assertTrue(self.daemon.state["outcome_checks"]["captain"]["card"])
        self.tick(TICK)
        self.assertEqual(len(self.cards("add")), 2)

    def test_a_hung_card_that_keeps_failing_is_retried_each_tick_without_a_miss(self) -> None:
        self.world.agents[0] = agent("w1:p1", "captain", status="blocked")
        self.world.proc_codes["add"] = 2
        self.tick()
        self.tick(WINDOW)
        self.tick(TICK)
        self.tick(TICK)
        self.assertEqual(len(self.cards("add")), 3)
        self.assertEqual(self.events("captain"), ["MISS 1 captain hung-unwoken: operator"])
        self.assertEqual(self.daemon.state["outcome_checks"]["captain"]["card"], False)

    def test_a_retried_hung_card_after_unblocking_keeps_the_hung_text_and_skips_the_quartermaster(self) -> None:
        self.policy["captains"][0].update(quartermaster="coord",
                                          quartermaster_inbox=str(Path(self.tmp.name) / "coord_in"))
        self.write_policy()
        self.world.agents[0] = agent("w1:p1", "captain", status="blocked")
        self.world.proc_codes["add"] = 2
        self.tick()
        self.tick(WINDOW)
        del self.world.proc_codes["add"]
        self.world.agents[0] = agent("w1:p1", "captain")
        self.tick(TICK)
        self.assertEqual([line for line in self.events("captain") if line.startswith("MISS")],
                         ["MISS 1 captain hung-unwoken: operator"])
        retry = " ".join(self.cards("add")[-1])
        self.assertIn("before any delivered wake", retry)
        self.assertNotIn("hung-unwoken wake", retry)
        self.assertFalse((Path(self.tmp.name) / "coord_in").exists())
        self.assertTrue(self.daemon.state["outcome_checks"]["captain"]["card"])

    def test_a_retried_hung_card_notifies_with_the_hung_text(self) -> None:
        enable(self)
        self.world.tails["w1:p1"] = "earlier\nrunning tests\n\nwaiting on approval\n"
        self.world.agents[0] = agent("w1:p1", "captain", status="blocked")
        self.world.proc_codes["add"] = 2
        self.tick()
        self.tick(WINDOW)
        del self.world.proc_codes["add"]
        self.tick(TICK)
        [body] = [run[-1] for run in self.notify.runs]
        self.assertRegex(body, r"^captain has not responded for \d+ min before any delivered wake; "
                               r"last output \"running tests / waiting on approval\"\. "
                               r"Check its pane, or run fleet_agents\.py agent relaunch "
                         r"captain\. Card no-idle:captain in ")
        self.assertEqual(self.notify.runs[0][-2], "alpha: captain not responding")
        self.assertNotIn("hung-unwoken wake", body)

    def test_a_long_or_chrome_filled_pane_keeps_the_action_and_card_in_the_alert(self) -> None:
        enable(self)
        self.world.agents[0] = agent("w1:p1", "captain", status="blocked")
        self.world.tails["w1:p1"] = "\n".join(["x " * 150, RULE, "> ", "─" * 80, ""])
        self.tick()
        self.tick(WINDOW)
        [body] = [run[-1] for run in self.notify.runs]
        self.assertLessEqual(len(body), 400)
        self.assertIn(f'last output "{"x " * 59}x…"', body)
        self.assertIn("Check its pane, or run fleet_agents.py agent relaunch captain. Card no-idle:captain in ", body)
        self.assertTrue(body.endswith("decisions.yaml."), body)

    def test_the_excerpt_masks_a_secret_and_the_policy_switch_removes_it(self) -> None:
        enable(self)
        self.world.agents[0] = agent("w1:p1", "captain", status="blocked")
        self.world.tails["w1:p1"] = "export GH_TOKEN=ghp_FAKE0000FAKE0000\nrunning tests\n"
        self.tick()
        self.tick(WINDOW)
        self.assertIn('last output "export GH_TOKEN=[masked] / running tests"', self.notify.runs[0][-1])
        self.assertNotIn("FAKE0000", self.notify.runs[0][-1])

    def test_the_policy_can_turn_the_excerpt_off(self) -> None:
        enable(self)
        self.policy.setdefault("notify", {})["hung_excerpt"] = False
        self.write_policy()
        self.world.agents[0] = agent("w1:p1", "captain", status="blocked")
        self.world.tails["w1:p1"] = "running tests\n"
        self.tick()
        self.tick(WINDOW)
        [body] = [run[-1] for run in self.notify.runs]
        self.assertNotIn("last output", body)
        self.assertFalse([call for call in self.world.herdr_calls if call[:3] == ["pane", "read", "w1:p1"]
                          and call[3:5] == ["--source", "recent"] and call[-1] == str(noidle_captain.READ_LINES)])

    def test_a_slow_pane_read_leaves_the_output_out(self) -> None:
        enable(self)
        self.world.agents[0] = agent("w1:p1", "captain", status="blocked")
        fast = self.world.herdr_run

        def slow(argv: list[str]) -> str:
            if argv[:3] == ["pane", "read", "w1:p1"] and argv[3:5] == ["--source", "recent"]:
                time.sleep(0.3)
            return fast(argv)

        self.world.herdr_run = slow
        with unittest.mock.patch.object(noidle_captain, "TAIL_SECONDS", 0.05):
            self.tick()
            self.tick(WINDOW)
        [body] = [run[-1] for run in self.notify.runs]
        self.assertRegex(body, r"^captain has not responded for \d+ min before any delivered wake\. Check its pane")
        self.assertNotIn("hung-unwoken wake", body)

    def test_a_missing_captain_gets_no_hung_card(self) -> None:
        del self.world.agents[0]
        self.tick()
        self.tick(WINDOW)
        self.assertEqual(self.cards("add"), [])


class QuartermasterHungUnwokenTests(QuartermasterCase):
    def test_a_quartermaster_hung_before_its_first_duty_wake_reaches_the_operator_once(self) -> None:
        self.world.agents[-1] = agent("w0:p1", "coord", status="unknown")
        self.result()
        self.tick()
        self.assertNotIn("coord", self.daemon.state.get("outcome_checks", {}))
        self.tick(WINDOW)
        self.tick(WINDOW)
        self.assertEqual(self.events("coord"), ["MISS 1 coord duty: operator",
                                                "MISS 2 coord duty: operator"])
        [alert] = list(self.operator_inbox.glob("quartermaster-alert_coord_*.md"))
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
        self.assertEqual(self.events("coord"), ["MISS 1 coord duty: operator"])
        self.operator_inbox.unlink()
        self.tick(TICK)
        self.assertEqual(self.events("coord"), ["MISS 1 coord duty: operator"])
        [alert] = list(self.operator_inbox.glob("quartermaster-alert_coord_*.md"))
        text = alert.read_text(encoding="utf-8")
        self.assertIn("missed 1 outcome windows; its pane hung before any delivered duty wake", text)
        self.assertTrue(self.daemon.state["quartermaster"]["outcome_checks"]["coord"]["alerted"])
        self.tick(TICK)
        self.assertEqual(len(list(self.operator_inbox.glob("quartermaster-alert_coord_*.md"))), 1)

    def test_an_alert_still_owed_at_the_next_window_retries_with_that_window_count(self) -> None:
        self.operator_inbox.write_text("not a directory", encoding="utf-8")
        self.world.agents[-1] = agent("w0:p1", "coord", status="unknown")
        self.result()
        self.tick()
        self.tick(WINDOW)
        self.tick(WINDOW)
        self.assertEqual(self.events("coord"), ["MISS 1 coord duty: operator",
                                                "MISS 2 coord duty: operator"])
        self.operator_inbox.unlink()
        self.tick(TICK)
        [alert] = list(self.operator_inbox.glob("quartermaster-alert_coord_*.md"))
        self.assertIn("missed 2 outcome windows; its pane hung before any delivered duty wake",
                      alert.read_text(encoding="utf-8"))
        self.assertNotIn("owed_miss", self.daemon.state["quartermaster"]["outcome_checks"]["coord"])

    def test_the_hung_unwoken_alert_carries_the_logged_miss_count(self) -> None:
        eventlog.append(self.state / eventlog.EVENT_LOG, "MISS 1 coord duty: reprompt", self.world.clock - 1,
                        eventlog.Limits())
        self.world.agents[-1] = agent("w0:p1", "coord", status="unknown")
        self.result()
        self.tick()
        self.tick(WINDOW)
        self.assertEqual(self.events("coord")[-1], "MISS 2 coord duty: operator")
        [alert] = list(self.operator_inbox.glob("quartermaster-alert_coord_*.md"))
        self.assertIn("missed 2 outcome windows", alert.read_text(encoding="utf-8"))

    def test_two_instances_write_one_hung_unwoken_line(self) -> None:
        self.world.agents[-1] = agent("w0:p1", "coord", status="unknown")
        self.result()
        self.tick()
        self.second = self.live_daemon()
        self.tick_twice(WINDOW)
        self.assertEqual(self.events("coord"), ["MISS 1 coord duty: operator"])


if __name__ == "__main__":
    unittest.main()
