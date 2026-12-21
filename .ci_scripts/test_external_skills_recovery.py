#!/usr/bin/env python3
"""Offline tests for how scripts/external_skills.py records, recognizes, and names its own entries."""

from __future__ import annotations

import contextlib
import io
import os
import shutil
import unittest
from pathlib import Path
from unittest import mock

from external_skills_test_support import CommandTestCase, external_skills, make_skill


class RecoveryTest(CommandTestCase):
    """An interrupted install or a moved clone loses no entry, and no name can forge one."""

    def entry_after_interruption(self) -> Path:
        """Configure one linked skill and stop after recording and linking, before the final write-block."""
        self.config.write_text(f"schema: 1\nsources:\n  - name: team\n    path: {self.team}\n"
                               "    exclude: [tracked]\n", encoding="utf-8")
        status, output = self.run_main("plan", "--record")
        self.assertEqual((status, output), (0, f"link\treview\t{self.team / 'review'}\n"))
        link = self.repo / "skills/review"
        link.symlink_to(self.team / "review")
        return link

    def test_planned_entries_are_recorded_before_they_are_made(self) -> None:
        self.entry_after_interruption()
        self.config.unlink()
        self.assertEqual(self.run_main("plan"), (0, "remove\treview\tlink\n"))

    def test_an_interrupted_relink_is_still_the_installers(self) -> None:
        link = self.entry_after_interruption()
        self.run_main("write-block", "--", "review")
        other = self.root / "other"
        make_skill(other, "review")
        self.config.write_text(f"schema: 1\nsources:\n  - name: o\n    path: {other}\n", encoding="utf-8")
        self.run_main("plan", "--record")
        self.config.unlink()
        for target in (self.team / "review", other / "review"):
            link.unlink()
            link.symlink_to(target)
            self.assertEqual(self.run_main("plan"), (0, "remove\treview\tlink\n"))

    def test_record_failure_is_a_warning(self) -> None:
        self.config.write_text(f"schema: 1\nsources:\n  - name: team\n    path: {self.team}\n", encoding="utf-8")
        with mock.patch.object(external_skills.exclude_block, "write_text", side_effect=OSError("read-only")):
            status, output = self.run_main("plan", "--record")
            self.assertEqual(status, 0)
            self.assertIn("warn\tcould not record", output)
            stderr = io.StringIO()
            with contextlib.redirect_stderr(stderr):
                self.assertEqual(self.run_main("write-block", "--", "review")[0], 1)
            self.assertIn("read-only", stderr.getvalue())

    def copied(self) -> Path:
        """Install one renamed copy and record it."""
        self.config.write_text(f"schema: 1\nsources:\n  - name: team\n    path: {self.team}\n"
                               "    prefix: t-\n    exclude: [review]\n", encoding="utf-8")
        self.assertIn("copy\tt-tracked\t", self.run_main("plan", "--record")[1])
        self.assertEqual(self.run_main("copy", "--", "t-tracked", str(self.team / "tracked"))[0], 0)
        self.run_main("write-block", "--", "t-tracked")
        return self.repo / "skills/t-tracked"

    def assert_left_alone(self, copy: Path) -> None:
        """No plan removes or refreshes the copy, with or without its source."""
        for _ in range(2):
            lines = self.run_main("plan", "--record")[1].splitlines()
            self.assertFalse([line for line in lines if line.startswith((f"remove\t{copy.name}\t",
                                                                         f"copy\t{copy.name}\t"))], lines)
            self.assertTrue([line for line in lines if line.startswith("warn\t") and str(copy) in line], lines)
            self.run_main("refresh-block")
            self.config.unlink(missing_ok=True)

    def assert_commands_refuse(self, copy: Path) -> None:
        with contextlib.redirect_stderr(io.StringIO()) as stderr:
            self.assertEqual(self.run_main("remove", "--", copy.name)[0], 1)
            self.assertEqual(self.run_main("copy", "--", copy.name, str(self.team / "tracked"))[0], 1)
        self.assertIn("not removed", stderr.getvalue())

    def test_a_folder_copied_or_moved_from_an_installed_copy_is_the_users(self) -> None:
        copy = self.copied()
        for make in (shutil.copytree, shutil.move):
            with self.subTest(make=make.__name__):
                own = self.repo / "skills" / f"own-{make.__name__}"
                make(copy, own)
                self.assert_left_alone(own)
                self.assert_commands_refuse(own)

    def test_an_edited_copy_is_neither_refreshed_nor_removed(self) -> None:
        def edit(copy: Path) -> None:
            (copy / "SKILL.md").write_text("my work\n", encoding="utf-8")

        def add(copy: Path) -> None:
            (copy / "notes").mkdir()
            (copy / "notes/mine.md").write_text("my work\n", encoding="utf-8")

        def delete(copy: Path) -> None:
            (copy / "SKILL.md").unlink()

        def relink(copy: Path) -> None:
            (copy / "link").symlink_to("elsewhere")

        for change in (edit, add, delete, relink):
            with self.subTest(change=change.__name__):
                shutil.rmtree(self.repo / "skills/t-tracked", ignore_errors=True)
                copy = self.copied()
                change(copy)
                self.assert_left_alone(copy)
                self.assert_commands_refuse(copy)

    def test_running_a_copys_scripts_is_no_edit(self) -> None:
        copy = self.copied()
        (copy / "__pycache__").mkdir()
        (copy / "__pycache__/x.pyc").write_bytes(b"x")
        self.config.unlink()
        self.assertEqual(self.run_main("plan"), (0, "remove\tt-tracked\tcopy\n"))
        (copy / "__pycache__/notes.md").write_text("my work\n", encoding="utf-8")
        self.assert_left_alone(copy)

    def test_an_unrecorded_copy_is_taken_back_only_while_its_name_and_contents_match(self) -> None:
        copy = self.copied()
        stray = copy / "notes.md"
        stray.write_bytes(b"x")
        self.run_main("write-block", "--")
        self.assertNotIn("copy\tt-tracked\t", self.run_main("plan")[1])
        stray.unlink()
        self.assertIn("copy\tt-tracked\t", self.run_main("plan")[1])
        # Moved away it is the user's; moved back unedited it is provably the installer's again.
        away = copy.rename(copy.parent / "away")
        self.assertNotIn("\taway\tcopy", self.run_main("plan")[1])
        away.rename(copy)
        self.config.unlink()
        self.assertEqual(self.run_main("plan"), (0, "remove\tt-tracked\tcopy\n"))

    def test_a_vanished_worktrees_record_claims_nothing_here(self) -> None:
        link = self.repo / "skills/review"
        link.symlink_to(self.team / "review")
        exclude = self.repo / ".git/info/exclude"
        block = external_skills.exclude_block
        installed = block.Section({"review": str(self.team / "review")}, [])
        for others in (["review"], ["unrelated"]):
            with self.subTest(others=others):
                text = block.updated_text("", str(self.repo), block.Section({}, others), [])
                text = block.updated_text(text, str(self.root), installed, [])
                exclude.write_text(text.replace(f"checkout: {self.root}\n", f"checkout: {self.root / 'gone'}\n"),
                                   encoding="utf-8")
                self.assertIn(str(self.root / "gone"), block.parse(block.read_text(exclude), []).sections)
                self.assertNotIn("remove\t", self.run_main("plan")[1])

    def test_a_private_link_needs_no_record(self) -> None:
        (self.repo / "skills/mine").symlink_to(self.repo / "private-skills/mine")
        (self.repo / "skills/elsewhere").symlink_to(self.repo / "private-skills/mine")
        lines = self.run_main("plan")[1].splitlines()
        self.assertIn("remove\tmine\tlink", lines)
        self.assertFalse([line for line in lines if line.startswith("remove\telsewhere")])

    def test_a_moved_clone_keeps_its_entries(self) -> None:
        link = self.entry_after_interruption()
        (self.repo / "skills/other").symlink_to(self.team)
        self.run_main("write-block", "--", "review", "other")
        moved = self.root / "moved"
        self.repo.rename(moved)
        self.repo, self.config = moved, moved / "external-skills.yaml"
        (moved / "skills/other").unlink()
        (moved / "skills/other").symlink_to(self.root)
        self.assertEqual(self.run_main("plan")[1].splitlines()[-1], f"ok\treview\t{self.team / 'review'}")
        self.config.unlink()
        lines = self.run_main("plan")[1].splitlines()
        self.assertIn("remove\treview\tlink", lines)
        self.assertNotIn("remove\tother\tlink", lines)
        self.assertFalse(link.exists())

    def test_an_earlier_copy_left_by_a_killed_install_is_named_and_kept(self) -> None:
        left = [self.repo / ".cache" / path for path in ("private-skills/.x.abc.old", "external-skills/t-x.abc.old")]
        for folder in left:
            folder.mkdir(parents=True)
        lines = self.run_main("plan")[1].splitlines()
        for folder in left:
            self.assertEqual([line for line in lines if str(folder) in line],
                             [f"warn\tan interrupted install left an earlier copy in {folder}; delete it if you do not"
                              " need it"])
            self.assertTrue(folder.is_dir())

    def test_names_after_the_separator_are_never_options(self) -> None:
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(self.run_main("remove", "--", "-foo")[0], 1)
            self.assertEqual(self.run_main("write-block", "--dry-run", "--")[0], 0)

    def test_plan_lines_cannot_be_forged(self) -> None:
        weird = "x\nremove\tREADME.md\tlink"
        (self.repo / "skills" / weird).symlink_to(self.team)
        # A name that is not UTF-8; APFS refuses one, and the name above still covers the escaping there.
        with contextlib.suppress(OSError):
            os.symlink(self.team, os.fsencode(self.repo / "skills") + b"/caf\xe9")
        lines = self.run_main("plan", "--record")[1].splitlines()
        self.assertEqual({line.split("\t")[0] for line in lines}, {"skip"})
        self.run_main("write-block", "--")
        text = (self.repo / ".git/info/exclude").read_text(encoding="utf-8", errors="surrogateescape")
        self.assertNotIn("\nremove", text)


if __name__ == "__main__":
    unittest.main()
