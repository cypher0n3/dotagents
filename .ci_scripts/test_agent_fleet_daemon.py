#!/usr/bin/env python3
"""Tests for the leader-wake daemon against fake herdr, herdr_send, decision-log, and clock edges."""

from __future__ import annotations

import contextlib
import copy
import io
import tempfile
import time
import unittest
from pathlib import Path

from agent_fleet_test_support import (NO_XDG_ENV, RULE, FakeNotifyHost, FleetWorld, agent, lib, make_work_root,
                                      run_script, script)

leader_wake = lib("leader_wake")
daemon_mod = lib("daemon")
policy_mod = lib("policy")
yamlio = lib("yamlio")
sender = lib("sender")
screen = lib("screen")
coordinator_tick = lib("coordinator_tick")

FIXTURES = Path(__file__).parent / "fixtures" / "herdr_screens"
PENDING_TASK = {"id": "t1", "title": "Build", "status": "pending", "assignee": {"kind": "agent", "agent_type": "coder"}}


class DaemonCase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name)
        self.world = FleetWorld(base)
        self.notify = FakeNotifyHost()
        self.root = make_work_root(base)
        self.inbox = self.root / "agent_files" / "_inbox" / "lead"
        self.config = base / "cfg" / "leader-wake" / "alpha"
        self.state = base / "state" / "leader-wake" / "alpha"
        self.policy = copy.deepcopy(policy_mod.DEFAULT_POLICY)
        self.policy["leads"] = [policy_mod.new_lead("work_area", str(self.root), NO_XDG_ENV)]
        self.policy["prompting"]["cooldown_seconds"] = 300
        self.write_policy()
        self.world.agents = [agent("w1:p1", "lead", status="idle"), agent("w1:p2", "coder", status="idle")]
        self.world.tails = {"w1:p1": "lead output\n", "w1:p2": "coder output\n"}
        self.board([PENDING_TASK])

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def write_policy(self) -> None:
        self.config.mkdir(parents=True, exist_ok=True)
        (self.config / "policy.yaml").write_text(yamlio.dump_yaml(self.policy), encoding="utf-8")

    def board(self, tasks: list[dict]) -> None:
        (self.root / "agent_files" / "_todos" / "todos.yaml").write_text(yamlio.dump_yaml({"todos": tasks}),
                                                                         encoding="utf-8")

    def io(self) -> leader_wake.Io:
        return leader_wake.Io(env=self.world.env, home=self.world.home, herdr_run=self.world.herdr_run,
                              proc=self.world.proc, now=self.world.now, sleep=self.world.sleep, err=io.StringIO(),
                              notify_host=self.notify.host())

    def run_ticks(self, ticks: int = 1, argv: list[str] | None = None) -> tuple[int, str]:
        streams = self.io()
        code = leader_wake.main(argv if argv is not None else ["--fleet", "alpha"], streams, max_ticks=ticks)
        return code, streams.err.getvalue()

    def live_daemon(self):
        daemon = leader_wake.build_daemon("alpha", self.io())
        daemon.start()
        return daemon

    def log(self) -> list[dict]:
        path = self.state / "wake_log.yaml"
        return yamlio.plain(yamlio.load_yaml(path)) if path.is_file() else []

    def decisions(self, lead: str = "lead") -> list[dict]:
        return [entry for entry in self.log() if entry.get("lead") == lead]

    def last(self, lead: str = "lead") -> dict:
        return self.decisions(lead)[-1]

    def wake_files(self) -> list[Path]:
        return sorted(self.inbox.glob("*-wake.md"))


class FatalStartTests(DaemonCase):
    def test_invalid_policy_stops_with_78(self) -> None:
        self.policy["tick_seconds"] = 1
        self.write_policy()
        code, err = self.run_ticks()
        self.assertEqual(code, 78)
        self.assertIn("tick_seconds", err)

    def test_missing_policy_fleet_and_tools(self) -> None:
        self.assertEqual(self.run_ticks(argv=["--fleet", "beta"])[0], 78)
        with contextlib.redirect_stderr(io.StringIO()) as usage, self.assertRaises(SystemExit) as stop:
            self.run_ticks(argv=[])
        self.assertEqual(stop.exception.code, 78)
        self.assertIn("Example: leader_wake.py --fleet <FLEET>", usage.getvalue())
        (self.world.home / ".agents" / "skills" / "decision-log" / "scripts" / "decision_log.py").unlink()
        code, err = self.run_ticks()
        self.assertEqual(code, 78)
        self.assertIn("decision_log.py", err)

    def test_unreadable_profiles_and_state(self) -> None:
        (self.state).mkdir(parents=True)
        (self.state / "state.yaml").write_text("- not a mapping\n", encoding="utf-8")
        self.assertEqual(self.run_ticks()[0], 78)
        (self.world.home / ".agents" / "skills" / "herdr" / "assets" / "tui-profiles.json").write_text("{")
        self.assertEqual(self.run_ticks()[0], 78)

    def test_os_error_is_an_error_line(self) -> None:
        streams = self.io()
        streams.sleep = lambda _s: (_ for _ in ()).throw(OSError("disk gone"))
        self.assertEqual(leader_wake.main(["--fleet", "alpha"], streams, max_ticks=1), 1)

    def test_fleet_from_environment(self) -> None:
        self.world.env["LEADER_WAKE_FLEET"] = "alpha"
        self.assertEqual(self.run_ticks(argv=[])[0], 0)


class WakeDeliveryTests(DaemonCase):
    def test_wake_file_and_fixed_ping_argv(self) -> None:
        self.assertEqual(self.run_ticks()[0], 0)
        files = self.wake_files()
        self.assertEqual(len(files), 1)
        text = files[0].read_text(encoding="utf-8")
        self.assertTrue(text.startswith("WAKE: work-pending, hourly-duties\n"))
        self.assertTrue(files[0].name.endswith("Z-wake.md"))
        prompt = self.world.prompts()[0]
        wake_line = f"WAKE agent_files/_inbox/lead/{files[0].name}: work-pending, hourly-duties"
        self.assertEqual(prompt[2:], ["prompt", "lead", "--text", wake_line, "--from-role", "leader-wake",
                                      "--external-caller", "--no-header", "--wait", "0", "--no-handoff"])
        self.assertTrue(prompt[1].endswith("herdr/scripts/herdr_send.py"))
        entry = self.last()
        self.assertEqual((entry["decision"], entry["reasons"], entry["send"]["exit"]),
                         ("wake", ["work-pending", "hourly-duties"], 0))

    def test_startup_sweep_runs_before_any_wake(self) -> None:
        self.run_ticks()
        sweep = ["pending", "drop", "--target", "lead", "--from-role", "leader-wake"]
        self.assertEqual(self.world.calls[0][2:], sweep)
        self.assertEqual(self.world.calls[1][2:], sweep)

    def test_cooldown_and_rate_limit(self) -> None:
        self.policy["prompting"]["cooldown_seconds"] = 3600
        self.write_policy()
        self.run_ticks(2)
        self.assertEqual(self.last()["skip_reason"], "cooldown")
        self.policy["prompting"].update(cooldown_seconds=0, max_prompts_per_hour=2)
        self.policy["tick_seconds"] = 10
        self.write_policy()
        self.run_ticks(2)
        self.assertEqual(self.last()["skip_reason"], "rate-limit")
        self.assertEqual(len(self.world.prompts()), 2)

    def test_cooldown_survives_a_restart(self) -> None:
        self.policy["prompting"]["cooldown_seconds"] = 1000
        self.write_policy()
        self.run_ticks()
        self.run_ticks()
        self.assertEqual(self.last()["skip_reason"], "cooldown")
        self.run_ticks()
        self.assertEqual(self.last()["decision"], "wake")

    def test_delivery_tier_two_for_a_run_kind(self) -> None:
        self.world.agents[0] = agent("w1:p1", "lead", kind="xorc")
        self.world.screens["w1:p1"] = "x\n"
        self.policy["leads"][0]["name"] = "lead"
        self.write_policy()
        self.run_ticks()
        self.assertEqual(self.last()["skip_reason"], "input-unverified:no_input_frame")
        self.assertEqual(sender.delivery_flags({"delivery": {"mode": "run", "tui": "xorc"}}), ["--tui", "xorc"])
        self.assertEqual(sender.delivery_flags({"delivery": {"mode": "prompt"}}), [])


class SendFailureTests(DaemonCase):
    def refuse(self, code: int, report: dict) -> tuple[int, str]:
        self.world.send_results = [(code, report)]
        return self.run_ticks()

    def test_kept_message_is_dropped_and_cooldown_not_consumed(self) -> None:
        code, _ = self.refuse(10, {"kept": True, "message_id": "m1", "last_refusal": {"reason": "typed_text"}})
        self.assertEqual(code, 0)
        self.assertIn(["pending", "drop", "m1"], [call[2:] for call in self.world.calls])
        self.assertEqual(self.wake_files(), [])
        self.assertTrue(self.last()["skip_reason"].startswith("send-skip: exit 10"))
        self.run_ticks()
        self.assertEqual(self.last()["decision"], "wake")

    def test_skip_codes(self) -> None:
        for code in (11, 12, 20):
            self.refuse(code, {"kept": False})
            self.assertEqual(self.last()["decision"], "skip", code)
        self.refuse(13, {"result": "dead", "kept": False})
        self.assertIn("send-skip", self.last()["skip_reason"])

    def test_missing_lead_backs_off(self) -> None:
        self.world.send_results = [(13, {"last_refusal": {"reason": "target_missing", "detail": "not found"}})]
        daemon = self.live_daemon()
        daemon.tick()
        self.assertIn("send-lead-missing", self.last()["skip_reason"])
        daemon.tick()
        self.assertEqual(self.last()["skip_reason"], "send-lead-missing (backoff)")
        self.refuse(13, {})
        self.assertEqual(sender.classify(13, {"last_refusal": {"detail": "No agents found"}}), sender.LEAD_MISSING)

    def test_fatal_codes_stop_with_78(self) -> None:
        cases = [(2, {}), (10, {"last_refusal": {"reason": "no_profile"}}), (13, {"last_refusal": {"reason": "x"}}),
                 (14, {}), (21, {})]
        for code, report in cases:
            self.world.clock += 10_000
            self.assertEqual(self.refuse(code, report)[0], 78, code)

    def test_unlisted_codes_are_logged_ambiguous_skips(self) -> None:
        for code in (1, 99, -9):
            self.world.clock += 10_000
            self.assertEqual(self.refuse(code, {"kept": False})[0], 0, code)
            self.assertEqual(self.last()["decision"], "skip", code)
            self.assertTrue(self.last()["skip_reason"].startswith(f"send-ambiguous: exit {code}"), code)

    def test_sweep_usage_error_is_fatal(self) -> None:
        self.world.proc_codes["pending"] = 21
        self.assertEqual(self.run_ticks()[0], 78)

    def test_unparsable_report(self) -> None:
        self.assertEqual(sender._report("not json"), {})
        self.assertEqual(sender._report("[1]"), {})
        self.assertEqual(sender._report(""), {})

    def test_proc_runner_runs_without_a_shell(self) -> None:
        self.assertEqual(sender.proc_runner(["true"], None)[0], 0)

    def test_proc_runner_timeout_kills_the_child_and_is_ambiguous(self) -> None:
        start = time.monotonic()
        code, _, err = sender.proc_runner(["sh", "-c", "sleep 30 & sleep 30"], None, timeout=0.2)
        self.assertLess(time.monotonic() - start, 10)
        self.assertEqual(code, sender.TIMEOUT_EXIT)
        self.assertIn("timed out after 0.2 s", err)
        self.assertEqual(sender.classify(code, {}), sender.AMBIGUOUS)


class HerdrDownTests(DaemonCase):
    def test_backoff_doubles_to_an_hour_and_recovery_resweeps(self) -> None:
        self.world.herdr_down = True
        self.policy["tick_seconds"] = 600
        self.write_policy()
        self.run_ticks(5)
        self.assertEqual(self.world.slept, [600, 1200, 2400, 3600, 3600])
        self.assertEqual(self.world.calls, [])
        self.assertTrue(all(e["skip_reason"].startswith("herdr-unreachable") for e in self.log()))
        self.world.herdr_down = False
        self.run_ticks()
        self.assertEqual(self.world.calls[0][2:4], ["pending", "drop"])

    def test_recovery_restarts_stall_baselines(self) -> None:
        self.set_working_coder()
        daemon = self.live_daemon()
        daemon.tick()
        self.world.herdr_down = True
        daemon.tick()
        self.world.advance(4000)
        self.world.herdr_down = False
        daemon.tick()
        self.assertNotIn("stall-likely:coder", self.last()["reasons"])

    def set_working_coder(self) -> None:
        self.world.agents[1] = agent("w1:p2", "coder", status="working")


class ReasonTests(DaemonCase):
    def reasons(self) -> list[str]:
        return self.last().get("reasons", [])

    def test_stall_likely_after_unchanged_tail(self) -> None:
        self.world.agents[1] = agent("w1:p2", "coder", status="working")
        self.board([])
        self.policy["gates"]["running_review_max_agents"] = 0
        self.write_policy()
        self.run_ticks()
        self.world.advance(1800)
        self.run_ticks()
        self.assertIn("stall-likely:coder", self.reasons())
        line = self.world.prompts()[-1][5]
        self.assertNotIn("coder output", line)
        self.assertIn("coder output", self.wake_files()[-1].read_text(encoding="utf-8"))

    def test_changing_tail_and_unverified_kind_never_stall(self) -> None:
        (self.root / "agent_files" / "agent-kinds.yaml").write_text(
            "agent_kinds:\n  claude:\n    verified: false\n", encoding="utf-8")
        self.world.agents[1] = agent("w1:p2", "coder", kind="claude", status="working")
        self.run_ticks()
        self.world.advance(4000)
        self.run_ticks()
        self.assertFalse(any(r.startswith("stall") for r in self.reasons()))
        self.world.agents[1] = agent("w1:p2", "coder", kind="pi", status="working")
        self.world.tails["w1:p2"] = "new output\n"
        self.world.advance(4000)
        self.run_ticks()
        self.assertFalse(any(r.startswith("stall") for r in self.reasons()))

    def test_stall_ignore_patterns_from_an_override(self) -> None:
        (self.root / "agent_files" / "agent-kinds.yaml").write_text(
            "agent_kinds:\n  pi:\n    stall_ignore:\n      - '\\(\\d+s\\)'\n", encoding="utf-8")
        self.world.agents[1] = agent("w1:p2", "coder", status="working")
        self.world.tails["w1:p2"] = "Working (5s)\n"
        self.run_ticks()
        self.world.advance(1900)
        self.world.tails["w1:p2"] = "Working (1905s)\n"
        self.run_ticks()
        self.assertIn("stall-likely:coder", self.reasons())

    def test_blocked_pattern_overrides_a_done_report(self) -> None:
        self.world.agents[1] = agent("w1:p2", "coder", kind="xorc", status="done")
        self.world.screens["w1:p2"] = "⠴ | session: 6d99 | [GOAL BLOCK missing_goal_audit_result]\n"
        self.run_ticks()
        self.assertIn("blocked:coder", self.reasons())

    def test_blocked_pattern_misses_and_unreadable_screens_keep_the_state(self) -> None:
        self.world.agents[1] = agent("w1:p2", "coder", kind="xorc", status="done")
        self.world.screens["w1:p2"] = "| session: 6d99 | [GOAL DONE]\n"
        self.run_ticks()
        self.assertNotIn("blocked:coder", self.reasons())
        self.world.dead_screens.add("w1:p2")
        self.world.advance(1000)
        self.run_ticks()
        self.assertNotIn("blocked:coder", self.reasons())

    def test_blocked_agent(self) -> None:
        self.world.agents[1] = agent("w1:p2", "coder", status="blocked")
        self.run_ticks()
        self.assertIn("blocked:coder", self.reasons())

    def test_backlog_review_on_transition_then_periodic(self) -> None:
        self.board([])
        self.policy["prompting"]["cooldown_seconds"] = 0
        self.policy["no_idle"] = {"outcome_window_minutes": 100000}  # keep the no-idle ladder out of this cadence
        self.write_policy()
        self.run_ticks()
        self.assertEqual(self.reasons(), ["backlog-review", "hourly-duties"])
        self.world.advance(600)
        self.run_ticks()
        self.assertEqual(self.last()["skip_reason"], "no-reason")
        self.world.advance(21600)
        self.run_ticks()
        self.assertIn("backlog-review", self.reasons())

    def test_backlog_review_periodic_with_the_default_no_idle_window(self) -> None:
        self.board([])
        self.policy["prompting"]["cooldown_seconds"] = 0
        self.write_policy()
        self.run_ticks()
        self.world.advance(21600)
        self.run_ticks()
        self.assertIn("backlog-review", self.reasons())
        events = (self.state / "event_log.yaml").read_text(encoding="utf-8")
        self.assertIn("MISS 1 lead backlog-review: reprompt", events)

    def test_backlog_transition_waits_for_a_delivered_wake(self) -> None:
        reasons = lib("reasons")
        now = 1_800_000_000.0
        clock = {"backlog": now - 10, "actionable_prev": 1}
        self.assertTrue(reasons._backlog_due(clock, 0, now, 21600))
        self.assertTrue(reasons._backlog_due(clock, 0, now + 300, 21600))
        reasons.stamp_cadence(clock, reasons.Found(reasons=["backlog-review"]), now + 300)
        self.assertFalse(reasons._backlog_due(clock, 0, now + 600, 21600))
        self.assertFalse(reasons._backlog_due(clock, 2, now + 900, 21600))
        self.assertTrue(reasons._backlog_due(clock, 0, now + 1200, 21600))
        self.assertFalse(reasons._backlog_due(clock, 1, now + 1500, 21600))
        self.assertFalse(reasons._backlog_due(clock, 1, now + 1800, 21600))
        self.assertNotIn("backlog_pending", clock)

    def test_in_progress_work_keeps_backlog_quiet_and_blocked_is_board_blocked(self) -> None:
        self.board([{**PENDING_TASK, "status": "in_progress"},
                    {"id": "b1", "title": "Stuck", "status": "blocked", "blocked_reason": "needs key"}])
        self.run_ticks()
        self.assertEqual(self.reasons(), ["board-blocked", "hourly-duties"])
        self.assertIn("b1: Stuck (needs key)", self.wake_files()[0].read_text(encoding="utf-8"))

    def test_running_review(self) -> None:
        self.board([{**PENDING_TASK, "status": "in_progress"}])
        self.world.agents[1] = agent("w1:p2", "coder", status="working")
        self.world.tails["w1:p2"] = "moving"
        self.run_ticks()
        self.assertIn("running-review", self.reasons())
        self.assertIn("Running review:", self.wake_files()[0].read_text(encoding="utf-8"))

    def test_hourly_duties_never_fires_alone(self) -> None:
        self.board([{**PENDING_TASK, "status": "in_progress"}])
        self.run_ticks()
        self.assertEqual(self.last()["skip_reason"], "no-reason")
        self.assertEqual(self.world.prompts(), [])

    def test_pool_low_warning_and_under_dispatch_alarm(self) -> None:
        self.policy["prompting"]["cooldown_seconds"] = 0
        self.write_policy()
        self.run_ticks()
        self.assertIn("pool-low: 0 unstarted pool tasks, minimum 3", self.last()["warnings"])
        self.assertNotIn("alarm", self.last())
        self.world.advance(60)
        self.run_ticks()
        self.assertEqual(self.last()["alarm"], "under-dispatch")
        self.assertIn("ALARM: under-dispatch", self.wake_files()[-1].read_text(encoding="utf-8"))


class PreconditionTests(DaemonCase):
    def test_working_lead_is_woken_without_disable_working(self) -> None:
        self.world.agents[0] = agent("w1:p1", "lead", status="working")
        self.run_ticks()
        self.assertEqual(self.last()["decision"], "wake")
        self.assertNotIn("--disable-working", self.world.prompts()[0])

    def test_working_lead_with_typed_input_is_not_woken(self) -> None:
        self.world.agents[0] = agent("w1:p1", "lead", status="working")
        self.world.screens["w1:p1"] = f"{RULE}\n> half typed\n{RULE}\n"
        self.run_ticks()
        self.assertEqual(self.last()["skip_reason"], "input-not-empty")
        self.assertEqual(self.world.prompts(), [])

    def test_working_pi_lead_with_its_submitted_message_on_screen_is_woken(self) -> None:
        # Live capture: pi draws the submitted message above its Working rule; the empty box sits below it.
        self.world.env["DECISION_LOG_FILE"] = str(self.root / "elsewhere.yaml")
        self.world.agents[0] = agent("w1:p1", "lead", status="working")
        self.world.screens["w1:p1"] = (FIXTURES / "a_pi_working.txt").read_text(encoding="utf-8")
        self.run_ticks(3)
        self.assertEqual(self.decisions()[0]["decision"], "wake")
        self.assertFalse([call for call in self.world.calls if call[2:3] == ["add"]])

    def test_lead_in_unknown_state_is_skipped(self) -> None:
        self.world.agents[0] = agent("w1:p1", "lead", status="unknown")
        self.run_ticks()
        self.assertEqual(self.last()["skip_reason"], "lead-unknown")
        self.assertEqual(self.world.prompts(), [])

    def test_lead_not_ready_or_missing(self) -> None:
        for status in ("blocked", "unknown"):
            self.world.agents[0] = agent("w1:p1", "lead", status=status)
            self.run_ticks()
            self.assertEqual(self.last()["skip_reason"], f"lead-{status}")
        self.assertEqual(self.world.prompts(), [])
        self.world.agents = self.world.agents[1:]
        daemon = self.live_daemon()
        daemon.tick()
        self.assertTrue(self.last()["skip_reason"].startswith("lead-missing: "))
        daemon.tick()
        self.assertEqual(self.last()["skip_reason"], "lead-missing (backoff)")

    def test_compacting_and_unverified_compacting(self) -> None:
        self.run_ticks()
        self.assertIn("compacting-unverified", self.last()["warnings"])
        (self.root / "agent_files" / "agent-kinds.yaml").write_text(
            "agent_kinds:\n  pi:\n    compacting: 'Compacting'\n", encoding="utf-8")
        self.world.advance(1000)
        self.run_ticks()
        self.assertNotIn("compacting-unverified", self.last()["warnings"])
        self.world.tails["w1:p1"] = "Compacting conversation\n"
        self.world.advance(1000)
        self.run_ticks()
        self.assertEqual(self.last()["skip_reason"], "compacting")

    def test_input_box_states(self) -> None:
        self.world.screens["w1:p1"] = f"{RULE}\n> half typed\n{RULE}\n"
        self.run_ticks()
        self.assertEqual(self.last()["skip_reason"], "input-not-empty")
        self.assertEqual(screen.read_input_box([], None).unverified, "no_profile")
        codex = {"prompt_regex": "^›", "idle_chrome_patterns": ["^› Ask"]}
        self.assertTrue(screen.read_input_box(["› Ask"], codex).empty)
        self.assertEqual(screen.read_input_box(["nothing"], codex).unverified, "no_input_frame")

    def test_cursor_working_captures_read_as_empty(self) -> None:
        cursor = daemon_mod.load_profiles(self.world.home / ".agents" / "skills" / "herdr" / "scripts" / "x")["cursor"]
        for name in ("cursor_working_task_row_113cols", "cursor_working_task_row_56cols",
                     "cursor_working_no_task_row_56cols"):
            lines = (FIXTURES / f"{name}.txt").read_text(encoding="utf-8").splitlines()
            self.assertTrue(screen.read_input_box(lines, cursor).empty, name)
        self.assertEqual(screen.read_input_box(["  →", "  2 tasks"], cursor).draft, "2 tasks")

    def test_cursor_reflow_tail_is_unverified_not_a_draft(self) -> None:
        cursor = daemon_mod.load_profiles(self.world.home / ".agents" / "skills" / "herdr" / "scripts" / "x")["cursor"]
        for name in ("cursor_reflow_a", "cursor_reflow_b"):
            box = screen.read_input_box((FIXTURES / f"{name}.txt").read_text(encoding="utf-8").splitlines(), cursor)
            self.assertEqual((box.empty, box.draft, box.unverified), (False, "", "reflowing"), name)
        steady = (FIXTURES / "cursor_steady_57cols.txt").read_text(encoding="utf-8").splitlines()
        self.assertTrue(screen.read_input_box(steady, cursor).empty)
        self.assertEqual(screen.read_input_box(["  →", "  ctrl+c to stop"], cursor).draft, "ctrl+c to stop")

    def test_codex_wrapped_footer_tail_counts_only_below_the_footer(self) -> None:
        codex = daemon_mod.load_profiles(self.world.home / ".agents" / "skills" / "herdr" / "scripts" / "x")["codex"]
        narrow = (FIXTURES / "c_codex_57cols_idle.txt").read_text(encoding="utf-8").splitlines()
        self.assertTrue(screen.read_input_box(narrow, codex).empty)
        for tail in ("left", "5% left"):
            self.assertEqual(screen.read_input_box(["›", f"  {tail}"], codex).draft, tail)
        stacked = ["› ", "  gpt-5.1 high · Context 9% used · ~/x", "  5% left", "", "  gpt-5 high · Context 5% used"]
        self.assertEqual(screen.read_input_box(stacked, codex).draft, "gpt-5.1 high · Context 9% used · ~/x\n5% left")

    def test_stuck_input_opens_one_card_and_closes_it(self) -> None:
        self.world.env["DECISION_LOG_FILE"] = str(self.root / "elsewhere.yaml")
        self.world.screens["w1:p1"] = f"{RULE}\n> stuck draft\n{RULE}\n"
        self.run_ticks(3)
        adds = [call for call in self.world.calls if call[2:3] == ["add"]]
        self.assertEqual(len(adds), 1)
        self.assertIn("--key", adds[0])
        self.assertEqual(adds[0][3], "--fleet")
        self.assertTrue(adds[0][adds[0].index("--key") + 1].startswith("leader-wake:alpha:lead:stuck-input:"))
        env = self.world.envs[self.world.calls.index(adds[0])]
        self.assertEqual(env["AGENT_WORK_ROOT"], str(self.root))
        self.assertNotIn("DECISION_LOG_FILE", env)
        self.assertIn("stuck-input", [e.get("skip_reason") for e in self.log()])
        self.world.screens["w1:p1"] = f"{RULE}\n> \n{RULE}\n"
        self.run_ticks()
        closes = [call for call in self.world.calls if call[2:3] == ["close"]]
        self.assertEqual(len(closes), 1)
        self.assertEqual(closes[0][3], "--fleet")
        self.assertIn("stuck-input-cleared", [e.get("skip_reason") for e in self.log()])

    def test_changed_draft_closes_the_old_card_before_opening_the_new(self) -> None:
        self.world.screens["w1:p1"] = f"{RULE}\n> draft x\n{RULE}\n"
        self.run_ticks(2)
        self.world.screens["w1:p1"] = f"{RULE}\n> draft y\n{RULE}\n"
        self.run_ticks(2)
        self.world.screens["w1:p1"] = f"{RULE}\n> \n{RULE}\n"
        self.run_ticks()
        adds = [call[call.index("--key") + 1] for call in self.world.calls if call[2:3] == ["add"]]
        closes = [call[call.index("--key") + 1] for call in self.world.calls if call[2:3] == ["close"]]
        self.assertEqual(len(adds), 2)
        self.assertNotEqual(adds[0], adds[1])
        self.assertEqual(closes, adds)
        reasons = [call[call.index("--reason") + 1] for call in self.world.calls if call[2:3] == ["close"]]
        self.assertEqual(reasons, [sender.DRAFT_CHANGED, sender.BOX_EMPTY])
        self.assertIn("draft", reasons[0])
        self.assertNotIn("empty", reasons[0])

    def test_failed_close_keeps_the_key_and_retries(self) -> None:
        self.world.screens["w1:p1"] = f"{RULE}\n> stuck draft\n{RULE}\n"
        self.run_ticks(2)
        self.world.screens["w1:p1"] = f"{RULE}\n> \n{RULE}\n"
        self.world.proc_codes["close"] = 1
        self.run_ticks()
        self.world.proc_codes["close"] = 0
        self.run_ticks()
        self.run_ticks()
        closes = [call for call in self.world.calls if call[2:3] == ["close"]]
        self.assertEqual(len(closes), 2)
        self.assertEqual(closes[0], closes[1])
        state = yamlio.plain(yamlio.load_mapping(self.state / "state.yaml"))
        self.assertNotIn("key", state["leads"]["lead"]["stuck"])

    def test_decision_log_failure_is_logged_and_retried(self) -> None:
        self.world.proc_codes["add"] = 1
        self.world.screens["w1:p1"] = f"{RULE}\n> stuck draft\n{RULE}\n"
        self.run_ticks(3)
        errors = [e for e in self.log() if e["decision"] == "error"]
        self.assertEqual(len(errors), 2)
        self.assertIn("decision-log exited 1", errors[0]["skip_reason"])


class EntryPointTests(unittest.TestCase):
    def test_script_without_fleet_stops_with_78(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            code, _, err = run_script("leader_wake.py", [], {"HOME": tmp}, Path(tmp))
            self.assertEqual(code, 78)
            self.assertIn("leader_wake.py: error: the following arguments are required: --fleet", err)
            self.assertTrue(hasattr(script("leader_wake"), "__doc__"))


if __name__ == "__main__":
    unittest.main()
