#!/usr/bin/env python3
"""Copying an agent's memory to its home (R-FLEET-229). Every path is under a temporary folder."""

from __future__ import annotations

import unittest
from pathlib import Path
from unittest import mock

from agent_fleet_test_support import lib
from git_test_support import git
from scratch_env import make_temp_dir

memory_copy = lib("memory_copy")
session_move = lib("session_move")
FILES = {"transcripts": "~/.claude/projects/{folder}", "running": "~/.claude/sessions", "memory": "memory"}
SPEC = {"session_scope": "start_folder", "session_files": FILES}


class MemoryCase(unittest.TestCase):
    def setUp(self) -> None:
        self.base = make_temp_dir(self).resolve()
        self.user, self.old, self.new = (self.base / name for name in ("user", "old", "new"))
        for path in (self.user, self.old, self.new):
            path.mkdir()

    def store(self, folder: Path) -> Path:
        return self.user / ".claude" / "projects" / session_move.folder_slug(folder)

    def seed(self, folder: Path, **files: str) -> Path:
        memory = self.store(folder) / "memory"
        memory.mkdir(parents=True, exist_ok=True)
        for name, text in files.items():
            (memory / f"{name}.md").write_text(text, encoding="utf-8")
        return memory

    def plan(self, **options) -> object:
        return memory_copy.planned(SPEC, self.user, str(self.old), self.new, **options)


class PlannedTests(MemoryCase):
    def test_the_memory_of_the_old_folder_goes_to_the_home(self) -> None:
        source = self.seed(self.old, MEMORY="index")
        self.assertEqual(self.plan().shown(), {"from": [str(source)], "to": str(self.store(self.new) / "memory")})

    def test_nothing_is_planned_without_a_field_a_folder_or_a_source(self) -> None:
        self.assertIsNone(self.plan())
        self.seed(self.old, MEMORY="index")
        without = {"session_files": {key: value for key, value in FILES.items() if key != "memory"}}
        for spec, cwd, home in ((without, self.old, self.new), ({}, self.old, self.new), (SPEC, "", self.new),
                                (SPEC, self.old, self.old)):
            with self.subTest(spec=spec, cwd=cwd):
                self.assertIsNone(memory_copy.planned(spec, self.user, str(cwd), home))

    def test_a_home_already_linked_to_the_old_memory_needs_no_copy(self) -> None:
        source = self.seed(self.old, MEMORY="index")
        self.store(self.new).mkdir(parents=True)
        (self.store(self.new) / "memory").symlink_to(source)
        self.assertIsNone(self.plan())

    def test_memory_beside_a_transcript_from_another_folder_comes_second(self) -> None:
        first = self.seed(self.old, MEMORY="recent")
        second = self.seed(self.base / "renamed", MEMORY="older", extra="kept too")
        plan = self.plan(transcripts=second.parent)
        self.assertEqual(plan.sources, (first, second))
        result = memory_copy.run(plan)
        self.assertEqual((plan.target / "MEMORY.md").read_text(encoding="utf-8"), "recent")
        self.assertEqual((result.copied, result.kept), (2, [str(plan.target / "MEMORY.md")]))


class ProjectTests(MemoryCase):
    def test_folders_of_one_repository_share_memory_so_nothing_is_copied(self) -> None:
        git(self.old, "init", "-q", "-b", "main")
        home = self.old / "agents" / "coder"
        home.mkdir(parents=True)
        self.seed(self.old, MEMORY="index")
        self.assertIsNone(memory_copy.planned(SPEC, self.user, str(self.old), home))

    def test_a_linked_worktree_uses_the_main_checkout(self) -> None:
        git(self.old, "init", "-q", "-b", "main")
        linked = self.old / ".git" / "worktrees" / "tree"
        linked.mkdir(parents=True)
        (self.new / ".git").write_text(f"gitdir: {linked}\n", encoding="utf-8")
        (self.new / "sub").mkdir()
        self.assertEqual(memory_copy.project_root(self.new / "sub"), self.old)

    def test_a_submodule_and_an_unreadable_mark_keep_their_own_root(self) -> None:
        for content in (b"gitdir: ../old/.git/modules/new\n", b"\xff\xfe"):
            with self.subTest(content=content):
                (self.new / ".git").write_bytes(content)
                self.assertEqual(memory_copy.project_root(self.new), self.new)


class CopyTests(MemoryCase):
    def test_files_and_subfolders_are_copied_and_the_source_stays(self) -> None:
        source = self.seed(self.old, MEMORY="index")
        (source / "team").mkdir()
        (source / "team" / "fact.md").write_text("fact", encoding="utf-8")
        plan = self.plan()
        self.assertEqual(memory_copy.run(plan).shown(), {"copied": 2})
        self.assertEqual((plan.target / "team" / "fact.md").read_text(encoding="utf-8"), "fact")
        self.assertEqual((source / "MEMORY.md").read_text(encoding="utf-8"), "index")

    def test_a_different_file_is_kept_and_reported_and_an_equal_one_is_not(self) -> None:
        self.seed(self.old, MEMORY="old", same="same")
        target = self.seed(self.new, MEMORY="home", same="same")
        self.assertEqual(memory_copy.run(self.plan()).shown(), {"copied": 0, "kept": [str(target / "MEMORY.md")]})
        self.assertEqual((target / "MEMORY.md").read_text(encoding="utf-8"), "home")

    def test_a_target_that_appears_during_the_copy_is_kept(self) -> None:
        self.seed(self.old, MEMORY="old")
        with mock.patch.object(memory_copy.os, "open", side_effect=FileExistsError):
            result = memory_copy.run(self.plan())
        self.assertEqual((result.copied, len(result.kept)), (0, 1))

    def test_links_are_reported_and_not_followed(self) -> None:
        source = self.seed(self.old, MEMORY="index")
        (source / "link.md").symlink_to(self.base / "elsewhere")
        (source / "folder").symlink_to(self.new)
        result = memory_copy.run(self.plan())
        self.assertEqual((result.copied, len(result.failed)), (1, 2))

    def test_a_failed_write_leaves_no_partial_file_and_the_rest_is_copied(self) -> None:
        self.seed(self.old, bad="bad", good="good")
        real = memory_copy.os.fdopen

        def failing(descriptor, mode):
            stream = real(descriptor, mode)
            if not failing.done:
                failing.done = True
                stream = mock.MagicMock(wraps=stream)
                stream.__enter__.return_value = stream
                stream.__exit__.side_effect = lambda *_: stream.close()
                stream.write.side_effect = OSError(28, "No space left on device")
            return stream

        failing.done = False
        plan = self.plan()
        # A fake, because a full disk cannot be made on demand.
        with mock.patch.object(memory_copy.os, "fdopen", failing):
            result = memory_copy.run(plan)
        self.assertEqual(result.copied, 1)
        self.assertIn("No space left", result.failed[0])
        self.assertEqual([path.name for path in plan.target.iterdir()], ["good.md"])

    def test_an_unreadable_source_folder_is_reported(self) -> None:
        result = memory_copy.run(memory_copy.Copy((self.base / "gone",), self.new))
        self.assertEqual((result.copied, len(result.failed)), (0, 1))


if __name__ == "__main__":
    unittest.main()
