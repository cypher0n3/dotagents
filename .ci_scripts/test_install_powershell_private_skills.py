#!/usr/bin/env python3
"""PowerShell installer tests for private skills: overrides, addenda, Xorc's native root, and the Hermes notice."""

import shutil
import subprocess
import sys

from pathlib import Path

from git_test_support import scrubbed_os_environ
from powershell_test_support import REPO, PowerShellTestCase
from scratch_env import make_temp_dir

QUIET = ("-NoStatusline", "-NoAttribution", "-NoHermes")
COPIED = ("scripts/install.ps1", "scripts/install_settings.py", "scripts/external_skills.py",
          "scripts/exclude_block.py", "scripts/skill_copies.py", "scripts/git_sources.py",
          "scripts/private_skills.py", ".ci_scripts/generate_agents.py", ".ci_scripts/agent_front_matter.py",
          ".ci_scripts/tracked_skills.py", ".ci_scripts/agent_source.py", ".ci_scripts/agent_render.py")
TRACKED = "---\nname: alpha\ndescription: Alpha. Use this skill when testing.\n---\n# Alpha\n"
ADDENDUM = "# Alpha Addendum\n\nPrivate rule.\n"


def write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


class PowerShellPrivateSkillsTest(PowerShellTestCase):
    """Private skills reach every tool through the plan; the tracked skill is never touched."""

    def setUp(self):
        patcher = scrubbed_os_environ()
        patcher.start()
        self.addCleanup(patcher.stop)
        super().setUp()
        self.repo = make_temp_dir(self).resolve() / "repo"
        for path in COPIED:
            (self.repo / path).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(REPO / path, self.repo / path)
        (self.repo / "agent_sources").mkdir()
        (self.repo / "AGENTS.md").write_text("Global\n", encoding="utf-8")
        self.skills = self.repo / "skills"
        write(self.skills / "alpha/SKILL.md", TRACKED)
        subprocess.run(["git", "init", "-q", str(self.repo)], check=True)
        subprocess.run(["git", "-C", str(self.repo), "add", "skills"], check=True)
        self.private = self.repo / "private-skills"
        self.copy = self.repo / ".cache/private-skills/alpha"
        self.xorc_skills = self.home / ".config/xorc/skills"

    def install(self, *flags, quiet=QUIET, setup="", check=True):
        installer = {"DOTAGENTS_TEST_INSTALLER": str(self.repo / "scripts/install.ps1")}
        return self.run_installer(*quiet, *flags, setup=setup, check=check, extra_env=installer)

    def linked(self):
        return (self.home / ".claude/skills/alpha").resolve()

    def test_override_and_restore(self):
        write(self.private / "alpha/SKILL.md", TRACKED)
        result = self.install()
        self.assertIn("override: skills/alpha replaced by private-skills/alpha", result.stdout)
        self.assertEqual(self.linked(), (self.private / "alpha").resolve())
        self.assertEqual((self.skills / "alpha/SKILL.md").read_text(encoding="utf-8"), TRACKED)
        shutil.rmtree(self.private / "alpha")
        self.install()
        self.assertEqual(self.linked(), (self.skills / "alpha").resolve())

    def test_addendum_builds_and_dry_run_builds_nothing(self):
        write(self.private / "alpha/SKILL.addendum.md", ADDENDUM)
        self.xorc_skills.mkdir(parents=True)
        result = self.install("-DryRun")
        self.assertIn(f"would link: {self.xorc_skills / 'alpha'} -> {self.copy}", result.stdout)
        self.assertIn(f"{Path('skills/alpha')} -> {self.copy}", result.stdout)
        self.assertIn("extend: skills/alpha extended by private-skills/alpha/SKILL.addendum.md", result.stdout)
        self.assertFalse(self.copy.exists())
        self.install()
        self.assertIn("## Private Addendum", (self.copy / "SKILL.md").read_text(encoding="utf-8"))
        self.assertEqual(self.linked(), self.copy.resolve())
        shutil.rmtree(self.private / "alpha")
        result = self.install()
        self.assertIn("removed: " + str(self.copy), result.stdout)
        self.assertFalse(self.copy.exists())

    def test_private_links_survive_whatever_stops_the_plan(self):
        config = self.home / ".config/dotagents/external-skills.yaml"
        self.xorc_skills.mkdir(parents=True)
        write(self.private / "alpha/SKILL.addendum.md", ADDENDUM)
        self.install()
        write(config, "schema: 1\nsources:\n  - name: x\n    typo: why\n")
        self.assertIn("unknown key 'typo'", self.install().stdout)
        self.assertEqual(self.linked(), self.copy.resolve())
        config.unlink()
        self.assertIn("keep: ", self.install(setup="$env:PATH = ''").stdout)
        self.assertEqual(self.linked(), self.copy.resolve())
        (self.private / "alpha/SKILL.addendum.md").write_bytes(b"# H\xff\n")
        self.assertIn("keep: ", self.install().stdout)
        self.assertEqual(self.linked(), self.copy.resolve())
        self.assertEqual((self.xorc_skills / "alpha").resolve(), self.copy.resolve())

    def test_extended_and_overridden_skills_run_their_scripts(self):
        for name in ("_lib", "herdr", "agent-fleet", "task-management"):
            shutil.copytree(REPO / "skills" / name, self.skills / name)
            shutil.rmtree(self.home / ".claude/skills" / name, ignore_errors=True)
        subprocess.run(["git", "-C", str(self.repo), "add", "skills"], check=True)
        for name in ("herdr", "agent-fleet"):
            write(self.private / name / "SKILL.addendum.md", "# More\n\nText.\n")
        shutil.copytree(self.skills / "task-management", self.private / "task-management")
        self.install()
        for script in ("herdr/scripts/herdr_send.py", "agent-fleet/scripts/kickoff.py",
                       "task-management/scripts/todos.py"):
            with self.subTest(script=script):
                path = self.home / ".claude/skills" / script
                self.assertFalse(path.resolve().is_relative_to(self.skills))
                run = subprocess.run([sys.executable, str(path), "--help"], check=False, capture_output=True,
                                     text=True)
                self.assertEqual(run.returncode, 0, run.stderr)
        root = subprocess.run([sys.executable, "-c", "from agent_fleet_lib import paths; print(paths.OWN_ROOT)"],
                              cwd=self.home / ".claude/skills/agent-fleet/scripts", check=True, capture_output=True,
                              text=True)
        self.assertEqual(Path(root.stdout.strip()), self.repo.resolve())

    def library_status(self):
        status = subprocess.run(["git", "-C", str(self.repo), "status", "--porcelain", "-uall", "--", "private-skills"],
                                check=True, capture_output=True, text=True)
        return [line for line in status.stdout.splitlines() if "_lib" in line]

    def test_only_the_installers_library_link_is_kept_out_of_git(self):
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

    def test_xorc_native_root_links(self):
        self.xorc_skills.mkdir(parents=True)
        write(self.home / "elsewhere/beta/SKILL.md", "theirs\n")
        (self.xorc_skills / "beta").symlink_to(self.home / "elsewhere/beta")
        write(self.private / "alpha/SKILL.md", TRACKED)
        result = self.install("-DryRun")
        self.assertIn("would link: " + str(self.xorc_skills / "alpha"), result.stdout)
        self.assertFalse((self.xorc_skills / "alpha").exists())
        self.install()
        self.assertEqual((self.xorc_skills / "alpha").resolve(), (self.private / "alpha").resolve())
        shutil.rmtree(self.private / "alpha")
        self.install()
        self.assertFalse((self.xorc_skills / "alpha").is_symlink())
        self.assertTrue((self.xorc_skills / "beta").is_symlink())

    def test_links_land_in_the_xorc_roots_config_folder(self):
        write(self.private / "alpha/SKILL.md", TRACKED)
        root = self.home / "root"
        (root / "config").mkdir(parents=True)
        installer = {"DOTAGENTS_TEST_INSTALLER": str(self.repo / "scripts/install.ps1"), "XORC_ROOT": str(root)}
        self.run_installer(*QUIET, extra_env=installer)
        self.assertEqual((root / "config/skills/alpha").resolve(), (self.private / "alpha").resolve())
        self.assertFalse((root / "skills").exists())
        self.assertEqual((self.home / ".agents/skills/alpha").resolve(), (self.private / "alpha").resolve())

    def test_hermes_gets_the_notice(self):
        self.seed_hermes([])
        write(self.private / "alpha/SKILL.md", TRACKED)
        result = self.install(quiet=("-NoStatusline", "-NoAttribution"))
        self.assertIn("notice: Hermes reads skills/ directly and will see the tracked alpha, not the private version",
                      result.stdout)
