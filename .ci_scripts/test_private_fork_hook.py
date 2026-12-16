"""Offline tests for templates/private-fork/hooks/pre-push: real pushes between local repositories."""

from __future__ import annotations

import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from private_fork_test_support import PUBLIC_URL, SETUP, ZERO, commit, git, git_env, path_with

PUBLIC_MAIN = "refs/dotagents/public-main"


@unittest.skipUnless(shutil.which("git") and shutil.which("bash"), "needs git and bash")
class PrePushHookTest(unittest.TestCase):
    """The recorded private URL takes every push; any other destination takes no private commit."""

    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.public, self.private, self.repo = self.tmp / "public.git", self.tmp / "private.git", self.tmp / "clone"
        git(self.tmp, "init", "--quiet", "--initial-branch=main", str(self.repo))
        self.base = commit(self.repo, "public")
        for server in (self.public, self.private):
            git(self.tmp, "init", "--quiet", "--bare", str(server))
            git(self.repo, "push", "--quiet", str(server), "main:main")
        # The hook fetches public main from PUBLIC_URL, which reaches the local server.
        git(self.repo, "config", f"url.{self.public}.insteadOf", PUBLIC_URL)
        git(self.repo, "remote", "add", "origin", str(self.public))
        self.setup()
        git(self.repo, "switch", "--quiet", "priv")
        self.secret = commit(self.repo, "private")
        self.assert_pushed(self.push("priv", "priv"))
        git(self.repo, "switch", "--quiet", "-c", "leak")
        commit(self.repo, "built on private")
        git(self.repo, "switch", "--quiet", "-c", "feature", "main")
        commit(self.repo, "public feature")

    def setup(self, *args: str) -> None:
        """Run setup in the current clone against the local private remote, and require success."""
        result = subprocess.run(["bash", str(SETUP), "--public-url", PUBLIC_URL, *args, str(self.private)],
                                cwd=self.repo, env=git_env(), capture_output=True, text=True, check=False)
        self.assertEqual(result.returncode, 0, result.stderr)

    def push(self, *args: str, **env: str) -> subprocess.CompletedProcess[str]:
        """Run git push with args in the current clone."""
        return subprocess.run(["git", "push", *args], cwd=self.repo, env={**git_env(), **env}, check=False,
                              capture_output=True, text=True)

    def run_hook(self, line: str, url: str = "", **env: str) -> subprocess.CompletedProcess[str]:
        """Run the installed hook the way Git does, for what a real push would fail on before the hook."""
        url = url or str(self.public)
        return subprocess.run([str(self.repo / ".git/hooks/pre-push"), url, url], cwd=self.repo, input=line,
                              env={**git_env(), **env}, check=False, capture_output=True, text=True)

    def assert_pushed(self, result: subprocess.CompletedProcess[str]) -> None:
        self.assertEqual(result.returncode, 0, result.stderr)

    def assert_refused(self, result: subprocess.CompletedProcess[str], reason: str = "commits of the private") -> None:
        """Assert the hook refused the push for reason and the private commit is not on the public server."""
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(reason, result.stderr)
        self.assertIn("pre-push: refusing to push", result.stderr)
        found = subprocess.run(["git", "cat-file", "-e", self.secret], cwd=self.public, env=git_env(), check=False,
                               capture_output=True)
        self.assertNotEqual(found.returncode, 0, "the private commit reached the public repository")

    def test_a_branch_cut_from_the_private_branch_is_refused(self) -> None:
        result = self.push("origin", "leak")
        self.assert_refused(result)
        self.assertIn(self.secret[:7], result.stderr)
        git(self.repo, "branch", "--quiet", "-D", "priv")
        self.assert_refused(self.push("origin", "leak"))
        git(self.repo, "tag", "v1", "leak")
        self.assert_refused(self.push("origin", "v1"))

    def test_a_clean_branch_and_a_deletion_pass(self) -> None:
        self.assert_pushed(self.push("origin", "feature"))
        self.assert_pushed(self.push("origin", "feature:main"))
        self.assert_pushed(self.push("origin", "--delete", "feature"))

    def test_private_to_private_passes(self) -> None:
        self.assert_pushed(self.push("priv", "priv", "leak", "leak:upstream-sync/x"))
        self.assert_pushed(self.push(str(self.private), "leak:other"))

    def test_private_branch_names_are_refused_even_with_public_commits(self) -> None:
        for refspec in ("feature:priv", "feature:upstream-sync/x", "priv:other", "refs/remotes/priv/priv:refs/heads/x"):
            with self.subTest(refspec=refspec):
                self.assert_refused(self.push("origin", refspec), "is a private branch")

    def test_a_renamed_or_unnamed_public_remote_is_still_public(self) -> None:
        git(self.repo, "remote", "rename", "origin", "upstream")
        self.assert_refused(self.push("upstream", "leak"))
        git(self.repo, "remote", "remove", "upstream")
        self.assert_refused(self.push(str(self.public), "leak"))
        self.assert_pushed(self.push(str(self.public), "feature"))

    def test_without_any_private_tip_nothing_can_be_checked(self) -> None:
        git(self.repo, "branch", "--quiet", "-D", "priv")
        git(self.repo, "update-ref", "-d", "refs/remotes/priv/priv")
        for branch in ("leak", "feature"):
            self.assert_refused(self.push("origin", branch), "no copy of the private branch")
        git(self.repo, "fetch", "--quiet", "priv")
        self.assert_pushed(self.push("origin", "feature"))

    def test_a_renamed_private_remote_and_branch_are_refused(self) -> None:
        git(self.repo, "remote", "remove", "priv")
        git(self.repo, "branch", "-m", "priv", "mine")
        self.assert_refused(self.push("origin", "mine"), "no copy of the private branch")

    def test_a_shallow_clone_pushes_only_to_the_private_url(self) -> None:
        self.assert_pushed(self.push("priv", "leak"))
        shallow = self.tmp / "shallow"
        git(self.tmp, "clone", "--quiet", "--depth", "1", "--no-single-branch", "--branch", "priv",
            f"file://{self.private}", str(shallow))
        self.repo = shallow
        git(shallow, "remote", "rename", "origin", "priv")
        git(shallow, "config", f"url.{self.public}.insteadOf", PUBLIC_URL)
        git(shallow, "remote", "add", "origin", str(self.public))
        self.setup()
        git(shallow, "fetch", "--quiet", "origin")
        git(shallow, "branch", "--no-track", "topic", "priv/leak")
        git(shallow, "branch", "--no-track", "clean", "origin/main")
        for branch in ("topic", "clean"):
            self.assert_refused(self.push("origin", branch), "git fetch --unshallow")
        self.assert_pushed(self.push("priv", "topic:other"))
        git(shallow, "fetch", "--quiet", "--unshallow", "priv")
        self.assert_refused(self.push("origin", "topic"))
        self.assert_pushed(self.push("origin", "clean"))

    def test_a_second_push_url_is_refused(self) -> None:
        for url in (self.private, self.public):
            git(self.repo, "remote", "set-url", "--push", "--add", "priv", str(url))
        self.assert_refused(self.push("priv", "leak"))

    def test_a_push_rule_that_redirects_the_private_remote_is_refused(self) -> None:
        git(self.repo, "config", f"url.{self.public}.pushInsteadOf", str(self.private))
        self.assert_refused(self.push("priv", "leak"))

    def test_tracking_refs_from_before_a_remote_was_repointed_prove_nothing(self) -> None:
        git(self.repo, "remote", "set-url", "origin", str(self.private))
        self.assert_pushed(self.push("origin", "priv:main", "leak"))
        git(self.repo, "remote", "set-url", "origin", str(self.public))
        self.assertEqual(git(self.repo, "rev-parse", "origin/main"), self.secret)
        self.assert_refused(self.push("origin", "leak:topic"))

    def test_public_main_is_fetched_only_when_a_push_would_be_refused(self) -> None:
        self.assert_pushed(self.push("origin", "feature:main"))
        git(self.repo, "switch", "--quiet", "priv")
        git(self.repo, "merge", "--quiet", "feature")
        git(self.repo, "branch", "topic", "feature")
        # Without the network, the last known public main counts, and these commits are newer.
        self.public.rename(self.tmp / "away.git")
        line = f"refs/heads/topic {git(self.repo, 'rev-parse', 'topic')} refs/heads/topic {ZERO}\n"
        offline = self.run_hook(line)
        self.assertEqual(offline.returncode, 1)
        self.assertIn("could not fetch public main", offline.stderr)
        (self.tmp / "away.git").rename(self.public)
        self.assert_pushed(self.push("origin", "topic"))
        self.assertEqual(git(self.repo, "rev-parse", PUBLIC_MAIN), git(self.repo, "rev-parse", "topic"))
        self.public.rename(self.tmp / "away.git")
        self.assertEqual(self.run_hook(line).returncode, 0)

    def test_a_feature_pushed_before_it_was_merged_can_be_updated(self) -> None:
        self.assert_pushed(self.push("origin", "feature"))
        git(self.repo, "switch", "--quiet", "priv")
        git(self.repo, "merge", "--quiet", "feature")
        git(self.repo, "switch", "--quiet", "feature")
        commit(self.repo, "more")
        self.assert_pushed(self.push("origin", "feature"))
        self.assert_refused(self.push("origin", "feature:other"))

    def test_missing_settings_refuse_every_push(self) -> None:
        for key in ("privateUrl", "publicUrl", "remote", "branch"):
            with self.subTest(key=key):
                value = git(self.repo, "config", f"dotagents.privateFork.{key}")
                git(self.repo, "config", "--unset", f"dotagents.privateFork.{key}")
                for remote in ("origin", "priv"):
                    result = self.push(remote, "feature")
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn("just private-fork-setup", result.stderr)
                git(self.repo, "config", f"dotagents.privateFork.{key}", value)

    def test_any_failing_git_command_refuses_the_push(self) -> None:
        real = shutil.which("git")
        tools = self.tmp / "tools"
        tools.mkdir()
        sha = git(self.repo, "rev-parse", "feature")
        line = f"refs/heads/feature {sha} refs/heads/feature {ZERO}\n"
        for command in ("rev-list", "merge-base", "for-each-ref", "config"):
            with self.subTest(command=command):
                (tools / "git").write_text(f'#!/bin/sh\n[ "$1" != {command} ] || exit 128\nexec "{real}" "$@"\n',
                                           encoding="utf-8")
                (tools / "git").chmod(0o755)
                result = self.run_hook(line, PATH=path_with(tools))
                self.assertEqual(result.returncode, 1)
                self.assertIn("just private-fork-setup", result.stderr)
        self.assertEqual(self.run_hook(line).returncode, 0)

    def test_credentials_are_never_printed(self) -> None:
        url = "https://me:SECRET@public.example/owner/dotagents.git"
        line = f"refs/heads/leak {git(self.repo, 'rev-parse', 'leak')} refs/heads/leak {ZERO}\n"
        refused = self.run_hook(line, url)
        git(self.repo, "config", "--unset", "dotagents.privateFork.privateUrl")
        for result in (refused, self.run_hook(line, url)):
            self.assertEqual(result.returncode, 1)
            self.assertIn("https://public.example/owner/dotagents.git", result.stderr)
            self.assertNotIn("SECRET", result.stdout + result.stderr)


if __name__ == "__main__":
    unittest.main()
