#!/usr/bin/env python3
"""Tests for the fleet-monitor daemon's agent tracking, multi-captain scope, wake files, and quartermaster duties."""

from __future__ import annotations

import contextlib
import os
import tempfile
import time
import unittest
from collections.abc import Iterator
from datetime import datetime
from pathlib import Path
from unittest import mock

from agent_fleet_test_support import NO_XDG_ENV, agent, lib, make_work_root
from fleet_daemon_test_support import PENDING_TASK, DaemonCase

policy_mod = lib("policy")
yamlio = lib("yamlio")
screen = lib("screen")
quartermaster_tick = lib("quartermaster_tick")


class TrackingTests(DaemonCase):
    def test_rename_carries_state_by_pane(self) -> None:
        self.world.agents[1] = agent("w1:p2", "coder", status="working")
        self.board([])
        self.run_ticks()
        self.world.agents[1] = agent("w1:p2", "coder2", status="working")
        self.world.advance(1800)
        self.run_ticks()
        self.assertIn("stall-likely:coder2", self.last()["reasons"])

    def test_pane_fallback_then_drop(self) -> None:
        self.world.agents[1] = agent("w1:p2", "coder", status="working")
        self.board([])
        self.run_ticks()
        self.world.agents = self.world.agents[:1]
        self.world.panes = {"w1:p1", "w1:p2"}
        self.world.advance(1800)
        self.run_ticks()
        self.assertIn("stall-likely:coder", self.last()["reasons"])
        state = yamlio.plain(yamlio.load_mapping(self.state / "state.yaml"))
        self.assertIn("coder", state["captains"]["captain"]["agents"])
        self.world.panes = {"w1:p1"}
        self.run_ticks()
        state = yamlio.plain(yamlio.load_mapping(self.state / "state.yaml"))
        self.assertNotIn("coder", state["captains"]["captain"]["agents"])

    def test_a_stopped_seat_whose_shell_pane_remains_is_dropped_not_stall_watched(self) -> None:
        self.world.agents[1] = agent("w1:p2", "coder", status="working")
        self.board([])
        self.run_ticks()
        self.world.agents = self.world.agents[:1]
        self.world.panes = {"w1:p1", "w1:p2"}
        self.world.shells = {"w1:p2"}
        self.world.advance(1800)
        self.run_ticks()
        self.assertFalse(any(reason.startswith("stall-likely") for reason in self.last().get("reasons", [])))
        state = yamlio.plain(yamlio.load_mapping(self.state / "state.yaml"))
        self.assertNotIn("coder", state["captains"]["captain"]["agents"])

    def test_agent_moved_to_another_workspace_is_dropped_not_stall_watched(self) -> None:
        self.world.agents[1] = agent("w1:p2", "coder", status="working")
        self.board([])
        self.run_ticks()
        self.world.agents[1] = agent("w1:p2", "coder", status="idle", workspace_id="w9")
        self.world.panes = {"w1:p1", "w1:p2"}
        self.run_ticks()
        self.world.advance(1800)
        self.run_ticks()
        self.assertFalse(any(reason.startswith("stall-likely") for reason in self.last().get("reasons", [])))
        state = yamlio.plain(yamlio.load_mapping(self.state / "state.yaml"))
        self.assertNotIn("coder", state["captains"]["captain"]["agents"])

    def test_unnamed_pane_label_and_unreadable_tail(self) -> None:
        self.world.agents[1] = agent("w1:p2", "", status="working")
        del self.world.tails["w1:p2"]
        self.run_ticks()
        self.assertTrue(any(w.startswith("tail-unreadable: pane:w1:p2") for w in self.last()["warnings"]))
        lib_tracking = lib("tracking")
        self.assertEqual(lib_tracking.label("pane:w1:p2", "w1:p2"), "w1:p2")


@contextlib.contextmanager
def local_zone(name: str) -> Iterator[None]:
    """Run the block with the process's local time zone set to name."""
    try:
        with mock.patch.dict(os.environ, {"TZ": name}):
            time.tzset()
            yield
    finally:
        time.tzset()


def fail_screen_reads(world, pane: str) -> None:
    """Make every visible-screen read of pane raise HerdrUnavailable."""
    real = world.herdr_run

    def run(argv: list[str]) -> str:
        if argv[:3] == ["pane", "read", pane] and "visible" in argv:
            raise lib("herdr").HerdrUnavailable(f"cannot read {pane}")
        return real(argv)

    world.herdr_run = run


class MultiCaptainAndHangWatchTests(DaemonCase):
    def add_second_captain(self) -> Path:
        other = make_work_root(self.base / "two", agents=("boss",))
        second = policy_mod.new_captain("work_area", str(other), NO_XDG_ENV)
        second.update(name="boss", inbox=str(other / "agents" / "boss" / "_inbox"), workspace_id="w2",
                      worker_workspace_id="w2")
        self.policy["captains"].append(second)
        self.write_policy()
        self.world.agents.append(agent("w2:p1", "boss"))
        self.world.tails["w2:p1"] = "boss"
        return other

    def test_each_captain_gets_its_own_wake_and_scope(self) -> None:
        other = self.add_second_captain()
        self.world.agents.append(agent("w2:p2", "builder", status="working"))
        self.world.tails["w2:p2"] = "b"
        self.run_ticks()
        self.assertEqual(self.last("captain")["reasons"], ["work-pending", "hourly-duties"])
        self.assertEqual(self.last("boss")["reasons"], ["backlog-review", "hourly-duties"])
        self.assertEqual(list((other / "agents" / "boss" / "_inbox").glob("*.md")), [])
        self.assertEqual([p[3] for p in self.world.prompts()], ["captain", "boss"])

    def test_pane_read_failure_skips_one_captain_and_keeps_earlier_stamps(self) -> None:
        self.add_second_captain()
        self.policy["prompting"]["cooldown_seconds"] = 1000
        self.write_policy()
        fail_screen_reads(self.world, "w2:p1")
        code, _ = self.run_ticks()
        self.assertEqual(code, 0)
        self.assertEqual(self.last("captain")["decision"], "wake")
        self.assertEqual(self.last("boss")["decision"], "error")
        self.assertIn("cannot read w2:p1", self.last("boss")["skip_reason"])
        self.run_ticks()
        self.assertEqual(self.last("captain")["skip_reason"], "cooldown")

    def test_fatal_send_still_saves_earlier_stamps(self) -> None:
        self.add_second_captain()
        self.policy["prompting"]["cooldown_seconds"] = 1000
        self.write_policy()
        self.world.send_results = [(0, {"result": "sent", "tier": "1"}), (2, {"result": "usage"})]
        code, _ = self.run_ticks()
        self.assertEqual(code, 78)
        state = yamlio.plain(yamlio.load_mapping(self.state / "state.yaml"))
        self.assertIn("last_wake", state["captains"]["captain"])

    def test_failed_watch_drop_is_a_warning(self) -> None:
        watch = self.config.joinpath("hang_watch.yaml")
        watch.write_text("captain:\n  - ghost\n", encoding="utf-8")
        self.policy["hang_watch"]["miss_ticks"] = 1
        self.write_policy()
        failing = mock.patch.object(lib("captain_tick"), "edit_watch", side_effect=lib("errors").FleetError("locked"))
        with failing:
            code, _ = self.run_ticks()
        self.assertEqual(code, 0)
        self.assertTrue(any(w.startswith("watch-drop-failed: ghost") for w in self.last()["warnings"]))

    def test_watched_agent_outside_the_workspace_is_in_scope(self) -> None:
        self.world.agents.append(agent("w9:p1", "remote", status="blocked"))
        self.world.tails["w9:p1"] = "r"
        self.run_ticks()
        self.assertNotIn("blocked:remote", self.last()["reasons"])
        self.config.joinpath("hang_watch.yaml").write_text("captain:\n  - remote\n", encoding="utf-8")
        self.world.advance(1000)
        self.run_ticks()
        self.assertIn("blocked:remote", self.last()["reasons"])

    def test_watched_pane_entry_is_in_scope_and_drops_when_gone(self) -> None:
        self.world.agents.append(agent("wJ:p6", "", status="blocked"))
        self.world.tails["wJ:p6"] = "r"
        self.config.joinpath("hang_watch.yaml").write_text("captain:\n  - pane:wJ:p6\n", encoding="utf-8")
        self.run_ticks()
        self.assertIn("blocked:wJ:p6", self.last()["reasons"])
        self.assertFalse(any(w.startswith("watch-miss") for w in self.last().get("warnings", [])))
        self.world.agents = self.world.agents[:2]
        self.policy["hang_watch"]["miss_ticks"] = 1
        self.write_policy()
        self.run_ticks()
        self.assertIn("watch-drop: pane:wJ:p6", self.last()["warnings"])

    def test_hang_reasons_batch_to_one_wake_per_interval(self) -> None:
        self.policy["prompting"]["cooldown_seconds"] = 0
        self.write_policy()
        self.world.agents[1] = agent("w1:p2", "coder", status="blocked")
        self.run_ticks()
        self.world.advance(600)
        self.run_ticks()
        self.assertNotIn("blocked:coder", self.last()["reasons"])
        self.assertTrue(any(w.startswith("hang-batched") for w in self.last()["warnings"]))
        self.world.advance(1200)
        self.run_ticks()
        self.assertIn("blocked:coder", self.last()["reasons"])

    def test_watch_miss_flags_then_drops(self) -> None:
        self.config.joinpath("hang_watch.yaml").write_text("captain:\n  - ghost\n  - coder\n", encoding="utf-8")
        self.policy["tick_seconds"] = 10
        self.write_policy()
        self.run_ticks(3)
        warnings = [w for e in self.decisions() for w in e.get("warnings", []) if w.startswith("watch-")]
        self.assertEqual(warnings, ["watch-miss: ghost (1/3)", "watch-miss: ghost (2/3)", "watch-miss: ghost (3/3)",
                                    "watch-drop: ghost"])
        self.assertEqual(self.config.joinpath("hang_watch.yaml").read_text(encoding="utf-8"), "captain:\n  - coder\n")
        self.assertEqual(len(list(self.config.glob("hang_watch.yaml.bak-*"))), 1)

    def test_watch_miss_count_resets_when_the_name_returns(self) -> None:
        self.config.joinpath("hang_watch.yaml").write_text("captain:\n  - coder\n", encoding="utf-8")
        self.world.agents = self.world.agents[:1]
        self.run_ticks()
        self.world.agents.append(agent("w1:p2", "coder"))
        self.run_ticks()
        state = yamlio.plain(yamlio.load_mapping(self.state / "state.yaml"))
        self.assertEqual(state["captains"]["captain"]["misses"], {})


class WakeFileLifecycleTests(DaemonCase):
    def test_expired_and_superseded_files_move_and_old_read_files_go(self) -> None:
        """Uses the old -leader-wake-wake.md names: the -wake.md glob still sweeps files from before the rename."""
        old = self.inbox / "20200101T000000000000Z-leader-wake-wake.md"
        old.write_text("old", encoding="utf-8")
        os.utime(old, (self.world.clock - 7200, self.world.clock - 7200))
        stale_read = self.inbox / "read" / "20190101T000000000000Z-leader-wake-wake.md"
        stale_read.write_text("older", encoding="utf-8")
        os.utime(stale_read, (self.world.clock - 30 * 86400, self.world.clock - 30 * 86400))
        self.board([{**PENDING_TASK, "status": "in_progress"}])
        self.run_ticks()
        self.assertTrue((self.inbox / "read" / old.name).is_file())
        self.assertFalse(stale_read.exists())
        self.board([PENDING_TASK])
        fresh = self.inbox / "20991231T000000000000Z-leader-wake-wake.md"
        fresh.write_text("unread", encoding="utf-8")
        os.utime(fresh, (self.world.clock, self.world.clock))
        self.run_ticks()
        self.assertTrue((self.inbox / "read" / fresh.name).is_file())
        self.assertEqual(self.wake_files(), [])

    def test_tidy_of_a_missing_inbox_creates_nothing(self) -> None:
        missing = self.base / "empty"
        lib("wakefile").tidy_inbox(missing, self.world.clock, 60, 1, False)
        self.assertFalse(missing.exists())

    def test_tidy_skips_files_that_vanish_under_it(self) -> None:
        wakefile = lib("wakefile")
        names = ["20200101T000000000000Z-wake.md", "20200102T000000000000Z-wake.md"]
        for name in names:
            (self.inbox / name).write_text("x", encoding="utf-8")
            (self.inbox / "read" / name).write_text("x", encoding="utf-8")
        real_stat = Path.stat

        def stat(path: Path, *args, **kwargs):
            if path.name == names[0]:
                path.unlink(missing_ok=True)
            return real_stat(path, *args, **kwargs)

        with mock.patch.object(Path, "stat", stat):
            wakefile.tidy_inbox(self.inbox, self.world.clock + 30 * 86400, 60, 1, False)
        self.assertEqual(sorted(p.name for p in self.inbox.glob("*-wake.md")), [])
        self.assertEqual(sorted(p.name for p in (self.inbox / "read").glob("*-wake.md")), [])


class QuartermasterTests(DaemonCase):
    def setUp(self) -> None:
        super().setUp()
        self.coord_inbox = self.base / "coord_inbox"
        self.result = Path(self.world.env["XDG_STATE_HOME"]) / "quartermaster" / "hygiene.yaml"
        self.policy["quartermaster"] = {
            "name": "coord", "inbox": str(self.coord_inbox), "operator_inbox": str(self.coord_inbox),
            "urgent_push": [], "hygiene": {"branch_cap": 20, "worktree_cap": 20}}
        self.policy["schedule"] = {"duties": [{"name": "hygiene-count", "every_minutes": 60,
                                               "result_file": "quartermaster/hygiene.yaml", "max_age_minutes": 90}]}
        self.write_policy()
        self.world.agents.append(agent("w0:p1", "coord"))
        self.world.tails["w0:p1"] = "c"

    def test_duty_wake_points_at_the_result(self) -> None:
        self.policy["no_idle"] = {"outcome_window_minutes": 100000}  # keep the no-idle ladder out of this test
        self.write_policy()
        self.result.parent.mkdir(parents=True)
        self.result.write_text("repos: []\n", encoding="utf-8")
        os.utime(self.result, (self.world.clock, self.world.clock))
        self.run_ticks()
        entry = self.last("coord")
        self.assertEqual((entry["decision"], entry["reasons"]), ("wake", ["duty:hygiene-count"]))
        body = self.wake_text("coord")
        self.assertIn(f"hygiene-count: read {self.result}", body)
        self.world.advance(600)
        self.run_ticks()
        self.assertEqual(len(self.decisions("coord")), 1)

    def test_duty_wake_with_the_default_no_idle_window_reprompts(self) -> None:
        self.result.parent.mkdir(parents=True)
        self.result.write_text("repos: []\n", encoding="utf-8")
        os.utime(self.result, (self.world.clock, self.world.clock))
        self.run_ticks()
        self.world.advance(600)
        self.run_ticks()
        self.assertEqual([entry["reasons"] for entry in self.decisions("coord")],
                         [["duty:hygiene-count"], ["no-idle-violation"]])

    def test_missing_and_stale_results_are_missed(self) -> None:
        self.run_ticks()
        self.assertIn("missed (no result", self.last("coord")["warnings"][0])
        self.result.parent.mkdir(parents=True)
        self.result.write_text("x", encoding="utf-8")
        os.utime(self.result, (self.world.clock - 6000, self.world.clock - 6000))
        line, missed = quartermaster_tick.result_lines(self.policy["schedule"]["duties"][0], self.world.env,
                                                       self.world.clock)
        self.assertTrue(missed)
        self.assertIn("minutes old", line)

    def test_a_result_removed_during_the_check_is_missed(self) -> None:
        # is_file() sees the file, then it is gone before stat() runs.
        with mock.patch.object(Path, "is_file", return_value=True), \
                mock.patch.object(Path, "stat", side_effect=FileNotFoundError("gone")):
            line, missed = quartermaster_tick.result_lines(self.policy["schedule"]["duties"][0], self.world.env,
                                                           self.world.clock)
        self.assertTrue(missed)
        self.assertIn("missed (no result", line)

    def test_quiet_hours_send_only_problems(self) -> None:
        self.result.parent.mkdir(parents=True)
        self.result.write_text("x", encoding="utf-8")
        os.utime(self.result, (self.world.clock, self.world.clock))
        self.policy["schedule"]["quiet_hours"] = {"start": "00:00", "end": "23:59"}
        self.write_policy()
        self.run_ticks()
        self.assertEqual(self.last("coord")["skip_reason"], "quiet-hours")

    def test_failed_send_leaves_the_duty_due(self) -> None:
        self.world.send_results = [(0, {"result": "sent"}), (11, {})]
        self.run_ticks()
        self.assertEqual(self.last("coord")["decision"], "skip")
        self.run_ticks()
        self.assertEqual(self.last("coord")["decision"], "wake")

    def test_quartermaster_missing_or_busy(self) -> None:
        self.world.agents = self.world.agents[:-1]
        self.run_ticks()
        self.assertEqual(self.last("coord")["skip_reason"], "quartermaster-missing")
        self.world.agents.append(agent("w0:p1", "coord", status="blocked"))
        self.run_ticks()
        self.assertEqual(self.last("coord")["skip_reason"], "captain-blocked")

    def test_unreadable_quartermaster_screen_is_an_error_entry(self) -> None:
        fail_screen_reads(self.world, "w0:p1")
        code, _ = self.run_ticks()
        self.assertEqual(code, 0)
        self.assertEqual(self.last("coord")["decision"], "error")
        self.assertEqual(self.last("captain")["decision"], "wake")

    def test_unwritable_quartermaster_inbox_is_an_error_entry(self) -> None:
        self.coord_inbox.write_text("not a directory\n", encoding="utf-8")
        self.policy["prompt"]["header"] = "x" * 2001
        self.write_policy()
        code, _ = self.run_ticks()
        self.assertEqual(code, 0)
        self.assertEqual(self.last("coord")["decision"], "error")
        self.assertIn("cannot write", self.last("coord")["skip_reason"])

    def test_fatal_quartermaster_send_still_stops_with_78(self) -> None:
        self.world.send_results = [(0, {"result": "sent"}), (2, {})]
        self.assertEqual(self.run_ticks()[0], 78)

    def test_schedule_helpers(self) -> None:
        day = 1_800_000_000.0
        self.assertTrue(quartermaster_tick.is_due({"at": ["00:00", "23:59"]}, 0, day))
        self.assertFalse(quartermaster_tick.is_due({"every_minutes": 60}, day - 60, day))
        duty = {"result_file": "fleet/hygiene.yaml"}
        self.assertEqual(quartermaster_tick.result_path(duty, {"HOME": "/h"}),
                         Path("/h/.local/state/fleet/hygiene.yaml"))
        # An empty HOME is no home: the result stays under the user's real home, never the current directory.
        self.assertEqual(quartermaster_tick.result_path(duty, {"HOME": ""}),
                         Path.home() / ".local" / "state" / "fleet" / "hygiene.yaml")

    def test_fixed_time_duty_missed_across_midnight_is_still_due(self) -> None:
        with local_zone("America/New_York"):
            now = datetime(2026, 3, 10, 0, 10).timestamp()
            duty = {"at": ["23:30"]}
            self.assertTrue(quartermaster_tick.is_due(duty, datetime(2026, 3, 9, 23, 0).timestamp(), now))
            self.assertFalse(quartermaster_tick.is_due(duty, datetime(2026, 3, 9, 23, 31).timestamp(), now))

    def test_fixed_time_duty_fires_once_across_a_dst_change(self) -> None:
        with local_zone("America/New_York"):
            spring = {"at": ["02:30"]}
            last = datetime(2026, 3, 7, 3, 0).timestamp()
            now = datetime(2026, 3, 8, 4, 0).timestamp()
            self.assertTrue(quartermaster_tick.is_due(spring, last, now))
            self.assertFalse(quartermaster_tick.is_due(spring, now, now + 3600))
            autumn = {"at": ["01:30"]}
            last = datetime(2026, 10, 31, 2, 0).timestamp()
            first_pass = datetime(2026, 11, 1, 1, 45).timestamp()
            self.assertTrue(quartermaster_tick.is_due(autumn, last, first_pass))
            self.assertFalse(quartermaster_tick.is_due(autumn, first_pass, first_pass + 3600))

    def test_unsafe_duty_name_uses_a_plain_label(self) -> None:
        self.policy["schedule"]["duties"][0]["name"] = "Hygiene Count"
        self.write_policy()
        self.run_ticks()
        self.assertEqual(self.last("coord")["reasons"], ["duty"])


class HelperTests(unittest.TestCase):
    def test_wake_log_file_shapes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            log = lib("wakelog").WakeLog(Path(tmp), 10)
            (Path(tmp) / "wake_log.yaml").write_text("", encoding="utf-8")
            self.assertEqual(log.entries(), [])
            (Path(tmp) / "wake_log.yaml").write_text("a: 1\n", encoding="utf-8")
            with self.assertRaises(lib("errors").FleetError):
                log.entries()

    def test_render_points_to_agents_md_by_default(self) -> None:
        wakefile = lib("wakefile")
        body = wakefile.WakeBody(reasons=["work-pending", "hourly-duties"], evidence=["e1"], board_blocked=["t1: x"],
                                 duties=True, running_review=True, warnings=["w1"], alarm="under-dispatch")
        pointer = 'see AGENTS.md "Handling a WAKE".'
        self.assertEqual(wakefile.render(body, policy_mod.DEFAULT_POLICY["prompt"]), "\n".join([
            "WAKE: work-pending, hourly-duties", f"Verify before acting: {pointer}", "", "ALARM: under-dispatch",
            "", "Evidence:", "  | e1", "", f"Board blocked: {pointer}", "  | t1: x", "",
            f"Running review: {pointer} {wakefile.NO_IDLE}",
            "", f"Hourly duties: {pointer}", "", "Warnings:", "  | w1", ""]))
        self.assertEqual(wakefile.render(wakefile.WakeBody(reasons=["r"]), {}),
                         f"WAKE: r\nVerify before acting: {pointer}\n")

    def test_review_and_violation_wakes_carry_the_no_idle_short_form(self) -> None:
        wakefile = lib("wakefile")
        defaults = policy_mod.DEFAULT_POLICY["prompt"]
        self.assertEqual(defaults["no_idle_violation"], "")
        for reason in ("backlog-review", "no-idle-violation"):
            self.assertIn(wakefile.NO_IDLE, wakefile.render(wakefile.WakeBody(reasons=[reason]), defaults))
        self.assertNotIn(wakefile.NO_IDLE, wakefile.render(wakefile.WakeBody(reasons=["work-pending"]), defaults))

    def test_set_violation_prompt_replaces_the_default(self) -> None:
        wakefile = lib("wakefile")
        text = wakefile.render(wakefile.WakeBody(reasons=["no-idle-violation"]), {"no_idle_violation": "Act now.\n"})
        self.assertIn("No-idle violation:\nAct now.\n", text)
        self.assertNotIn(wakefile.NO_IDLE, text)

    def test_render_writes_set_overrides_in_place_of_pointers(self) -> None:
        wakefile = lib("wakefile")
        prompt = {"header": "Auto {reasons}", "verify_line": "Check.\n", "board_blocked": "Chase.\n",
                  "running_review": "Review.\n", "hourly_duties": "Duties.\n"}
        body = wakefile.WakeBody(reasons=["r"], board_blocked=["t1: x"], duties=True, running_review=True)
        self.assertEqual(wakefile.render(body, prompt), "\n".join([
            "Auto r", "WAKE: r", "Verify before acting:", "Check.", "", "Board blocked:", "  | t1: x", "Chase.", "",
            "Running review:", "Review.", "", "Hourly duties:", "Duties.", "",
            f"Standing instructions: {wakefile.POINTER}", ""]))

    def test_ping_path_is_relative_to_the_work_area(self) -> None:
        ping_path = lib("wake_delivery").ping_path
        self.assertEqual(ping_path(Path("/w/agents/captain/_inbox/x-wake.md"), "/w"), "agents/captain/_inbox/x-wake.md")
        self.assertEqual(ping_path(Path("/srv/inbox/x-wake.md"), "/w"), "/srv/inbox/x-wake.md")

    def test_render_without_warnings_and_verified_compacting(self) -> None:
        wakefile = lib("wakefile")
        text = wakefile.render(wakefile.WakeBody(reasons=["work-pending"]), policy_mod.DEFAULT_POLICY["prompt"])
        self.assertNotIn("Warnings:", text)
        self.assertFalse(screen.is_compacting(["busy"], "Compacting"))

    def test_strip_keeps_text_and_drops_blank_lines(self) -> None:
        self.assertEqual(screen.strip_self_updating(["Working (5s) now", "(9s)", "plain"], [r"\(\d+s\)"]),
                         ["Working  now", "plain"])

    def test_relative_and_absolute_result_files(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            result = Path(tmp) / "r.yaml"
            result.write_text("x", encoding="utf-8")
            duty = {"name": "d", "result_file": str(result), "max_age_minutes": 60}
            self.assertFalse(quartermaster_tick.result_lines(duty, {}, result.stat().st_mtime)[1])


if __name__ == "__main__":
    unittest.main()
