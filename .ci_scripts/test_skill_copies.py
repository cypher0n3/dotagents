#!/usr/bin/env python3
"""Offline tests for scripts/skill_copies.py, the renamed copies of external skills."""

from __future__ import annotations

import contextlib
import errno
import io
import os
import shutil
import subprocess
import unittest
from pathlib import Path
from unittest import mock

from external_skills_test_support import TempTestCase, external_skills, make_skill, skill_copies
from git_test_support import write_strays


class CopyTest(TempTestCase):
    """A renamed copy carries its new name and the installer's marker."""

    def test_copy_rewrites_name_and_marks_copy(self) -> None:
        source = make_skill(self.root / "src", "lint", "---\ndescription: d\nname: lint\n---\n# Lint\nname: body\n")
        (source / "notes.txt").write_text("n", encoding="utf-8")
        skill_copies.install_copy(self.repo / "skills", "v-lint", source)
        copy = self.repo / "skills/v-lint"
        self.assertEqual((copy / "SKILL.md").read_text(encoding="utf-8"),
                         "---\ndescription: d\nname: v-lint\n---\n# Lint\nname: body\n")
        self.assertEqual((copy / "notes.txt").read_text(encoding="utf-8"), "n")
        self.assertEqual((copy / skill_copies.COPY_MARKER).read_text(encoding="utf-8").splitlines()[:2],
                         [str(source), f"name: {copy.name}"])
        self.assertEqual(skill_copies.entry_kind(copy), "copy")
        self.assertEqual((source / "SKILL.md").read_text(encoding="utf-8").count("name: lint"), 1)

    def test_rename_inserts_a_missing_name(self) -> None:
        path = self.root / "SKILL.md"
        path.write_text("---\ndescription: d\n---\n# T\n", encoding="utf-8")
        skill_copies.rename_skill(path, "new")
        self.assertEqual(path.read_text(encoding="utf-8"), "---\nname: new\ndescription: d\n---\n# T\n")

    def test_skill_without_front_matter_is_not_copied(self) -> None:
        for text in ("# T\n", ""):
            with self.subTest(text=text):
                source = make_skill(self.root / f"src{len(text)}", "bare", text)
                with self.assertRaisesRegex(skill_copies.CopyError, "no front matter"):
                    skill_copies.install_copy(self.repo / "skills", "v-bare", source)
                self.assertEqual(sorted(path.name for path in (self.repo / "skills").iterdir()), [])

    def test_failed_refresh_keeps_the_earlier_copy(self) -> None:
        skills = self.repo / "skills"
        source = make_skill(self.root / "src", "lint")
        skill_copies.install_copy(skills, "v-lint", source)
        (source / "SKILL.md").write_bytes(b"---\nname: \xff\n---\n")
        with self.assertRaisesRegex(skill_copies.CopyError, "failed"):
            skill_copies.install_copy(skills, "v-lint", source)
        self.assertEqual(sorted(path.name for path in skills.iterdir()), ["v-lint"])
        self.assertEqual(skill_copies.entry_kind(skills / "v-lint"), "copy")
        self.assertIn("name: v-lint", (skills / "v-lint/SKILL.md").read_text(encoding="utf-8"))

    def test_read_only_folders_are_copied_refreshed_and_removed(self) -> None:
        skills = self.repo / "skills"
        source = make_skill(self.root / "src", "lint")
        (source / "refs").mkdir()
        (source / "refs/a.md").write_text("a", encoding="utf-8")
        outside = self.root / "outside"
        outside.mkdir()
        (source / "linked").symlink_to(outside)
        for folder in (source / "refs", source, outside):
            folder.chmod(0o555)
            self.addCleanup(folder.chmod, 0o755)
        for _ in range(2):
            skill_copies.install_copy(skills, "v-lint", source)
        skill_copies.remove_copy(skills, "v-lint")
        self.assertEqual(list(skills.iterdir()), [])
        self.assertEqual([path for path in (self.repo / ".cache").rglob("*") if path.is_file()], [])
        self.assertEqual(outside.stat().st_mode & 0o777, 0o555, "a linked folder is not the copy's to change")

    def test_a_failed_removal_leaves_no_partial_copy(self) -> None:
        skills = self.repo / "skills"
        skill_copies.install_copy(skills, "v-lint", make_skill(self.root / "src", "lint"))
        with mock.patch.object(Path, "rename", side_effect=OSError("busy")), \
                self.assertRaisesRegex(skill_copies.CopyError, "busy"):
            skill_copies.remove_copy(skills, "v-lint")
        self.assertTrue(skill_copies.is_untouched(skills / "v-lint"))

        def partial(path: Path, **_options: object) -> None:
            """Delete one file and stop, like an interrupted removal."""
            for found in Path(path).rglob("SKILL.md"):
                found.unlink()

        with mock.patch.object(skill_copies.shutil, "rmtree", side_effect=partial):
            skill_copies.remove_copy(skills, "v-lint")
        self.assertEqual(list(skills.iterdir()), [])

    def test_a_refresh_that_cannot_be_swapped_in_puts_the_earlier_copy_back(self) -> None:
        skills = self.repo / "skills"
        source = make_skill(self.root / "src", "lint")
        skill_copies.install_copy(skills, "v-lint", source)
        (source / "new.md").write_text("n", encoding="utf-8")
        rename = Path.rename

        def fail_for_the_new_copy(path: Path, target: Path) -> Path:
            if path.name == "new":
                raise OSError("busy")
            return rename(path, target)

        with mock.patch.object(Path, "rename", autospec=True, side_effect=fail_for_the_new_copy), \
                self.assertRaisesRegex(skill_copies.CopyError, "busy"):
            skill_copies.install_copy(skills, "v-lint", source)
        self.assertTrue(skill_copies.is_untouched(skills / "v-lint"))
        self.assertFalse((skills / "v-lint/new.md").exists())

    def test_a_cache_on_another_filesystem_is_named_and_left_empty(self) -> None:
        skills = self.repo / "skills"
        source = make_skill(self.root / "src", "lint")
        error = OSError(errno.EXDEV, "Invalid cross-device link")
        skill_copies.install_copy(skills, "v-lint", source)
        with mock.patch.object(Path, "rename", side_effect=error):
            for act in (lambda: skill_copies.install_copy(skills, "v-new", source),
                        lambda: skill_copies.install_copy(skills, "v-lint", source),
                        lambda: skill_copies.remove_copy(skills, "v-lint")):
                with self.assertRaisesRegex(skill_copies.CopyError, "must be on the same filesystem as skills/$"):
                    act()
        self.assertTrue(skill_copies.is_untouched(skills / "v-lint"))
        self.assertEqual(list((self.repo / ".cache/external-skills").iterdir()), [])

    def test_files_that_systems_drop_are_neither_copied_nor_an_edit(self) -> None:
        skills = self.repo / "skills"
        source = make_skill(self.root / "src", "lint")
        (source / "refs").mkdir()
        write_strays(source, source / "refs")
        skill_copies.install_copy(skills, "v-lint", source)
        copy = skills / "v-lint"
        self.assertEqual(sorted(path.name for path in copy.rglob("*")), [skill_copies.COPY_MARKER, "SKILL.md", "refs"])
        write_strays(copy, copy / "refs")
        self.assertTrue(skill_copies.is_untouched(copy))

    def test_other_files_and_folders_or_links_with_such_names_are_edits(self) -> None:
        copy = self.repo / "skills/v-lint"
        skill_copies.install_copy(copy.parent, copy.name, make_skill(self.root / "src", "lint"))
        for name in ("notes.md", "xthumbs.db", "tmp"):
            with self.subTest(name=name):
                (copy / name).write_bytes(b"x")
                self.assertFalse(skill_copies.is_untouched(copy))
                (copy / name).unlink()
        for name in (".DS_Store", "drafts.tmp"):
            with self.subTest(name=name):
                (copy / name).mkdir()
                (copy / name / "a.md").write_text("a", encoding="utf-8")
                self.assertFalse(skill_copies.is_untouched(copy))
                shutil.rmtree(copy / name)
                (copy / name).symlink_to("SKILL.md")
                self.assertFalse(skill_copies.is_untouched(copy))
                (copy / name).unlink()
        self.assertTrue(skill_copies.is_untouched(copy))

    def test_a_folder_with_such_a_name_is_copied(self) -> None:
        source = make_skill(self.root / "src", "lint")
        (source / "drafts.tmp").mkdir()
        (source / "drafts.tmp/a.md").write_text("a", encoding="utf-8")
        (source / "link.tmp").symlink_to("SKILL.md")
        skill_copies.install_copy(self.repo / "skills", "v-lint", source)
        self.assertTrue((self.repo / "skills/v-lint/drafts.tmp/a.md").is_file())
        self.assertTrue((self.repo / "skills/v-lint/link.tmp").is_symlink())

    def test_files_that_systems_drop_are_no_entries_and_leave_a_folder_empty(self) -> None:
        make_skill(self.root / "src", "lint")
        (self.repo / "skills/gone").mkdir()
        write_strays(self.root / "src", self.repo / "skills", self.repo / "skills/gone")
        self.repo.joinpath("external-skills.yaml").write_text(
            f"schema: 1\nsources:\n  - name: s\n    path: {self.root / 'src'}\n", encoding="utf-8")
        subprocess.run(["git", "init", "-q", str(self.repo)], check=True)
        lines, status = external_skills.build_plan(self.repo)
        self.assertEqual((lines, status), ([f"link\tlint\t{self.root / 'src/lint'}", "leftover\tgone"], 0))

    def test_an_interrupted_copy_leaves_nothing_in_skills(self) -> None:
        skills = self.repo / "skills"
        source = make_skill(self.root / "src", "lint")
        seen: list[list[Path]] = []

        def interrupted(*_args: object) -> None:
            seen.append(list(skills.iterdir()))
            raise KeyboardInterrupt

        with mock.patch.object(skill_copies, "rename_skill", side_effect=interrupted), \
                self.assertRaises(KeyboardInterrupt):
            skill_copies.install_copy(skills, "v-lint", source)
        self.assertEqual(seen, [[]])

    def test_a_linked_skill_file_is_not_written_through(self) -> None:
        source = make_skill(self.root / "src", "x")
        original = source / "SKILL.md"
        shared = self.root / "shared.md"
        original.rename(shared)
        original.symlink_to(shared)
        before = shared.read_text(encoding="utf-8")
        skill_copies.install_copy(self.repo / "skills", "p-x", source)
        self.assertEqual(shared.read_text(encoding="utf-8"), before)
        self.assertIn("name: p-x", (self.repo / "skills/p-x/SKILL.md").read_text(encoding="utf-8"))

    def test_refresh_replaces_the_copy(self) -> None:
        skills = self.repo / "skills"
        source = make_skill(self.root / "src", "lint")
        (source / "stale.md").write_text("s", encoding="utf-8")
        skill_copies.install_copy(skills, "v-lint", source)
        (source / "stale.md").unlink()
        (source / "new.md").write_text("n", encoding="utf-8")
        skill_copies.install_copy(skills, "v-lint", source)
        self.assertEqual(sorted(path.name for path in skills.iterdir()), ["v-lint"])
        self.assertEqual(sorted(path.name for path in (skills / "v-lint").iterdir()),
                         [skill_copies.COPY_MARKER, "SKILL.md", "new.md"])

    def test_copy_refuses_to_replace_what_it_did_not_make(self) -> None:
        source = make_skill(self.root / "src", "lint")
        (self.repo / "skills/v-lint").mkdir()
        with self.assertRaisesRegex(skill_copies.CopyError, "not an installer-made copy"):
            skill_copies.install_copy(self.repo / "skills", "v-lint", source)

    def test_remove_deletes_a_copy_without_following_links(self) -> None:
        skills = self.repo / "skills"
        outside = make_skill(self.root / "outside", "kept")
        source = make_skill(self.root / "src", "lint")
        (source / "link").symlink_to(outside, target_is_directory=True)
        skill_copies.install_copy(skills, "v-lint", source)
        self.assertTrue((skills / "v-lint/link").is_symlink())
        skill_copies.remove_copy(skills, "v-lint")
        self.assertFalse(os.path.lexists(skills / "v-lint"))
        self.assertTrue((outside / "SKILL.md").is_file())

    def test_remove_refuses_anything_but_a_copy(self) -> None:
        skills = self.repo / "skills"
        (skills / "mine").mkdir()
        (skills / "link").symlink_to(self.root, target_is_directory=True)
        for name in ("mine", "link", "missing"):
            with self.subTest(name=name), self.assertRaisesRegex(skill_copies.CopyError, "not an installer-made"):
                skill_copies.remove_copy(skills, name)
        self.assertTrue((skills / "mine").is_dir())

    def test_entry_kinds(self) -> None:
        skills = self.repo / "skills"
        self.assertEqual(skill_copies.entry_kind(skills / "none"), "missing")
        (skills / "dangling").symlink_to(self.root / "nowhere")
        self.assertEqual(skill_copies.entry_kind(skills / "dangling"), "link")
        (skills / "real").mkdir()
        self.assertEqual(skill_copies.entry_kind(skills / "real"), "other")

    def installed_with_strays(self) -> tuple[Path, Path]:
        """Return a source and its copy, with an old stray file at the copy's root and in refs/."""
        source = make_skill(self.root / "src", "lint")
        (source / "refs").mkdir()
        (source / "refs/a.md").write_text("a", encoding="utf-8")
        copy = self.repo / "skills/v-lint"
        skill_copies.install_copy(copy.parent, copy.name, source)
        for folder in (copy, copy / "refs"):
            (folder / ".DS_Store").write_bytes(folder.name.encode())
            os.utime(folder / ".DS_Store", (1000, 1000))
        return source, copy

    def assert_strays(self, copy: Path) -> None:
        for folder in (copy, copy / "refs"):
            self.assertEqual((folder / ".DS_Store").read_bytes(), folder.name.encode())
            self.assertEqual((folder / ".DS_Store").stat().st_mtime, 1000)

    def test_an_update_keeps_stray_files_also_where_the_folder_is_gone(self) -> None:
        source, copy = self.installed_with_strays()
        shutil.rmtree(source / "refs")
        for _ in range(2):
            skill_copies.install_copy(copy.parent, copy.name, source)
            self.assertEqual(sorted(path.name for path in (copy / "refs").iterdir()), [".DS_Store"])
            self.assert_strays(copy)
            self.assertTrue(skill_copies.is_untouched(copy))

    def test_a_stray_file_without_a_place_is_kept_elsewhere(self) -> None:
        source, copy = self.installed_with_strays()
        shutil.rmtree(source / "refs")
        (source / "refs").write_text("a file now", encoding="utf-8")
        (source / ".DS_Store").mkdir()
        (source / ".DS_Store/real.md").write_text("r", encoding="utf-8")
        with contextlib.redirect_stderr(io.StringIO()) as stderr:
            skill_copies.install_copy(copy.parent, copy.name, source)
        self.assertIn(str(self.repo / ".cache/kept-files/v-lint."), stderr.getvalue())
        kept = sorted(path.read_bytes() for path in (self.repo / ".cache/kept-files").rglob("*") if path.is_file())
        self.assertEqual(kept, [b"refs", b"v-lint"])
        self.assertTrue((copy / "refs").is_file() and (copy / ".DS_Store/real.md").is_file())

    def test_removal_leaves_only_stray_files_and_reinstall_goes_over_them(self) -> None:
        source, copy = self.installed_with_strays()
        (copy / "refs/__pycache__").mkdir()
        (copy / "refs/__pycache__/x.pyc").write_bytes(b"x")
        skill_copies.remove_copy(copy.parent, copy.name)
        self.assertEqual(sorted(path.relative_to(copy).as_posix() for path in copy.rglob("*")),
                         [".DS_Store", "refs", "refs/.DS_Store"])
        self.assert_strays(copy)
        self.assertEqual(skill_copies.entry_kind(copy), "missing")
        skill_copies.install_copy(copy.parent, copy.name, source)
        self.assert_strays(copy)
        self.assertTrue(skill_copies.is_untouched(copy))

    def test_a_failed_swap_loses_no_stray_file(self) -> None:
        source, copy = self.installed_with_strays()
        rename = Path.rename

        def fail_for_the_new_copy(path: Path, target: Path) -> Path:
            if path.name == "new":
                raise OSError("busy")
            return rename(path, target)

        for act in (lambda: skill_copies.install_copy(copy.parent, copy.name, source),
                    lambda: skill_copies.remove_copy(copy.parent, copy.name)):
            with mock.patch.object(Path, "rename", autospec=True, side_effect=fail_for_the_new_copy), \
                    self.assertRaisesRegex(skill_copies.CopyError, "busy"):
                act()
            self.assertTrue(skill_copies.is_untouched(copy))
            self.assert_strays(copy)

    def test_make_way_moves_only_a_folder_of_stray_files(self) -> None:
        _, copy = self.installed_with_strays()
        with self.assertRaisesRegex(skill_copies.CopyError, "not replaced"):
            skill_copies.make_way(copy.parent, copy.name)
        skill_copies.remove_copy(copy.parent, copy.name)
        with contextlib.redirect_stderr(io.StringIO()):
            skill_copies.make_way(copy.parent, copy.name)
        self.assertFalse(copy.exists())
        self.assertEqual(len(list((self.repo / ".cache/kept-files").rglob(".DS_Store"))), 2)

    def test_files_left_out_of_a_copy_are_named_on_one_line(self) -> None:
        source = make_skill(self.root / "src", "lint")
        (source / "refs").mkdir()
        (source / "refs/page.tmp").write_bytes(b"x")
        (source / "old.bak").write_bytes(b"x")
        with contextlib.redirect_stderr(io.StringIO()) as stderr:
            skill_copies.install_copy(self.repo / "skills", "v-lint", source)
        self.assertEqual(stderr.getvalue(), f"  note: not copied from {source}: old.bak, refs/page.tmp\n")


if __name__ == "__main__":
    unittest.main()
