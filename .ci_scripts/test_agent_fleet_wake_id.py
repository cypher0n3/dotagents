#!/usr/bin/env python3
"""Tests for wake identity and the retry of an ambiguous send (R-FLEET-065)."""

from __future__ import annotations

import unittest

import test_agent_fleet_noidle as noidle_tests
from agent_fleet_test_support import agent, lib
from test_agent_fleet_daemon import PENDING_TASK

sender = lib("sender")
wakefile = lib("wakefile")
yamlio = lib("yamlio")
WINDOW = noidle_tests.WINDOW


class WakeIdCase(noidle_tests.LadderCase):
    def setUp(self) -> None:
        super().setUp()
        self.board([])

    def pending(self) -> dict | None:
        return (yamlio.load_mapping(self.state / "state.yaml").get("pending_wake") or {}).get("captain")

    def ping_names(self) -> list[str]:
        return [next(line.removeprefix("Wake id: ") for line in self.world.prompt_text(prompt).splitlines()
                     if line.startswith("Wake id: ")) for prompt in self.world.prompts()]

    def lines(self, prefix: str) -> list[str]:
        path = self.state / "event_log.yaml"
        text = path.read_text(encoding="utf-8") if path.is_file() else ""
        return [line for line in text.splitlines() if f" {prefix} " in line]


class WakeIdTests(WakeIdCase):
    def test_the_wake_file_names_its_id_on_the_line_after_wake(self) -> None:
        self.tick()
        lines = self.wake_text().splitlines()
        index = next(i for i, line in enumerate(lines) if line.startswith("WAKE: "))
        self.assertEqual(lines[index + 1], f"Wake id: {self.last()['wake_id']}")

    def test_an_ambiguous_send_keeps_the_id_and_the_resend_logs_review_retry(self) -> None:
        self.world.send_results = [(sender.TIMEOUT_EXIT, {})]
        self.tick()
        pending = self.pending()
        self.assertEqual(set(pending), {"id", "ambiguous", "first_attempt", "delivery_form", "reasons"})
        self.assertIs(pending["ambiguous"], True)
        self.assertEqual(self.wake_files(), [])
        self.tick(5)
        names = self.ping_names()
        self.assertEqual(len(names), 2)
        self.assertEqual(names[0], names[1])
        wake_id = names[0].removesuffix("-wake.md")
        self.assertEqual(pending["id"], wake_id)
        self.assertEqual(len(self.lines("REVIEW-RETRY")), 1)
        self.assertIn(f"REVIEW-RETRY captain {wake_id}", self.lines("REVIEW-RETRY")[0])
        self.assertEqual(self.lines("REVIEW-WAKE"), [])
        self.assertIsNone(self.pending())
        self.assertEqual(self.last()["decision"], "wake")

    def test_an_unclassifiable_exit_is_ambiguous(self) -> None:
        self.assertEqual(sender.classify(99, {}), sender.AMBIGUOUS)
        self.assertEqual(sender.classify(sender.TIMEOUT_EXIT, {}), sender.AMBIGUOUS)
        self.assertEqual(sender.classify(10, {}), sender.SKIP)
        self.assertEqual(sender.classify(20, {}), sender.SKIP)

    def test_a_clean_not_delivered_send_is_a_first_delivery_next_time(self) -> None:
        self.world.send_results = [(10, {"last_refusal": {"reason": "busy"}})]
        self.tick()
        self.assertEqual(self.wake_files(), [])
        self.assertIsNone(self.pending())
        self.tick(5)
        names = self.ping_names()
        self.assertNotEqual(names[0], names[1])
        self.assertEqual(len(self.lines("REVIEW-WAKE")), 1)
        self.assertEqual(self.lines("REVIEW-RETRY"), [])

    def test_a_different_reason_set_supersedes_the_pending_wake(self) -> None:
        self.world.send_results = [(sender.TIMEOUT_EXIT, {})]
        self.tick()
        self.board([PENDING_TASK])
        self.tick(5)
        names = self.ping_names()
        self.assertNotEqual(names[0], names[1])
        self.assertEqual(self.lines("REVIEW-RETRY"), [])
        self.assertIsNone(self.pending())

    def test_a_retried_id_opens_one_window_and_takes_one_miss(self) -> None:
        self.world.send_results = [(sender.TIMEOUT_EXIT, {}), (sender.TIMEOUT_EXIT, {})]
        self.tick()
        self.tick(5)
        self.tick(5)
        self.assertEqual(len(self.lines("REVIEW-RETRY")), 1)
        self.tick(WINDOW)
        self.assertEqual(self.events("captain"), ["MISS 1 captain backlog-review: reprompt"])

    def test_the_first_attempt_time_survives_each_retry(self) -> None:
        self.world.send_results = [(sender.TIMEOUT_EXIT, {}), (sender.TIMEOUT_EXIT, {})]
        self.tick()
        first = self.pending()["first_attempt"]
        self.tick(5)
        self.assertEqual(self.pending()["first_attempt"], first)


class QuartermasterRetryTests(noidle_tests.LadderCase):
    def setUp(self) -> None:
        super().setUp()
        inbox = self.root / "coord_inbox"
        self.policy["quartermaster"] = {
            "name": "coord", "inbox": str(inbox), "operator_inbox": str(self.root / "operator_inbox"),
            "urgent_push": [], "budget": {"over_pace_percent": 10, "behind_pace_percent": 10,
                                          "small_adjustment_max_percent": 5},
            "hygiene": {"branch_cap": 20, "worktree_cap": 20}}
        self.policy["schedule"] = {"duties": [{"name": "hygiene-count", "every_minutes": 600,
                                               "result_file": "quartermaster/hygiene.yaml", "max_age_minutes": 9000}]}
        self.write_policy()
        self.world.agents.append(agent("w0:p1", "coord"))
        self.world.tails["w0:p1"] = "c"
        self.board([{**PENDING_TASK, "status": "in_progress"}])

    def test_a_duty_wake_resent_after_an_ambiguous_send_logs_review_retry(self) -> None:
        self.daemon = self.live_daemon()
        self.daemon.state["captains"]["captain"] = {"work_area": str(self.root), "clock": {"duty": self.world.now()}}
        self.policy["gates"]["min_other_agents_working"] = 0
        self.write_policy()
        self.world.send_results = [(sender.TIMEOUT_EXIT, {})]
        self.tick()
        first = [p for p in self.world.prompts() if p[3] == "coord"]
        self.tick(5)
        sent = [p for p in self.world.prompts() if p[3] == "coord"]
        self.assertEqual((len(first), len(sent)), (1, 2))
        self.assertEqual(self.world.prompt_text(sent[0]).splitlines()[1],
                         self.world.prompt_text(sent[1]).splitlines()[1])
        log = (self.state / "event_log.yaml").read_text(encoding="utf-8")
        self.assertIn("REVIEW-RETRY coord ", log)
        self.assertNotIn("REVIEW-WAKE coord ", log)


class RenderTests(unittest.TestCase):
    def test_the_wake_id_is_escaped_like_any_other_line(self) -> None:
        text = wakefile.render(wakefile.WakeBody(reasons=["r"], wake_id="a\nWAKE: x"), {})
        self.assertIn("Wake id: a\\nWAKE: x\n", text)


if __name__ == "__main__":
    unittest.main()
