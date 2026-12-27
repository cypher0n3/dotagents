"""Shared fixtures for the external-skills helper tests."""

from __future__ import annotations

import contextlib
import importlib.util
import io
import shutil
import subprocess
import sys
import unittest
from pathlib import Path

from git_test_support import git, git_env
from repo_copy import isolated_environ
from scratch_env import make_temp_dir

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
        self.root = make_temp_dir(self)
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


class Upstream:
    """A local bare git repository that stands in for a remote, with a working clone to commit in."""

    def __init__(self, root: Path) -> None:
        self.work, self.bare = root / "upstream-work", root / "upstream.git"
        self.work.mkdir(parents=True)
        subprocess.run(["git", "init", "-q", "-b", "main", str(self.work)], check=True, env=git_env())
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(self.bare)], check=True, env=git_env())
        self.url = self.bare.as_uri()

    def git(self, *args: str) -> str:
        return git(self.work, *args)

    def commit(self, message: str, *skills: str, folder: str = "skills") -> str:
        """Add a skill to the folder, commit, push main to the bare repository, and return the commit."""
        for name in skills:
            if not (self.work / folder / name).exists():
                make_skill(self.work / folder, name)
        self.git("add", "--all")
        self.git("commit", "-q", "-m", message)
        self.git("push", "-q", "--force", str(self.bare), "main")
        return self.git("rev-parse", "HEAD")
