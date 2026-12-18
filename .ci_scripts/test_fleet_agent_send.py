#!/usr/bin/env python3
"""Real terminal delivery, exit guards, and bounded sender failures."""

from __future__ import annotations

import json
import os
import shlex
import subprocess
import sys
import time
import unittest
from io import StringIO
from pathlib import Path
from unittest import mock

from agent_fleet_test_support import lib
from fleet_agent_real_support import FLEET, NOW, RealRunCase, eventlog

agent_live = lib("agent_live")
fleet_agents = lib("fleet_agents")
herdr = lib("herdr")
kinds = lib("kinds")
sender = lib("sender")
command_gen = lib("command_gen")
ROOT = Path(__file__).resolve().parent.parent
SEND = ROOT / "skills" / "herdr" / "scripts" / "herdr_send.py"


def wait_for(predicate, detail: str) -> None:
    """Wait for a real terminal effect, with a bounded diagnostic failure."""
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.05)
    raise AssertionError(detail)


def start_kind(case: RealRunCase, kind: str) -> str:
    """Start every kind through its supported native or launch-template form."""
    if kind != "xorc":
        return case.start(kind, name=kind)
    before = {row["pane_id"] for row in case.rows("pane")}
    case.session.command(["tab", "create", "--workspace", case.session.workspace,
                          "--cwd", str(case.work), "--env", "DOTAGENTS_STUB_ROOT=" + str(case.herdr_root)])
    pane = next(row["pane_id"] for row in case.rows("pane") if row["pane_id"] not in before)
    command = shlex.quote(str(case.herdr_root / "bin" / "xorc"))
    case.session.command(["pane", "run", pane, command])
    wait_for(lambda: any(row["pane_id"] == pane for row in case.rows("agent")), "xorc stub did not report")
    case.session.command(["agent", "rename", pane, kind])
    return pane


class RealSendTests(RealRunCase):
    """Generated sends reach inert agents through the real safe-send CLI and server."""

    def test_every_kind_send_exits_0_inside_and_outside_a_pane(self) -> None:
        loaded = kinds.load_kinds(None)
        self.assertEqual(set(loaded), {"agy", "claude", "codex", "cursor", "grok", "pi", "xorc"})
        ran = []
        for inside in (True, False):
            for kind, spec in sorted(loaded.items()):
                probe = command_gen.Gen(kind, kind, kind, "w1:p1", str(self.work), {}, spec, "", True)
                self.assertEqual(bool(command_gen.naming_line(sys.executable, str(SEND), probe)),
                                 "session_naming" in spec)
                for label in ("naming", "exit"):
                    if label == "naming" and "session_naming" not in spec:
                        continue
                    with self.subTest(kind=kind, label=label, inside=inside):
                        pane = start_kind(self, kind)
                        env = {**self.env, "HERDR_SEND_STATE_DIR": str(self.herdr_root / f"send-{len(ran)}")}
                        if inside:
                            env.update(HERDR_ENV="1", HERDR_PANE_ID="w1:p1")
                        else:
                            env.pop("HERDR_ENV", None)
                            env.pop("HERDR_PANE_ID", None)
                        gen = command_gen.Gen(kind, kind, kind, pane, str(self.work), {}, spec, "", True)
                        with mock.patch.dict(os.environ, env, clear=True):
                            command = (command_gen.exit_line if label == "exit" else command_gen.naming_line)(
                                sys.executable, str(SEND), gen)
                        completed = subprocess.run(shlex.split(command), cwd=self.work, env=env,
                                                   capture_output=True, text=True, timeout=30, check=False)
                        self.assertEqual(completed.returncode, 0, completed.stderr + completed.stdout)
                        report = json.loads(completed.stdout.strip().splitlines()[-1])
                        self.assertEqual(report.get("result"), "sent")
                        ran.append((kind, label, inside))
                        self.assertNotIn("fleet-monitor", command)
                        if inside:
                            self.assertNotIn("--external-caller", command)
                        else:
                            self.assertIn("--external-caller", command)
                            self.assertIn("--from-role fleet-agents", command)
                        if label == "exit":
                            for flag in ("--no-handoff", "--wait 0", "--disable-working"):
                                self.assertIn(flag, command)
                        else:
                            self.assertNotIn("--disable-working", command)
                            self.assertIn("--no-handoff", command)
                            self.session.command(["pane", "send-text", pane, " /quit"])
                            self.session.command(["pane", "send-keys", pane, "Enter"])
                        wait_for(lambda: not any(row.get("name") == kind for row in self.rows("agent")),
                                 f"{kind} stub did not exit")
        self.assertEqual(len(ran), 24)


class ProcessInfoTests(RealRunCase):
    def test_a_real_idle_shell_is_at_a_prompt_and_a_busy_pane_is_not(self) -> None:
        pane = self.rows("pane")[0]["pane_id"]
        client = herdr.Herdr(self.session.command)
        self.assertTrue(agent_live._at_shell(pane, self.rows("pane"), client.process_info(pane)))
        self.session.command(["pane", "run", pane, "sleep 30"])
        wait_for(lambda: not agent_live._at_shell(pane, self.rows("pane"), client.process_info(pane)),
                 "sleep did not own the terminal")


class RefusedExitTests(RealRunCase):
    def test_a_refused_exit_drops_the_message_and_closes_nothing(self) -> None:
        self.write_config()
        self.start()
        calls = []
        actual = agent_live._invoke

        def refused(io, argv):
            if argv[0] == "herdr":
                return actual(io, argv)
            calls.append(argv)
            if "drop" in argv:
                return 0, json.dumps({"result": "dropped", "dropped": [argv[-1]]}), ""
            return 10, json.dumps({"result": "refused", "message_id": "msg-1", "kept": True}), "typed"

        # Inject the sender's post-check refusal race; all herdr reads and the agent remain real.
        with mock.patch.object(agent_live, "_invoke", refused):
            before = len(self.starts())
            code, _out, err = self.command("agent", "relaunch", "Implementer", "--session", "sess-1")
        self.assertEqual(code, 1)
        self.assertIn("nothing was closed", err)
        self.assertEqual([call for call in calls if "drop" in call][-1][-1], "msg-1")
        self.assertEqual(len(self.starts()), before)
        self.assertTrue(self.rows("agent"))


class XorcTests(RealRunCase):
    def test_xorc_without_a_launch_template_is_refused_before_any_send(self) -> None:
        self.write_config("root: agent_files\nagents:\n  Implementer:\n    purpose: Runs xorc.\n    kind: xorc\n")
        for argv in (("agent", "launch", "Implementer", "--dry-run"), ("agent", "launch", "Implementer")):
            code, _out, err = self.command(*argv)
            self.assertEqual(code, 1)
            self.assertIn("xorc", err)
            self.assertIn("refused", err)
            self.assertEqual(self.sends, [])
            self.assertEqual(self.starts(), [])
        pane = start_kind(self, "xorc")
        self.session.command(["agent", "rename", pane, "implementer"])
        for extra in (("--dry-run",), ()):
            code, _out, err = self.command("agent", "relaunch", "Implementer", "--fresh", *extra)
            self.assertEqual(code, 1)
            self.assertIn("xorc", err)
            self.assertIn("refused", err)
            self.assertEqual(self.sends, [])
            self.assertEqual(self.starts(), [])


class SessionTests(RealRunCase):
    def test_session_given_while_running_is_the_one_resumed(self) -> None:
        self.write_config()
        self.start(session="")
        code, _out, err = self.command("agent", "relaunch", "Implementer", "--session", "given-id")
        self.assertEqual((code, err), (0, ""))
        self.assertIn("given-id", self.starts()[-1])
        pane = self.rows("agent")[0]["pane_id"]
        self.session.command(["pane", "send-text", pane, "/quit"])
        self.session.command(["pane", "send-keys", pane, "Enter"])
        wait_for(lambda: not self.rows("agent"), "previous stub did not exit")
        self.start(session="sess-1")
        code, _out, err = self.command("agent", "relaunch", "Implementer", "--session", "other-id")
        self.assertEqual((code, err), (0, ""))
        self.assertIn("other-id", self.starts()[-1])
        self.assertNotIn("sess-1", self.starts()[-1])


class ShellTests(RealRunCase):
    def test_a_busy_foreground_process_is_not_a_shell(self) -> None:
        self.write_config()
        pane = self.rows("pane")[0]["pane_id"]
        self.session.command(["pane", "run", pane, "sleep 30"])
        client = herdr.Herdr(self.session.command)
        wait_for(lambda: not agent_live._at_shell(pane, self.rows("pane"), client.process_info(pane)),
                 "sleep did not own the terminal")
        code, _out, err = self.command("agent", "launch", "Implementer", pane)
        self.assertEqual(code, 1)
        self.assertIn("not at a shell prompt", err)
        self.assertEqual(self.sends, [])
        self.assertEqual(self.starts(), [])
        path = self.state / "fleet-monitor" / FLEET / eventlog.EVENT_LOG
        eventlog.append(path, f"agents relaunch Implementer pane={pane} session=from-log", NOW, eventlog.limits(None))
        code, _out, err = self.command("agent", "relaunch", "Implementer")
        self.assertEqual(code, 1)
        self.assertIn(pane, err)
        self.assertIn("not at a shell prompt", err)
        self.assertNotIn("no pane recorded", err)
        self.assertEqual(self.sends, [])
        tab = next(row["tab_id"] for row in self.rows("pane") if row["pane_id"] == pane)
        self.session.command(["tab", "rename", tab, "Implementer"])
        code, _out, err = self.command("agent", "launch", "Implementer")
        self.assertEqual((code, err), (0, ""))
        self.assertFalse(any(call[:3] == ["pane", "run", pane] and "sleep" not in call[-1] for call in self.calls()))
        active = next(row["pane_id"] for row in self.rows("agent") if row.get("name") == "implementer")
        self.session.command(["pane", "send-text", active, "/quit"])
        self.session.command(["pane", "send-keys", active, "Enter"])
        wait_for(lambda: not any(row.get("agent") == "pi" for row in self.rows("agent")),
                 "previous inert agent did not exit")
        self.session.command(["pane", "close", active])
        self.write_config("root: agent_files\nkinds:\n  cursor:\n    delivery:\n      mode: run\n"
                          "      tui: cursor\nagents:\n  Implementer:\n    purpose: Writes code.\n    kind: cursor\n")
        self.configure_stub("cursor", after_quit_sleep=30, quit_delay=0.3)
        self.start("cursor")
        before = len(self.starts())
        with mock.patch.object(agent_live, "BOUND_SECONDS", 0.5):
            code, out, err = self.command("agent", "relaunch", "Implementer", "--fresh")
        self.assertEqual(code, 1)
        self.assertIn("exit sent", err)
        self.assertEqual(self.shown(out)["last_step"], "exit sent")
        self.assertEqual(len(self.starts()), before)


class FailedStartTests(RealRunCase):
    def test_a_failed_start_after_the_exit_reports_the_session_and_the_rest(self) -> None:
        self.write_config()
        self.start(session="sess-1")
        (self.herdr_root / "bin" / "pi").write_text("#!/bin/sh\necho 'No conversation found'\nexit 1\n")
        code, out, err = self.command("agent", "relaunch", "Implementer", "--session", "sess-1")
        self.assertEqual(code, 1)
        shown = self.shown(out)
        self.assertEqual(shown["session"], "sess-1")
        self.assertIn("cd", shown["last_step"])
        self.assertTrue(any("agent start" in line for line in shown["remaining"]))
        self.assertIn("last step that worked", err)


class SendHangTests(RealRunCase):
    def test_a_send_that_hangs_past_the_bound_reports_the_last_step(self) -> None:
        self.write_config("root: agent_files\nagents:\n  Implementer:\n    purpose: Writes code.\n    kind: cursor\n")
        self.start("cursor", session="sess-1")
        actual = agent_live.run_bounded

        def hang(_argv, _env, timeout):
            return actual(["sleep", "5"], None, timeout)

        # A deliberately hung sender tests the process deadline; herdr and its agent are real.
        with mock.patch.object(sender, "PROC_TIMEOUT_SECONDS", 0.2), mock.patch.object(agent_live, "run_bounded", hang):
            before = len(self.starts())
            code, out, err = self.command("agent", "stop", "Implementer")
        self.assertEqual(code, 1, err)
        self.assertNotIn("Traceback", err)
        self.assertIn("timed out", err)
        self.assertIn("last step that worked", err)
        shown = self.shown(out)
        self.assertEqual(shown["session"], "sess-1")
        self.assertEqual(shown["last_step"], "recorded")
        self.assertTrue(any("/quit" in line for line in shown["remaining"]))
        self.assertEqual(len(self.starts()), before)


class NamingFailureTests(RealRunCase):
    def test_a_queued_or_refused_naming_send_fails_the_step(self) -> None:
        self.write_config()
        actual = agent_live._invoke
        for result in ("queued", "refused"):
            with self.subTest(result=result):
                sent = []

                def naming(io, argv):
                    if argv[0] == "herdr":
                        return actual(io, argv)
                    sent.append(argv)
                    return 0, json.dumps({"result": result}), ""
                # --no-handoff precludes queued; native refusal is nonzero, so rc0/refused is deliberately invalid.
                started = time.monotonic()
                with mock.patch.object(agent_live, "_invoke", naming):
                    code, out, err = self.command("agent", "launch", "Implementer")
                self.assertEqual(code, 1, err)
                self.assertIn(f"herdr_send.py result {result}", err)
                self.assertNotIn("naming did not take", err)
                self.assertNotIn("repeated", err)
                self.assertLess(time.monotonic() - started, 30)
                self.assertTrue(any("--again" in argv for argv in sent))
                shown = self.shown(out)
                self.assertTrue(any("/name" in line and "--no-handoff" in line for line in shown["remaining"]))
                self.assertFalse(any("--disable-working" in line or "--wait 0" in line
                                     for line in shown["remaining"]))
                named = next(argv for argv in sent if "/name Implementer" in argv)
                self.assertIn("--no-handoff", named)
                self.assertNotIn("--disable-working", named)
                pane = next(row["pane_id"] for row in self.rows("agent") if row["name"] == "implementer")
                self.session.command(["pane", "send-text", pane, "/quit"])
                self.session.command(["pane", "send-keys", pane, "Enter"])
                wait_for(lambda: not self.rows("agent"), "stub did not exit")


class ShellExitTests(RealRunCase):
    def test_a_quit_is_not_typed_into_a_shell(self) -> None:
        self.write_config()
        self.start()
        code, _out, err = self.command("agent", "stop", "Implementer")
        self.assertEqual((code, err), (0, ""))
        sent = [row for row in self.sends if row["text"] == "/quit"]
        self.assertEqual(len(sent), 1)
        wait_for(lambda: not self.rows("agent"), "exited agent remained listed")
        code, _out, err = self.command("agent", "stop", "Implementer")
        self.assertEqual((code, err), (0, ""))
        self.assertEqual([row for row in self.sends if row["text"] == "/quit"], sent)
        prompts = [argv for argv in self.calls() if argv[:2] == ["agent", "prompt"]]
        self.assertEqual(len(prompts), 1)

    def test_a_reused_pane_is_not_ready_while_it_still_shows_the_shell(self) -> None:
        self.write_config()
        self.configure_stub("pi", startup_delay=0.3, startup_output="q9 stub ready marker")
        pane = self.rows("pane")[0]["pane_id"]
        self.session.command(["pane", "run", pane, "printf '\\n> \\n'"])
        actual = agent_live._invoke
        observed = []

        def observe(io, argv):
            if argv[0] != "herdr" and "/name Implementer" in argv:
                observed.append(self.session.command(["pane", "read", pane, "--source", "visible"]))
            return actual(io, argv)

        # Observe real delivery without replacing the server, process, or sender result.
        with mock.patch.object(agent_live, "_invoke", observe):
            code, _out, err = self.command("agent", "launch", "Implementer", pane)
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(len(observed), 1)
        self.assertIn("q9 stub ready marker", observed[0])
        self.assertTrue(any(row.get("terminal_title_stripped") == "Implementer" for row in self.rows("agent")))


class TimeoutTests(unittest.TestCase):
    def test_herdr_send_is_killed_at_the_proc_timeout(self) -> None:
        seen = {}

        def run(_argv, _env, timeout):
            seen["timeout"] = timeout
            return 0, json.dumps({"result": "sent"}), ""

        io = fleet_agents.Io(env={}, cwd=Path("/work"), home=Path("/home"), now=lambda: 0.0,
                             out=StringIO(), err=StringIO())
        # The process boundary records its configured deadline without creating an agent lifecycle.
        with mock.patch.object(agent_live, "run_bounded", run):
            agent_live.execute(io, "python send.py prompt seat --text /quit")
        self.assertEqual(seen["timeout"], sender.PROC_TIMEOUT_SECONDS)


if __name__ == "__main__":
    unittest.main()
