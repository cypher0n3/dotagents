"""Offline tests for templates/private-fork/guard-public-push.sh, the provider-neutral CI push guard."""

from __future__ import annotations

import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from private_fork_test_support import GUARD, PUBLIC_URL, git, git_env

SERVER, PROJECT = "https://private.example", "owner/fork"


@unittest.skipUnless(shutil.which("git") and shutil.which("bash"), "needs git and bash")
class GuardTest(unittest.TestCase):
    """The guard fails when a push could go anywhere but the project's own URL."""

    def setUp(self) -> None:
        self.repo = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.repo, True)
        git(self.repo, "init", "--quiet")
        git(self.repo, "remote", "add", "upstream", PUBLIC_URL)
        git(self.repo, "remote", "set-url", "--push", "upstream", "DISABLED")
        git(self.repo, "remote", "add", "origin", f"{SERVER}/{PROJECT}.git")

    def guard(self, **env: str) -> subprocess.CompletedProcess[str]:
        env = {**git_env(), "CI_SERVER_URL": SERVER, "CI_PROJECT_PATH": PROJECT, **env}
        return subprocess.run(["bash", str(GUARD), str(self.repo)], env=env,
                              capture_output=True, text=True, check=False)

    def test_the_projects_own_url_passes_with_or_without_credentials(self) -> None:
        plain = self.guard()
        self.assertEqual(plain.returncode, 0, plain.stderr)
        git(self.repo, "remote", "set-url", "origin", f"https://token:SECRET@private.example/{PROJECT}.git")
        result = self.guard()
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_any_other_push_url_fails_without_printing_credentials(self) -> None:
        for url in (PUBLIC_URL, f"{SERVER}/owner/other.git", "git@private.example:owner/fork.git",
                    "https://me:SECRET@public.example/owner/dotagents.git"):
            with self.subTest(url=url):
                git(self.repo, "remote", "set-url", "--push", "upstream", url)
                result = self.guard()
                self.assertEqual(result.returncode, 1)
                self.assertIn("remote 'upstream'", result.stderr)
                self.assertNotIn("SECRET", result.stdout + result.stderr)

    def test_a_second_push_url_fails(self) -> None:
        for url in (f"{SERVER}/{PROJECT}.git", PUBLIC_URL):
            git(self.repo, "remote", "set-url", "--push", "--add", "origin", url)
        self.assertEqual(self.guard().returncode, 1)

    def test_rewriting_rules_fail(self) -> None:
        git(self.repo, "config", "url.https://public.example/.insteadOf", f"{SERVER}/")
        self.assertEqual(self.guard().returncode, 1)
        git(self.repo, "config", "--unset", "url.https://public.example/.insteadOf")
        self.assertEqual(self.guard().returncode, 0)
        git(self.repo, "config", "url.https://public.example/.pushInsteadOf", "unused:")
        result = self.guard()
        self.assertEqual(result.returncode, 1)
        self.assertIn("pushInsteadOf", result.stderr)

    def test_an_allowed_url_argument_replaces_the_project_variables(self) -> None:
        allowed = "git@private.example:owner/fork.git"
        git(self.repo, "remote", "set-url", "origin", allowed)
        env = {**git_env(), "CI_SERVER_URL": "", "CI_PROJECT_PATH": ""}
        result = subprocess.run(["bash", str(GUARD), str(self.repo), allowed], env=env,
                                capture_output=True, text=True, check=False)
        self.assertEqual(result.returncode, 0, result.stderr)
        git(self.repo, "remote", "set-url", "--push", "upstream", PUBLIC_URL)
        result = subprocess.run(["bash", str(GUARD), str(self.repo), allowed], env=env,
                                capture_output=True, text=True, check=False)
        self.assertEqual(result.returncode, 1)
        self.assertIn("remote 'upstream'", result.stderr)

    def test_missing_project_variables_are_an_error(self) -> None:
        for name in ("CI_SERVER_URL", "CI_PROJECT_PATH"):
            with self.subTest(name=name):
                self.assertEqual(self.guard(**{name: ""}).returncode, 2)


if __name__ == "__main__":
    unittest.main()
