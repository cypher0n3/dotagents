#!/usr/bin/env python3
"""Tests for the no-idle outcome checks and escalation ladders of the fleet-monitor daemon."""

from __future__ import annotations

import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from agent_fleet_test_support import NO_XDG_ENV, RULE, agent, lib
from test_agent_fleet_daemon import PENDING_TASK, DaemonCase

eventlog = lib("eventlog")
noidle_log = lib("noidle_log")
noidle_outcome = lib("noidle_outcome")
noidle_captain = lib("noidle_captain")
noidle_quartermaster = lib("noidle_quartermaster")
policy_mod = lib("policy")
duty_flags = lib("duty_flags")
wakelog = lib("wakelog")

WINDOW = 600
DRAFT_SCREEN = f"output\n{RULE}\n> half typed\n{RULE}\n"


def stamped(text: str, when: str = "2027-01-15T08:00:00Z") -> str:
    return f"{when} {text}"


class MissCountTests(unittest.TestCase):
    def test_counts_from_the_newest_miss_or_checked_line(self) -> None:
        lines = [stamped("MISS 1 captain backlog-review: reprompt"), stamped("MISS 2 captain backlog-review: operator"),
                 stamped("REVIEW-WAKE captain backlog-review /x"), stamped("MISS 7 other running-review: operator")]
        self.assertEqual(noidle_log.miss_count(lines, "captain"), 2)
        self.assertEqual(noidle_log.miss_count([*lines, stamped("CHECKED captain backlog-review: board")],
                                               "captain"), 0)
        self.assertEqual(noidle_log.miss_count([], "captain"), 0)

    def test_rotated_log_resumes_from_the_surviving_rung(self) -> None:
        self.assertEqual(noidle_log.miss_count([stamped("MISS 3 captain running-review: operator")], "captain"), 3)
        self.assertEqual(noidle_log.miss_count([stamped("REVIEW-WAKE captain backlog-review /x")], "captain"), 0)

    def test_rungs(self) -> None:
        self.assertEqual([noidle_captain.pick_rung(n, False, True) for n in (1, 2, 3)],
                         ["reprompt", "admiral", "operator"])
        self.assertEqual(noidle_captain.pick_rung(2, False, False), "operator")
        self.assertEqual(noidle_captain.pick_rung(1, True, True), "operator")
        self.assertEqual([noidle_quartermaster.pick_rung(n, False) for n in (1, 2)], ["reprompt", "operator"])
        self.assertEqual(noidle_quartermaster.pick_rung(1, True), "operator")


class LockedLadderTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / eventlog.EVENT_LOG

    def test_concurrent_checks_never_write_the_same_miss(self) -> None:
        def decide(lines: list[str]) -> str:
            count = noidle_log.miss_count(lines, "captain") + 1
            time.sleep(0.05)
            return noidle_log.miss(count, "captain", "backlog-review", "reprompt")

        threads = [threading.Thread(target=eventlog.decide_append, args=(self.path, decide, 0, eventlog.Limits()))
                   for _ in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        texts = [line.split(" ", 2)[2] for line in eventlog.entries(self.path.read_text(encoding="utf-8"))]
        self.assertEqual([text.split(" ")[0] for text in texts], ["1", "2"])

    def test_decided_since_reads_only_ladder_lines_at_or_after_the_time(self) -> None:
        lines = [stamped("MISS 1 captain backlog-review: reprompt"),
                 stamped("CHECKED other duty: x", "2027-01-15T09:00:00Z"),
                 stamped("REVIEW-WAKE captain backlog-review /x", "2027-01-15T09:00:00Z")]
        since = noidle_log.parse_time("2027-01-15T08:00:00Z")
        self.assertTrue(noidle_log.decided_since(lines, "captain", since))
        self.assertFalse(noidle_log.decided_since(lines, "captain", since + 1))
        self.assertTrue(noidle_log.decided_since(lines, "other", since + 1))

    def test_same_second_rotations_keep_every_backup_in_order(self) -> None:
        bounds = eventlog.Limits(max_entries=1, keep=10)
        for number in range(4):
            eventlog.append(self.path, f"e{number}", 0, bounds)
        backups = eventlog.backups(self.path)
        self.assertEqual([eventlog.entries(path.read_text(encoding="utf-8"))[0].split(" ")[1] for path in backups],
                         ["e0", "e1", "e2"])

    def test_a_rotation_after_pruning_takes_the_next_sequence(self) -> None:
        bounds = eventlog.Limits(max_entries=1, keep=1)
        for number in range(3):
            eventlog.append(self.path, f"e{number}", 0, bounds)
        self.assertEqual([path.name.split("-")[2] for path in eventlog.backups(self.path)], ["000001"])
        eventlog.append(self.path, "e3", 0, bounds)
        self.assertEqual([path.name.split("-")[2] for path in eventlog.backups(self.path)], ["000002"])

    def test_sequences_past_three_digits_still_sort_in_order(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.with_name(f"{self.path.name}.bak-19700101T000000-000999-rotate").write_text("[]\n", encoding="utf-8")
        eventlog.append(self.path, "e0", 0, eventlog.Limits(max_entries=1, keep=10))
        eventlog.append(self.path, "e1", 0, eventlog.Limits(max_entries=1, keep=10))
        self.assertEqual([path.name.split("-")[2] for path in eventlog.backups(self.path)], ["000999", "001000"])

    def fill(self, texts: list[str], bounds: object) -> None:
        for second, text in enumerate(texts):
            eventlog.append(self.path, text, second, bounds)

    def live(self) -> list[str]:
        return eventlog.entries(self.path.read_text(encoding="utf-8"))

    def test_a_pruned_rotation_carries_each_ladder_forward(self) -> None:
        bounds = eventlog.Limits(max_entries=5, keep=0)
        self.fill(["MISS 1 captain backlog-review: reprompt", "MISS 2 captain backlog-review: quartermaster",
                   "CHECKED coord duty: quartermaster-line", "MISS 1 coord duty: reprompt",
                   "REVIEW-WAKE captain backlog-review /x", "next"], bounds)
        self.assertEqual(eventlog.backups(self.path), [])
        live = self.live()
        self.assertEqual([line.split(" carried-from ")[0] for line in live[:2]],
                         ["1970-01-01T00:00:01Z MISS 2 captain backlog-review: quartermaster",
                          "1970-01-01T00:00:03Z MISS 1 coord duty: reprompt"])
        self.assertTrue(live[0].endswith("carried-from event_log.yaml.bak-19700101T000005-000000-rotate"))
        self.assertEqual(noidle_log.miss_count(live, "captain"), 2)
        self.assertEqual(noidle_log.miss_count(live, "coord"), 1)
        self.assertFalse(noidle_log.decided_since(live, "captain", 5))

    def test_a_carried_checked_line_still_resets_the_ladder(self) -> None:
        bounds = eventlog.Limits(max_entries=2, keep=0)
        self.fill(["MISS 1 captain backlog-review: reprompt", "CHECKED captain backlog-review: board", "next"], bounds)
        self.assertEqual(len(self.live()), 2)
        self.assertEqual(noidle_log.miss_count(self.live(), "captain"), 0)

    def test_repeated_rotations_keep_one_carried_line_per_ladder(self) -> None:
        bounds = eventlog.Limits(max_entries=2, keep=0)
        self.fill(["MISS 3 captain backlog-review: operator", *[f"e{number}" for number in range(6)]], bounds)
        carried = [line for line in self.live() if "carried-from" in line]
        self.assertEqual(len(carried), 1)
        self.assertEqual(carried[0].count("carried-from"), 1)
        self.assertEqual(noidle_log.miss_count(self.live(), "captain"), 3)


class QuartermasterOutcomeLineTests(unittest.TestCase):
    since = 1_800_000_000.0

    def outcome(self, text: str, flagged: bool = False, when: str = "2027-01-15T08:00:00Z") -> bool:
        return noidle_log.quartermaster_outcome([stamped(text, when)], "coord", ["w1"], self.since, flagged)

    def test_only_the_exact_form_for_the_checked_wake_counts(self) -> None:
        self.assertTrue(self.outcome("OUTCOME coord duty=w1 kind=acted"))
        self.assertTrue(self.outcome("OUTCOME coord duty=w1 kind=escalated", flagged=True))
        self.assertFalse(self.outcome("OUTCOME coord duty=w2 kind=acted"))
        self.assertFalse(self.outcome("OUTCOME other duty=w1 kind=acted"))
        self.assertFalse(self.outcome("OUTCOME coord duty=w1 kind=maybe"))
        self.assertFalse(self.outcome("CHECKED coord duty: quartermaster-line"))
        self.assertFalse(self.outcome("OUTCOME coord duty=w1 kind=acted", when="2020-01-01T00:00:00Z"))

    def test_none_needed_counts_only_for_an_unflagged_wake(self) -> None:
        self.assertTrue(self.outcome("OUTCOME coord duty=w1 kind=none-needed"))
        self.assertFalse(self.outcome("OUTCOME coord duty=w1 kind=none-needed", flagged=True))


class DutyFlagTests(unittest.TestCase):
    def flagged(self, text: str | None) -> bool:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "result.yaml"
            if text is not None:
                path.write_text(text, encoding="utf-8")
            return duty_flags.result_flagged(path)

    def test_known_flags_and_clean_results(self) -> None:
        self.assertFalse(self.flagged("pools:\n  - name: a\n"))
        self.assertFalse(self.flagged("repos:\n  - repo: x\n    over_cap: false\n"))
        for flag in ("over_pace", "behind_pace", "reset_mismatch"):
            self.assertTrue(self.flagged(f"pools:\n  - name: a\n    flag: {flag}\n"))
        self.assertTrue(self.flagged("repos:\n  - repo: x\n    over_cap: true\n"))

    def test_unknown_or_malformed_counts_as_flagged(self) -> None:
        self.assertTrue(self.flagged("pools:\n  - name: a\n    flag: weird\n"))
        self.assertTrue(self.flagged("repos:\n  - repo: x\n    over_cap: 'yes'\n"))
        self.assertTrue(self.flagged("pools: 3\n"))
        self.assertTrue(self.flagged("repos:\n  - just-a-string\n"))
        self.assertTrue(self.flagged("- not a mapping\n"))
        self.assertTrue(self.flagged("pools: [\n"))
        self.assertTrue(self.flagged(None))
        self.assertTrue(self.flagged("other: 1\n"))
        self.assertTrue(self.flagged(""))

    def test_captain_hang_entries(self) -> None:
        entry = wakelog.Entry
        self.assertFalse(duty_flags.captains_flagged([entry("t", "wake", reasons=["work-pending"])]))
        self.assertTrue(duty_flags.captains_flagged([entry("t", "wake", reasons=["stall-likely:coder"])]))
        self.assertTrue(duty_flags.captains_flagged([entry("t", "skip", reasons=["blocked:coder"])]))
        self.assertTrue(duty_flags.captains_flagged([entry("t", "skip", warnings=["watch-miss: coder (1/3)"])]))
        self.assertTrue(duty_flags.captains_flagged([entry("t", "skip", warnings=[
            "hang-batched: stall and blocked reasons wait for hang_watch.min_minutes_between_wakes"])]))


class CaptainOutcomeTests(unittest.TestCase):
    def test_outcomes(self) -> None:
        tasks = [PENDING_TASK]
        check = {"reason": "backlog-review", "wake": 1_800_000_000.0, "digest": noidle_outcome.board_digest(tasks)}
        self.assertEqual(noidle_outcome.captain_outcome(check, tasks, [], "captain", 2), "")
        self.assertEqual(noidle_outcome.captain_outcome({**check, "reason": "running-review"}, tasks, [], "captain", 1),
                         "motion")
        self.assertEqual(noidle_outcome.captain_outcome(check, [{**PENDING_TASK, "status": "in_progress"}],
                                                        [], "captain",
                                                        0), "board")
        card = {"question": "blocked: need direction on X", "requester": "captain", "created": "2027-12-01T00:00:00Z"}
        self.assertEqual(noidle_outcome.captain_outcome(check, tasks, [card], "captain", 0), "blocked-card")
        self.assertEqual(noidle_outcome.captain_outcome(check, tasks, [{**card, "requester": "x"}], "captain", 0), "")
        notional = {**PENDING_TASK, "tags": ["notional"], "created": "2027-12-01T00:00:00Z"}
        self.assertEqual(noidle_outcome.captain_outcome({**check, "digest": noidle_outcome.board_digest([notional])},
                                                        [notional], [], "captain", 0), "notional")


class LadderCase(DaemonCase):
    def setUp(self) -> None:
        super().setUp()
        self.daemon = None

    def tick(self, advance: float = 0) -> None:
        """Advance the fake clock and run one tick of one live daemon, so in-memory pane tracking persists."""
        if self.daemon is None:
            self.daemon = self.live_daemon()
        self.world.advance(advance)
        self.daemon.tick()

    def tick_twice(self, advance: float) -> list[str]:
        """Tick the live daemon and a second instance that loaded the same state, at the same moment."""
        self.world.advance(advance)
        self.daemon.tick()
        self.second.tick()
        return [entry.get("skip_reason", "") for entry in self.log()]

    def events(self, name: str) -> list[str]:
        path = self.state / eventlog.EVENT_LOG
        lines = eventlog.entries(path.read_text(encoding="utf-8")) if path.is_file() else []
        texts = [line.split(" ", 1)[1] for line in lines]
        return [" ".join(text.split(" ")[:3]) if text.startswith("REVIEW-WAKE ") else text for text in texts
                if text.split(" ")[0] in ("REVIEW-WAKE", "CHECKED", "MISS") and f" {name} " in f"{text} "]


class CaptainLadderTests(LadderCase):
    def setUp(self) -> None:
        super().setUp()
        self.board([])
        self.policy["prompting"]["duty_seconds"] = 660
        self.write_policy()

    def cards(self, command: str) -> list[list[str]]:
        return [call for call in self.world.calls if call[2:3] == [command] and "no-idle:captain" in call]

    def test_each_rung_without_a_admiral(self) -> None:
        self.tick()
        self.tick(WINDOW)
        self.assertEqual(self.events("captain"),
                         ["REVIEW-WAKE captain backlog-review", "MISS 1 captain backlog-review: reprompt"])
        self.tick(60)
        self.assertTrue(self.world.prompt_text(self.world.prompts()[-1]).startswith("WAKE: hourly-duties\n"))
        self.assertIn("Missed outcome: backlog-review", self.wake_text())
        self.tick(WINDOW)
        self.tick(WINDOW)
        self.assertEqual(self.events("captain")[2:], ["REVIEW-WAKE captain no-idle-violation",
                                                      "MISS 2 captain backlog-review: operator",
                                                      "MISS 3 captain backlog-review: operator"])
        self.assertEqual(len(self.cards("add")), 1)
        self.assertIn("Captain captain has missed 2 no-idle outcome windows after a backlog-review wake",
                      " ".join(self.cards("add")[0]))

    def test_unaddressable_admiral_is_a_visible_error(self) -> None:
        self.policy["captains"][0].update(admiral="coord", admiral_inbox=str(Path(self.tmp.name) / "coord_in"))
        self.write_policy()
        self.tick()
        # Exercise the defensive guard after loading a valid policy, simulating a lost runtime address.
        del self.daemon.policy["captains"][0]["admiral"]
        with mock.patch.object(self.daemon, "reload"):
            self.tick(WINDOW)
            self.tick(60)
            self.tick(WINDOW)
        self.assertEqual(self.events("captain")[-1], "MISS 2 captain backlog-review: admiral")
        self.assertEqual(self.cards("add"), [])
        self.assertFalse((Path(self.tmp.name) / "coord_in").exists())
        self.assertTrue(any("no addressable recipient" in entry.get("skip_reason", "") for entry in self.log()))

    def test_admiral_rung_pings_the_named_admiral(self) -> None:
        coord_inbox = Path(self.tmp.name) / "coord_in"
        self.policy["captains"][0].update(admiral_inbox=str(coord_inbox), admiral="coord")
        self.write_policy()
        self.tick()
        self.tick(WINDOW)
        self.tick(60)
        sent = len(self.world.prompts())
        self.tick(WINDOW)
        pings = [call for call in self.world.prompts()[sent:] if call[3] == "coord"]
        self.assertEqual(list(coord_inbox.glob("*.md")), [])
        self.assertEqual(len(pings), 1)
        self.assertIn("no-idle: captain captain missed 2 outcome windows after a backlog-review wake",
                      self.world.prompt_text(pings[0]))
        self.assertIn("--external-caller", pings[0])
        self.assertEqual(pings[0][pings[0].index("--from") + 1], "fleet-monitor@alpha")

    def test_an_outcome_resets_the_ladder_and_closes_the_card(self) -> None:
        self.tick()
        self.tick(WINDOW)
        self.tick(60)
        self.tick(WINDOW)
        self.assertEqual(len(self.cards("add")), 1)
        self.board([{**PENDING_TASK, "status": "in_progress"}])
        self.tick(WINDOW)
        self.assertEqual(self.events("captain")[-1], "CHECKED captain backlog-review: board")
        self.assertEqual(len(self.cards("close")), 1)
        self.assertNotIn("captain", self.daemon.state["outcome_checks"])

    def test_a_due_backlog_review_and_a_pending_violation_share_one_wake(self) -> None:
        self.policy["prompting"]["duty_seconds"] = 1200
        self.write_policy()
        self.tick()
        self.tick(WINDOW)
        self.tick(WINDOW)
        reasons = next(entry["reasons"] for entry in reversed(self.decisions()) if entry["decision"] == "wake")
        self.assertEqual(reasons, ["hourly-duties"])
        self.assertIn("No-idle violation:", self.wake_text())
        self.assertIn("REVIEW-WAKE captain no-idle-violation", self.events("captain"))
        self.assertEqual(self.events("captain").count("REVIEW-WAKE captain backlog-review"), 1)

    def test_reaching_minimum_clears_work_pending_check(self) -> None:
        self.policy["gates"]["min_other_agents_working"] = 1
        self.write_policy()
        self.board([PENDING_TASK])
        self.tick()
        self.world.agents[1] = agent("w1:p2", "coder", status="working")
        self.assertEqual(self.events("captain"), ["REVIEW-WAKE captain work-pending"])
        self.tick(WINDOW)
        self.assertEqual(self.events("captain")[-1], "CHECKED captain work-pending: minimum working agents reached")

    def test_backlog_review_does_not_count_motion(self) -> None:
        self.tick()
        self.world.agents[1] = agent("w1:p2", "coder", status="working")
        self.tick(WINDOW)
        self.assertEqual(self.events("captain")[-1], "MISS 1 captain backlog-review: reprompt")

    def test_a_blocked_violation_wake_retries_and_misses_once_per_window(self) -> None:
        self.tick()
        self.world.screens["w1:p1"] = DRAFT_SCREEN
        self.tick(WINDOW)
        for _ in range(3):
            self.tick(60)
            self.assertEqual(self.last()["skip_reason"], "input-not-empty")
        self.assertEqual(self.events("captain")[1:], ["MISS 1 captain backlog-review: reprompt"])
        self.tick(WINDOW)
        self.assertEqual(self.events("captain")[-1], "MISS 1 captain backlog-review: reprompt")
        self.world.screens["w1:p1"] = f"{RULE}\n> \n{RULE}\n"
        self.tick()
        self.tick(WINDOW)
        self.assertEqual(self.events("captain")[-1], "MISS 2 captain backlog-review: operator")

    def test_a_hung_captain_pane_goes_to_the_operator(self) -> None:
        self.policy["captains"][0].update(admiral="coord", admiral_inbox=str(Path(self.tmp.name) / "coord_in"))
        self.write_policy()
        self.tick()
        self.world.agents[0] = agent("w1:p1", "captain", status="blocked")
        self.tick(1)
        self.tick(WINDOW)
        self.assertEqual(self.events("captain")[-1], "MISS 1 captain backlog-review: operator")

    def test_rotated_log_resumes_and_never_restarts_lower(self) -> None:
        self.tick()
        path = self.state / eventlog.EVENT_LOG
        path.write_text(eventlog.quoted_line(stamped("MISS 2 captain backlog-review: operator")), encoding="utf-8")
        self.tick(WINDOW)
        self.assertEqual(self.events("captain")[-1], "MISS 3 captain backlog-review: operator")

    def test_a_rotation_that_drops_every_ladder_line_still_resumes_from_the_backup(self) -> None:
        self.tick()
        self.tick(WINDOW)
        self.tick(60)
        self.tick(WINDOW)
        self.assertEqual(self.events("captain")[-1], "MISS 2 captain backlog-review: operator")
        path = self.state / eventlog.EVENT_LOG
        path.replace(path.with_name(f"{path.name}.bak-20270115T080000-rotate"))
        self.tick(WINDOW)
        self.assertEqual(self.events("captain"), ["MISS 3 captain backlog-review: operator"])

    def test_two_instances_of_one_window_write_one_miss(self) -> None:
        self.tick()
        self.second = self.live_daemon()
        reasons = self.tick_twice(WINDOW)
        self.assertEqual(self.events("captain")[1:], ["MISS 1 captain backlog-review: reprompt"])
        self.assertIn("no-idle-miss already written", reasons)
        self.tick_twice(WINDOW)
        self.assertEqual([text for text in self.events("captain") if text.startswith("MISS")],
                         ["MISS 1 captain backlog-review: reprompt", "MISS 2 captain backlog-review: operator"])


class QuartermasterCase(LadderCase):
    """A fleet with a quartermaster seat and one hygiene duty; holds no tests of its own."""

    def setUp(self) -> None:
        super().setUp()
        self.coord_inbox = Path(self.tmp.name) / "coord_inbox"
        self.operator_inbox = Path(self.tmp.name) / "operator_inbox"
        self.policy["quartermaster"] = {
            "name": "coord", "inbox": str(self.coord_inbox), "operator_inbox": str(self.operator_inbox),
            "urgent_push": [], "budget": {"over_pace_percent": 10, "behind_pace_percent": 10,
                                          "small_adjustment_max_percent": 5},
            "hygiene": {"branch_cap": 20, "worktree_cap": 20}}
        self.policy["schedule"] = {"duties": [{"name": "hygiene-count", "every_minutes": 600,
                                               "result_file": "quartermaster/hygiene.yaml", "max_age_minutes": 9000}]}
        self.write_policy()
        self.world.agents.append(agent("w0:p1", "coord"))
        self.world.tails["w0:p1"] = "c"
        self.board([{**PENDING_TASK, "status": "in_progress"}])

    def result(self, text: str = "repos: []\n") -> None:
        path = Path(self.world.env["XDG_STATE_HOME"]) / "quartermaster" / "hygiene.yaml"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        os.utime(path, (self.world.clock, self.world.clock))

    def outcome(self, kind: str) -> None:
        wake_id = next(entry["wake_id"] for entry in reversed(self.decisions("coord")) if "wake_id" in entry)
        eventlog.append(self.state / eventlog.EVENT_LOG, f"OUTCOME coord duty={wake_id} kind={kind}",
                        self.world.clock + 1, eventlog.Limits())


class QuartermasterLadderTests(QuartermasterCase):
    def test_an_explicit_none_needed_reply_is_an_outcome(self) -> None:
        self.result()
        self.tick()
        self.outcome("none-needed")
        self.tick(WINDOW)
        self.assertEqual(self.events("coord"), ["REVIEW-WAKE coord duty", "CHECKED coord duty: quartermaster-line"])

    def test_two_instances_of_one_duty_window_write_one_miss(self) -> None:
        self.tick()
        self.second = self.live_daemon()
        self.tick_twice(WINDOW)
        self.assertEqual([text for text in self.events("coord") if text.startswith("MISS")],
                         ["MISS 1 coord duty: reprompt"])

    def test_none_needed_for_a_flagged_wake_misses_then_reaches_the_operator(self) -> None:
        self.tick()
        self.outcome("none-needed")
        self.tick(WINDOW)
        self.assertEqual(self.events("coord")[1:],
                         ["MISS 1 coord duty: reprompt", "REVIEW-WAKE coord no-idle-violation"])
        self.tick(WINDOW)
        self.assertEqual(self.events("coord")[-1], "MISS 2 coord duty: operator")
        path = next(self.operator_inbox.glob("quartermaster-alert_coord_*.md"))
        alert = path.read_text(encoding="utf-8")
        self.assertRegex(alert, r"^Key: quartermaster-alert:coord:\d{8}T\d{6}Z\n")
        self.assertTrue(path.name.startswith(alert.split()[1].replace(":", "_") + "_"))
        self.assertIn("quartermaster coord missed 2 outcome windows", alert)
        self.tick(WINDOW)
        self.assertEqual(self.events("coord")[-1], "MISS 3 coord duty: operator")
        self.assertEqual(len(list(self.operator_inbox.glob("quartermaster-alert_coord_*.md"))), 1)

    def test_a_flagged_result_file_makes_none_needed_a_miss(self) -> None:
        self.result("repos:\n  - repo: x\n    over_cap: true\n")
        self.tick()
        self.outcome("none-needed")
        self.tick(WINDOW)
        self.assertEqual(self.events("coord")[1], "MISS 1 coord duty: reprompt")

    def test_a_captain_hang_entry_in_the_same_tick_flags_the_wake(self) -> None:
        self.result()
        self.policy["stall"]["seconds"] = 60
        self.write_policy()
        self.world.agents[1] = agent("w1:p2", "coder", status="working")
        quartermaster = self.world.agents.pop()
        self.tick()
        self.world.agents.append(quartermaster)
        self.tick(120)
        self.assertIn("stall-likely:coder", self.decisions()[-1]["reasons"])
        self.assertTrue(self.daemon.state["quartermaster"]["outcome_checks"]["coord"]["flagged"])

    def test_an_alert_episode_ends_at_a_counted_outcome(self) -> None:
        self.tick()
        self.tick(WINDOW)
        self.tick(WINDOW)
        self.outcome("acted")
        self.tick(WINDOW)
        self.assertEqual(self.events("coord")[-1], "CHECKED coord duty: quartermaster-line")
        self.assertNotIn("coord", self.daemon.state["outcome_checks"])

    def test_a_hung_quartermaster_pane_goes_to_the_operator(self) -> None:
        self.result()
        self.tick()
        self.world.agents[-1] = agent("w0:p1", "coord", status="unknown")
        self.tick(1)
        self.tick(WINDOW)
        self.assertEqual(self.events("coord")[-1], "MISS 1 coord duty: operator")


class PolicyTests(unittest.TestCase):
    def test_quartermaster_inbox_must_be_absolute_and_no_idle_is_accepted(self) -> None:
        policy = dict(policy_mod.DEFAULT_POLICY)
        captain = policy_mod.new_captain("work_area", "/w", NO_XDG_ENV)
        policy["captains"] = [{**captain, "quartermaster": "coord", "quartermaster_inbox": "rel"}]
        policy["no_idle"] = {"outcome_window_minutes": 5}
        errors = policy_mod.policy_errors(policy)
        self.assertEqual(errors, ["$.captains[0].quartermaster_inbox: 'rel' must be an absolute path"])
        policy["no_idle"] = {"outcome_window_minutes": 0}
        policy["captains"] = [captain]
        self.assertTrue(policy_mod.policy_errors(policy))

    def test_quartermaster_and_inbox_must_be_set_together(self) -> None:
        """No-Idle Protocol / Policy Extensions requires the pair in both directions."""
        policy = dict(policy_mod.DEFAULT_POLICY)
        captain = policy_mod.new_captain("work_area", "/w", NO_XDG_ENV)
        for extra in ({}, {"quartermaster": "coord", "quartermaster_inbox": "/c"}):
            with self.subTest(valid=extra):
                policy["captains"] = [{**captain, **extra}]
                self.assertEqual(policy_mod.policy_errors(policy), [])
        for extra in ({"quartermaster": "coord"}, {"quartermaster_inbox": "/c"}):
            with self.subTest(incomplete=extra):
                policy["captains"] = [{**captain, **extra}]
                errors = policy_mod.policy_errors(policy)
                self.assertEqual(len(errors), 1)
                self.assertIn("quartermaster", errors[0])
                self.assertIn("quartermaster_inbox", errors[0])

    def test_quartermaster_requires_quartermaster_inbox(self) -> None:
        policy = dict(policy_mod.DEFAULT_POLICY)
        policy["captains"] = [{**policy_mod.new_captain("work_area", "/w", NO_XDG_ENV), "quartermaster": "coord"}]
        self.assertEqual(policy_mod.policy_errors(policy), [
            "$.captains[0]: quartermaster and quartermaster_inbox must be set together: "
            "set captains.0.quartermaster NAME captains.0.quartermaster_inbox PATH"])
        policy["captains"][0].update(quartermaster="Bad Name", quartermaster_inbox="/c")
        self.assertEqual(len(policy_mod.policy_errors(policy)), 1)


if __name__ == "__main__":
    unittest.main()
