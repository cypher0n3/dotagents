#!/usr/bin/env python3
"""Bash installer tests for private skills: overrides, addenda, Xorc's native root, and the Hermes notice."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import unittest
from pathlib import Path

from git_test_support import scrubbed_os_environ
from install_test_support import REPO, SKILL_TARGETS, InstallerTestCase, LinkTestCase

TRACKED = "---\nname: alpha\ndescription: Alpha. Use this skill when testing.\n---\n# Alpha\n"
ADDENDUM = "# Alpha Addendum\n\nPrivate rule.\n"


def write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


@unittest.skipUnless(shutil.which("git"), "requires git")
class PrivateSkillsCase(LinkTestCase):
    """A fake clone with one tracked skill, alpha, and an empty private-skills location."""

    def setUp(self) -> None:
        patcher = scrubbed_os_environ()
        patcher.start()
        self.addCleanup(patcher.stop)
        super().setUp()
        write(self.skills / "alpha/SKILL.md", TRACKED)
        subprocess.run(["git", "init", "-q", str(self.repo)], check=True)
        subprocess.run(["git", "-C", str(self.repo), "add", "skills"], check=True)
        self.private = self.repo / "private-skills"
        self.copy = self.repo / ".cache/private-skills/alpha"
        self.xorc_skills = self.home / ".config/xorc/skills"

    def linked(self, target: str) -> Path:
        return (self.home / target / "alpha").resolve()

    def assert_tracked_clean(self) -> None:
        self.assertEqual((self.skills / "alpha/SKILL.md").read_text(encoding="utf-8"), TRACKED)
        status = subprocess.run(["git", "-C", str(self.repo), "status", "--porcelain", "--", "skills"],
                                check=True, capture_output=True, text=True)
        self.assertEqual([line for line in status.stdout.splitlines() if not line.startswith("A ")], [])


class InstallPrivateSkillsTest(PrivateSkillsCase):
    """Private skills reach every tool through the plan; the tracked skill is never touched."""

    def test_override_is_linked_into_every_tool_and_removal_restores(self) -> None:
        write(self.private / "alpha/SKILL.md", TRACKED)
        write(self.private / "own/SKILL.md", "---\nname: own\n---\n# Own\n")
        result = self.install()
        self.assertIn("override: skills/alpha replaced by private-skills/alpha", result.stdout)
        for target in SKILL_TARGETS:
            with self.subTest(target=target):
                self.assertEqual(self.linked(target), (self.private / "alpha").resolve())
                self.assertEqual((self.home / target / "own").resolve(), (self.private / "own").resolve())
        self.assert_tracked_clean()

        shutil.rmtree(self.private / "alpha")
        self.install()
        for target in SKILL_TARGETS:
            self.assertEqual(self.linked(target), (self.skills / "alpha").resolve())

    def test_dry_run_lists_the_override_and_changes_nothing(self) -> None:
        write(self.private / "alpha/SKILL.addendum.md", ADDENDUM)
        result = self.install("--dry-run")
        self.assertIn("extend: skills/alpha extended by private-skills/alpha/SKILL.addendum.md", result.stdout)
        self.assertIn(f"would build: {self.copy}", result.stdout)
        self.assertFalse(self.copy.exists())
        self.assertFalse((self.home / ".claude/skills/alpha").exists())

    def test_addendum_builds_a_copy_linked_into_every_tool(self) -> None:
        write(self.private / "alpha/SKILL.addendum.md", ADDENDUM)
        self.install()
        self.assertIn("## Private Addendum\n\nPrivate rule.", (self.copy / "SKILL.md").read_text(encoding="utf-8"))
        for target in SKILL_TARGETS:
            self.assertEqual(self.linked(target), self.copy.resolve())
        self.assert_tracked_clean()

        # Removing the addendum removes the marked copy and restores the tracked link.
        shutil.rmtree(self.private / "alpha")
        result = self.install()
        self.assertIn(f"removed: {self.copy} (no longer extended)", result.stdout)
        self.assertFalse(self.copy.exists())
        self.assertEqual(self.linked(".claude/skills"), (self.skills / "alpha").resolve())

    def test_failed_build_keeps_the_tracked_link(self) -> None:
        write(self.private / "alpha/SKILL.addendum.md", ADDENDUM)
        # A plain file where the copies go makes the build itself fail.
        write(self.repo / ".cache/private-skills", "in the way\n")
        result = self.install()
        self.assertIn(f"could not build {self.copy}", result.stderr)
        self.assertEqual(self.linked(".claude/skills"), (self.skills / "alpha").resolve())

    def test_a_failed_rebuild_keeps_the_private_links(self) -> None:
        self.xorc_skills.parent.mkdir(parents=True)
        write(self.private / "alpha/SKILL.addendum.md", ADDENDUM)
        self.install()
        python = self.home / "failing-build" / "python3"
        write(python, f'#!/bin/sh\ncase " $* " in *" build "*) exit 1 ;; esac\nexec "{sys.executable}" "$@"\n')
        python.chmod(0o755)
        self.env["PATH"] = f"{python.parent}{os.pathsep}{self.env['PATH']}"
        result = self.install()
        self.assertIn(f"could not build {self.copy}", result.stderr)
        self.assertEqual(self.linked(".claude/skills"), self.copy.resolve())
        self.assertEqual((self.xorc_skills / "alpha").resolve(), self.copy.resolve())

    def test_private_links_survive_whatever_stops_the_plan(self) -> None:
        self.xorc_skills.parent.mkdir(parents=True)
        config = self.home / ".config/dotagents/external-skills.yaml"
        for file_name, linked in (("SKILL.md", self.private / "alpha"), ("SKILL.addendum.md", self.copy)):
            with self.subTest(file_name=file_name):
                shutil.rmtree(self.private, ignore_errors=True)
                write(self.private / "alpha" / file_name, ADDENDUM if "addendum" in file_name else TRACKED)
                self.install()
                self.assertEqual(self.linked(".claude/skills"), linked.resolve())
                write(config, "schema: 1\nsources:\n  - name: x\n    typo: why\n")
                result = self.install()
                self.assertIn("unknown key 'typo'", result.stderr)
                self.assertEqual(self.linked(".claude/skills"), linked.resolve())
                config.unlink()

                path, self.env["PATH"] = self.env["PATH"], str(self.path_without_python())
                result = self.install()
                self.assertIn("keep: ", result.stdout)
                self.env["PATH"] = path
                self.assertEqual(self.linked(".claude/skills"), linked.resolve())
                self.assertEqual((self.xorc_skills / "alpha").resolve(), linked.resolve())

    def path_without_python(self) -> Path:
        tools = self.home / "no-python-bin"
        tools.mkdir(exist_ok=True)
        for command in ("bash", "dirname", "basename", "readlink", "mkdir", "ln", "rm"):
            if not (tools / command).exists():
                (tools / command).symlink_to(str(shutil.which(command)))
        return tools

    def test_one_bad_addendum_leaves_its_links_and_the_others_alone(self) -> None:
        write(self.private / "alpha/SKILL.addendum.md", ADDENDUM)
        write(self.private / "beta/SKILL.md", TRACKED)
        self.install()
        (self.private / "alpha/SKILL.addendum.md").write_bytes(b"# H\xff\n")
        result = self.install()
        self.assertIn("error: private-skills/alpha", result.stderr)
        self.assertEqual(self.linked(".claude/skills"), self.copy.resolve())
        self.assertEqual((self.home / ".claude/skills/beta").resolve(), (self.private / "beta").resolve())

    def test_extended_and_overridden_skills_run_their_scripts(self) -> None:
        for name in ("_lib", "herdr", "agent-fleet", "task-management"):
            shutil.copytree(REPO / "skills" / name, self.skills / name)
        subprocess.run(["git", "-C", str(self.repo), "add", "skills"], check=True)
        for name in ("herdr", "agent-fleet"):
            write(self.private / name / "SKILL.addendum.md", "# More\n\nText.\n")
        shutil.copytree(self.skills / "task-management", self.private / "task-management")
        for attempt in ("first", "second"):
            result = self.install()
            self.assertNotIn("_lib", result.stderr)
            for script in ("herdr/scripts/herdr_send.py", "agent-fleet/scripts/kickoff.py",
                           "task-management/scripts/todos.py"):
                with self.subTest(script=script, attempt=attempt):
                    path = self.home / ".claude/skills" / script
                    self.assertFalse(path.resolve().is_relative_to(self.skills))
                    run = subprocess.run([sys.executable, str(path), "--help"], env=self.env, check=False,
                                         capture_output=True, text=True)
                    self.assertEqual(run.returncode, 0, run.stderr)
        root = subprocess.run([sys.executable, "-c", "from agent_fleet_lib import paths; print(paths.OWN_ROOT)"],
                              cwd=self.home / ".claude/skills/agent-fleet/scripts", env=self.env, check=True,
                              capture_output=True, text=True)
        self.assertEqual(Path(root.stdout.strip()), self.repo.resolve())

    def library_status(self) -> list[str]:
        status = subprocess.run(["git", "-C", str(self.repo), "status", "--porcelain", "-uall", "--", "private-skills"],
                                check=True, capture_output=True, text=True)
        return [line for line in status.stdout.splitlines() if "_lib" in line]

    def test_only_the_installers_library_link_is_kept_out_of_git(self) -> None:
        write(self.skills / "_lib/tool.py", "")
        write(self.private / "mine/SKILL.md", TRACKED)
        self.install()
        self.install()
        self.assertTrue((self.private / "_lib").is_symlink())
        self.assertEqual(self.library_status(), [])
        (self.private / "_lib").unlink()
        write(self.private / "_lib/mylib.py", "x = 1\n")
        self.install()
        self.assertEqual(self.library_status(), ["?? private-skills/_lib/mylib.py"])

    def test_a_folder_with_both_files_keeps_the_tracked_link(self) -> None:
        write(self.private / "alpha/SKILL.addendum.md", ADDENDUM)
        write(self.private / "alpha/SKILL.md", TRACKED)
        result = self.install()
        self.assertIn("error: private-skills/alpha has both SKILL.md and SKILL.addendum.md; skipped", result.stderr)
        self.assertEqual(self.linked(".claude/skills"), (self.skills / "alpha").resolve())

    def test_xorc_native_root_links(self) -> None:
        self.xorc_skills.parent.mkdir(parents=True)
        write(self.private / "alpha/SKILL.md", TRACKED)
        write(self.home / "elsewhere/beta/SKILL.md", "theirs\n")
        self.xorc_skills.mkdir()
        (self.xorc_skills / "beta").symlink_to(self.home / "elsewhere/beta")

        result = self.install("--dry-run")
        self.assertIn(f"would link: {self.xorc_skills / 'alpha'} -> {self.private / 'alpha'}", result.stdout)
        self.assertFalse((self.xorc_skills / "alpha").exists())

        self.install()
        self.assertEqual((self.xorc_skills / "alpha").resolve(), (self.private / "alpha").resolve())
        (self.private / "alpha/SKILL.md").unlink()
        write(self.private / "alpha/SKILL.addendum.md", ADDENDUM)
        self.install()
        self.assertEqual((self.xorc_skills / "alpha").resolve(), self.copy.resolve())

        shutil.rmtree(self.private / "alpha")
        result = self.install()
        self.assertIn(f"removed: {self.xorc_skills / 'alpha'}", result.stdout)
        self.assertFalse(self.xorc_skills.joinpath("alpha").is_symlink())
        self.assertTrue((self.xorc_skills / "beta").is_symlink())

    def test_no_xorc_leaves_the_native_root_alone(self) -> None:
        self.xorc_skills.parent.mkdir(parents=True)
        write(self.private / "alpha/SKILL.md", TRACKED)
        self.install("--no-xorc")
        self.assertFalse((self.xorc_skills / "alpha").exists())


class InstallPrivateSkillsHermesTest(PrivateSkillsCase):
    """Hermes reads skills/ directly, so each override gets a not-honored notice."""

    def install(self, *args: str, check=True) -> subprocess.CompletedProcess:
        result = subprocess.run(["bash", str(self.repo / "scripts/install.sh"), "--no-statusline",
                                 "--no-attribution", "--no-hermes-personalities", *args],
                                check=False, env=self.env, cwd=self.repo, text=True, capture_output=True,
                                timeout=30)
        if check:
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return result

    def test_hermes_gets_the_notice(self) -> None:
        InstallerTestCase.seed_hermes(self)
        write(self.private / "alpha/SKILL.md", TRACKED)
        result = self.install()
        self.assertIn("notice: Hermes reads skills/ directly and will see the tracked alpha, not the private version",
                      result.stdout)


if __name__ == "__main__":
    unittest.main()
