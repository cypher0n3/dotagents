#!/usr/bin/env python3
"""The installer tests never change the checkout they run from."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import unittest

from git_test_support import clean_git_env
from install_test_support import REPO
from scratch_env import make_temp_dir

# One test per class that runs an installer, each with a full install.
TESTS = ("test_install_settings.InstallSettingsTest.test_skipping_both_steps_does_not_require_python",
         "test_install_settings.InstallSettingsTest.test_skipping_both_settings_steps_creates_no_backups")


@unittest.skipUnless(shutil.which("git") and shutil.which("bash") and os.name != "nt", "requires git and Unix Bash")
class InstallerIsolationTest(unittest.TestCase):
    """Runs installer tests from a checkout that has an external skill installed and recorded."""

    def test_the_checkout_keeps_its_external_skills(self) -> None:
        root = make_temp_dir(self)
        checkout = root / "checkout"
        shutil.copytree(REPO, checkout, symlinks=True)
        skill = root / "team/shared"
        skill.mkdir(parents=True)
        (skill / "SKILL.md").write_text("---\nname: shared\ndescription: d\n---\n", encoding="utf-8")
        link = checkout / "skills/shared"
        link.symlink_to(skill)
        subprocess.run([sys.executable, str(checkout / "scripts/external_skills.py"), "write-block", "shared"],
                       check=True, env=clean_git_env(), capture_output=True)
        exclude = checkout / ".git/info/exclude"
        recorded, names = exclude.read_bytes(), sorted(os.listdir(checkout / "skills"))
        self.assertIn(b"/skills/shared", recorded)

        env = {**clean_git_env(), "HOME": str(root / "home"), "PYTHONDONTWRITEBYTECODE": "1"}
        result = subprocess.run([sys.executable, "-m", "unittest", *TESTS], cwd=checkout / ".ci_scripts", env=env,
                                check=False, capture_output=True, text=True, timeout=120)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertTrue(link.is_symlink())
        self.assertEqual(sorted(os.listdir(checkout / "skills")), names)
        self.assertEqual(exclude.read_bytes(), recorded)


if __name__ == "__main__":
    unittest.main()
