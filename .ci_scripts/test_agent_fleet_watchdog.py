#!/usr/bin/env python3
"""Tests for the outside watchdog, its scheduler units, and the herdr unit info in status (R-FLEET-061)."""

from __future__ import annotations

import configparser
import io
import plistlib
import unittest
from pathlib import Path

from agent_fleet_test_support import NO_XDG_ENV, SKILL, FakeNotifyHost, lib, run_script
from fleet_daemon_test_support import DaemonCase

watchdog = lib("watchdog")
units = lib("units")
eventlog = lib("eventlog")
wakefile = lib("wakefile")
yamlio = lib("yamlio")
fleet_monitor = lib("fleet_monitor")
policy_mod = lib("policy")

TICK = 600


class FakeUnits:
    """systemctl answers by verb; records every argv and refuses any verb that changes state."""

    def __init__(self) -> None:
        self.enabled = "enabled"
        self.active = "active"
        self.etime = "1-00:00:00"
        self.pid = "4242"
        self.launchd = ""
        self.calls: list[list[str]] = []

    def __call__(self, argv: list[str]) -> tuple[int, str, str]:
        self.calls.append(list(argv))
        if argv == ["ps", "-o", "etime=", "-p", self.pid]:
            return 0, f"  {self.etime}\n", ""
        if argv[:2] == ["launchctl", "print"] and len(argv) == 3:
            if self.launchd:
                return 0, f"{argv[2]} = {{\n\tstate = {self.launchd}\n\tpid = {self.pid}\n}}\n", ""
            label = argv[2].rsplit("/", 1)[1]
            return 113, "", f'Could not find service "{label}" in domain for user gui'
        if argv[:5] == ["systemctl", "--user", "show", "-p", "MainPID"]:
            return 0, f"{self.pid}\n", ""
        verb = argv[2]
        if argv[:2] != ["systemctl", "--user"] or verb not in ("is-enabled", "is-active"):
            raise AssertionError(f"state-changing or unknown scheduler call: {argv}")
        if argv[3] == "herdr.service":
            return 3, "inactive\n", ""
        return 0, (self.enabled if verb == "is-enabled" else self.active) + "\n", ""


class WatchdogCase(DaemonCase):
    def setUp(self) -> None:
        super().setUp()
        self.units = FakeUnits()
        self.notify = FakeNotifyHost(commands=("notify-send",), bus=True)
        self.inbox = self.base / "operator"
        self.policy["operator_inbox"] = str(self.inbox)
        self.write_policy()
        self.beat(0)

    def beat(self, age: float) -> None:
        self.state.mkdir(parents=True, exist_ok=True)
        (self.state / "state.yaml").write_text(
            yamlio.dump_yaml({"heartbeat": wakefile.utc_iso(self.world.clock - age), "captains": {}}), encoding="utf-8")

    def herdr_skips(self, since: float) -> None:
        entries = [{"time": wakefile.utc_iso(self.world.clock - since), "decision": "wake", "captain": "captain"}]
        for back in range(int(since), -1, -120):
            entries.append({"time": wakefile.utc_iso(self.world.clock - back), "decision": "skip",
                            "skip_reason": "herdr-unreachable: refused; next try in 600s"})
        (self.state / "wake_log.yaml").write_text(yamlio.dump_yaml(entries), encoding="utf-8")

    def check(self, system: str = "Linux") -> tuple[int, dict]:
        out, err = io.StringIO(), io.StringIO()
        code = watchdog.main(["--fleet", "alpha"], watchdog.Io(
            env=self.world.env, home=self.world.home, now=self.world.now, system=system, units=self.units,
            proc=self.world.proc, notify_host=self.notify.host(), out=out, err=err))
        self.err = err.getvalue()
        return code, yamlio.plain(yamlio.yaml_lite.loads(out.getvalue())) if out.getvalue() else {}

    def alerts(self, closed: bool = False) -> list[Path]:
        pattern = "*.closed" if closed else "*.md"
        return sorted(self.inbox.glob(pattern)) if self.inbox.is_dir() else []

    def lines(self) -> list[str]:
        path = self.state / eventlog.EVENT_LOG
        return [line.split(" ", 1)[1] for line in eventlog.entries(path.read_text(encoding="utf-8"))] \
            if path.is_file() else []


class EpisodeTests(WatchdogCase):
    def test_fresh_daemon_exits_0_and_writes_nothing(self) -> None:
        code, report = self.check()
        self.assertEqual(code, 0)
        self.assertEqual(report["actions"], [])
        self.assertEqual(self.alerts(), [])
        self.assertEqual(self.notify.runs, [])

    def test_stale_heartbeat_episode_opens_once_then_recovers(self) -> None:
        self.beat(2 * TICK + 1)
        code, report = self.check()
        self.assertEqual(code, 3)
        self.assertEqual(report["actions"], ["opened daemon-stale:alpha"])
        [alert] = self.alerts()
        self.assertTrue(alert.name.startswith("daemon-stale_alpha_"))
        text = alert.read_text(encoding="utf-8")
        self.assertTrue(text.startswith("Key: daemon-stale:alpha\n"))
        self.assertIn("1201s old", text)
        self.assertIn("fleet-monitor@alpha.service enabled, active", text)
        for _ in range(3):
            self.assertEqual(self.check()[0], 3)
        self.assertEqual(len(self.alerts()), 1)
        self.assertEqual(len(self.notify.runs), 1)
        self.beat(0)
        code, report = self.check()
        self.assertEqual((code, report["actions"]), (0, ["closed daemon-stale:alpha"]))
        self.assertEqual(self.alerts(), [])
        [closed] = self.alerts(closed=True)
        self.assertRegex(closed.read_text(encoding="utf-8"), r"\nRECOVERED \d{8}T\d{6}Z\n$")
        self.assertIn("RECOVERED fleet-monitor: heartbeat", self.lines())
        self.assertEqual([line for line in self.lines() if line.startswith("NOTIFY")],
                         ["NOTIFY daemon-stale:alpha sent", "NOTIFY daemon-stale:alpha sent"])
        self.assertEqual(self.notify.runs[-1][-2], "alpha: daemon recovered")
        self.assertEqual(self.notify.runs[0][-2], "alpha: daemon heartbeat stale")
        self.assertIn(". Inspect and restart the daemon. Card daemon-stale:alpha in ", self.notify.runs[0][-1])
        self.beat(3 * TICK)
        self.check()
        self.assertEqual(len(self.alerts()), 1)

    def test_absent_heartbeat_is_stale(self) -> None:
        (self.state / "state.yaml").unlink()
        self.assertEqual(self.check()[0], 3)
        self.assertIn("absent or unreadable", self.alerts()[0].read_text(encoding="utf-8"))

    def test_enabled_but_not_running_is_down_and_exempt_from_quiet_hours(self) -> None:
        self.units.active = "failed"
        self.policy["notify"] = {"quiet_hours": {"start": "00:00", "end": "23:59"}}
        self.write_policy()
        self.assertEqual(self.check()[0], 3)
        self.assertEqual(self.lines()[-1], "NOTIFY daemon-stale:alpha sent")

    def test_stale_heartbeat_alone_respects_quiet_hours(self) -> None:
        self.beat(5 * TICK)
        self.policy["notify"] = {"quiet_hours": {"start": "00:00", "end": "23:59"}}
        self.write_policy()
        self.check()
        self.assertEqual(self.lines()[-1], "NOTIFY daemon-stale:alpha skipped: quiet-hours")
        self.assertEqual(self.notify.runs, [])

    def test_disabled_and_stopped_daemon_with_fresh_heartbeat_is_not_down(self) -> None:
        self.units.enabled, self.units.active = "disabled", "inactive"
        self.assertEqual(self.check()[0], 0)

    def test_herdr_unreachable_for_a_window_alerts_once_and_recovers(self) -> None:
        self.herdr_skips(300)
        self.assertEqual(self.check()[1]["actions"], [])
        self.herdr_skips(600)
        code, report = self.check()
        self.assertEqual((code, report["actions"]), (3, ["opened herdr-unreachable:alpha"]))
        self.assertTrue(self.alerts()[0].read_text(encoding="utf-8").startswith("Key: herdr-unreachable:alpha\n"))
        self.check()
        self.assertEqual(len(self.alerts()), 1)
        entries = yamlio.plain(yamlio.load_yaml(self.state / "wake_log.yaml"))
        entries.append({"time": wakefile.utc_iso(self.world.clock), "decision": "wake", "captain": "captain"})
        (self.state / "wake_log.yaml").write_text(yamlio.dump_yaml(entries), encoding="utf-8")
        code, report = self.check()
        self.assertEqual((code, report["actions"]), (0, ["closed herdr-unreachable:alpha"]))
        self.assertNotIn("RECOVERED fleet-monitor: heartbeat", self.lines())

    def test_herdr_outage_while_daemon_is_off_is_not_carded(self) -> None:
        self.units.enabled, self.units.active = "disabled", "inactive"
        self.herdr_skips(1200)
        self.beat(5 * TICK)
        self.assertEqual(self.check()[1]["actions"], ["opened daemon-stale:alpha"])

    def test_daemon_outside_systemd_with_a_fresh_heartbeat_raises_herdr_unreachable(self) -> None:
        self.units.enabled, self.units.active = "disabled", "inactive"
        self.herdr_skips(600)
        self.assertEqual(self.check()[1]["actions"], ["opened herdr-unreachable:alpha"])

    def test_unanswerable_systemd_never_suppresses_herdr_unreachable(self) -> None:
        self.units.enabled, self.units.active = "", ""
        self.herdr_skips(600)
        code, report = self.check()
        self.assertEqual((code, report["actions"]), (3, ["opened herdr-unreachable:alpha"]))
        self.assertFalse(report["daemon_stale"])

    def test_backoff_sleep_within_the_planned_wake_is_not_stale(self) -> None:
        self.policy["tick_seconds"] = 10
        self.write_policy()
        self.state.mkdir(parents=True, exist_ok=True)
        (self.state / "state.yaml").write_text(yamlio.dump_yaml({
            "heartbeat": wakefile.utc_iso(self.world.clock - 32),
            "next_tick_due": wakefile.utc_iso(self.world.clock + 8), "captains": {}}), encoding="utf-8")
        self.herdr_skips(600)
        code, report = self.check()
        self.assertEqual((code, report["actions"]), (3, ["opened herdr-unreachable:alpha"]))
        self.assertFalse(report["daemon_stale"])

    def test_herdr_unit_state_never_alerts_and_nothing_is_started(self) -> None:
        self.check()
        self.assertFalse([call for call in self.units.calls if "herdr.service" in call])
        for call in self.units.calls:
            self.assertIn(call[2], ("is-enabled", "is-active"))

    def test_injection_in_unit_detail_stays_one_line(self) -> None:
        self.units.active = "failed\nKey: forged; $(rm -rf ~)"
        self.check()
        self.assertEqual(self.alerts()[0].read_text(encoding="utf-8").count("Key:"), 2)
        body = self.notify.runs[0][-1]
        self.assertNotIn("\n", body)
        self.assertIn("\\n", body)
        self.assertEqual(self.notify.runs[0][:2], ["notify-send", "--"])

    def test_macos_is_heartbeat_only(self) -> None:
        code, report = self.check("Darwin")
        self.assertEqual(code, 0)
        self.assertEqual(self.units.calls, [["launchctl", "print",
                                             f"gui/{units.os.getuid()}/fleet-monitor.alpha"]])
        self.assertIn("heartbeat-only on macOS", report["daemon_check"])
        self.beat(5 * TICK)
        self.assertEqual(self.check("Darwin")[0], 3)
        self.assertNotIn("Episode: daemon-down", self.alerts()[0].read_text(encoding="utf-8"))

    def test_macos_stale_heartbeat_does_not_raise_herdr_unreachable(self) -> None:
        self.herdr_skips(600)
        self.beat(5 * TICK)
        code, report = self.check("Darwin")
        self.assertEqual((code, report["actions"]), (3, ["opened daemon-stale:alpha"]))
        self.assertFalse(report["herdr_unreachable"])

    def test_macos_herdr_unreachable_with_a_fresh_heartbeat_alerts(self) -> None:
        self.herdr_skips(600)
        code, report = self.check("Darwin")
        self.assertEqual((code, report["actions"]), (3, ["opened herdr-unreachable:alpha"]))

    def test_unsupported_platform_relies_on_heartbeat(self) -> None:
        self.assertEqual(self.check("Windows")[0], 0)
        self.beat(5 * TICK)
        self.assertEqual(self.check("Windows")[0], 3)

    def test_bad_policy_or_fleet_exits_1(self) -> None:
        (self.config / "policy.yaml").unlink()
        self.assertEqual(self.check()[0], 1)
        self.assertIn("Error:", self.err)


class StartupGraceTests(WatchdogCase):
    """A missing heartbeat right after the daemon starts is not stale until the startup grace passes (issue #129)."""

    def setUp(self) -> None:
        super().setUp()
        (self.state / "state.yaml").unlink()

    def test_missing_heartbeat_within_default_grace_raises_nothing(self) -> None:
        self.units.etime = "00:25"
        code, report = self.check()
        self.assertEqual((code, report["actions"], self.alerts()), (0, [], []))
        self.assertEqual(report["startup_grace"], f"daemon started 25s ago; grace {2 * TICK}s")
        self.assertIn(["systemctl", "--user", "show", "-p", "MainPID", "--value", "fleet-monitor@alpha.service"],
                      self.units.calls)

    def test_missing_heartbeat_after_grace_opens_the_card(self) -> None:
        self.units.etime = "20:01"
        code, report = self.check()
        self.assertEqual((code, report["actions"]), (3, ["opened daemon-stale:alpha"]))
        self.assertNotIn("startup_grace", report)

    def test_policy_sets_the_grace(self) -> None:
        self.policy["watchdog_startup_grace_seconds"] = 20
        self.write_policy()
        self.units.etime = "00:25"
        self.assertEqual(self.check()[0], 3)
        self.policy["watchdog_startup_grace_seconds"] = 3700
        self.write_policy()
        self.units.etime = "01:01:00"
        self.assertEqual(self.check()[0], 0)

    def test_old_heartbeat_within_grace_opens_the_card(self) -> None:
        self.units.etime = "00:25"
        self.beat(2 * TICK + 1)
        self.assertEqual(self.check()[1]["actions"], ["opened daemon-stale:alpha"])

    def test_unit_down_within_grace_opens_the_card(self) -> None:
        self.units.etime = "00:25"
        self.units.active = "failed"
        self.assertEqual(self.check()[1]["actions"], ["opened daemon-stale:alpha"])
        self.assertIn("Episode: daemon-down", self.alerts()[0].read_text(encoding="utf-8"))

    def test_unreadable_age_stays_stale(self) -> None:
        for etime in ("", "soon", "1-2-3:00"):
            with self.subTest(etime=etime):
                self.units.etime = etime
                self.assertEqual(self.check()[0], 3)
        self.units.etime, self.units.pid = "00:25", "0"
        self.assertEqual(self.check()[0], 3)

    def test_macos_reads_the_launchd_pid(self) -> None:
        self.units.launchd = "running"
        self.units.etime = "00:25"
        code, report = self.check("Darwin")
        self.assertEqual((code, report["actions"]), (0, []))
        self.assertIn(["ps", "-o", "etime=", "-p", "4242"], self.units.calls)
        self.units.etime = "02:00:00"
        self.assertEqual(self.check("Darwin")[0], 3)

    def test_etime_forms(self) -> None:
        for text, seconds in (("05", None), ("01:05", 65), ("02:01:05", 7265), ("3-02:01:05", 266465)):
            with self.subTest(text=text):
                self.assertEqual(units.elapsed_seconds(text), seconds)


class ReviewFixTests(WatchdogCase):
    def quiet(self) -> None:
        self.policy["notify"] = {"quiet_hours": {"start": "00:00", "end": "23:59"}}
        self.write_policy()

    def test_stale_heartbeat_recovery_follows_quiet_hours(self) -> None:
        self.quiet()
        self.beat(5 * TICK)
        self.check()
        self.beat(0)
        self.check()
        self.assertEqual(self.lines()[-1], "NOTIFY daemon-stale:alpha skipped: quiet-hours")
        self.assertEqual(self.notify.runs, [])

    def test_daemon_down_recovery_is_exempt(self) -> None:
        self.quiet()
        self.units.active = "failed"
        self.check()
        self.assertIn("Episode: daemon-down\n", self.alerts()[0].read_text(encoding="utf-8"))
        self.units.active = "active"
        self.check()
        self.assertEqual(self.lines()[-1], "NOTIFY daemon-stale:alpha sent")
        self.assertEqual(self.notify.runs[0][-2], "alpha: daemon down")
        self.assertEqual(self.notify.runs[-1][-2], "alpha: daemon recovered")

    def test_herdr_recovery_is_exempt(self) -> None:
        self.quiet()
        self.herdr_skips(600)
        self.check()
        entries = yamlio.plain(yamlio.load_yaml(self.state / "wake_log.yaml"))
        entries.append({"time": wakefile.utc_iso(self.world.clock), "decision": "wake", "captain": "captain"})
        (self.state / "wake_log.yaml").write_text(yamlio.dump_yaml(entries), encoding="utf-8")
        self.check()
        self.assertEqual(self.lines()[-1], "NOTIFY herdr-unreachable:alpha sent")
        self.assertEqual(len(self.notify.runs), 2)
        self.assertEqual(self.notify.runs[0][-2], "alpha: herdr unreachable")
        self.assertIn("the daemon's herdr calls have failed for one outcome window. "
                      "Check that the herdr server is running. Card herdr-unreachable:alpha in ",
                      self.notify.runs[0][-1])
        self.assertEqual(self.notify.runs[1][-2], "alpha: herdr recovered")

    def test_corrupt_alert_file_stays_open_notes_once_and_closes(self) -> None:
        self.inbox.mkdir(parents=True)
        bad = self.inbox / "daemon-stale_alpha_20270101T000000Z.md"
        bad.write_bytes(b"\xff\xfe garbage \x80\n")
        self.beat(5 * TICK)
        for _ in range(2):
            code, report = self.check()
            self.assertEqual((code, report["actions"]), (3, []))
        degraded_lines = [line for line in self.lines() if line.startswith("DEGRADED")]
        self.assertEqual(len(degraded_lines), 1)
        self.assertIn("fleet-monitor-watchdog: alert file unparseable", degraded_lines[0])
        self.beat(0)
        code, report = self.check()
        self.assertEqual((code, report["actions"]), (0, ["closed daemon-stale:alpha"]))
        closed = self.alerts(closed=True)[0].read_bytes()
        self.assertTrue(closed.startswith(b"\xff\xfe garbage"))
        self.assertIn("RECOVERED fleet-monitor-watchdog: alert file unparseable", self.lines())


class FallbackTests(WatchdogCase):
    def setUp(self) -> None:
        super().setUp()
        del self.policy["operator_inbox"]
        self.write_policy()

    def card_log(self, keys: list[str]) -> None:
        path = self.root / "agents" / "_data" / "decisions.yaml"
        path.write_text(yamlio.dump_yaml({"open": [{"letter": "A", "key": key, "status": "open"} for key in keys]}),
                        encoding="utf-8")

    def test_quartermaster_operator_inbox_serves(self) -> None:
        self.policy["quartermaster"] = {"name": "coord", "inbox": str(self.inbox), "operator_inbox": str(self.inbox),
                                        "urgent_push": [], "hygiene": {"branch_cap": 20, "worktree_cap": 20}}
        self.write_policy()
        self.beat(5 * TICK)
        self.check()
        self.assertEqual(len(self.alerts()), 1)

    def test_first_captain_decision_log_card_opens_and_closes(self) -> None:
        self.beat(5 * TICK)
        self.assertEqual(self.check()[1]["actions"], ["opened daemon-stale:alpha"])
        add = self.world.calls[-1]
        self.assertEqual(add[2:4], ["add", "--fleet"])
        self.assertEqual(add[add.index("--key") + 1], "daemon-stale:alpha")
        self.assertEqual(self.world.envs[-1]["AGENT_WORK_ROOT"], str(self.root))
        self.card_log(["daemon-stale:alpha"])
        self.check()
        self.assertEqual(len([c for c in self.world.calls if c[2] == "add"]), 1)
        self.beat(0)
        self.assertEqual(self.check()[1]["actions"], ["closed daemon-stale:alpha"])
        self.assertEqual(self.world.calls[-1][2:5], ["close", "--fleet", "--key"])

    def test_card_recovery_of_herdr_unreachable_is_exempt(self) -> None:
        self.policy["notify"] = {"quiet_hours": {"start": "00:00", "end": "23:59"}}
        self.write_policy()
        self.card_log(["herdr-unreachable:alpha"])
        self.assertEqual(self.check()[1]["actions"], ["closed herdr-unreachable:alpha"])
        self.assertEqual(self.lines()[-1], "NOTIFY herdr-unreachable:alpha sent")
        self.assertEqual(self.notify.runs[-1][-2], "alpha: herdr recovered")
        self.assertIn("the watchdog saw the herdr recover. No action is needed.", self.notify.runs[-1][-1])

    def test_card_recovery_of_daemon_stale_follows_quiet_hours(self) -> None:
        self.policy["notify"] = {"quiet_hours": {"start": "00:00", "end": "23:59"}}
        self.write_policy()
        self.card_log(["daemon-stale:alpha"])
        self.check()
        self.assertEqual(self.lines()[-1], "NOTIFY daemon-stale:alpha skipped: quiet-hours")

    def test_decision_log_failure_is_reported_and_not_notified(self) -> None:
        self.world.proc_codes["add"] = 2
        self.beat(5 * TICK)
        self.assertTrue(self.check()[1]["actions"][0].startswith("error daemon-stale:alpha: decision-log exited 2"))
        self.assertEqual(self.notify.runs, [])
        self.card_log(["daemon-stale:alpha"])
        self.world.proc_codes["close"] = 4
        self.beat(0)
        self.assertTrue(self.check()[1]["actions"][0].startswith("error daemon-stale:alpha: decision-log exited 4"))


class StatusHerdrUnitTests(DaemonCase):
    def test_herdr_unit_state_is_information(self) -> None:
        streams = self.io()
        streams.out, streams.units, streams.system = io.StringIO(), FakeUnits(), "Linux"
        fleet_monitor.main(["status", "--fleet", "alpha"], streams)
        self.assertEqual(yamlio.plain(yamlio.yaml_lite.loads(streams.out.getvalue()))["herdr_unit"], "inactive")
        self.assertEqual(units.herdr_unit_info("Darwin", FakeUnits()), "not checked")
        self.assertNotIn("daemon_check", yamlio.plain(yamlio.yaml_lite.loads(streams.out.getvalue())))

    def test_macos_status_notes_heartbeat_only(self) -> None:
        streams = self.io()
        streams.out, streams.units, streams.system = io.StringIO(), FakeUnits(), "Darwin"
        fleet_monitor.main(["status", "--fleet", "alpha"], streams)
        report = yamlio.plain(yamlio.yaml_lite.loads(streams.out.getvalue()))
        self.assertIn("daemon-down check is skipped", report["daemon_check"])


class SchedulerTemplateTests(unittest.TestCase):
    def test_systemd_timer_and_service(self) -> None:
        parser = configparser.ConfigParser(interpolation=None, strict=True)
        parser.optionxform = str
        parser.read(SKILL / "references" / "systemd" / "fleet-monitor-watchdog@.timer")
        self.assertEqual(parser["Timer"]["OnCalendar"], "*:0/5")
        service = configparser.ConfigParser(interpolation=None, strict=True)
        service.optionxform = str
        service.read(SKILL / "references" / "systemd" / "fleet-monitor-watchdog@.service")
        self.assertEqual(service["Service"]["Type"], "oneshot")
        self.assertEqual(service["Service"]["Environment"], "DBUS_SESSION_BUS_ADDRESS=unix:path=%t/bus")
        self.assertNotIn("Restart", service["Service"])

    def test_launchd_plist(self) -> None:
        with open(SKILL / "references" / "launchd" / "fleet-monitor-watchdog.plist", "rb") as handle:
            plist = plistlib.load(handle)
        self.assertEqual(plist["StartInterval"], 300)
        self.assertEqual(plist["ProgramArguments"][-2:], ["--fleet", "@FLEET@"])
        self.assertTrue(plist["ProgramArguments"][2].endswith("/scripts/fleet_monitor_watchdog.py"))
        self.assertTrue((SKILL / "scripts" / "fleet_monitor_watchdog.py").is_file())


class ScriptTests(unittest.TestCase):
    def test_entry_point_needs_a_fleet(self) -> None:
        code, _, err = run_script("fleet_monitor_watchdog.py", [], {"HOME": "/nonexistent"}, Path.cwd())
        self.assertEqual(code, 1)
        self.assertIn("the following arguments are required: --fleet", err)

    def test_real_runner_reports_a_missing_command(self) -> None:
        self.assertEqual(units.real_runner(["/nonexistent/systemctl-missing"])[0], 127)

    def test_policy_operator_inbox_must_be_absolute(self) -> None:
        policy = dict(policy_mod.DEFAULT_POLICY, captains=[policy_mod.new_captain("work_area", "/srv/x", NO_XDG_ENV)],
                      operator_inbox="relative")
        self.assertTrue(policy_mod.policy_errors(policy))


if __name__ == "__main__":
    unittest.main()
