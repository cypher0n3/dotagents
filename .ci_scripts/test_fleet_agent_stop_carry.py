#!/usr/bin/env python3
"""Stop keeps a logged id, and every up exit resends a quit that was not typed.

Spec: docs/specs/fleet-config.md, Agent Tool.
"""

from __future__ import annotations

import json

from test_fleet_agent_run import RunCase, flag
from test_fleet_agent_trust import AGY_ID, CODEX_UUID, SCREENS, TrustWorld, _config


class StopCarryTests(RunCase):
    def setUp(self) -> None:
        super().setUp()
        self.world = TrustWorld()

    def _empty_herdr(self) -> None:
        self.world.session_shape = "missing"

    def _trust_agy(self, home) -> None:
        path = self.home / ".gemini" / "antigravity-cli" / "settings.json"
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps({"trustedWorkspaces": [home.as_posix()]}), encoding="utf-8")

    def _quit_lands(self, *, land_on: int, history: str = "") -> None:
        """The first exit reports sent and types nothing. A later one may drop the agent."""
        original = self.send

        def sending(argv: list[str]) -> tuple[int, str, str]:
            if flag(argv, "--text") in {"/quit", "/exit"}:
                self.sends.append(list(argv))
                sent = [item for item in self.sends if flag(item, "--text") in {"/quit", "/exit"}]
                if len(sent) >= land_on:
                    if history:
                        self.world.scrollback["w1:p1"] = history
                    self.world.drop("Coder")
                return 0, json.dumps({"result": "sent"}), ""
            return original(argv)

        self.send = sending

    def test_agy_stop_keeps_the_session_a_relaunch_logged(self) -> None:
        self.write_config(_config("Reader", "agy"))
        home = (self.work / "agent_files" / "Reader").resolve()
        self._trust_agy(home)
        self._empty_herdr()
        self.world.add("w1:p1", "Reader", kind="agy", cwd=str(home))
        self.world.screens["w1:p1"] = (SCREENS / "agy_idle.txt").read_text(encoding="utf-8")
        code, _out, err = self.command("agent", "relaunch", "Reader", "--session", AGY_ID)
        self.assertEqual((code, err), (0, ""))
        code, _out, err = self.command("agent", "stop", "Reader")
        self.assertEqual((code, err), (0, ""))
        self.assertTrue(self.log_lines()[-1].endswith(f"session={AGY_ID}"))
        code, _out, err = self.command("agent", "relaunch", "Reader")
        self.assertEqual((code, err), (0, ""))
        self.assertTrue(any(part == f"--conversation={AGY_ID}" for part in self.starts()[-1]))

    def test_pi_stop_keeps_the_session_a_relaunch_logged(self) -> None:
        self.write_config(_config("Coder", "pi"))
        home = str((self.work / "agent_files" / "Coder").resolve())
        self._empty_herdr()
        self.world.add("w1:p1", "Coder", kind="pi", cwd=home)
        code, _out, err = self.command("agent", "relaunch", "Coder", "--session", "pi-session")
        self.assertEqual((code, err), (0, ""))
        code, _out, err = self.command("agent", "stop", "Coder")
        self.assertEqual((code, err), (0, ""))
        self.assertTrue(self.log_lines()[-1].endswith("session=pi-session"))
        code, _out, err = self.command("agent", "relaunch", "Coder")
        self.assertEqual((code, err), (0, ""))
        self.assertIn("pi-session", self.starts()[-1])

    def test_an_agy_fresh_launch_stop_still_has_no_session(self) -> None:
        self.write_config(_config("Reader", "agy"))
        home = (self.work / "agent_files" / "Reader").resolve()
        self._trust_agy(home)
        self._empty_herdr()
        code, _out, err = self.command("agent", "launch", "Reader")
        self.assertEqual((code, err), (0, ""))
        self.assertTrue(self.log_lines()[-1].endswith("session=unknown"))
        code, _out, err = self.command("agent", "stop", "Reader")
        self.assertEqual((code, err), (0, ""))
        self.assertTrue(self.log_lines()[-1].endswith("session=unknown"))
        code, _out, err = self.command("agent", "relaunch", "Reader")
        self.assertEqual(code, 1)
        self.assertIn("no session to resume", err)
        self.assertEqual(len(self.starts()), 1)

    def test_an_up_relaunch_resends_a_quit_that_was_not_typed(self) -> None:
        self.write_config(_config("Coder", "codex"))
        home = str((self.work / "agent_files" / "Coder").resolve())
        self._empty_herdr()
        self.world.add("w1:p1", "Coder", kind="codex", cwd=home)
        idle = (SCREENS / "c_codex_57cols_idle.txt").read_text(encoding="utf-8")
        self.world.screens["w1:p1"] = idle
        self.world.scrollback["w1:p1"] = "codex\n"
        history = f"codex\ncodex resume {CODEX_UUID}\n"
        self._quit_lands(land_on=2, history=history)
        code, out, err = self.command("agent", "relaunch", "Coder")
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(self.shown(out)["session"], CODEX_UUID)
        quits = [item for item in self.sends if flag(item, "--text") == "/quit"]
        self.assertEqual(len(quits), 2)
        self.assertNotIn("--again", quits[0])
        self.assertIn("--again", quits[1])
        self.assertLess(self.clock.now, 30)

    def test_a_second_missed_up_exit_fails_without_a_new_session(self) -> None:
        self.write_config(_config("Coder", "codex"))
        home = str((self.work / "agent_files" / "Coder").resolve())
        self._empty_herdr()
        self.world.add("w1:p1", "Coder", kind="codex", cwd=home)
        self.world.screens["w1:p1"] = (SCREENS / "c_codex_57cols_idle.txt").read_text(encoding="utf-8")
        self._quit_lands(land_on=99)
        code, out, err = self.command("agent", "relaunch", "Coder")
        self.assertEqual(code, 1)
        self.assertIn("exit was not typed", err)
        shown = self.shown(out)
        self.assertTrue(shown["last_lines"])
        self.assertIn("--again", shown["remaining"][0])
        self.assertEqual(self.starts(), [])
        self.assertFalse(any(line.endswith(f"session={CODEX_UUID}") for line in self.log_lines()))
        self.assertLess(self.clock.now, 30)

    def test_a_fresh_up_exit_resends_a_quit_that_was_not_typed(self) -> None:
        self.write_config(_config("Coder", "codex"))
        home = str((self.work / "agent_files" / "Coder").resolve())
        self._empty_herdr()
        self.world.add("w1:p1", "Coder", kind="codex", cwd=home)
        self.world.screens["w1:p1"] = (SCREENS / "c_codex_57cols_idle.txt").read_text(encoding="utf-8")
        self._quit_lands(land_on=2)
        code, _out, err = self.command("agent", "relaunch", "Coder", "--fresh")
        self.assertEqual((code, err), (0, ""))
        quits = [item for item in self.sends if flag(item, "--text") == "/quit"]
        self.assertEqual(len(quits), 2)
        self.assertNotIn("--again", quits[0])
        self.assertIn("--again", quits[1])
        self.assertNotIn("resume", self.starts()[-1])
        self.assertLess(self.clock.now, 30)


if __name__ == "__main__":
    import unittest
    unittest.main()
