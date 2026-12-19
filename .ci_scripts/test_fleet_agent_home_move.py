#!/usr/bin/env python3
"""Real-herdr relaunch of a Claude seat running outside its home (R-FLEET-184 through R-FLEET-186).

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
        return lib("workroot").config_for(self.env, self.work, work_root=self.work).home("Coder").resolve()

    def store(self, folder: Path) -> Path:
        return self.home / ".claude" / "projects" / session_move.folder_slug(folder)

    def claude_elsewhere(self, *, record: bool = True) -> None:
        """Start the inert Claude program in the old folder, with its session filed there."""
        self.write_config(config_text("Coder", "claude"))
        trust = self.home / ".claude.json"
        trust.parent.mkdir(parents=True, exist_ok=True)
        trust.write_text(json.dumps({"projects": {str(self.home_of()): {"hasTrustDialogAccepted": True}}}),
                         encoding="utf-8")
        running = str(self.home / ".claude" / "sessions") if record else ""
        self.configure_stub("claude", quit_output="claude\n" + QUIT_LINE, running_dir=running)
        self.start(kind="claude", name="Coder", session=HERDR_UUID, cwd=self.old)
        source = self.store(self.old)
        (source / QUIT_UUID).mkdir(parents=True)
        (source / f"{QUIT_UUID}.jsonl").write_text("transcript\n", encoding="utf-8")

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

    def test_dry_run_shows_the_move_and_changes_nothing(self) -> None:
        self.claude_elsewhere()
        began = len(self.starts())
        code, out, err = self.command("agent", "relaunch", "Coder", "--dry-run")
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(self.shown(out)["checks"]["session_move"], {"from": str(self.old), "to": str(self.home_of())})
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

    def test_an_unconfirmed_start_is_reported_as_not_resumed(self) -> None:
        self.claude_elsewhere(record=False)
        code, out, err = self.command("agent", "relaunch", "Coder")
        self.assertEqual(code, 1)
        shown = self.shown(out)
        self.assertIs(shown["resumed"], False)
        self.assertIsNone(shown["session"])
        self.assertIn(f"agent relaunch Coder --session {QUIT_UUID}", err)
        self.assertTrue(self.log_lines()[-1].endswith("session=unknown"))


if __name__ == "__main__":
    unittest.main()
