#!/usr/bin/env python3
"""Regression test: a test that runs git must not touch the repository an inherited GIT_DIR names."""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from git_test_support import clean_git_env

HERE = Path(__file__).resolve().parent
GIT_TEST = "test_agent_fleet_kickoff.RepoHygieneTests.test_counts_and_over_cap_flag"


def git(repo: Path, *argv: str) -> str:
    """Run git -C repo with a scrubbed environment and return its stdout."""
    result = subprocess.run(["git", "-C", str(repo), *argv], env=clean_git_env(), check=True,
                            capture_output=True, text=True)
    return result.stdout


def snapshot(repo: Path) -> tuple[str, str, str, str]:
    """Return the refs, HEAD, bare flag, and config text of repo."""
    return (git(repo, "for-each-ref"), git(repo, "symbolic-ref", "HEAD"),
            git(repo, "config", "core.bare"), (repo / ".git" / "config").read_text(encoding="utf-8"))


class GitIsolationTests(unittest.TestCase):
    def test_inherited_git_dir_leaves_sentinel_untouched(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            sentinel = Path(tmp) / "sentinel"
            sentinel.mkdir()
            git(sentinel, "init", "-q", "-b", "main")
            git(sentinel, "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-q", "--allow-empty", "-m", "s")
            before = snapshot(sentinel)
            env = dict(os.environ, GIT_DIR=str(sentinel / ".git"), GIT_WORK_TREE=str(sentinel),
                       GIT_INDEX_FILE=str(sentinel / ".git" / "index"))
            result = subprocess.run([sys.executable, "-m", "unittest", GIT_TEST], cwd=HERE, env=env,
                                    capture_output=True, text=True, timeout=120, check=False)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(snapshot(sentinel), before)

    def test_clean_git_env_drops_git_variables_and_user_config(self) -> None:
        self.assertEqual(clean_git_env({"GIT_DIR": "x", "GIT_WORK_TREE": "y", "HOME": "h"}),
                         {"HOME": "h", "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"})


if __name__ == "__main__":
    unittest.main()
