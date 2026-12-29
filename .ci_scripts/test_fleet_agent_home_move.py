#!/usr/bin/env python3
"""Real-herdr relaunch of a Claude seat running outside its home (R-FLEET-184 through R-FLEET-186, R-FLEET-214,
R-FLEET-215, R-FLEET-227 through R-FLEET-229).

The pane folder, the user home, and its .claude folder are all under the test's temporary folder.
"""

from __future__ import annotations

import json
import unittest
from pathlib import Path
from unittest import mock

from agent_fleet_test_support import lib
from fleet_agent_real_support import RealRunCase, config_text

agent_run = lib("agent_run")
session_move = lib("session_move")
QUIT_UUID = "551621dd-7cba-4094-8894-0ae0adc7c7fa"
HERDR_UUID = "9d3a9b8e-9a9b-4ac7-8a8d-2f6f1d7f463a"
QUIT_LINE = f"claude --model haiku --resume {QUIT_UUID}\n"


class HomeMoveTests(RealRunCase):
    def setUp(self) -> None:
        super().setUp()
        self.old = self.base / "repo_root"
        self.old.mkdir()

    def home_of(self) -> Path:
        return lib("workroot").config_for(self.env, self.work, work_root=self.work).planned_home("Coder").resolve()

    def store(self, folder: Path) -> Path:
        return self.home / ".claude" / "projects" / session_move.folder_slug(folder)

    def trust_home(self) -> None:
        """Record the agent's home as trusted in the temporary user home."""
        trust = self.home / ".claude.json"
        trust.parent.mkdir(parents=True, exist_ok=True)
        trust.write_text(json.dumps({"projects": {str(self.home_of()): {"hasTrustDialogAccepted": True}}}),
                         encoding="utf-8")

    def claude_elsewhere(self, *, record: bool = True, cwd: Path | None = None, trusted: bool = True) -> None:
        """Start the inert Claude program in the old folder, with its session filed there."""
        self.write_config(config_text("Coder", "claude"))
        if trusted:
            self.trust_home()
        running = str(self.home / ".claude" / "sessions") if record else ""
        self.configure_stub("claude", quit_output="claude\n" + QUIT_LINE, running_dir=running)
        self.start(kind="claude", name="Coder", session=HERDR_UUID, cwd=cwd or self.old)
        self.file_session(cwd or self.old)

    def file_session(self, folder: Path) -> None:
        source = self.store(folder)
        (source / QUIT_UUID).mkdir(parents=True)
        (source / f"{QUIT_UUID}.jsonl").write_text("transcript\n", encoding="utf-8")

    def remove_session(self, folder: Path) -> None:
        source = self.store(folder)
        (source / QUIT_UUID).rmdir()
        (source / f"{QUIT_UUID}.jsonl").unlink()

    def assert_left_running(self, logged: list[str]) -> None:
        """Nothing reached the pane, nothing was logged, and the agent is still listed."""
        self.assertEqual(self.sends, [])
        self.assertEqual(self.log_lines(), logged)
        self.assertTrue([row for row in self.rows("agent") if row.get("agent") == "claude"])

    def test_relaunch_moves_the_session_and_resumes_it_in_the_home(self) -> None:
        self.claude_elsewhere()
        code, out, err = self.command("agent", "relaunch", "Coder")
        self.assertEqual((code, err), (0, ""))
        shown = self.shown(out)
        self.assertEqual(shown["session"], QUIT_UUID)
        self.assertEqual(shown["moved"], {"from": str(self.store(self.old)), "to": str(self.store(self.home_of()))})
        self.assertEqual((self.store(self.home_of()) / f"{QUIT_UUID}.jsonl").read_text(encoding="utf-8"),
                         "transcript\n")
        self.assertTrue((self.store(self.home_of()) / QUIT_UUID).is_dir())
        self.assertFalse((self.store(self.old) / f"{QUIT_UUID}.jsonl").exists())
        self.assertIn(QUIT_UUID, self.starts()[-1])
        self.assertTrue(self.log_lines()[-1].endswith(f"session={QUIT_UUID}"))

    def test_memory_is_copied_and_a_file_in_the_home_is_kept(self) -> None:
        self.claude_elsewhere()
        old, new = self.store(self.old) / "memory", self.store(self.home_of()) / "memory"
        for folder, name, text in ((old, "MEMORY.md", "old index"), (old, "fact.md", "a fact"),
                                   (new, "MEMORY.md", "home index")):
            folder.mkdir(parents=True, exist_ok=True)
            (folder / name).write_text(text, encoding="utf-8")
        code, out, err = self.command("agent", "relaunch", "Coder", "--dry-run")
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(self.shown(out)["checks"]["memory_copy"], {"from": [str(old)], "to": str(new)})
        self.assertFalse((new / "fact.md").exists())
        code, out, err = self.command("agent", "relaunch", "Coder")
        self.assertEqual(code, 0, err)
        self.assertIn("Note: memory files already in", err)
        self.assertEqual(self.shown(out)["session"], QUIT_UUID)
        self.assertEqual(self.shown(out)["memory"], {"from": [str(old)], "to": str(new), "copied": 1,
                                                     "kept": [str(new / "MEMORY.md")]})
        self.assertEqual((new / "MEMORY.md").read_text(encoding="utf-8"), "home index")
        self.assertEqual((new / "fact.md").read_text(encoding="utf-8"), "a fact")
        self.assertEqual((old / "MEMORY.md").read_text(encoding="utf-8"), "old index")

    def test_a_fresh_relaunch_copies_memory_and_a_failed_copy_does_not_stop_it(self) -> None:
        self.claude_elsewhere()
        old, new = self.store(self.old) / "memory", self.store(self.home_of()) / "memory"
        old.mkdir()
        (old / "fact.md").write_text("a fact", encoding="utf-8")
        new.parent.mkdir(parents=True)
        new.write_text("a file where the folder belongs", encoding="utf-8")
        code, out, err = self.command("agent", "relaunch", "Coder", "--fresh")
        self.assertEqual(code, 0, err)
        self.assertIn("Note: some memory was not copied", err)
        self.assertEqual(self.shown(out)["memory"]["copied"], 0)
        self.assertIn(str(old / "fact.md"), self.shown(out)["memory"]["failed"][0])
        self.assertEqual((old / "fact.md").read_text(encoding="utf-8"), "a fact")

    def test_dry_run_shows_the_move_and_changes_nothing(self) -> None:
        self.claude_elsewhere()
        began = len(self.starts())
        code, out, err = self.command("agent", "relaunch", "Coder", "--dry-run")
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(self.shown(out)["checks"]["session_move"], {"from": str(self.old), "to": str(self.home_of())})
        self.assertEqual(self.shown(out)["checks"]["trust"], "trusted")
        self.assertTrue((self.store(self.old) / f"{QUIT_UUID}.jsonl").is_file())
        self.assertEqual(len(self.starts()), began)

    def test_an_existing_target_refuses_and_records_the_session(self) -> None:
        self.claude_elsewhere()
        target = self.store(self.home_of()) / f"{QUIT_UUID}.jsonl"
        target.parent.mkdir(parents=True)
        target.write_text("keep\n", encoding="utf-8")
        began = len(self.starts())
        code, _out, err = self.command("agent", "relaunch", "Coder")
        self.assertEqual(code, 1)
        self.assertIn("Error:", err)
        self.assertIn(str(target), err)
        self.assertIn("agent relaunch Coder", err)
        self.assertEqual(target.read_text(encoding="utf-8"), "keep\n")
        self.assertTrue((self.store(self.old) / f"{QUIT_UUID}.jsonl").is_file())
        self.assertEqual(len(self.starts()), began)
        self.assertIn("agents stop Coder pane=", self.log_lines()[-1])
        self.assertTrue(self.log_lines()[-1].endswith(f"session={QUIT_UUID}"))

    def test_an_agent_still_online_after_the_exit_is_refused(self) -> None:
        self.claude_elsewhere()
        began = len(self.starts())
        # A fake: the real seat cannot be made to stay listed once the exit wait has passed.
        with mock.patch.object(agent_run, "_offline", return_value=False):
            code, _out, err = self.command("agent", "relaunch", "Coder")
        self.assertEqual(code, 1)
        self.assertIn("is not offline", err)
        self.assertIn("agent stop Coder", err)
        self.assertTrue((self.store(self.old) / f"{QUIT_UUID}.jsonl").is_file())
        self.assertEqual(len(self.starts()), began)

    def test_an_agent_still_online_is_not_replaced_without_a_move_or_with_fresh(self) -> None:
        self.claude_elsewhere(cwd=self.home_of())
        began = len(self.starts())
        for flags in ((), ("--fresh",)):
            with self.subTest(flags=flags):
                # A fake, for the reason above. The second round starts an agent again in the same pane.
                with mock.patch.object(agent_run, "_offline", return_value=False):
                    code, _out, err = self.command("agent", "relaunch", "Coder", *flags)
                self.assertEqual(code, 1)
                self.assertIn("is not offline", err)
                self.assertEqual(len(self.starts()), began)
                self.assertIn("agents stop Coder pane=", self.log_lines()[-1])
                self.session.command(["agent", "start", "coder", "--kind", "claude", "--pane", self.pane])
                began += 1

    def test_an_untrusted_new_home_refuses_before_the_exit_until_the_operator_accepts(self) -> None:
        self.claude_elsewhere(trusted=False)
        logged, began = self.log_lines(), len(self.starts())
        for flags in ((), ("--fresh",), ("--dry-run",)):
            with self.subTest(flags=flags):
                code, _out, err = self.command("agent", "relaunch", "Coder", *flags)
                self.assertEqual(code, 1)
                for part in (str(self.home_of()), ".claude.json", "nothing was closed", "The operator must accept",
                             "&& claude", "agent relaunch Coder"):
                    self.assertIn(part, err)
                self.assertEqual(len(self.starts()), began)
                self.assert_left_running(logged)
        self.trust_home()
        code, out, err = self.command("agent", "relaunch", "Coder")
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(self.shown(out)["session"], QUIT_UUID)

    def test_an_agent_already_in_an_unrecorded_home_is_not_refused(self) -> None:
        self.claude_elsewhere(trusted=False, cwd=self.home_of())
        code, out, err = self.command("agent", "relaunch", "Coder", "--dry-run")
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(self.shown(out)["checks"]["trust"], "running in the home")
        code, _out, err = self.command("agent", "relaunch", "Coder")
        self.assertEqual((code, err), (0, ""))

    def test_an_unconfirmed_start_is_reported_as_not_resumed(self) -> None:
        self.claude_elsewhere(record=False)
        code, out, err = self.command("agent", "relaunch", "Coder")
        self.assertEqual(code, 1)
        shown = self.shown(out)
        self.assertIs(shown["resumed"], False)
        self.assertIsNone(shown["session"])
        self.assertIn(f"agent relaunch Coder --session {QUIT_UUID}", err)
        self.assertTrue(self.log_lines()[-1].endswith("session=unknown"))

    def test_a_missing_transcript_refuses_before_the_exit(self) -> None:
        self.claude_elsewhere()
        self.remove_session(self.old)
        logged, began = self.log_lines(), len(self.starts())
        code, _out, err = self.command("agent", "relaunch", "Coder", "--session", QUIT_UUID)
        self.assertEqual(code, 1)
        self.assertIn("Error:", err)
        self.assertIn(f"{QUIT_UUID}.jsonl", err)
        self.assertIn("agent relaunch Coder", err)
        self.assertEqual(len(self.starts()), began)
        self.assert_left_running(logged)

    def test_a_transcript_under_another_project_folder_is_moved_and_resumed(self) -> None:
        self.claude_elsewhere()
        self.remove_session(self.old)
        before = self.base / "renamed_before"
        self.file_session(before)
        code, out, err = self.command("agent", "relaunch", "Coder", "--session", QUIT_UUID)
        self.assertEqual((code, err), (0, ""))
        shown = self.shown(out)
        self.assertEqual(shown["session"], QUIT_UUID)
        self.assertEqual(shown["moved"], {"from": str(self.store(before)), "to": str(self.store(self.home_of()))})
        self.assertTrue((self.store(self.home_of()) / f"{QUIT_UUID}.jsonl").is_file())
        self.assertTrue((self.store(self.home_of()) / QUIT_UUID).is_dir())
        self.assertFalse((self.store(before) / f"{QUIT_UUID}.jsonl").exists())
        self.assertIn(QUIT_UUID, self.starts()[-1])

    def test_two_transcripts_refuse_before_the_exit_and_name_both(self) -> None:
        self.claude_elsewhere()
        self.remove_session(self.old)
        first, second = self.base / "first", self.base / "second"
        self.file_session(first)
        self.file_session(second)
        logged = self.log_lines()
        code, _out, err = self.command("agent", "relaunch", "Coder", "--session", QUIT_UUID)
        self.assertEqual(code, 1)
        for folder in (first, second):
            self.assertIn(str(self.store(folder) / f"{QUIT_UUID}.jsonl"), err)
            self.assertTrue((self.store(folder) / f"{QUIT_UUID}.jsonl").is_file())
        self.assert_left_running(logged)

    def test_dry_run_with_a_session_shows_the_resolved_source(self) -> None:
        self.claude_elsewhere()
        self.remove_session(self.old)
        before = self.base / "renamed_before"
        self.file_session(before)
        code, out, err = self.command("agent", "relaunch", "Coder", "--session", QUIT_UUID, "--dry-run")
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(self.shown(out)["checks"]["session_move"],
                         {"from": str(self.old), "to": str(self.home_of()), "source": str(self.store(before))})
        self.assertTrue((self.store(before) / f"{QUIT_UUID}.jsonl").is_file())

    def test_a_transcript_already_in_the_home_folder_resumes_without_a_move(self) -> None:
        self.claude_elsewhere()
        self.remove_session(self.old)
        self.file_session(self.home_of())
        code, out, err = self.command("agent", "relaunch", "Coder", "--session", QUIT_UUID)
        self.assertEqual((code, err), (0, ""))
        shown = self.shown(out)
        self.assertEqual(shown["session"], QUIT_UUID)
        self.assertNotIn("moved", shown)
        self.assertTrue((self.store(self.home_of()) / f"{QUIT_UUID}.jsonl").is_file())
        self.assertIn(QUIT_UUID, self.starts()[-1])

    def test_an_unknown_id_already_in_the_home_folder_reports_no_move(self) -> None:
        self.claude_elsewhere()
        self.remove_session(self.old)
        self.file_session(self.home_of())
        code, out, err = self.command("agent", "relaunch", "Coder")
        self.assertEqual((code, err), (0, ""))
        shown = self.shown(out)
        self.assertEqual(shown["session"], QUIT_UUID)
        self.assertNotIn("moved", shown)
        self.assertTrue((self.store(self.home_of()) / f"{QUIT_UUID}.jsonl").is_file())

    def test_a_missing_transcript_in_the_home_refuses_before_the_exit(self) -> None:
        self.claude_elsewhere(cwd=self.home_of())
        self.remove_session(self.home_of())
        logged, began = self.log_lines(), len(self.starts())
        code, _out, err = self.command("agent", "relaunch", "Coder", "--session", QUIT_UUID)
        self.assertEqual(code, 1)
        self.assertIn(str(self.store(self.home_of()) / f"{QUIT_UUID}.jsonl"), err)
        self.assertEqual(len(self.starts()), began)
        self.assert_left_running(logged)


if __name__ == "__main__":
    unittest.main()
