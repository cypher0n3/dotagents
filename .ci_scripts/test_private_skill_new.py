#!/usr/bin/env python3
"""Offline tests for scripts/private_skill_new.py, the `just private-skill-new` scaffold."""

from __future__ import annotations

import contextlib
import importlib.util
import io
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from git_test_support import clean_git_env, write_strays

import validate_skills
import validate_skills_spec

REPO = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("private_skill_new", REPO / "scripts" / "private_skill_new.py")
private_skill_new = importlib.util.module_from_spec(SPEC)
sys.modules["private_skill_new"] = private_skill_new
SPEC.loader.exec_module(private_skill_new)

SAMPLE_DESCRIPTION = "Keep my private notes tidy. Use this skill when editing private notes."


class ScaffoldTest(unittest.TestCase):
    """The scaffold refuses bad or existing names, notes a tracked name, and keeps extra_python_roots right."""

    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.repo = Path(temp.name).resolve()
        (self.repo / "skills/tracked-one").mkdir(parents=True)
        self.roots = self.repo / ".ci_scripts/extra_python_roots"

    def create(self, name: str) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            status = private_skill_new.main(["--repo", str(self.repo), "--", name])
        return status, out.getvalue(), err.getvalue()

    def test_bad_names_create_nothing(self) -> None:
        for name in ("Bad", "a--b", "-a", "a_b", "a/b", "", "a\n"):
            with self.subTest(name=name):
                status, _, err = self.create(name)
                self.assertEqual(status, 1)
                self.assertIn("not a valid skill name", err)
        self.assertFalse((self.repo / "private-skills").exists())
        self.assertFalse(self.roots.exists())

    def test_create_and_refuse_to_overwrite(self) -> None:
        status, out, _ = self.create("notes-and-more")
        self.assertEqual(status, 0)
        skill = self.repo / "private-skills/notes-and-more/SKILL.md"
        text = skill.read_text(encoding="utf-8")
        self.assertTrue(text.startswith("---\nname: notes-and-more\n"))
        self.assertIn("# Notes and More\n", text)
        self.assertIn(f"created {skill}", out)
        self.assertIn("just install", out)
        self.assertEqual(self.roots.read_text(encoding="utf-8"), "private-skills\n")
        status, _, err = self.create("notes-and-more")
        self.assertEqual(status, 1)
        self.assertIn("already exists", err)
        self.assertEqual(skill.read_text(encoding="utf-8"), text)

    def test_a_folder_with_only_dropped_files_counts_as_empty(self) -> None:
        folder = self.roots.parent.parent / "private-skills/mine"
        folder.mkdir(parents=True)
        write_strays(folder)
        self.assertEqual(self.create("mine")[0], 0)
        self.assertTrue((folder / "SKILL.md").is_file())
        (folder / "SKILL.md").rename(folder / "notes.md")
        self.assertEqual(self.create("mine")[0], 1)

    def test_tracked_name_gets_a_notice(self) -> None:
        status, out, _ = self.create("tracked-one")
        self.assertEqual(status, 0)
        self.assertIn("notice: skills/tracked-one is a tracked skill; private-skills/tracked-one will override it", out)

    @unittest.skipUnless(shutil.which("git"), "requires git")
    def test_an_untracked_name_gets_no_notice(self) -> None:
        subprocess.run(["git", "init", "-q", str(self.repo)], check=True, env=clean_git_env())
        status, out, _ = self.create("tracked-one")
        self.assertEqual(status, 0)
        self.assertNotIn("notice", out)

    def test_extra_python_roots_stays_correct(self) -> None:
        self.roots.parent.mkdir(parents=True)
        self.roots.write_text("# mine\ntools", encoding="utf-8")
        self.create("first")
        self.create("second")
        self.assertEqual(self.roots.read_text(encoding="utf-8"), "# mine\ntools\nprivate-skills\n")


class SkeletonGatesTest(unittest.TestCase):
    """The shipped skeleton, with a sample description, passes the skill gates and the Markdown lint."""

    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.repo = Path(temp.name).resolve()
        shutil.copytree(REPO / "skills/docs-only-convo", self.repo / "skills/docs-only-convo")
        template = (REPO / private_skill_new.TEMPLATE).read_text(encoding="utf-8")
        self.skill = self.repo / "private-skills/sample-notes/SKILL.md"
        self.skill.parent.mkdir(parents=True)
        self.skill.write_text(private_skill_new.render(template, "sample-notes", SAMPLE_DESCRIPTION),
                              encoding="utf-8")

    def test_validate_skills_and_spec(self) -> None:
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(validate_skills.main([str(self.repo / "skills")]), 0)
            self.assertEqual(validate_skills_spec.main([str(self.repo / "skills")]), 0)
        self.assertIn(self.skill.parent, validate_skills.all_skill_dirs(self.repo / "skills")[0])

    @unittest.skipUnless(shutil.which("markdownlint-cli2") and (REPO / ".markdownlint-rules").is_dir(),
                         "requires markdownlint-cli2 and the custom rules from `just install-markdownlint`")
    def test_markdown_lint(self) -> None:
        for name in (".markdownlint.yml", ".markdownlint-cli2.jsonc"):
            shutil.copy(REPO / name, self.repo / name)
        os.symlink(REPO / ".markdownlint-rules", self.repo / ".markdownlint-rules")
        result = subprocess.run(["markdownlint-cli2", "private-skills/sample-notes/SKILL.md"], cwd=self.repo,
                                capture_output=True, text=True, check=False)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == "__main__":
    unittest.main()
