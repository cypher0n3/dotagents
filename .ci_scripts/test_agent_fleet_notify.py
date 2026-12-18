#!/usr/bin/env python3
"""Tests for the desktop notifier and the daemon's card notifications (R-FLEET-063)."""

from __future__ import annotations

import base64
import io
import subprocess
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from agent_fleet_test_support import NO_XDG_ENV, RULE, FakeNotifyHost, agent, lib
from test_agent_fleet_daemon import DaemonCase
from test_agent_fleet_captain_missing import CaptainCase
from test_agent_fleet_noidle import WINDOW, QuartermasterLadderTests, CaptainLadderTests

wallclock = lib("wallclock")
notify = lib("notify")
degraded = lib("degraded")
eventlog = lib("eventlog")
fleet_monitor = lib("fleet_monitor")
policy_mod = lib("policy")
yamlio = lib("yamlio")

INJECTION = "x\"; rm -rf ~ #\n$(reboot) `id` ' & | <b>bold</b>\x1b[31m"


class NotifierCase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.log_path = Path(self.tmp.name) / "event_log.yaml"
        self.lines: list[str] = []
        self.fake = FakeNotifyHost(commands=("notify-send",), bus=True)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def write(self, text: str) -> None:
        self.lines.append(text)
        eventlog.append(self.log_path, text, 1_800_000_000.0, eventlog.Limits())

    def notifier(self, **settings: object) -> object:
        policy = {"notify": settings} if settings else {}
        return notify.Notifier(policy, self.fake.host(), self.write, degraded.DegradedStates(self.log_path, self.write))

    def send(self, notifier, urgent: bool = False) -> str:
        return notifier.notify("no-idle:captain", "alpha: captain missing outcomes", "captain: body", 0.0, urgent)


class ResolveTests(unittest.TestCase):
    def resolve(self, fake: FakeNotifyHost):
        return notify.resolve(fake.host())

    def test_each_platform_resolves_a_notifier_or_names_why_not(self) -> None:
        cases = [
            (FakeNotifyHost(commands=("notify-send",), bus=True), "notify-send", ""),
            (FakeNotifyHost(commands=("notify-send",)), None, "no session bus"),
            (FakeNotifyHost(), None, "notify-send not found"),
            (FakeNotifyHost(env={"WSL_DISTRO_NAME": "Ubuntu"}, commands=("powershell.exe",)), "powershell-toast", ""),
            (FakeNotifyHost(osrelease="5.15-microsoft-standard-WSL2", commands=("powershell.exe",)),
             "powershell-toast", ""),
            (FakeNotifyHost(env={"WSL_DISTRO_NAME": "Ubuntu"}), None, "WSL interop disabled"),
            (FakeNotifyHost(env={"WSL_DISTRO_NAME": "U"}, commands=("notify-send", "powershell.exe"), bus=True),
             "notify-send", ""),
            (FakeNotifyHost(system="Darwin", commands=("osascript",)), "osascript", ""),
            (FakeNotifyHost(system="Darwin"), None, "osascript not found"),
            (FakeNotifyHost(system="Windows"), None, "no desktop notifier on Windows"),
        ]
        for fake, name, reason in cases:
            backend, why = self.resolve(fake)
            self.assertEqual(backend.name if backend else None, name, fake.__dict__)
            self.assertIn(reason, why)

    def test_bus_address_must_be_a_unix_path_that_exists(self) -> None:
        exists = {"/run/user/1/bus"}.__contains__
        self.assertTrue(notify.session_bus({"DBUS_SESSION_BUS_ADDRESS": "unix:path=/run/user/1/bus,guid=x"}, exists))
        self.assertFalse(notify.session_bus({"DBUS_SESSION_BUS_ADDRESS": "unix:path=/nope"}, exists))
        self.assertFalse(notify.session_bus({"DBUS_SESSION_BUS_ADDRESS": "tcp:host=x"}, exists))
        self.assertFalse(notify.session_bus({}, exists))


class CommandTests(unittest.TestCase):
    def test_notify_send_argv_ends_options_before_text(self) -> None:
        self.assertEqual(notify.notify_send_argv("critical")("-t", "-b"),
                         ["notify-send", "--urgency", "critical", "--", "-t", "-b"])
        self.assertEqual(notify.notify_send_argv("")("t", "b"), ["notify-send", "--", "t", "b"])

    def test_osascript_text_is_argv_never_script(self) -> None:
        argv = notify.osascript_argv(INJECTION, "body")
        self.assertEqual(argv[:7], ["osascript", "-e", "on run argv", "-e", notify.APPLESCRIPT[1], "-e", "end run"])
        self.assertEqual(argv[7:], [INJECTION, "body"])

    def test_toast_script_is_fixed_and_text_is_base64(self) -> None:
        argv = notify.toast_argv(INJECTION, "bödy")
        self.assertEqual(argv[:5], ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command",
                                    notify.TOAST_SCRIPT])
        self.assertEqual(base64.b64decode(argv[5]).decode("utf-8"), INJECTION)
        self.assertEqual(base64.b64decode(argv[6]).decode("utf-8"), "bödy")
        for arg in argv[5:]:
            self.assertRegex(arg, r"^[A-Za-z0-9+/=]+$")
        self.assertNotIn("rm -rf", notify.TOAST_SCRIPT)

    def test_message_says_what_is_wrong_and_what_to_do(self) -> None:
        notice = notify.Notice("captain not responding", "captain has not responded for 20 min",
                               "Check its pane, or run fleet_agents.py agent relaunch captain")
        self.assertEqual(notify.message("alpha", notice, "/work/log.yaml", "no-idle:captain"), (
            "alpha: captain not responding",
            "captain has not responded for 20 min. Check its pane, or run fleet_agents.py agent relaunch captain. "
            "Card no-idle:captain in /work/log.yaml."))

    def test_message_is_one_line_and_capped(self) -> None:
        notice = notify.Notice("stuck\n" + INJECTION, "captain\nx: " + INJECTION * 40, INJECTION)
        title, body = notify.message("alpha", notice, "/log", "key\r")
        self.assertTrue(title.startswith("alpha: stuck\\n"))
        self.assertTrue(body.startswith("captain\\nx: "))
        for text in (title, body):
            self.assertNotIn("\n", text)
            self.assertNotIn("\x1b", text)
        self.assertLessEqual(len(title), notify.TITLE_CAP)
        self.assertEqual(len(body), notify.BODY_CAP)


class NotifierTests(NotifierCase):
    def test_sent_records_notify_line_and_runs_no_shell(self) -> None:
        self.assertEqual(self.send(self.notifier(urgency="low")), "sent")
        self.assertEqual(self.lines, ["NOTIFY no-idle:captain sent"])
        self.assertEqual(self.fake.runs, [["notify-send", "--urgency", "low", "--",
                                           "alpha: captain missing outcomes", "captain: body"]])

    def test_a_call_may_set_its_own_urgency(self) -> None:
        notifier = self.notifier(urgency="low")
        self.assertEqual(notifier.notify("note:alpha:captain:1", "alpha: t", "b", 0.0, urgency="critical"), "sent")
        self.assertEqual(self.fake.runs[-1][:3], ["notify-send", "--urgency", "critical"])
        notifier.notify("note:alpha:captain:2", "alpha: t", "b", 0.0)
        self.assertEqual(self.fake.runs[-1][:3], ["notify-send", "--urgency", "low"])

    def test_a_call_may_set_a_larger_body_cap(self) -> None:
        notifier = self.notifier()
        notifier.notify("k", "t", "b" * 1500, 0.0, body_cap=1600)
        self.assertEqual(self.fake.runs[-1][-1], "b" * 1500)
        notifier.notify("k", "t", "b" * 1500, 0.0)
        self.assertEqual(self.fake.runs[-1][-1], "b" * notify.BODY_CAP)

    def test_notify_send_gets_markup_characters_escaped(self) -> None:
        self.notifier().notify("k", "a & <b>", "x < y > z & w", 0.0)
        self.assertEqual(self.fake.runs[-1][-2:], ["a &amp; &lt;b&gt;", "x &lt; y &gt; z &amp; w"])

    def test_osascript_and_the_toast_get_the_text_as_it_is(self) -> None:
        for fake in (FakeNotifyHost(system="Darwin", commands=("osascript",)),
                     FakeNotifyHost(commands=("powershell.exe",), env={"WSL_DISTRO_NAME": "Arch"})):
            self.fake = fake
            self.notifier().notify("k", "a & <b>", "x < y", 0.0)
            argv = fake.runs[-1]
            self.assertNotIn("&amp;", " ".join(argv))
            if argv[0] == "osascript":
                self.assertEqual(argv[-2:], ["a & <b>", "x < y"])
            else:
                self.assertEqual(base64.b64decode(argv[-2]).decode("utf-8"), "a & <b>")

    def test_off_skips(self) -> None:
        self.assertEqual(self.send(self.notifier(desktop="off")), "skipped: off")
        self.assertEqual(self.fake.runs, [])

    def test_auto_without_notifier_skips_with_reason(self) -> None:
        self.fake.bus = False
        self.assertEqual(self.send(self.notifier()), "skipped: no session bus reachable "
                                                     "(DBUS_SESSION_BUS_ADDRESS socket missing)")
        self.assertEqual(degraded.active_states(self.log_path), {})

    def test_on_without_notifier_fails_and_degrades_once(self) -> None:
        self.fake.commands = set()
        notifier = self.notifier(desktop="on")
        self.assertEqual(self.send(notifier), "failed: notify-send not found")
        self.send(notifier)
        degraded_lines = [line for line in self.lines if line.startswith("DEGRADED")]
        self.assertEqual(degraded_lines, ["DEGRADED notifier: unavailable; notify-send not found"])

    def test_failures_degrade_once_and_success_recovers(self) -> None:
        notifier = self.notifier()
        self.fake.code = 2
        self.assertEqual(self.send(notifier), "failed: notify-send exited 2: boom\\nline")
        self.fake.code, self.fake.error = 0, subprocess.TimeoutExpired("notify-send", 5)
        self.assertEqual(self.send(notifier), "failed: notify-send timed out after 5s")
        self.fake.error = FileNotFoundError(2, "No such file or directory")
        self.assertEqual(self.send(notifier), "failed: notify-send: No such file or directory")
        self.fake.error = None
        self.assertEqual(self.send(notifier), "sent")
        self.assertEqual([line for line in self.lines if line.startswith(("DEGRADED", "RECOVERED"))],
                         ["DEGRADED notifier: notify-send; notify-send exited 2: boom\\nline",
                          "RECOVERED notifier: notify-send"])
        self.assertTrue(self.lines[1].startswith("NOTIFY no-idle:captain failed: "))

    def test_quiet_hours_skip_except_urgent(self) -> None:
        notifier = self.notifier(quiet_hours={"start": "22:00", "end": "07:00"})
        self.fake.minutes = 23 * 60
        self.assertEqual(self.send(notifier), "skipped: quiet-hours")
        self.assertEqual(self.send(notifier, urgent=True), "sent")
        self.fake.minutes = 12 * 60
        self.assertEqual(self.send(notifier), "sent")

    def test_quiet_hours_window(self) -> None:
        day = {"start": "09:00", "end": "17:00"}
        night = {"start": "22:00", "end": "07:00"}
        for quiet, minutes, inside in ((day, 9 * 60, True), (day, 17 * 60, False), (day, 8 * 60, False),
                                       (night, 23 * 60, True), (night, 6 * 60, True), (night, 7 * 60, False),
                                       (None, 0, False)):
            self.assertEqual(wallclock.in_quiet_hours(quiet, minutes), inside, (quiet, minutes))

    def test_unwritable_event_log_never_raises(self) -> None:
        def broken(_text: str) -> None:
            raise lib("errors").FleetError("disk full")
        notifier = notify.Notifier({"notify": {"desktop": "on"}}, FakeNotifyHost().host(), broken,
                                   degraded.DegradedStates(self.log_path, broken))
        self.assertEqual(self.send(notifier), "failed: notify-send not found")

    def test_mode_for_status(self) -> None:
        self.assertEqual(self.notifier().mode()["backend"], "notify-send")
        self.assertEqual(self.notifier(desktop="off").mode()["resolved"], "off")
        self.fake.bus = False
        mode = self.notifier().mode()
        self.assertEqual((mode["resolved"], mode["desktop"]), ("off", "auto"))
        self.assertIn("session bus", mode["reason"])
        self.assertEqual(self.notifier(desktop="on").mode()["resolved"], "on")

    def test_real_host_shape(self) -> None:
        host = notify.real_host({})
        self.assertIsInstance(host.osrelease, str)
        self.assertIn(host.local_minutes(0.0), range(24 * 60))


class PolicyTests(unittest.TestCase):
    def policy(self, value: object) -> list[str]:
        policy = dict(policy_mod.DEFAULT_POLICY, captains=[policy_mod.new_captain("work_area", "/srv/x", NO_XDG_ENV)],
                      notify=value)
        return policy_mod.policy_errors(policy)

    def test_notify_keys_validate(self) -> None:
        self.assertEqual(self.policy({"desktop": "on", "urgency": "critical",
                                      "quiet_hours": {"start": "22:00", "end": "07:00"}}), [])
        self.assertTrue(self.policy({"desktop": "loud"}))
        self.assertTrue(self.policy({"urgency": "high"}))
        self.assertTrue(self.policy({"quiet_hours": {"start": "25:00", "end": "07:00"}}))
        self.assertTrue(self.policy({"bell": True}))
        self.assertEqual(self.policy({"hung_excerpt": False}), [])
        self.assertTrue(self.policy({"hung_excerpt": "no"}))


def notify_lines(case: DaemonCase) -> list[str]:
    path = case.state / eventlog.EVENT_LOG
    lines = eventlog.entries(path.read_text(encoding="utf-8")) if path.is_file() else []
    return [line.split(" ", 1)[1] for line in lines if " NOTIFY " in f" {line.split(' ', 1)[1]}"]


def enable(case: DaemonCase) -> None:
    case.notify.commands = {"notify-send"}
    case.notify.bus = True


class MissingCaptainNotifyTests(CaptainCase):
    def setUp(self) -> None:
        super().setUp()
        enable(self)
        self.world.agents = self.world.agents[1:]

    def test_card_refire_and_recovery_each_notify_once(self) -> None:
        self.tick()
        for _ in range(5):
            self.tick(WINDOW / 5)
        self.assertEqual(notify_lines(self), ["NOTIFY captain-missing:captain sent"])
        self.assertEqual(self.notify.runs[0][-2], "alpha: captain missing")
        self.assertIn("captain has been missing for one outcome window: herdr agent name captain not found",
                      self.notify.runs[0][-1])
        self.assertIn("Rename captain's herdr pane, or update captains[].name in the policy. "
                      "Card captain-missing:captain in ",
                      self.notify.runs[0][-1])
        self.tick(4 * 3600)
        self.assertEqual(notify_lines(self)[-1], "NOTIFY captain-missing:captain:1 sent")
        self.world.agents.insert(0, agent("w1:p1", "captain"))
        self.tick(60)
        self.assertEqual(notify_lines(self)[-1], "NOTIFY captain-missing:captain sent")
        self.assertEqual(self.notify.runs[-1][-2], "alpha: captain found again")
        self.assertIn("the daemon found captain again. No action is needed.", self.notify.runs[-1][-1])
        self.assertEqual(len(self.notify.runs), 3)


class StuckInputNotifyTests(DaemonCase):
    def test_stuck_input_card_notifies_once(self) -> None:
        enable(self)
        self.world.screens["w1:p1"] = f"{RULE}\n> stuck draft\n{RULE}\n"
        self.run_ticks(4)
        lines = notify_lines(self)
        self.assertEqual(len(lines), 1)
        self.assertRegex(lines[0], r"^NOTIFY fleet-monitor:alpha:captain:stuck-input:\S+ sent$")
        self.assertEqual(self.notify.runs[0][-2], "alpha: captain input stuck")
        self.assertIn("captain's input box has held the same unsubmitted draft for several ticks. "
                      "Clear or submit the draft in captain's pane.", self.notify.runs[0][-1])


class NoIdleNotifyTests(CaptainLadderTests):
    def test_operator_rung_notifies_once_per_episode(self) -> None:
        enable(self)
        self.tick()
        for _ in range(4):
            self.tick(WINDOW)
        self.assertEqual(notify_lines(self), ["NOTIFY no-idle:captain sent"])
        self.assertEqual(self.notify.runs[0][-2], "alpha: captain missing outcomes")
        self.assertIn("captain missed 2 no-idle outcome windows", self.notify.runs[0][-1])
        self.assertIn("Inspect captain's pane, then steer or restart it.", self.notify.runs[0][-1])


class QuartermasterNotifyTests(QuartermasterLadderTests):
    def test_quartermaster_alert_notifies_with_its_key(self) -> None:
        enable(self)
        self.tick()
        self.outcome("none-needed")
        self.tick(WINDOW)
        self.tick(WINDOW)
        self.tick(WINDOW)
        lines = notify_lines(self)
        self.assertEqual(len(lines), 1)
        self.assertRegex(lines[0], r"^NOTIFY quartermaster-alert:coord:\d{8}T\d{6}Z sent$")
        self.assertIn(str(self.operator_inbox), self.notify.runs[0][-1])
        self.assertEqual(self.notify.runs[0][-2], "alpha: quartermaster missing outcomes")
        self.assertIn("quartermaster coord missed 2 outcome windows; last duty wake ", self.notify.runs[0][-1])
        self.assertIn("Inspect coord's pane, then steer or restart it.", self.notify.runs[0][-1])

    def test_quiet_hours_suppress_the_quartermaster_alert(self) -> None:
        enable(self)
        self.policy["notify"] = {"quiet_hours": {"start": "00:00", "end": "23:59"}}
        self.write_policy()
        self.tick()
        self.outcome("none-needed")
        self.tick(WINDOW)
        self.tick(WINDOW)
        self.assertRegex(notify_lines(self)[0], r" skipped: quiet-hours$")
        self.assertEqual(self.notify.runs, [])


class StatusNotifyTests(DaemonCase):
    def status(self) -> dict:
        streams = self.io()
        streams.out = io.StringIO()
        fleet_monitor.main(["status", "--fleet", "alpha"], streams)
        return yamlio.plain(yamlio.yaml_lite.loads(streams.out.getvalue()))["notify"]

    def test_auto_resolves_off_with_reason(self) -> None:
        report = self.status()
        self.assertEqual((report["desktop"], report["resolved"]), ("auto", "off"))
        self.assertEqual(report["reason"], "notify-send not found")
        self.assertEqual(report["degraded"], [])

    def test_active_notifier_degraded_state_shows(self) -> None:
        self.state.mkdir(parents=True)
        eventlog.append(self.state / eventlog.EVENT_LOG, "DEGRADED notifier: notify-send; exited 1",
                        self.world.clock, eventlog.Limits())
        enable(self)
        report = self.status()
        self.assertEqual((report["resolved"], report["backend"]), ("on", "notify-send"))
        self.assertEqual(report["degraded"], ["notifier: notify-send"])

    def test_notes_sent_and_held_in_the_last_day_are_counted(self) -> None:
        self.state.mkdir(parents=True)
        log = self.state / eventlog.EVENT_LOG
        for ago, text in ((90_000, "NOTIFY note:alpha:captain:1 sent"), (3600, "NOTIFY note:alpha:captain:2 sent"),
                          (1800, "NOTIFY note:alpha:coord:3 skipped: rate limit"),
                          (600, "NOTIFY note:alpha:captain:4 skipped: quiet hours")):
            eventlog.append(log, text, self.world.clock - ago, eventlog.Limits())
        self.assertEqual(self.status()["notes"], {"sent": 1, "held": 2})
        (self.state / eventlog.EVENT_LOG).unlink()
        self.assertEqual(self.status()["notes"], {"sent": 0, "held": 0})

    def test_a_note_in_the_newest_rotated_log_is_counted(self) -> None:
        self.state.mkdir(parents=True)
        log = self.state / eventlog.EVENT_LOG
        rotated = datetime.fromtimestamp(self.world.clock - 3600, timezone.utc)
        backup = log.with_name(f"{log.name}.bak-{rotated:%Y%m%dT%H%M%S}-000000-rotate")
        line = f"{eventlog.stamp(self.world.clock - 7200)} NOTIFY note:alpha:captain:1 sent"
        backup.write_text(eventlog.quoted_line(line), encoding="utf-8")
        eventlog.append(log, "after rotation", self.world.clock, eventlog.Limits())
        self.assertEqual(self.status()["notes"], {"sent": 1, "held": 0})


if __name__ == "__main__":
    unittest.main()
