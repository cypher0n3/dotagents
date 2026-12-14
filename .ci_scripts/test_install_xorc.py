#!/usr/bin/env python3
"""Bash installer tests for exposing a clone outside ~/.agents to Xorc."""

from __future__ import annotations

import os
import shutil
import subprocess
import unittest
from pathlib import Path
from unittest import mock

from git_test_support import clean_git_env
from install_test_support import LinkTestCase
from repo_copy import xorc_cases


class InstallXorcTest(LinkTestCase):
    """Xorc reads ~/.agents only, so a clone elsewhere is linked there when Xorc is installed."""

    def setUp(self) -> None:
        super().setUp()
        self.agents_home = self.home / ".agents"
        # This repository's own rules, which Xorc must never load as global instructions.
        (self.repo / "AGENTS.override.md").write_text("Repository rules\n", encoding="utf-8")

    def install_xorc(self) -> None:
        (self.home / ".config/xorc").mkdir(parents=True, exist_ok=True)

    def test_clone_elsewhere_is_linked_into_agents_home(self) -> None:
        self.install_xorc()
        self.install()
        self.assertEqual((self.agents_home / "AGENTS.md").resolve(), (self.repo / "AGENTS.md").resolve())
        skills = self.agents_home / "skills"
        self.assertTrue(skills.is_dir() and not skills.is_symlink())
        for name in ("alpha", "beta"):
            self.assertEqual((skills / name).resolve(), (self.skills / name).resolve())
        # agent_sources/ is one directory link, so Xorc's /model writes land in the clone.
        sources = self.agents_home / "agent_sources"
        self.assertTrue(sources.is_symlink())
        self.assertEqual(sources.resolve(), (self.repo / "agent_sources").resolve())
        self.assertFalse((self.agents_home / "AGENTS.override.md").exists())

        result = self.install()
        self.assertNotIn("linked: ", result.stdout.replace("already linked", ""))

    def test_the_configuration_folder_is_found_as_xorc_finds_it(self) -> None:
        without_python = {"PATH": str(self.tools_without_python())}
        for environ, expected in xorc_cases(self.home):
            for extra in ({}, without_python):
                with self.subTest(environ=environ, python=not extra):
                    result = self.install_with({**environ, **extra})
                    if expected is None:
                        self.assertIn("skip: XORC_ROOT is not an absolute path", result.stdout)
                    else:
                        self.assertIn(f"skip: Xorc configuration not found at {expected}\n", result.stdout)
        self.assertFalse(self.agents_home.exists())

    def test_links_land_in_the_xorc_roots_config_folder(self) -> None:
        private = self.repo / "private-skills/alpha"
        private.mkdir(parents=True)
        (private / "SKILL.md").write_text("---\nname: alpha\n---\n", encoding="utf-8")
        subprocess.run(["git", "init", "-q", str(self.repo)], check=True, env=clean_git_env(self.env))
        subprocess.run(["git", "-C", str(self.repo), "add", "skills"], check=True, env=clean_git_env(self.env))
        root = self.home / "root"
        (root / "config").mkdir(parents=True)
        self.install_with({"XORC_ROOT": str(root)})
        self.assertEqual((root / "config/skills/alpha").resolve(), private.resolve())
        self.assertFalse((root / "skills").exists())
        self.assertEqual((self.agents_home / "skills/alpha").resolve(), private.resolve())

    def install_with(self, environ: dict[str, str]) -> subprocess.CompletedProcess:
        """Run the installer with these variables added to the test's environment."""
        with mock.patch.object(self, "env", {**self.env, **environ}):
            return self.install()

    def tools_without_python(self) -> Path:
        """Return a folder with the commands the installer needs, and no python3."""
        tools = self.home / "no-python-bin"
        tools.mkdir()
        for command in ("bash", "dirname", "basename", "readlink", "mkdir", "ln", "rm"):
            (tools / command).symlink_to(str(shutil.which(command)))
        return tools

    def test_without_xorc_nothing_is_created(self) -> None:
        result = self.install()
        self.assertIn("skip: Xorc configuration not found", result.stdout)
        self.assertFalse(self.agents_home.exists())

    def test_clone_at_agents_home_needs_nothing(self) -> None:
        self.install_xorc()
        self.agents_home.symlink_to(self.repo)
        result = self.install()
        self.assertIn("ok: Xorc reads this clone", result.stdout)
        self.assertFalse((self.repo / "agent_sources/agent_sources").exists())

    def test_switch_dry_run_and_blocked_home_change_nothing(self) -> None:
        self.install_xorc()
        self.assertIn("skipped (--no-xorc)", self.install("--no-xorc").stdout)
        self.install("--dry-run")
        self.assertFalse(self.agents_home.exists())

        self.agents_home.write_text("not a directory\n", encoding="utf-8")
        result = self.install()
        self.assertIn("is not a directory", result.stderr)
        self.assertEqual(self.agents_home.read_text(encoding="utf-8"), "not a directory\n")

    def test_existing_entries_are_not_replaced_without_force(self) -> None:
        self.install_xorc()
        own_sources = self.home / "my-agents"
        own_sources.mkdir()
        self.agents_home.mkdir()
        (self.agents_home / "agent_sources").symlink_to(own_sources)
        (self.agents_home / "AGENTS.md").write_text("Mine\n", encoding="utf-8")
        result = self.install()
        self.assertIn("(use --force to replace)", result.stderr)
        self.assertEqual(os.readlink(self.agents_home / "agent_sources"), str(own_sources))
        self.assertEqual((self.agents_home / "AGENTS.md").read_text(encoding="utf-8"), "Mine\n")


if __name__ == "__main__":
    unittest.main()
