#!/usr/bin/env python3
"""Codex session precedence through real herdr, and quit-line parser boundaries."""

from __future__ import annotations

import unittest

from agent_fleet_test_support import lib
from fleet_agent_real_support import RealRunCase
from test_fleet_agent_trust import CODEX_UUID, EXIT_LINE, OLD_UUID, _config

trust = lib("trust")
kinds = lib("kinds")


class CodexQuitParserTests(unittest.TestCase):
    """Exercise recorded terminal histories directly, without a herdr double."""

    def session(self, history: str, *, before: str = "", started: str | None = None) -> str:
        spec = kinds.load_kinds(None)["codex"]
        return trust.session_after_exit(spec, {"kind": "codex"}, history.splitlines(), before.splitlines(),
                                        started=started)

    def test_only_the_resume_line_printed_after_the_exit_is_used(self) -> None:
        before = f"codex\ncodex resume {OLD_UUID}\n"
        self.assertEqual(self.session(f"{before}codex resume {CODEX_UUID}\n", before=before), CODEX_UUID)

    def test_an_older_resume_line_alone_is_not_a_new_session(self) -> None:
        history = f"codex\ncodex resume {OLD_UUID}\n"
        self.assertEqual(self.session(history, before=history), "")

    def test_no_quit_line_produces_no_session(self) -> None:
        self.assertEqual(self.session("codex\nAsk Codex to do anything\n"), "")

    def test_an_idle_snapshot_keeps_the_logged_resume_when_the_quit_line_matches(self) -> None:
        history = f"codex resume {OLD_UUID}\ncodex resume {CODEX_UUID}\ncodex resume {CODEX_UUID}\n"
        self.assertEqual(self.session(history, before="idle\n", started=CODEX_UUID), CODEX_UUID)

    def test_a_second_run_keeps_the_logged_resume(self) -> None:
        history = (f"codex\ncodex resume {OLD_UUID}\ncodex\ncodex resume {OLD_UUID}\n"
                   f"codex resume {CODEX_UUID}\n")
        self.assertEqual(self.session(history, before="idle\n", started=CODEX_UUID), CODEX_UUID)

    def test_a_quit_line_after_the_logged_resume_echo_names_the_new_id(self) -> None:
        history = f"codex resume {OLD_UUID}\ncodex resume {CODEX_UUID}\n"
        self.assertEqual(self.session(history, before="idle\n", started=OLD_UUID), CODEX_UUID)

    def test_a_fresh_start_reads_only_the_line_after_the_fresh_echo(self) -> None:
        history = f"codex resume {OLD_UUID}\ncodex\ncodex resume {CODEX_UUID}\n"
        self.assertEqual(self.session(history, before="idle\n", started=""), CODEX_UUID)
        self.assertEqual(self.session(f"codex resume {OLD_UUID}\ncodex\n", started=""), "")

    def test_a_repeated_resume_echo_without_a_new_line_is_not_resumed(self) -> None:
        history = f"codex\ncodex resume {OLD_UUID}\ncodex resume {OLD_UUID}\n"
        self.assertEqual(self.session(history, before="idle\n"), "")

    def test_a_matching_new_quit_line_after_the_echo_is_a_session(self) -> None:
        before = f"codex resume {OLD_UUID}\ncodex resume {CODEX_UUID}\n"
        self.assertEqual(self.session(f"{before}codex resume {CODEX_UUID}\n", before=before), CODEX_UUID)


class CodexQuitTests(RealRunCase):
    """Check CLI results, resumed arguments, and durable sessions with real herdr."""

    def codex_up(self, *, session: str = "") -> None:
        self.write_config(_config("Coder", "codex"))
        self.configure_stub("codex", quit_output=f"codex resume {CODEX_UUID}\n", session=session)
        self.start(kind="codex", name="Coder", session=session)

    def test_relaunch_resumes_the_quit_line_and_logs_the_session(self) -> None:
        self.codex_up()
        code, out, err = self.command("agent", "relaunch", "Coder")
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(self.shown(out)["session"], CODEX_UUID)
        self.assertIn(CODEX_UUID, self.starts()[-1])
        self.assertNotIn(f"session={EXIT_LINE}", "\n".join(self.log_lines()))
        self.assertTrue(self.log_lines()[-1].endswith(f"session={CODEX_UUID}"))

    def test_dry_run_names_the_exit_line_and_changes_nothing(self) -> None:
        self.codex_up()
        before = len(self.starts())
        code, out, err = self.command("agent", "relaunch", "Coder", "--dry-run")
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(self.shown(out)["checks"]["session"], EXIT_LINE)
        self.assertEqual(len(self.starts()), before)
        self.assertEqual(self.sends, [])

    def test_the_session_flag_beats_the_quit_line(self) -> None:
        self.codex_up()
        code, out, err = self.command("agent", "relaunch", "Coder", "--session", "explicit-session")
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(self.shown(out)["session"], "explicit-session")
        self.assertIn("explicit-session", self.starts()[-1])
        self.assertNotIn(CODEX_UUID, self.starts()[-1])

    def test_the_herdr_session_beats_the_quit_line(self) -> None:
        self.codex_up(session="sess-1")
        code, out, err = self.command("agent", "relaunch", "Coder")
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(self.shown(out)["session"], "sess-1")
        self.assertIn("sess-1", self.starts()[-1])
        self.assertNotIn(CODEX_UUID, self.starts()[-1])
        self.assertFalse(any(EXIT_LINE in line for line in self.log_lines()))

    def test_a_missing_quit_line_reports_remedies_without_starting(self) -> None:
        self.codex_up()
        self.configure_stub("codex", quit_output="")
        before = len(self.starts())
        code, out, err = self.command("agent", "relaunch", "Coder")
        self.assertEqual(code, 1)
        self.assertIn("down", err)
        shown = self.shown(out)
        self.assertEqual(shown["agent"], "down")
        self.assertEqual(shown["pane"], self.pane)
        self.assertEqual(shown["command"], "agent relaunch Coder --session ID")
        self.assertEqual(shown["remedies"],
                         ["agent relaunch Coder --session ID", "agent relaunch Coder --fresh"])
        self.assertTrue(any("Ask Codex" in line for line in shown["last_lines"]))
        self.assertEqual(len(self.starts()), before)
        self.assertTrue(self.log_lines()[-1].endswith("session=unknown"))
        code, _out, err = self.command("agent", "relaunch", "Coder")
        self.assertEqual(code, 1)
        self.assertIn("no session to resume", err)
        code, _out, err = self.command("agent", "relaunch", "Coder", "--session", "explicit-id")
        self.assertEqual((code, err), (0, ""))
        self.assertIn("explicit-id", self.starts()[-1])

    def test_stop_logs_the_quit_line_for_a_later_down_relaunch(self) -> None:
        self.codex_up()
        code, _out, err = self.command("agent", "stop", "Coder")
        self.assertEqual((code, err), (0, ""))
        self.assertTrue(self.log_lines()[-1].endswith(f"session={CODEX_UUID}"))
        code, _out, err = self.command("agent", "relaunch", "Coder")
        self.assertEqual((code, err), (0, ""))
        self.assertIn(CODEX_UUID, self.starts()[-1])

    def test_an_older_resume_line_is_reported_without_starting(self) -> None:
        self.write_config(_config("Coder", "codex"))
        self.configure_stub("codex", startup_output=f"codex resume {OLD_UUID}\n", session="", quit_output="")
        self.start(kind="codex", name="Coder", session="")
        started = len(self.starts())
        code, out, err = self.command("agent", "relaunch", "Coder")
        self.assertEqual(code, 1)
        self.assertIn("down", err)
        shown = self.shown(out)
        self.assertEqual(shown["agent"], "down")
        self.assertEqual(shown["pane"], self.pane)
        self.assertEqual(shown["command"], "agent relaunch Coder --session ID")
        self.assertTrue(any(OLD_UUID in line for line in shown["last_lines"]))
        self.assertEqual(len(self.starts()), started)
        self.assertTrue(any(item["text"] == "/quit" for item in self.sends))

    def test_successful_fresh_then_stop_does_not_resume_the_old_id(self) -> None:
        self.codex_up()
        code, _out, err = self.command("agent", "relaunch", "Coder")
        self.assertEqual((code, err), (0, ""))
        self.configure_stub("codex", quit_output="")
        code, _out, err = self.command("agent", "relaunch", "Coder", "--fresh")
        self.assertEqual((code, err), (0, ""))
        self.assertTrue(self.log_lines()[-1].endswith("session=unknown"))
        self.assertNotIn(CODEX_UUID, self.starts()[-1])
        code, _out, err = self.command("agent", "stop", "Coder")
        self.assertEqual((code, err), (0, ""))
        self.assertTrue(self.log_lines()[-1].endswith("session=unknown"))
        started = len(self.starts())
        code, _out, err = self.command("agent", "relaunch", "Coder")
        self.assertEqual(code, 1)
        self.assertIn("no session to resume", err)
        self.assertNotIn(CODEX_UUID, err)
        self.assertEqual(len(self.starts()), started)


if __name__ == "__main__":
    unittest.main()
