#!/usr/bin/env python3
"""Exit and naming sends, and the launch guards (spec: docs/specs/fleet-config.md, Agent Tool)."""

from __future__ import annotations

import json
import os
import shlex
import stat
import subprocess
import sys
import tempfile
import unittest
from io import StringIO
from pathlib import Path
from unittest import mock

from agent_fleet_test_support import lib
from test_fleet_agent_run import FLEET, NOW, RunCase, command_gen, eventlog

agent_live = lib("agent_live")
fleet_agents = lib("fleet_agents")
herdr = lib("herdr")
kinds = lib("kinds")
sender = lib("sender")

ROOT = Path(__file__).resolve().parent.parent
SEND = ROOT / "skills" / "herdr" / "scripts" / "herdr_send.py"
HERDR_CLI = Path(__file__).resolve().parent / "fixtures" / "herdr_cli"
GROK_SCREEN = Path(__file__).resolve().parent / "fixtures" / "herdr_screens" / "grok_idle.txt"
RULE = "─" * 30
FRAMED = f"{RULE}\n> \n{RULE}\n"
CURSOR = "\n".join([
    "  REVIEW DONE",
    "",
    "  → Add a follow-up",
    "",
    "",
    "  [repo] (main) {Auto} | ctx ━━━━╌╌╌╌╌╌ 40% | models 85% used | api 95% used",
])
CODEX = "\n".join([
    "• Working (4h 00m 38s • esc to interrupt)",
    "",
    "",
    "› Ask Codex to do anything",
    "",
    "  GPT-6 medium · repo · main · Context 10% used · weekly 87% left · Main [default]",
    "  ← for agents · ? for shortcuts" + " " * 40 + "⚠ 2 warnings · f2 to view",
])
FAKE_HERDR = r"""#!/bin/bash
set -uo pipefail
cmd=$1
shift
case "$cmd" in
  agent)
    sub=$1
    shift
    case "$sub" in
      list)
        agent="{\"pane_id\":\"w1:p2\",\"name\":\"${HERDR_AGENT_NAME}\",\"agent\":\"${HERDR_AGENT_KIND}\"}"
        printf '%s\n' "{\"result\":{\"agents\":[$agent]}}"
        ;;
      get)
        printf '%s\n' '{"result":{"agent":{"agent_status":"idle","interactive_ready":true,"state_change_seq":10}}}'
        ;;
      read) printf '%s\n' 'Approve?' ;;
      prompt) ;;
      *) echo "unknown agent $sub" >&2; exit 1 ;;
    esac
    ;;
  pane)
    sub=$1
    shift
    case "$sub" in
      read) cat "$HERDR_SCREEN_FILE" ;;
      run) ;;
      *) echo "unknown pane $sub" >&2; exit 1 ;;
    esac
    ;;
  *) echo "unknown $cmd" >&2; exit 1 ;;
esac
"""


def screen_for(kind: str) -> str:
    """Return an empty visible screen the kind's safe-send profile accepts."""
    if kind == "grok":
        return GROK_SCREEN.read_text(encoding="utf-8")
    if kind == "cursor":
        return CURSOR
    if kind == "codex":
        return CODEX
    return FRAMED


class PaneEnv:
    """Set or clear the herdr pane variables around one generated send."""

    def __init__(self, inside: bool) -> None:
        self.inside = inside
        self.saved: dict[str, str | None] = {}

    def __enter__(self) -> dict[str, str]:
        for key in ("HERDR_ENV", "HERDR_PANE_ID"):
            self.saved[key] = os.environ.get(key)
        if self.inside:
            os.environ["HERDR_ENV"] = "1"
            os.environ["HERDR_PANE_ID"] = "w1:p9"
        else:
            os.environ.pop("HERDR_ENV", None)
            os.environ.pop("HERDR_PANE_ID", None)
        return dict(os.environ)

    def __exit__(self, *_) -> None:
        for key, value in self.saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


def run_send(command: str, kind: str, name: str, state: Path, base: dict[str, str]) -> tuple[int, dict, str]:
    """Run one generated line through the real herdr_send.py and a fake herdr binary."""
    work = state / kind / name
    work.mkdir(parents=True, exist_ok=True)
    binary = work / "herdr"
    binary.write_text(FAKE_HERDR, encoding="utf-8")
    binary.chmod(binary.stat().st_mode | stat.S_IEXEC)
    screen = work / "screen.txt"
    screen.write_text(screen_for(kind), encoding="utf-8")
    env = dict(base)
    env.update(PATH=str(work) + os.pathsep + base.get("PATH", "/usr/bin"), HERDR_AGENT_KIND=kind,
               HERDR_AGENT_NAME=kind, HERDR_SCREEN_FILE=str(screen), HERDR_SEND_STATE_DIR=str(work / "state"))
    completed = subprocess.run(shlex.split(command), cwd=work, env=env, capture_output=True, text=True,
                               timeout=30, check=False)
    text = completed.stdout.strip().splitlines()
    try:
        report = json.loads(text[-1]) if text else {}
    except json.JSONDecodeError:
        report = {}
    if not isinstance(report, dict):
        report = {}
    return completed.returncode, report, completed.stderr


class RealSendTests(unittest.TestCase):
    """Every generated exit and naming line is a real herdr_send.py prompt."""

    def test_every_kind_send_exits_0_inside_and_outside_a_pane(self) -> None:
        loaded = kinds.load_kinds(None)
        self.assertEqual(set(loaded), {"agy", "claude", "codex", "cursor", "grok", "pi", "xorc"})
        python = os.environ.get("PYTHON", "") or sys.executable
        ran = []
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp)
            for inside in (True, False):
                with PaneEnv(inside) as base:
                    for kind, spec in sorted(loaded.items()):
                        gen = command_gen.Gen(kind, kind, kind, "w1:p2", f"/work/{kind}", {}, spec, "", True)
                        lines = {"exit": command_gen.exit_line(python, str(SEND), gen),
                                 "naming": command_gen.naming_line(python, str(SEND), gen)}
                        self.assertEqual(bool(lines["naming"]), "session_naming" in spec)
                        for label, command in lines.items():
                            if not command:
                                continue
                            place = "inside" if inside else "outside"
                            with self.subTest(kind=kind, label=label, place=place):
                                code, report, err = run_send(command, kind, f"{kind}-{place}-{label}", state, base)
                                ran.append((kind, label, place, code, report.get("result"), err))
                                self.assertEqual(code, 0, f"{kind} {label} {place}: {err}\n{command}")
                                self.assertEqual(report.get("result"), "sent", f"{kind} {label} {place}: {report}")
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
        self.assertEqual(len(ran), 24)


class ProcessInfoTests(unittest.TestCase):
    def test_a_real_idle_shell_is_at_a_prompt_and_a_busy_pane_is_not(self) -> None:
        answers = {"w1:p2": json.loads((HERDR_CLI / "process-info-shell.json").read_text(encoding="utf-8")),
                   "w1:p9": json.loads((HERDR_CLI / "process-info-busy.json").read_text(encoding="utf-8"))}

        def run(argv: list[str]) -> str:
            return json.dumps(answers[argv[argv.index("--pane") + 1]])

        client = herdr.Herdr(run)
        rows = [{"pane_id": "w1:p2"}, {"pane_id": "w1:p9"}]
        self.assertTrue(agent_live._at_shell("w1:p2", rows, client.process_info("w1:p2")))
        self.assertFalse(agent_live._at_shell("w1:p9", rows, client.process_info("w1:p9")))


class RefusedExitTests(RunCase):
    def test_a_refused_exit_drops_the_message_and_closes_nothing(self) -> None:
        self.write_config()
        self.world.add("w1:p1", "implementer", cwd=self.home_path, session="sess-1")

        def sending(argv: list[str]) -> tuple[int, str, str]:
            self.sends.append(list(argv))
            if "drop" in argv:
                return 0, json.dumps({"result": "dropped", "dropped": [argv[-1]]}), ""
            return 10, json.dumps({"result": "refused", "message_id": "msg-1", "kept": True}), "typed"

        self.send = sending
        code, _out, err = self.command("agent", "relaunch", "Implementer")
        self.assertEqual(code, 1)
        self.assertIn("nothing was closed", err)
        self.assertEqual([send for send in self.sends if "drop" in send][-1][-1], "msg-1")
        self.assertEqual(self.starts(), [])
        self.assertTrue(self.world.agents)


class XorcTests(RunCase):
    def test_xorc_without_a_launch_template_is_refused_before_any_send(self) -> None:
        self.write_config("root: agent_files\nagents:\n  Implementer:\n    purpose: Runs xorc.\n    kind: xorc\n")
        cases = ((("agent", "launch", "Implementer", "--dry-run"), False),
                 (("agent", "launch", "Implementer"), False),
                 (("agent", "relaunch", "Implementer", "--fresh", "--dry-run"), True),
                 (("agent", "relaunch", "Implementer", "--fresh"), True))
        for argv, running in cases:
            self.world.agents.clear()
            if running:
                self.world.add("w1:p1", "implementer", kind="xorc", cwd=self.home_path, session="sess-1")
            code, _out, err = self.command(*argv)
            self.assertEqual(code, 1, argv)
            self.assertIn("xorc", err)
            self.assertIn("refused", err)
            self.assertEqual(self.sends, [])
            self.assertEqual(self.starts(), [])
            self.sends.clear()


class SessionTests(RunCase):
    def test_session_given_while_running_is_the_one_resumed(self) -> None:
        self.write_config()
        self.world.add("w1:p1", "implementer", cwd=self.home_path, session="")
        code, _out, err = self.command("agent", "relaunch", "Implementer", "--session", "given-id")
        self.assertEqual((code, err), (0, ""))
        self.assertIn("given-id", self.starts()[-1])
        self.world.agents.clear()
        self.world.add("w1:p1", "implementer", cwd=self.home_path, session="sess-1")
        code, _out, err = self.command("agent", "relaunch", "Implementer", "--session", "other-id")
        self.assertEqual((code, err), (0, ""))
        started = self.starts()[-1]
        self.assertIn("other-id", started)
        self.assertNotIn("sess-1", started)


class ShellTests(RunCase):
    def test_a_busy_foreground_process_is_not_a_shell(self) -> None:
        self.write_config()
        self.world.panes.append({"pane_id": "w1:p9", "tab_id": "t9", "cwd": ""})
        self.world.foreground["w1:p9"] = (10, 20)
        code, _out, err = self.command("agent", "launch", "Implementer", "w1:p9")
        self.assertEqual(code, 1)
        self.assertIn("not at a shell prompt", err)
        self.assertEqual(self.sends, [])
        self.assertEqual(self.starts(), [])
        path = self.state / "fleet-monitor" / FLEET / eventlog.EVENT_LOG
        eventlog.append(path, "agents relaunch Implementer pane=w1:p9 session=from-log", NOW,
                        eventlog.limits(None))
        code, _out, err = self.command("agent", "relaunch", "Implementer")
        self.assertEqual(code, 1)
        self.assertIn("w1:p9", err)
        self.assertIn("not at a shell prompt", err)
        self.assertNotIn("no pane recorded", err)
        self.assertEqual(self.sends, [])
        self.world.tabs.append({"tab_id": "t9", "label": "Implementer"})
        code, _out, err = self.command("agent", "launch", "Implementer")
        self.assertEqual((code, err), (0, ""))
        self.assertFalse(any(call[:3] == ["pane", "run", "w1:p9"] for call in self.world.calls))
        self.world.agents.clear()
        self.world.foreground["w1:p1"] = (10, 20)
        self.world.add("w1:p1", "implementer", cwd=self.home_path, session="sess-1")
        self.sends.clear()
        self.world.calls.clear()
        code, out, err = self.command("agent", "relaunch", "Implementer", "--fresh")
        self.assertEqual(code, 1)
        self.assertIn("exit sent", err)
        self.assertEqual(self.shown(out)["last_step"], "exit sent")
        self.assertEqual(self.starts(), [])


class FailedStartTests(RunCase):
    def test_a_failed_start_after_the_exit_reports_the_session_and_the_rest(self) -> None:
        self.write_config()
        self.world.add("w1:p1", "implementer", cwd=self.home_path, session="sess-1")
        self.world.fail_start = True
        code, out, err = self.command("agent", "relaunch", "Implementer")
        self.assertEqual(code, 1)
        shown = self.shown(out)
        self.assertEqual(shown["session"], "sess-1")
        self.assertIn("cd", shown["last_step"])
        self.assertTrue(any("agent start" in line for line in shown["remaining"]))
        self.assertIn("last step that worked", err)


class SendHangTests(RunCase):
    def test_a_send_that_hangs_past_the_bound_reports_the_last_step(self) -> None:
        self.write_config()
        self.world.add("w1:p1", "implementer", cwd=self.home_path, session="sess-1")
        real = agent_live.run_bounded

        def hang(_argv: list[str], _env: object, timeout: float) -> tuple[int, str, str]:
            return real(["sleep", "5"], None, timeout)

        self.send = None
        with mock.patch.object(sender, "PROC_TIMEOUT_SECONDS", 0.2), mock.patch.object(agent_live, "run_bounded", hang):
            code, out, err = self.command("agent", "stop", "Implementer")
        self.assertEqual(code, 1, err)
        self.assertNotIn("Traceback", err)
        self.assertIn("timed out", err)
        self.assertIn("last step that worked", err)
        shown = self.shown(out)
        self.assertEqual(shown["session"], "sess-1")
        self.assertEqual(shown["last_step"], "recorded")
        self.assertTrue(any("/quit" in line for line in shown["remaining"]))
        self.assertEqual(self.starts(), [])


class TimeoutTests(unittest.TestCase):
    def test_herdr_send_is_killed_at_the_proc_timeout(self) -> None:
        seen = {}

        def run(_argv: list[str], _env: object, timeout: float) -> tuple[int, str, str]:
            seen["timeout"] = timeout
            return 0, json.dumps({"result": "sent"}), ""

        io = fleet_agents.Io(env={}, cwd=Path("/work"), home=Path("/home"), now=lambda: 0.0,
                             out=StringIO(), err=StringIO())
        with mock.patch.object(agent_live, "run_bounded", run):
            agent_live.execute(io, "python send.py prompt seat --text /quit")
        self.assertEqual(seen["timeout"], sender.PROC_TIMEOUT_SECONDS)


if __name__ == "__main__":
    unittest.main()
