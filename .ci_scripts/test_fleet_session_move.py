#!/usr/bin/env python3
"""Moving a session filed by start folder to the agent's home (spec: fleet-config.md, Relaunch Into the
Configured Home). Every path is under a temporary folder; the real ~/.claude is never read or written."""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from agent_fleet_test_support import lib

kinds = lib("kinds")
errors = lib("errors")
session_move = lib("session_move")
UUID = "551621dd-7cba-4094-8894-0ae0adc7c7fa"
FILES = {"transcripts": "~/.claude/projects/{folder}", "running": "~/.claude/sessions"}
SPEC = {"session_scope": "start_folder", "session_files": FILES}


class Tree(unittest.TestCase):
    """A fake user home, a fake old pane folder, and a fake agent home under one temporary folder."""

    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory(prefix="move-")
        self.addCleanup(folder.cleanup)
        base = Path(folder.name).resolve()
        self.user = base / "user"
        self.old = base / "repo_root"
        self.new = base / "agents" / "Coder.home"
        for path in (self.user, self.old, self.new):
            path.mkdir(parents=True)

    def store(self, folder: Path) -> Path:
        return self.user / ".claude" / "projects" / session_move.folder_slug(folder)

    def seed(self, *, with_folder: bool = True) -> None:
        source = self.store(self.old)
        source.mkdir(parents=True)
        (source / f"{UUID}.jsonl").write_text("transcript\n", encoding="utf-8")
        if with_folder:
            (source / UUID).mkdir()
            (source / UUID / "tool.txt").write_text("result\n", encoding="utf-8")

    def plan(self) -> object:
        return session_move.planned(SPEC, str(self.old), self.new, name="Coder")


class SlugTests(Tree):
    def test_each_character_other_than_a_letter_or_digit_becomes_one_hyphen(self) -> None:
        self.assertEqual(session_move.folder_slug(Path("/Users/me/.agents/a_b c")), "-Users-me--agents-a-b-c")

    def test_the_slug_uses_the_resolved_folder(self) -> None:
        link = self.old.parent / "alias"
        link.symlink_to(self.old)
        self.assertEqual(session_move.folder_slug(link), session_move.folder_slug(self.old))


class PlannedTests(Tree):
    def test_a_start_folder_kind_in_another_folder_plans_a_move(self) -> None:
        move = self.plan()
        self.assertEqual((move.old, move.new), (self.old, self.new))

    def test_no_move_in_the_home_for_a_global_kind_or_without_a_cwd(self) -> None:
        self.assertIsNone(session_move.planned(SPEC, str(self.new), self.new, name="Coder"))
        self.assertIsNone(session_move.planned({"session_scope": "global"}, str(self.old), self.new, name="Coder"))
        self.assertIsNone(session_move.planned({}, str(self.old), self.new, name="Coder"))
        self.assertIsNone(session_move.planned(SPEC, "", self.new, name="Coder"))

    def test_a_start_folder_kind_without_session_files_refuses_before_the_exit(self) -> None:
        with self.assertRaises(errors.FleetError) as caught:
            session_move.planned({"session_scope": "start_folder"}, str(self.old), self.new, name="Coder")
        text = str(caught.exception)
        for part in ("nothing was closed", "agent relaunch Coder --fresh", str(self.old)):
            self.assertIn(part, text)


class MoveTests(Tree):
    def test_the_transcript_and_its_folder_move_to_the_home_folder(self) -> None:
        self.seed()
        moved = session_move.move(self.plan(), self.user, UUID, name="Coder")
        self.assertEqual(moved, (self.store(self.old), self.store(self.new)))
        self.assertEqual((self.store(self.new) / f"{UUID}.jsonl").read_text(encoding="utf-8"), "transcript\n")
        self.assertTrue((self.store(self.new) / UUID / "tool.txt").is_file())
        self.assertFalse((self.store(self.old) / f"{UUID}.jsonl").exists())
        self.assertFalse((self.store(self.old) / UUID).exists())

    def test_a_transcript_without_a_folder_moves_alone(self) -> None:
        self.seed(with_folder=False)
        session_move.move(self.plan(), self.user, UUID, name="Coder")
        self.assertTrue((self.store(self.new) / f"{UUID}.jsonl").is_file())
        self.assertFalse((self.store(self.new) / UUID).exists())

    def test_an_existing_target_file_or_folder_is_never_overwritten(self) -> None:
        for existing in (f"{UUID}.jsonl", UUID):
            with self.subTest(existing=existing):
                self.setUp()
                self.seed()
                target = self.store(self.new) / existing
                target.parent.mkdir(parents=True)
                if existing.endswith(".jsonl"):
                    target.write_text("keep\n", encoding="utf-8")
                else:
                    target.mkdir()
                with self.assertRaises(errors.FleetError) as caught:
                    session_move.move(self.plan(), self.user, UUID, name="Coder")
                self.assertIn(str(target), str(caught.exception))
                self.assertIn("agent relaunch Coder", str(caught.exception))
                self.assertTrue((self.store(self.old) / f"{UUID}.jsonl").is_file())
                if existing.endswith(".jsonl"):
                    self.assertEqual(target.read_text(encoding="utf-8"), "keep\n")

    def test_a_missing_source_refuses_and_names_the_folder(self) -> None:
        with self.assertRaises(errors.FleetError) as caught:
            session_move.move(self.plan(), self.user, UUID, name="Coder")
        self.assertIn(str(self.store(self.old) / f"{UUID}.jsonl"), str(caught.exception))
        self.assertFalse(self.store(self.new).exists())

    def test_an_id_that_is_not_a_uuid_is_refused_before_any_path_is_built(self) -> None:
        self.seed()
        for bad in ("../x", "", f"{UUID}/..", "abc"):
            with self.subTest(bad=bad), self.assertRaises(errors.FleetError):
                session_move.move(self.plan(), self.user, bad, name="Coder")
        self.assertTrue((self.store(self.old) / f"{UUID}.jsonl").is_file())

    def test_a_failed_folder_rename_puts_the_transcript_back(self) -> None:
        self.seed()
        real = os.rename

        def failing(source, target) -> None:
            if Path(source).name == UUID:
                raise OSError("busy")
            real(source, target)

        with mock.patch.object(session_move.os, "rename", failing), self.assertRaises(errors.FleetError):
            session_move.move(self.plan(), self.user, UUID, name="Coder")
        self.assertTrue((self.store(self.old) / f"{UUID}.jsonl").is_file())
        self.assertFalse((self.store(self.new) / f"{UUID}.jsonl").exists())


class RunningTests(Tree):
    def record(self, name: str, body: object) -> None:
        folder = self.user / ".claude" / "sessions"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / name).write_text(body if isinstance(body, str) else json.dumps(body), encoding="utf-8")

    def running(self) -> bool:
        return session_move.running_here(FILES, self.user, self.new, UUID)

    def test_a_record_of_this_session_in_the_home_confirms_the_resume(self) -> None:
        self.record("1.json", {"sessionId": UUID, "cwd": str(self.new)})
        self.assertTrue(self.running())

    def test_another_session_another_folder_or_no_record_is_not_a_resume(self) -> None:
        self.assertFalse(self.running())
        self.record("1.json", {"sessionId": "960273c2-49c0-4e42-9b22-da8362921208", "cwd": str(self.new)})
        self.record("2.json", {"sessionId": UUID, "cwd": str(self.old)})
        self.record("3.json", "not json")
        self.record("4.json", ["a list"])
        self.assertFalse(self.running())


class KindDataTests(unittest.TestCase):
    def test_shipped_kinds_record_their_session_scope(self) -> None:
        loaded = kinds.load_kinds(None)
        self.assertEqual(loaded["claude"]["session_scope"], "start_folder")
        self.assertEqual(loaded["claude"]["session_files"], FILES)
        self.assertIn("2026-12-19", loaded["claude"]["notes"])
        self.assertEqual(loaded["codex"]["session_scope"], "global")
        self.assertIn("unverified", loaded["codex"]["notes"])
        self.assertEqual(loaded["grok"]["session_scope"], "start_folder")
        self.assertNotIn("session_files", loaded["grok"])

    def test_the_schema_refuses_an_unknown_scope_or_incomplete_files(self) -> None:
        for override in ({"session_scope": "anywhere"}, {"session_files": {"transcripts": "x"}}):
            with self.subTest(override=override), self.assertRaises(errors.FleetError):
                kinds.load_kinds({"claude": override})


if __name__ == "__main__":
    unittest.main()
