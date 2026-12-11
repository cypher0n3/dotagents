#!/usr/bin/env python3
"""Offline tests for tracked_skills.py and the checks that skip untracked skills/ entries."""

from __future__ import annotations

import contextlib
import io
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

import tracked_skills
from validate_doc_links import discover_markdown
from validate_skills import discover_skill_dirs


def write(path: Path, text: str = "x\n") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


class OutsideCloneTest(unittest.TestCase):
    """Outside a git clone every entry counts as tracked."""

    def test_everything_is_tracked(self) -> None:
        root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, root, ignore_errors=True)
        write(root / "skills/a/SKILL.md")
        self.assertIsNone(tracked_skills.tracked_names(root / "skills"))
        self.assertEqual(tracked_skills.untracked_entries(root / "skills"), [])
        self.assertEqual(discover_skill_dirs(root / "skills"), [root / "skills/a"])


@unittest.skipUnless(shutil.which("git"), "requires git")
class CloneTest(unittest.TestCase):
    """In a clone, untracked skills/ entries are skipped by every check."""

    def setUp(self) -> None:
        self.repo = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.repo, ignore_errors=True)
        self.external = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.external, ignore_errors=True)
        subprocess.run(["git", "init", "-q", str(self.repo)], check=True)
        self.skills = self.repo / "skills"
        write(self.skills / "ours/SKILL.md")
        write(self.skills / "README.md")
        subprocess.run(["git", "-C", str(self.repo), "add", "skills"], check=True)
        write(self.skills / "copied/SKILL.md")
        write(self.external / "linked/SKILL.md")
        (self.skills / "linked").symlink_to(self.external / "linked")

    def run_main(self, *args: str) -> list[str]:
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            self.assertEqual(tracked_skills.main(list(args)), 0)
        return output.getvalue().splitlines()

    def test_untracked_entries(self) -> None:
        self.assertEqual(tracked_skills.tracked_names(self.skills), {"ours", "README.md"})
        self.assertEqual(tracked_skills.untracked_entries(self.skills),
                         [self.skills / "copied", self.skills / "linked"])

    def test_command_output(self) -> None:
        self.assertEqual(self.run_main("tracked", str(self.skills)), [(self.skills / "ours").as_posix()])
        self.assertEqual(self.run_main("untracked", str(self.skills)),
                         [(self.skills / "copied").as_posix(), (self.skills / "linked").as_posix()])

    def test_roots_expand_skills_to_tracked_entries(self) -> None:
        cwd = os.getcwd()
        os.chdir(self.repo)
        self.addCleanup(os.chdir, cwd)
        self.assertEqual(self.run_main("roots", ".ci_scripts", "skills"), [".ci_scripts", "skills/ours"])

    def test_checks_skip_untracked_entries(self) -> None:
        self.assertEqual(discover_skill_dirs(self.skills), [self.skills / "ours"])
        write(self.repo / "README.md")
        expected = [self.repo / "README.md", self.skills / "README.md", self.skills / "ours/SKILL.md"]
        self.assertEqual(discover_markdown(self.repo), expected)


if __name__ == "__main__":
    unittest.main()
