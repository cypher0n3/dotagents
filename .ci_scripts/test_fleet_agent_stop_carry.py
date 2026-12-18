#!/usr/bin/env python3
"""Real-herdr stop preserves resumed ids, and missed exits are retried once."""

from __future__ import annotations

import json
import shlex
import sys
import time
import unittest

from agent_fleet_test_support import lib
from fleet_agent_real_support import RealRunCase
from fleet_herdr_test_support import CONTAINER_MARKER, ENGINE_ENV
from test_fleet_agent_trust import AGY_ID, CODEX_UUID, _config


class StopCarryTests(RealRunCase):
    def trust_agy(self) -> None:
        path = self.home / ".gemini" / "antigravity-cli" / "settings.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"trustedWorkspaces": [str(self.work / "agent_files" / "Reader")]}),
                        encoding="utf-8")

    def assert_carried(self, name: str, kind: str, session: str) -> None:
        self.write_config(_config(name, kind))
        self.configure_stub(kind, session="", quit_output="")
        self.start(kind=kind, name=name, session="")
        code, _out, err = self.command("agent", "relaunch", name, "--session", session)
        self.assertEqual((code, err), (0, ""))
        code, _out, err = self.command("agent", "stop", name)
        self.assertEqual((code, err), (0, ""))
        self.assertTrue(self.log_lines()[-1].endswith(f"session={session}"))
        code, _out, err = self.command("agent", "relaunch", name)
        self.assertEqual((code, err), (0, ""))

    def test_agy_stop_keeps_the_session_a_relaunch_logged(self) -> None:
        self.trust_agy()
        self.assert_carried("Reader", "agy", AGY_ID)
        self.assertIn(f"--conversation={AGY_ID}", self.starts()[-1])

    def test_pi_stop_keeps_the_session_a_relaunch_logged(self) -> None:
        self.assert_carried("Coder", "pi", "pi-session")
        self.assertIn("pi-session", self.starts()[-1])

    def test_pi_stop_and_immediate_relaunch_keep_the_session_with_native_cli_latency(self) -> None:
        """Fast real CLI transport exposes the stale-name window hidden by Python-wrapper overhead."""
        route = {key: value for key, value in self.session.env.items()
                 if key in {"HOME", "PATH", "DOTAGENTS_STUB_ROOT"} or key.startswith(("XDG_", "HERDR_"))}
        source = "#!/bin/sh\n" + "".join("export " + key + "=" + shlex.quote(value) + "\n"
                                         for key, value in route.items())
        prefix = self.session.prefix
        if self.session.container:
            source += ("if [ \"${" + CONTAINER_MARKER + "-}\" = " + shlex.quote(self.session.name) + " ]; then\n"
                       "  exec /usr/local/bin/herdr --session " + shlex.quote(self.session.name) + ' "$@"\nfi\n')
            prefix = ["/usr/bin/env", "-i", *[key + "=" + value for key, value in ENGINE_ENV.items()], *prefix]
        self.session.launcher.write_text(source + "exec " + shlex.join(prefix) + ' "$@"\n', encoding="utf-8")
        self.assert_carried("Coder", "pi", "pi-session")
        calls = self.herdr_root / "stub-calls.jsonl"
        starts = [json.loads(line) for line in calls.read_text(encoding="utf-8").splitlines()]
        self.assertIn("pi-session", starts[-1]["argv"])
        current = next(row for row in self.rows("agent") if row.get("name") == "coder")
        self.assertEqual(current["pane_id"], self.pane)

    def test_an_agy_fresh_launch_stop_still_has_no_session(self) -> None:
        self.write_config(_config("Reader", "agy"))
        self.trust_agy()
        self.configure_stub("agy", session="", quit_output="")
        code, _out, err = self.command("agent", "launch", "Reader")
        self.assertEqual((code, err), (0, ""))
        self.assertTrue(self.log_lines()[-1].endswith("session=unknown"))
        code, _out, err = self.command("agent", "stop", "Reader")
        self.assertEqual((code, err), (0, ""))
        self.assertTrue(self.log_lines()[-1].endswith("session=unknown"))
        started = len(self.starts())
        self.assertEqual(started, 1)
        code, _out, err = self.command("agent", "relaunch", "Reader")
        self.assertEqual(code, 1)
        self.assertIn("no session to resume", err)
        self.assertEqual(len(self.starts()), started)

    def codex_up(self, ignored: int, *, history: str = "") -> None:
        self.write_config(_config("Coder", "codex"))
        self.configure_stub("codex", session="", ignore_quits=ignored, quit_output=history)
        self.start(kind="codex", name="Coder", session="")

    def quits(self) -> list[dict]:
        return [item for item in self.sends if item["text"] == "/quit"]

    def test_an_up_relaunch_resends_a_quit_that_was_not_typed(self) -> None:
        self.codex_up(1, history=f"codex resume {CODEX_UUID}\n")
        began = time.monotonic()
        code, out, err = self.command("agent", "relaunch", "Coder")
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(self.shown(out)["session"], CODEX_UUID)
        self.assertEqual(len(self.quits()), 2)
        self.assertLess(time.monotonic() - began, 30)

    def test_a_second_missed_up_exit_fails_without_a_new_session(self) -> None:
        self.codex_up(99)
        started = len(self.starts())
        began = time.monotonic()
        code, out, err = self.command("agent", "relaunch", "Coder")
        self.assertEqual(code, 1)
        self.assertIn("exit was not typed", err)
        shown = self.shown(out)
        self.assertTrue(shown["last_lines"])
        self.assertIn("--again", shown["remaining"][0])
        self.assertEqual(len(self.starts()), started)
        self.assertFalse(any(line.endswith(f"session={CODEX_UUID}") for line in self.log_lines()))
        self.assertLess(time.monotonic() - began, 30)

    def test_a_fresh_up_exit_resends_a_quit_that_was_not_typed(self) -> None:
        self.codex_up(1)
        began = time.monotonic()
        code, _out, err = self.command("agent", "relaunch", "Coder", "--fresh")
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(len(self.quits()), 2)
        self.assertNotIn("resume", self.starts()[-1])
        self.assertLess(time.monotonic() - began, 30)

    def test_stop_resends_a_quit_that_was_not_typed(self) -> None:
        self.codex_up(1)
        began = time.monotonic()
        code, _out, err = self.command("agent", "stop", "Coder")
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(len(self.quits()), 2)
        self.assertLess(time.monotonic() - began, 30)

    def test_a_second_missed_stop_fails_with_the_pane_and_again_remedy(self) -> None:
        self.codex_up(99)
        began = time.monotonic()
        code, out, err = self.command("agent", "stop", "Coder")
        self.assertEqual(code, 1)
        self.assertIn("exit was not typed", err)
        shown = self.shown(out)
        self.assertTrue(shown["last_lines"])
        self.assertTrue(any("/quit" in line for line in shown["remaining"]))
        self.assertIn("--again", shown["remaining"][-1])
        self.assertEqual(len(self.quits()), 2)
        self.assertLess(time.monotonic() - began, 30)


class ExitRetryCommandTests(unittest.TestCase):
    """The real two-delivery cases also retain the exact resend argument contract."""

    def test_only_the_resend_adds_again_without_changing_the_exit(self) -> None:
        command_gen = lib("command_gen")
        gen = command_gen.Gen("Coder", "coder", "codex", "w1:p1", "/work/Coder", {},
                              {"exit_command": "/quit"}, "", True)
        command = command_gen.exit_line(sys.executable, "send.py", gen)
        first = shlex.split(command)
        retry = shlex.split(command_gen.with_again(command))
        self.assertNotIn("--again", first)
        self.assertIn("--again", retry)
        self.assertEqual([part for part in retry if part != "--again"], first)
        self.assertIn("--no-handoff", retry)
        self.assertIn("--disable-working", retry)
        self.assertEqual(retry[retry.index("--wait") + 1], "0")


if __name__ == "__main__":
    unittest.main()
