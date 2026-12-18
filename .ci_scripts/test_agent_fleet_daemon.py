#!/usr/bin/env python3
"""Tests for the fleet-monitor daemon against fake herdr, herdr_send, decision-log, and clock edges."""

from __future__ import annotations

import copy
import io
import tempfile
import time
import unittest
from pathlib import Path

from agent_fleet_test_support import (NO_XDG_ENV, RULE, FakeNotifyHost, FleetWorld, agent, lib, make_work_root,
                                      run_script, script)

fleet_monitor = lib("fleet_monitor")
daemon_mod = lib("daemon")
policy_mod = lib("policy")
yamlio = lib("yamlio")
sender = lib("sender")
screen = lib("screen")
quartermaster_tick = lib("quartermaster_tick")

FIXTURES = Path(__file__).parent / "fixtures" / "herdr_screens"
PENDING_TASK = {"id": "t1", "title": "Build", "status": "pending", "assignee": {"kind": "agent", "agent_type": "coder"}}


class DaemonCase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name)
        self.world = FleetWorld(base)
        self.notify = FakeNotifyHost()
        self.root = make_work_root(base)
        self.inbox = self.root / "agents" / "captain" / "_inbox"
        (self.root / "agents" / "fleet-config.yaml").write_text(yamlio.dump_yaml({"agents": {
            name: {"purpose": "Works.", "kind": "pi"} for name in ("captain", "coder")}}), encoding="utf-8")
        self.config = base / "cfg" / "agent-fleet" / "fleets" / "alpha"
        # The host-shared backend registry (docs/specs/config-paths.md, Layout).
        self.registry_file = base / "cfg" / "agent-fleet" / "backends.yaml"
        self.registry_file.parent.mkdir(parents=True)
        self.state = base / "state" / "fleet-monitor" / "alpha"
        self.policy = copy.deepcopy(policy_mod.DEFAULT_POLICY)
        self.policy["gates"]["min_other_agents_working"] = 3
        self.policy["captains"] = [policy_mod.new_captain("work_area", str(self.root), NO_XDG_ENV)]
        self.policy["prompting"]["cooldown_seconds"] = 300
        self.write_policy()
        self.registry_file.write_text("backends: []\n", encoding="utf-8")
        self.world.agents = [agent("w1:p1", "captain", status="idle"), agent("w1:p2", "coder", status="idle")]
        self.world.tails = {"w1:p1": "captain output\n", "w1:p2": "coder output\n"}
        self.board([PENDING_TASK])

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def write_policy(self) -> None:
        self.config.mkdir(parents=True, exist_ok=True)
        (self.config / "policy.yaml").write_text(yamlio.dump_yaml(self.policy), encoding="utf-8")

    def kinds_override(self, overrides: dict) -> None:
        path = self.root / "agents" / "fleet-config.yaml"
        data = yamlio.load_mapping(path)
        data["kinds"] = overrides
        path.write_text(yamlio.dump_yaml(data), encoding="utf-8")

    def board(self, tasks: list[dict]) -> None:
        (self.root / "agents" / "_data" / "todos.yaml").write_text(yamlio.dump_yaml({"todos": tasks}),
                                                                   encoding="utf-8")

    def io(self) -> fleet_monitor.Io:
        return fleet_monitor.Io(
            env=self.world.env, home=self.world.home, herdr_run=self.world.herdr_run, proc=self.world.proc,
            now=self.world.now, sleep=self.world.sleep, err=io.StringIO(), notify_host=self.notify.host(),
            units=lambda _argv: (0, "inactive", ""))

    def run_ticks(self, ticks: int = 1, argv: list[str] | None = None) -> tuple[int, str]:
        streams = self.io()
        code = fleet_monitor.main(argv if argv is not None else ["--fleet", "alpha"], streams, max_ticks=ticks)
        return code, streams.err.getvalue()

    def live_daemon(self):
        daemon = fleet_monitor.build_daemon("alpha", self.io())
        daemon.start()
        return daemon

    def log(self) -> list[dict]:
        path = self.state / "wake_log.yaml"
        return yamlio.plain(yamlio.load_yaml(path)) if path.is_file() else []

    def decisions(self, captain: str = "captain") -> list[dict]:
        return [entry for entry in self.log() if entry.get("captain") == captain]

    def last(self, captain: str = "captain") -> dict:
        return self.decisions(captain)[-1]

    def wake_files(self) -> list[Path]:
        return sorted(self.inbox.glob("*-wake.md"))

    def wake_text(self, target: str | None = None) -> str:
        """Read the last wake body from its inline message or notified file."""
        calls = [call for call in self.world.prompts() if target is None or call[3] == target]
        text = self.world.prompt_text(calls[-1])
        if text.startswith("WAKE: "):
            return text
        path = text.removeprefix("WAKE ").split(": ", 1)[0]
        return (self.root / path).read_text(encoding="utf-8")


class InboxRepairTests(DaemonCase):
    def test_escaping_inbox_part_is_reported_without_stopping_the_daemon(self):
        self.write_configured_agents()
        ignore = self.inbox / ".gitignore"
        ignore.unlink()
        outside = Path(self.tmp.name) / "outside-ignore"
        ignore.symlink_to(outside)
        code, _ = self.run_ticks()
        self.assertEqual(code, 0)
        self.assertFalse(outside.exists())
        self.assertEqual(self.last()["decision"], "error")
        self.assertIn("outside", self.last()["skip_reason"])

    def write_configured_agents(self):
        path = self.root / "agents" / "fleet-config.yaml"
        path.write_text(yamlio.dump_yaml({"agents": {
            name: {"purpose": "Works.", "kind": "pi"} for name in ("captain", "coder")}}), encoding="utf-8")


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

    def test_unsafe_submit_is_dropped_and_retried_without_config_fatal(self) -> None:
        """Fleet Monitor Daemon / exit 10: unsafe submit is busy after the wrapper saves the message."""
        self.policy["prompting"]["cooldown_seconds"] = 3600
        self.write_policy()
        code, err = self.refuse(10, {"kept": True, "message_id": "unsafe-1",
                                     "last_refusal": {"reason": "unsafe_submit"}})
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(self.last()["decision"], "skip")
        self.assertTrue(self.last()["skip_reason"].startswith("send-skip: exit 10"))
        self.assertIn(["pending", "drop", "unsafe-1"], [call[2:] for call in self.world.calls])
        self.assertEqual(self.run_ticks()[0], 0)
        self.assertEqual(self.last()["decision"], "wake")
        self.assertEqual(len(self.world.prompts()), 2)

    def test_refusal_exits_are_logged_as_skips(self) -> None:
        for code in (11, 12, 20):
            self.refuse(code, {"kept": False})
            self.assertEqual(self.last()["decision"], "skip", code)
        self.refuse(13, {"result": "dead", "kept": False})
        self.assertIn("send-skip", self.last()["skip_reason"])

    def test_missing_captain_backs_off(self) -> None:
        self.world.send_results = [(13, {"last_refusal": {"reason": "target_missing", "detail": "not found"}})]
        daemon = self.live_daemon()
        daemon.tick()
        self.assertIn("send-captain-missing", self.last()["skip_reason"])
        daemon.tick()
        self.assertEqual(self.last()["skip_reason"], "send-captain-missing (backoff)")
        self.refuse(13, {})
        self.assertEqual(sender.classify(13, {"last_refusal": {"detail": "No agents found"}}), sender.CAPTAIN_MISSING)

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
        line = self.world.prompt_text(self.world.prompts()[-1])
        self.assertIn("  | coder output", line)
        self.assertIn("coder output", self.wake_text())

    def test_changing_tail_and_unverified_kind_never_stall(self) -> None:
        self.kinds_override({"claude": {"verified": False}})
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
        self.kinds_override({"pi": {"stall_ignore": [r"\(\d+s\)"]}})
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

    def test_backlog_review_once_then_hourly_content(self) -> None:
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
        self.assertEqual(self.reasons(), ["hourly-duties"])
        self.assertIn("Backlog review:", self.wake_text())

    def test_hourly_wake_carries_backlog_after_first_miss(self) -> None:
        self.board([])
        self.policy["prompting"]["cooldown_seconds"] = 0
        self.write_policy()
        self.run_ticks()
        self.world.advance(21600)
        self.run_ticks()
        self.assertEqual(self.reasons(), ["hourly-duties"])
        self.assertIn("Backlog review:", self.wake_text())
        events = (self.state / "event_log.yaml").read_text(encoding="utf-8")
        self.assertIn("MISS 1 captain backlog-review: reprompt", events)

    def test_backlog_transition_waits_for_a_delivered_wake(self) -> None:
        reasons = lib("reasons")
        now = 1_800_000_000.0
        clock = {"backlog": now - 10, "actionable_prev": 1}
        self.assertTrue(reasons._backlog_due(clock, True))
        self.assertTrue(reasons._backlog_due(clock, True))
        reasons.stamp_cadence(clock, reasons.Found(reasons=["backlog-review"]), now + 300)
        self.assertFalse(reasons._backlog_due(clock, True))
        self.assertFalse(reasons._backlog_due(clock, False))
        self.assertTrue(reasons._backlog_due(clock, True))
        self.assertFalse(reasons._backlog_due(clock, False))
        self.assertFalse(reasons._backlog_due(clock, False))
        self.assertNotIn("backlog_pending", clock)

    def test_in_progress_is_not_ready_and_blocked_tasks_are_content(self) -> None:
        self.board([{**PENDING_TASK, "status": "in_progress"},
                    {"id": "b1", "title": "Stuck", "status": "blocked", "blocked_reason": "needs key"}])
        self.run_ticks()
        self.assertEqual(self.reasons(), ["backlog-review", "hourly-duties"])
        self.assertIn("b1: Stuck (needs key)", self.wake_text())

    def test_running_review(self) -> None:
        self.board([{**PENDING_TASK, "status": "in_progress"}])
        self.world.agents[1] = agent("w1:p2", "coder", status="working")
        self.world.tails["w1:p2"] = "moving"
        self.run_ticks()
        self.assertNotIn("running-review", self.reasons())
        self.assertIn("Running review:", self.wake_text())

    def test_hourly_duties_fires_independently(self) -> None:
        self.board([{**PENDING_TASK, "status": "in_progress"}])
        self.run_ticks()
        self.assertEqual(self.last()["decision"], "wake")
        self.assertIn("hourly-duties", self.reasons())

    def test_pool_low_warning_and_under_dispatch_alarm(self) -> None:
        self.policy["prompting"]["cooldown_seconds"] = 0
        self.write_policy()
        self.run_ticks()
        self.assertIn("pool-low: 0 unstarted pool tasks, minimum 3", self.last()["warnings"])
        self.assertNotIn("alarm", self.last())
        self.world.advance(60)
        self.run_ticks()
        self.assertEqual(self.last()["alarm"], "under-dispatch")
        self.assertIn("ALARM: under-dispatch", self.wake_text())


class PreconditionTests(DaemonCase):
    def test_working_captain_is_woken_without_disable_working(self) -> None:
        self.world.agents[0] = agent("w1:p1", "captain", status="working")
        self.run_ticks()
        self.assertEqual(self.last()["decision"], "wake")
        self.assertNotIn("--disable-working", self.world.prompts()[0])

    def test_working_captain_with_typed_input_is_not_woken(self) -> None:
        self.world.agents[0] = agent("w1:p1", "captain", status="working")
        self.world.screens["w1:p1"] = f"{RULE}\n> half typed\n{RULE}\n"
        self.run_ticks()
        self.assertEqual(self.last()["skip_reason"], "input-not-empty")
        self.assertEqual(self.world.prompts(), [])

    def test_working_pi_captain_with_its_submitted_message_on_screen_is_woken(self) -> None:
        # Live capture: pi draws the submitted message above its Working rule; the empty box sits below it.
        self.world.env["DECISION_LOG_FILE"] = str(self.root / "elsewhere.yaml")
        self.world.agents[0] = agent("w1:p1", "captain", status="working")
        self.world.screens["w1:p1"] = (FIXTURES / "a_pi_working.txt").read_text(encoding="utf-8")
        self.run_ticks(3)
        self.assertEqual(self.decisions()[0]["decision"], "wake")
        self.assertFalse([call for call in self.world.calls if call[2:3] == ["add"]])

    def test_captain_in_unknown_state_is_skipped(self) -> None:
        self.world.agents[0] = agent("w1:p1", "captain", status="unknown")
        self.run_ticks()
        self.assertEqual(self.last()["skip_reason"], "captain-unknown")
        self.assertEqual(self.world.prompts(), [])

    def test_captain_not_ready_or_missing(self) -> None:
        for status in ("blocked", "unknown"):
            self.world.agents[0] = agent("w1:p1", "captain", status=status)
            self.run_ticks()
            self.assertEqual(self.last()["skip_reason"], f"captain-{status}")
        self.assertEqual(self.world.prompts(), [])
        self.world.agents = self.world.agents[1:]
        daemon = self.live_daemon()
        daemon.tick()
        self.assertTrue(self.last()["skip_reason"].startswith("captain-missing: "))
        daemon.tick()
        self.assertEqual(self.last()["skip_reason"], "captain-missing (backoff)")

    def test_compacting_and_unverified_compacting(self) -> None:
        self.run_ticks()
        self.assertIn("compacting-unverified", self.last()["warnings"])
        self.kinds_override({"pi": {"compacting": "Compacting"}})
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
        self.assertTrue(adds[0][adds[0].index("--key") + 1].startswith("fleet-monitor:alpha:captain:stuck-input:"))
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
        self.assertNotIn("key", state["captains"]["captain"]["stuck"])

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
            code, _, err = run_script("fleet_monitor.py", [], {"HOME": tmp}, Path(tmp))
            self.assertEqual(code, 78)
            self.assertIn("fleet_monitor.py: error: the following arguments are required: --fleet", err)
            self.assertTrue(hasattr(script("fleet_monitor"), "__doc__"))


if __name__ == "__main__":
    unittest.main()
