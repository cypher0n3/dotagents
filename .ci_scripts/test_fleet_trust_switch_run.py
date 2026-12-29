#!/usr/bin/env python3
"""Real-herdr launch and relaunch with --trust (R-FLEET-241 through R-FLEET-243).

The agent home is a linked worktree of a repository in the test's temporary folder, and every trust record is in
the fake user home under it.
"""

from __future__ import annotations

import json
import os
import shutil
import tomllib
import unittest
from pathlib import Path

from agent_fleet_test_support import lib
from fleet_agent_real_support import SCREENS, RealRunCase, config_text
from trust_switch_test_support import add_worktree, claude_record, codex_record, make_repo, workspaces_record

HERDR_UUID = "9d3a9b8e-9a9b-4ac7-8a8d-2f6f1d7f463a"


class SwitchRunCase(RealRunCase):
    """A fleet whose agent Coder has a linked worktree as its home."""

    def setUp(self) -> None:
        super().setUp()
        # The inert agent programs stay first on PATH; git is found after them.
        self.env["PATH"] += os.pathsep + str(Path(shutil.which("git") or "git").parent)
        self.main = make_repo(self.base / "main repo")
        self.worktree = add_worktree(self.main, self.configured_home(), "coder")
        self.old = self.base / "elsewhere"
        self.old.mkdir()

    def configured_home(self) -> Path:
        return lib("workroot").config_for(self.env, self.work, work_root=self.work).planned_home("Coder")

    def claude(self, trusted: list[Path]) -> Path:
        self.write_config(config_text("Coder", "claude"))
        return claude_record(self.home, trusted)

    def trust_lines(self) -> list[str]:
        return [line for line in self.log_lines() if " agents trust " in f" {line}"]

    def record_projects(self, path: Path) -> dict:
        return json.loads(path.read_text(encoding="utf-8"))["projects"]


class LaunchTrustTests(SwitchRunCase):
    def test_a_dry_run_shows_the_grant_and_changes_nothing(self) -> None:
        path = self.claude([self.main])
        before = path.read_bytes()
        code, out, err = self.command("agent", "launch", "Coder", "--trust", "--dry-run")
        self.assertEqual((code, err), (0, ""))
        grant = self.shown(out)["checks"]["trust_grant"]
        self.assertEqual((grant["action"], grant["home"], grant["main_checkout"]),
                         ("write", str(self.worktree), str(self.main)))
        self.assertEqual(path.read_bytes(), before)
        self.assertEqual((self.starts(), self.log_lines()), ([], []))

    def test_trust_writes_the_home_alone_logs_it_before_the_start_and_shows_it(self) -> None:
        path = self.claude([self.main])
        code, out, err = self.command("agent", "launch", "Coder", "--trust")
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(self.shown(out)["trust_grant"]["action"], "write")
        self.assertEqual(self.record_projects(path).keys(), {str(self.main), str(self.worktree)})
        self.assertEqual(self.record_projects(path)[str(self.worktree)], {"hasTrustDialogAccepted": True})
        log = self.log_lines()
        self.assertTrue(log[0].endswith(f"agents trust Coder home={self.worktree} record={path}"), log)
        self.assertIn("agents launch Coder", log[1])
        self.assertEqual(len(self.starts()), 1)
        self.assertNotIn("--trust", self.starts()[0])

    def test_a_trusted_home_is_left_alone(self) -> None:
        path = self.claude([self.main, self.worktree])
        before = path.read_bytes()
        code, out, err = self.command("agent", "launch", "Coder", "--trust")
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(self.shown(out)["trust_grant"]["action"], "already trusted")
        self.assertEqual(path.read_bytes(), before)
        self.assertEqual(self.trust_lines(), [])

    def test_an_unproven_main_checkout_refuses_before_anything_starts(self) -> None:
        path = self.claude([self.base])
        before = path.read_bytes()
        tabs = len(self.rows("tab"))
        code, out, err = self.command("agent", "launch", "Coder", "--trust")
        self.assertEqual(code, 1)
        self.assertEqual(out, "")
        for part in (f"does not trust {self.main}", "run this command again"):
            self.assertIn(part, err)
        self.assertEqual((path.read_bytes(), self.starts(), self.log_lines(), len(self.rows("tab"))),
                         (before, [], [], tabs))

    def test_a_home_outside_any_repository_is_refused(self) -> None:
        self.write_config(config_text("Implementer", "claude"))
        claude_record(self.home, [self.main])
        code, _out, err = self.command("agent", "launch", "Implementer", "--trust")
        self.assertEqual(code, 1)
        self.assertIn("yourself and run again without --trust", err)
        self.assertEqual(self.starts(), [])

    def test_a_kind_with_no_trust_step_starts_with_nothing_added(self) -> None:
        self.write_config(config_text("Coder", "pi"))
        code, out, err = self.command("agent", "launch", "Coder", "--trust")
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(self.shown(out)["trust_grant"], {"action": "none needed"})
        self.assertEqual(len(self.starts()), 1)

    def test_codex_gets_one_appended_table(self) -> None:
        self.write_config(config_text("Coder", "codex"))
        path = codex_record(self.home, f'[projects."{self.main}"]\ntrust_level = "trusted"\n')
        code, _out, err = self.command("agent", "launch", "Coder", "--trust")
        self.assertEqual((code, err), (0, ""))
        projects = tomllib.loads(path.read_text(encoding="utf-8"))["projects"]
        self.assertEqual(projects[str(self.worktree)], {"trust_level": "trusted"})
        self.assertEqual(len(self.starts()), 1)

    def test_agy_lists_the_home_and_starts(self) -> None:
        self.write_config(config_text("Coder", "agy"))
        path = workspaces_record(self.home, [self.main])
        code, _out, err = self.command("agent", "launch", "Coder", "--trust")
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(json.loads(path.read_text(encoding="utf-8"))["trustedWorkspaces"],
                         [str(self.main), str(self.worktree)])
        self.assertEqual(len(self.trust_lines()), 1)

    def test_cursor_is_refused_after_the_proof_and_nothing_is_written(self) -> None:
        self.write_config(config_text("Coder", "cursor"))
        mark = lib("trust_records").CursorMark(self.home).mark(self.main)
        mark.parent.mkdir(parents=True)
        mark.touch()
        code, _out, err = self.command("agent", "launch", "Coder", "--trust")
        self.assertEqual(code, 1)
        self.assertIn("no verified content", err)
        self.assertEqual((self.starts(), self.trust_lines()), ([], []))

    def test_grok_keeps_its_one_flag_and_the_tool_writes_nothing(self) -> None:
        self.write_config(config_text("Coder", "grok"))
        record = self.home / ".grok" / "trusted_folders.toml"
        record.parent.mkdir(parents=True)
        record.write_text(f'[folders."{self.main}"]\ntrusted = true\n', encoding="utf-8")
        code, out, err = self.command("agent", "launch", "Coder", "--trust")
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(self.shown(out)["trust_grant"]["action"], "flag")
        self.assertEqual(self.starts()[0].count("--trust"), 1)
        self.assertEqual((record.read_text(encoding="utf-8"), self.trust_lines()),
                         (f'[folders."{self.main}"]\ntrusted = true\n', []))

    def test_without_the_switch_an_untrusted_home_still_stops_at_the_dialog_and_never_writes(self) -> None:
        self.write_config(config_text("Coder", "codex"))
        path = codex_record(self.home, f'[projects."{self.main}"]\ntrust_level = "trusted"\n')
        before = path.read_bytes()
        screen = (SCREENS / "codex_trust_dialog.txt").read_text(encoding="utf-8")
        self.configure_stub("codex", screen=screen, state="blocked")
        code, out, err = self.command("agent", "launch", "Coder")
        self.assertEqual((code, err), (3, ""))
        self.assertIn("With --trust, agent launch Coder would trust this home", self.shown(out)["trust_switch"])
        self.assertEqual((path.read_bytes(), self.trust_lines()), (before, []))

    def test_needs_trust_does_not_name_the_switch_when_it_would_not_apply(self) -> None:
        self.write_config(config_text("Coder", "codex"))
        screen = (SCREENS / "codex_trust_dialog.txt").read_text(encoding="utf-8")
        self.configure_stub("codex", screen=screen, state="blocked")
        code, out, err = self.command("agent", "launch", "Coder")
        self.assertEqual((code, err), (3, ""))
        self.assertNotIn("trust_switch", self.shown(out))

    def test_an_unlisted_agy_home_names_the_switch_only_when_it_would_apply(self) -> None:
        self.write_config(config_text("Coder", "agy"))
        workspaces_record(self.home, [self.base])
        code, _out, err = self.command("agent", "launch", "Coder")
        self.assertEqual(code, 1)
        self.assertNotIn("--trust", err)
        workspaces_record(self.home, [self.main])
        code, _out, err = self.command("agent", "launch", "Coder")
        self.assertEqual(code, 1)
        self.assertIn("With --trust, agent launch Coder would trust this home", err)
        self.assertEqual(self.starts(), [])


class RelaunchTrustTests(SwitchRunCase):
    def elsewhere(self, trusted: list[Path]) -> Path:
        """Run the inert Claude program outside its configured home, with a record that trusts these folders."""
        path = self.claude(trusted)
        self.start(kind="claude", name="Coder", session=HERDR_UUID, cwd=self.old)
        return path

    def test_an_up_relaunch_writes_the_record_before_the_exit_and_logs_it_first(self) -> None:
        path = self.elsewhere([self.main])
        code, out, err = self.command("agent", "relaunch", "Coder", "--fresh", "--trust")
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(self.shown(out)["trust_grant"]["action"], "write")
        self.assertEqual(self.record_projects(path).keys(), {str(self.main), str(self.worktree)})
        log = self.log_lines()
        self.assertIn("agents trust Coder", log[0])
        self.assertIn("agents relaunch Coder", log[1])
        self.assertEqual(len(self.starts()), 2)

    def test_the_dry_run_and_a_failed_proof_leave_the_agent_up_and_the_record_alone(self) -> None:
        path = self.elsewhere([self.main])
        before = path.read_bytes()
        code, out, err = self.command("agent", "relaunch", "Coder", "--fresh", "--trust", "--dry-run")
        self.assertEqual((code, err), (0, ""))
        checks = self.shown(out)["checks"]
        self.assertEqual(checks["trust_grant"]["action"], "write")
        self.assertNotIn("trust", checks)
        claude_record(self.home, [self.base])
        before = (self.home / ".claude.json").read_bytes()
        code, _out, err = self.command("agent", "relaunch", "Coder", "--fresh", "--trust")
        self.assertEqual(code, 1)
        self.assertIn(f"does not trust {self.main}", err)
        self.assertEqual(((self.home / ".claude.json").read_bytes(), self.sends, self.log_lines()), (before, [], []))
        self.assertTrue([row for row in self.rows("agent") if row.get("agent") == "claude"])
        self.assertEqual(len(self.starts()), 1)

    def test_a_refused_home_names_the_switch_only_when_it_would_apply(self) -> None:
        self.elsewhere([self.main])
        code, _out, err = self.command("agent", "relaunch", "Coder", "--fresh")
        self.assertEqual(code, 1)
        self.assertIn("nothing was closed", err)
        self.assertIn(f"With --trust, agent relaunch Coder would trust this home, because its repository's main "
                      f"checkout {self.main} is already trusted", err)
        claude_record(self.home, [self.base])
        code, _out, err = self.command("agent", "relaunch", "Coder", "--fresh")
        self.assertEqual(code, 1)
        self.assertNotIn("--trust", err)
        self.assertEqual(self.sends, [])

    def test_an_exited_agent_relaunches_with_the_switch(self) -> None:
        path = self.claude([self.main])
        self.start(kind="claude", name="Coder", session=HERDR_UUID, cwd=self.worktree)
        code, _out, err = self.command("agent", "stop", "Coder")
        self.assertEqual((code, err), (0, ""))
        code, out, err = self.command("agent", "relaunch", "Coder", "--fresh", "--trust")
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(self.shown(out)["trust_grant"]["action"], "write")
        self.assertIn(str(self.worktree), self.record_projects(path))


if __name__ == "__main__":
    unittest.main()
