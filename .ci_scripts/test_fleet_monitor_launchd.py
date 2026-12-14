"""R-FLEET-122/123: launchd templates, failure exits, and read-only scheduler evidence."""

import plistlib
import subprocess
import unittest
from pathlib import Path
from unittest import mock

from agent_fleet_test_support import SKILL, lib
from test_agent_fleet_daemon import DaemonCase
from test_agent_fleet_watchdog import WatchdogCase

units = lib("units")
fleet_monitor = lib("fleet_monitor")

TARGET = "gui/501/fleet-monitor.alpha"


def printed(state):
    return f"{TARGET} = {{\n\tstate = {state}\n\tpid = 123\n}}\n"


class LaunchdTemplateTests(unittest.TestCase):
    def test_all_jobs_have_literal_environment_and_fleet_logs(self):
        directory = SKILL / "references" / "launchd"
        names = ("fleet-monitor", "fleet-monitor-watchdog", "coordinator-hygiene", "coordinator-seat-watch")
        for name in names:
            with self.subTest(job=name):
                job = plistlib.loads((directory / f"{name}.plist").read_bytes())
                self.assertEqual(job["Label"], f"{name}.@FLEET@")
                argv = job["ProgramArguments"]
                self.assertEqual(argv[:2], ["/usr/bin/env", "python3"])
                self.assertTrue((SKILL / "scripts" / argv[2].split("/")[-1]).is_file())
                self.assertEqual(argv[3:5], ["--fleet", "@FLEET@"])
                env = job["EnvironmentVariables"]
                self.assertEqual(env["HOME"], "@HOME@")
                for key, token in (("XDG_CONFIG_HOME", "CONFIG_HOME"), ("XDG_STATE_HOME", "STATE_HOME"),
                                   ("XDG_DATA_HOME", "DATA_HOME"), ("XDG_CACHE_HOME", "CACHE_HOME")):
                    self.assertEqual(env[key], f"@{token}@")
                self.assertIn("/opt/homebrew/bin", env["PATH"].split(":"))
                self.assertIn("/usr/local/bin", env["PATH"].split(":"))
                for key in ("StandardOutPath", "StandardErrorPath"):
                    self.assertTrue(job[key].startswith("@STATE_HOME@/fleet-monitor/@FLEET@/"))
                self.assertNotIn("~", str(job))
                self.assertNotIn("$", str(job))

    def test_restart_and_calendar_contracts(self):
        def job(name):
            return plistlib.loads((SKILL / "references/launchd" / f"{name}.plist").read_bytes())
        daemon = job("fleet-monitor")
        self.assertEqual(daemon["KeepAlive"], {"SuccessfulExit": False})
        self.assertEqual(daemon["ThrottleInterval"], 30)
        self.assertIn("--launchd", daemon["ProgramArguments"])
        self.assertTrue(daemon["RunAtLoad"])
        watchdog = job("fleet-monitor-watchdog")
        self.assertEqual(watchdog["StartInterval"], 300)
        self.assertTrue(watchdog["RunAtLoad"])
        hygiene, watcher = job("coordinator-hygiene"), job("coordinator-seat-watch")
        self.assertEqual(hygiene["StartCalendarInterval"], {"Minute": 0})
        self.assertEqual(hygiene["ProgramArguments"][-2:], ["--result", "fleet-monitor/@FLEET@/hygiene.yaml"])
        self.assertEqual(watcher["StartCalendarInterval"], [{"Minute": 0}, {"Minute": 30}])
        self.assertEqual(watcher["ProgramArguments"][-2:], ["--lease-minutes", "30"])
        for periodic in (watchdog, hygiene, watcher):
            self.assertNotIn("KeepAlive", periodic)


class LaunchdExitTests(DaemonCase):
    def test_config_fatal_is_logged_but_does_not_restart_under_launchd(self):
        self.policy["tick_seconds"] = 1
        self.write_policy()
        self.assertEqual(self.run_ticks()[0], 78)
        code, err = self.run_ticks(argv=["--fleet", "alpha", "--launchd"])
        self.assertEqual(code, 0)
        self.assertIn("tick_seconds", err)

    def test_other_failure_and_status_codes_are_unchanged(self):
        with mock.patch.object(fleet_monitor, "serve", side_effect=OSError("disk failed")):
            code, err = self.run_ticks(argv=["--fleet", "alpha", "--launchd"])
        self.assertEqual(code, 1)
        self.assertIn("disk failed", err)
        self.policy["tick_seconds"] = 1
        self.write_policy()
        self.assertEqual(self.run_ticks(argv=["status", "--fleet", "alpha", "--launchd"])[0], 1)

    def test_invalid_fleet_suppresses_restart_and_missing_fleet_keeps_the_cause(self):
        code, err = self.run_ticks(argv=["--fleet", "Bad Fleet", "--launchd"])
        self.assertEqual(code, 0)
        self.assertIn("fleet", err)
        self.world.env.pop("FLEET_MONITOR_FLEET", None)
        with self.assertRaises(SystemExit) as caught:
            self.run_ticks(argv=["--launchd"])
        self.assertEqual(caught.exception.code, 0)


class DarwinStateTests(unittest.TestCase):
    def state(self, result):
        def run(argv):
            self.assertEqual(argv, ["launchctl", "print", TARGET])
            if isinstance(result, Exception):
                raise result
            return result
        with mock.patch.object(units.os, "getuid", return_value=501, create=True):
            return units.daemon_state("Darwin", run, "alpha")

    def test_running_and_loaded_stopped(self):
        for state, running in (("running", True), ("waiting", False), ("not running", False)):
            with self.subTest(state=state):
                found = self.state((0, printed(state), ""))
                self.assertEqual((found.enabled, found.running), (True, running))

    def test_not_loaded_retains_heartbeat_only(self):
        found = self.state((113, "", 'Could not find service "fleet-monitor.alpha" in domain for user gui: 501'))
        self.assertEqual((found.enabled, found.running), (False, False))
        self.assertIn("heartbeat-only", units.daemon_check_note("Darwin", found))

    def test_unreadable_and_unfamiliar_answers_never_mean_down(self):
        answers = [(1, "", "permission denied"), (0, "unrecognized", ""),
                   (0, printed("new state"), ""), (0, printed("xpcproxy"), ""),
                   (0, printed("waiting").replace(TARGET, "other"), ""),
                   (0, f"{TARGET} = {{\n environment = {{\n state = waiting\n }}\n}}", ""),
                   subprocess.TimeoutExpired("launchctl", 10), OSError("unavailable")]
        for answer in answers:
            with self.subTest(answer=answer):
                found = self.state(answer)
                self.assertFalse(found.enabled)
                self.assertIn("unknown", found.detail)


CAPTURES = Path(__file__).resolve().parent / "launchctl-fixtures"

# Outer service state, then whether that state is loaded and running.
# Nested "state = active" lines in these captures must not replace the outer one.
CAPTURED = {
    "print_running.txt": ("running", True, True),
    "print_running_after_kickstart.txt": ("running", True, True),
    "print_running_after_sigkill.txt": ("running", True, True),
    "print_seat_watch_calendar.txt": ("running", True, True),
    "print_not_running_after_fatal.txt": ("not running", True, False),
    "print_hygiene_calendar.txt": ("not running", True, False),
    "print_watchdog_interval.txt": ("not running", True, False),
    "print_spawn_scheduled_throttled.txt": ("spawn scheduled", True, False),
    "print_xpcproxy.txt": ("xpcproxy", False, False),
}


class LaunchctlCaptureTests(unittest.TestCase):
    def test_print_captures_keep_the_outer_state(self):
        """Real launchctl print text: one outer state, and xpcproxy stays unknown."""
        launchd = lib("launchd")
        for name, (state, enabled, running) in CAPTURED.items():
            with self.subTest(name=name):
                text = (CAPTURES / name).read_text(encoding="utf-8")
                target = text.split(" = {", 1)[0].strip()
                found = launchd._state(text, target)
                self.assertEqual(found, state)
                loaded = found == "running" or found in launchd.STOPPED
                self.assertEqual((loaded, found == "running"), (enabled, running))

    def test_catalog_matches_the_tabbed_prints_and_xpcproxy_stays_unknown(self) -> None:
        """captures.yaml decodes to the tabbed print files, and xpcproxy is not a known state."""
        launchd = lib("launchd")
        catalog = lib("yamlio").load_yaml(CAPTURES / "captures.yaml")
        self.assertEqual(len(catalog), 11)
        for item in catalog:
            name = str(item["name"])
            text = str(item["text"])
            self.assertEqual(text, (CAPTURES / f"{name}.txt").read_text(encoding="utf-8"), name)
        body = next(str(item["text"]) for item in catalog if item["name"] == "print_xpcproxy")
        target = body.split(" = {", 1)[0].strip()
        found = launchd._state(body, target)
        self.assertEqual(found, "xpcproxy")
        self.assertFalse(found == "running" or found in launchd.STOPPED)

    def test_not_loaded_capture_stays_heartbeat_only(self):
        launchd = lib("launchd")
        stderr = (CAPTURES / "print_not_loaded.stderr.txt").read_text(encoding="utf-8")
        code = int((CAPTURES / "print_not_loaded.exit.txt").read_text(encoding="utf-8").split("=", 1)[1])

        def run(argv):
            self.assertEqual(argv, ["launchctl", "print", "gui/501/fleet-monitor.absent"])
            return code, "", stderr

        enabled, running, detail, note = launchd.daemon_state(run, "absent", 501)
        self.assertEqual((enabled, running), (False, False))
        self.assertIn("not loaded", detail)
        self.assertIn("heartbeat-only", note)


class DarwinWatchdogTests(WatchdogCase):
    def test_loaded_stopped_alerts_even_with_a_fresh_heartbeat(self):
        def run(argv):
            self.assertEqual(argv, ["launchctl", "print", TARGET])
            return 0, printed("not running"), ""
        self.units = run
        with mock.patch.object(units.os, "getuid", return_value=501, create=True):
            code, report = self.check("Darwin")
        self.assertEqual(code, 3)
        self.assertTrue(report["daemon_stale"])
        self.assertIn("Episode: daemon-down", self.alerts()[0].read_text())

    def test_unknown_scheduler_state_does_not_create_a_down_alert(self):
        self.units = lambda _argv: (1, "", "permission denied")
        with mock.patch.object(units.os, "getuid", return_value=501, create=True):
            code, report = self.check("Darwin")
        self.assertEqual(code, 0)
        self.assertEqual(report["actions"], [])
        self.assertIn("unknown", report["daemon_check"])
