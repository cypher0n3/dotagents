"""Shared fixtures for the external-skills helper tests."""

from __future__ import annotations

import contextlib
import importlib.util
import io
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from repo_copy import isolated_environ

REPO = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("external_skills", REPO / "scripts" / "external_skills.py")
external_skills = importlib.util.module_from_spec(SPEC)
sys.modules["external_skills"] = external_skills
SPEC.loader.exec_module(external_skills)
skill_copies = external_skills.skill_copies

START, END = external_skills.exclude_block.BLOCK_START, external_skills.exclude_block.BLOCK_END


def make_skill(folder: Path, name: str, front: str | None = None) -> Path:
    """Create a skill folder whose SKILL.md names it."""
    skill = folder / name
    skill.mkdir(parents=True)
    text = front if front is not None else f"---\nname: {name}\ndescription: d\n---\n# {name}\n"
    (skill / "SKILL.md").write_text(text, encoding="utf-8")
    return skill


class TempTestCase(unittest.TestCase):
    """Gives each test a temporary root, a home, and an environment that leads nowhere else."""

    def setUp(self) -> None:
        self.root = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)
        self.home = self.root / "home"
        self.home.mkdir()
        patcher = isolated_environ(self.home)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.repo = self.root / "repo"
        (self.repo / "skills").mkdir(parents=True)


@unittest.skipUnless(shutil.which("git"), "requires git")
class CommandTestCase(TempTestCase):
    """The commands the installers run, against a real git clone."""

    def setUp(self) -> None:
        super().setUp()
        subprocess.run(["git", "init", "-q", str(self.repo)], check=True)
        make_skill(self.repo / "skills", "tracked")
        subprocess.run(["git", "-C", str(self.repo), "add", "skills"], check=True)
        self.config = self.repo / "external-skills.yaml"
        self.team = self.root / "team"
        make_skill(self.team, "tracked")
        make_skill(self.team, "review")

    def run_main(self, *args: str) -> tuple[int, str]:
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            status = external_skills.main(["--repo", str(self.repo), *args])
        return status, output.getvalue()
