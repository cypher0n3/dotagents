"""Offline tests for scripts/private_fork_sync.sh, the sync both runners share.

Each test builds a throwaway upstream repository and a bare stand-in for the private
project. The gitlab runner runs in a clone of the latter, as a CI job does; the local
runner runs from a stand-in checkout whose git config names both repositories, and
syncs in its own work clone under a temporary cache folder. A `git` wrapper logs every
push and a fake `just` logs any call, so nothing leaves the temporary directory.
"""

from __future__ import annotations

import os
import secrets
import shutil
import subprocess
import unittest
from pathlib import Path

from git_test_support import git, git_env
from private_fork_test_support import GUARD, SCHEDULE, SYNC, commit
from scratch_env import make_temp_dir

MERGE_MESSAGE = "Merge upstream main into priv"
# The github runner's settings with the SYNC_TOKEN secret empty, as when it is not set.
NO_TOKEN = dict.fromkeys(("SYNC_TOKEN",), "")


def make_checkout(root: Path, origin: Path, upstream: Path, name: str = "checkout", **config: str) -> Path:
    """Build a stand-in user checkout with the sync script, its templates, and the fork's git config."""
    checkout = root / name
    (checkout / "scripts").mkdir(parents=True)
    (checkout / "templates" / "private-fork").mkdir(parents=True)
    shutil.copy(SYNC, checkout / "scripts")
    shutil.copy(GUARD, checkout / "templates" / "private-fork")
    shutil.copytree(SCHEDULE, checkout / "templates" / "private-fork" / "schedule")
    git(root, "init", "--quiet", str(checkout))
    values = {"branch": "priv", "privateUrl": str(origin), "publicUrl": str(upstream), "mirror": "main",
              "provider": "none", **config}
    for key, value in values.items():
        git(checkout, "config", f"dotagents.privateFork.{key}", value)
    return checkout


class SyncCases:
    """The algorithm cases every runner passes."""

    committer = ""

    def setUp(self) -> None:
        self.tmp = make_temp_dir(self)
        self.upstream = self.tmp / "upstream"
        self.origin = self.tmp / "private" / "origin.git"
        git(self.tmp, "init", "--quiet", "--initial-branch=main", str(self.upstream))
        commit(self.upstream, "shared.txt", "base\n")
        git(self.tmp, "init", "--quiet", "--bare", str(self.origin))
        git(self.origin, "config", "receive.advertisePushOptions", "true")
        git(self.upstream, "push", "--quiet", str(self.origin), "main:main", "main:priv")
        self.bin = self.tmp / "bin"
        self.bin.mkdir()
        (self.bin / "just").write_text('#!/bin/sh\necho "$*" >> "$JUST_LOG"\n', encoding="utf-8")
        real_git = shutil.which("git")
        (self.bin / "git").write_text(
            '#!/bin/sh\ncase " $* " in *" push "*) echo "$*" >> "$PUSH_LOG";; esac\n'
            f'exec "{real_git}" "$@"\n', encoding="utf-8")
        for tool in ("just", "git"):
            (self.bin / tool).chmod(0o755)
        self.push_log = self.tmp / "push.log"
        self.just_log = self.tmp / "just.log"

    def base_env(self, path_dirs: tuple[Path, ...]) -> dict[str, str]:
        """Return the run's environment, with path_dirs ahead of the logging git and just."""
        return {
            **git_env(),
            "PATH": os.pathsep.join([*map(str, [*path_dirs, self.bin]), os.environ["PATH"]]),
            "PUSH_LOG": str(self.push_log),
            "JUST_LOG": str(self.just_log),
        }

    def run_sync(self, path_dirs: tuple[Path, ...] = (), **extra: str) -> subprocess.CompletedProcess[str]:
        """Run one sync with this runner; extra overrides one of its settings, and an empty value unsets it."""
        raise NotImplementedError

    def fail_before_any_push(self) -> list[dict[str, str]]:
        """Return setting overrides, each of which must fail the run before any push."""
        raise NotImplementedError

    def clone(self, name: str, branch: str = "priv") -> Path:
        """Clone the private stand-in at branch into a new folder."""
        path = self.tmp / name
        git(self.tmp, "clone", "--quiet", "--branch", branch, str(self.origin), str(path))
        return path

    def private_commit(self, name: str, text: str) -> str:
        """Commit a file on the private branch of the private stand-in and return the sha."""
        work = self.clone("private-work")
        sha = commit(work, name, text)
        git(work, "push", "--quiet", "origin", "priv")
        shutil.rmtree(work)
        return sha

    def ref(self, name: str) -> str:
        return git(self.origin, "rev-parse", name)

    def sync_branches(self) -> list[str]:
        return git(self.origin, "for-each-ref", "--format=%(refname)", "refs/heads/upstream-sync").split()

    def wrapper(self, name: str, case: str, action: str) -> Path:
        """Return a PATH folder whose git runs action before any call matching case."""
        folder = self.tmp / name
        folder.mkdir()
        (folder / "git").write_text(
            f'#!/bin/sh\ncase "$*" in {case}) {action} || exit 1;; esac\nexec "{self.bin / "git"}" "$@"\n',
            encoding="utf-8")
        (folder / "git").chmod(0o755)
        return folder

    def test_no_change_pushes_nothing(self) -> None:
        result = self.run_sync()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(self.push_log.exists())

    def test_mirror_and_private_branch_fast_forward(self) -> None:
        new = commit(self.upstream, "upstream.txt", "new\n")
        result = self.run_sync()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.ref("main"), new)
        self.assertEqual(self.ref("priv"), new)

    def test_sync_runs_no_checks_of_its_own(self) -> None:
        self.private_commit("private.txt", "mine\n")
        commit(self.upstream, "upstream.txt", "new\n")
        self.assertEqual(self.run_sync().returncode, 0)
        self.assertFalse(self.just_log.exists())

    def test_mirror_fast_forwards_when_private_branch_already_has_upstream(self) -> None:
        new = commit(self.upstream, "upstream.txt", "new\n")
        work = self.clone("work")
        git(work, "pull", "--quiet", str(self.upstream), "main")
        git(work, "push", "--quiet", "origin", "priv")
        result = self.run_sync()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.ref("main"), new)
        self.assertIn("nothing to merge", result.stdout)

    def test_clean_merge_makes_a_merge_commit(self) -> None:
        private = self.private_commit("private.txt", "mine\n")
        new = commit(self.upstream, "upstream.txt", "new\n")
        result = self.run_sync()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.ref("main"), new)
        self.assertEqual(git(self.origin, "log", "-1", "--format=%s", "priv"), MERGE_MESSAGE)
        self.assertEqual(git(self.origin, "log", "-1", "--format=%P", "priv").split(), [private, new])
        self.assertEqual(git(self.origin, "log", "-1", "--format=%an <%ae>|%cn <%ce>", "priv"),
                         f"{self.committer}|{self.committer}")
        self.assertEqual(self.sync_branches(), [])

    def test_conflict_pushes_a_sync_branch_and_a_repeat_opens_no_second(self) -> None:
        private = self.private_commit("shared.txt", "private edit\n")
        new = commit(self.upstream, "shared.txt", "upstream edit\n")
        result = self.run_sync()
        self.assertEqual(result.returncode, 1)
        self.assertIn("conflict: shared.txt", result.stdout)
        self.assertEqual(self.ref("priv"), private)
        branches = self.sync_branches()
        self.assertEqual(len(branches), 1)
        self.assertEqual(self.ref(branches[0]), new)
        again = self.run_sync()
        self.assertEqual(again.returncode, 1)
        self.assertIn("already exists", again.stdout)
        self.assertEqual(self.sync_branches(), branches)

    def test_moved_private_branch_rejects_the_plain_push(self) -> None:
        self.private_commit("private.txt", "mine\n")
        commit(self.upstream, "upstream.txt", "new\n")
        racer = self.clone("racer")
        raced = commit(racer, "race.txt", "pushed during the run\n")
        race = self.wrapper("racebin", "*HEAD:refs/heads/priv*",
                            f'"{self.bin / "git"}" -C "{racer}" push --quiet origin HEAD:refs/heads/priv')
        result = self.run_sync((race,))
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.ref("priv"), raced)

    def rewrite_upstream(self) -> str:
        commit(self.upstream, "c1.txt", "old\n")
        self.assertEqual(self.run_sync().returncode, 0)
        git(self.upstream, "reset", "--quiet", "--hard", "HEAD~1")
        return commit(self.upstream, "c1b.txt", "rewritten\n")

    def test_rewritten_upstream_resets_the_mirror_with_a_lease_and_merges(self) -> None:
        rewritten = self.rewrite_upstream()
        private = self.private_commit("private.txt", "mine\n")
        result = self.run_sync()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("resetting the main mirror", result.stdout)
        self.assertEqual(self.ref("main"), rewritten)
        self.assertEqual(git(self.origin, "log", "-1", "--format=%P", "priv").split(), [private, rewritten])

    def test_moved_mirror_fails_the_lease_before_the_private_branch_is_touched(self) -> None:
        self.rewrite_upstream()
        private = self.private_commit("private.txt", "mine\n")
        racer = self.clone("mirror-racer", "main")
        raced = commit(racer, "race.txt", "pushed during the run\n")
        race = self.wrapper("racebin", "*--force-with-lease*",
                            f'"{self.bin / "git"}" -C "{racer}" push --quiet origin HEAD:refs/heads/main')
        result = self.run_sync((race,))
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.ref("main"), raced)
        self.assertEqual(self.ref("priv"), private)
        self.assertEqual(self.sync_branches(), [])

    def test_no_push_to_the_private_or_sync_branch_uses_force(self) -> None:
        self.rewrite_upstream()
        self.private_commit("shared.txt", "private edit\n")
        commit(self.upstream, "shared.txt", "upstream edit\n")
        self.run_sync()
        pushes = self.push_log.read_text(encoding="utf-8").splitlines()
        targeted = [line for line in pushes if "refs/heads/priv" in line or "upstream-sync/" in line]
        self.assertTrue(targeted)
        for line in targeted:
            self.assertNotIn("--force", line)
            self.assertNotIn(" -f ", f" {line} ")
            self.assertNotIn(" +", line)

    def test_mirror_target_and_missing_settings_fail_before_any_push(self) -> None:
        commit(self.upstream, "upstream.txt", "new\n")
        for extra in self.fail_before_any_push():
            with self.subTest(extra=extra):
                self.assertNotEqual(self.run_sync(**extra).returncode, 0)
        self.assertFalse(self.push_log.exists())


@unittest.skipUnless(shutil.which("git") and shutil.which("bash"), "needs git and bash")
class GitlabRunnerTest(SyncCases, unittest.TestCase):
    """The gitlab runner syncs in the job's clone with the job's identity and opens requests by push options."""

    committer = "Sync <sync@example.com>"

    def run_sync(self, path_dirs: tuple[Path, ...] = (), **extra: str) -> subprocess.CompletedProcess[str]:
        job = self.tmp / "job"
        if job.exists():
            shutil.rmtree(job)
        job = self.clone("job")
        env = {
            **self.base_env(path_dirs),
            "CI_COMMIT_BRANCH": "priv",
            "CI_SERVER_URL": f"file://{self.origin.parent}",
            "CI_PROJECT_PATH": "origin",
            "UPSTREAM_URL": str(self.upstream),
            "SYNC_GIT_NAME": "Sync",
            "SYNC_GIT_EMAIL": "sync@example.com",
            **extra,
        }
        return subprocess.run(["bash", str(SYNC), "--runner", "gitlab"], cwd=job, env=env,
                              capture_output=True, text=True, check=False)

    def fail_before_any_push(self) -> list[dict[str, str]]:
        return [{"CI_COMMIT_BRANCH": "main"}, {"UPSTREAM_URL": ""}, {"SYNC_GIT_EMAIL": ""}]

    def test_mirror_pushes_and_requests_carry_gitlab_push_options(self) -> None:
        self.private_commit("shared.txt", "private edit\n")
        commit(self.upstream, "shared.txt", "upstream edit\n")
        self.run_sync()
        pushes = self.push_log.read_text(encoding="utf-8").splitlines()
        self.assertTrue(all("ci.skip" in line for line in pushes if "refs/heads/main" in line))
        self.assertTrue(any("merge_request.create" in line for line in pushes if "upstream-sync/" in line))

    def test_options_for_the_local_runner_are_refused(self) -> None:
        result = subprocess.run(["bash", str(SYNC), "--runner", "gitlab", "install"], env=self.base_env(()),
                                capture_output=True, text=True, check=False)
        self.assertNotEqual(result.returncode, 0)


@unittest.skipUnless(shutil.which("git") and shutil.which("bash"), "needs git and bash")
class GithubRunnerTest(SyncCases, unittest.TestCase):
    """The github runner syncs in the workflow's clone with a token secret and opens pull requests with gh."""

    committer = "Sync <sync@example.com>"

    def setUp(self) -> None:
        super().setUp()
        self.token = f"github_pat_{secrets.token_hex(8)}"
        # A stub gh stands in for GitHub; it logs its arguments and whether it got the token.
        self.gh_bin = self.tmp / "ghbin"
        self.gh_bin.mkdir()
        self.gh_log = self.tmp / "gh.log"
        (self.gh_bin / "gh").write_text(
            '#!/bin/sh\necho "$* token=${GH_TOKEN:+set} repo=${GH_REPO:-}" >> "$GH_LOG"\nexit "${GH_EXIT:-0}"\n',
            encoding="utf-8")
        (self.gh_bin / "gh").chmod(0o755)

    def run_sync(self, path_dirs: tuple[Path, ...] = (), **extra: str) -> subprocess.CompletedProcess[str]:
        job = self.tmp / "job"
        if job.exists():
            shutil.rmtree(job)
        job = self.clone("job")
        env = {
            **self.base_env((*path_dirs, self.gh_bin)),
            "GH_LOG": str(self.gh_log),
            "GITHUB_REF_NAME": "priv",
            "GITHUB_SERVER_URL": f"file://{self.origin.parent}",
            "GITHUB_REPOSITORY": "origin",
            "GITHUB_RUN_ID": "42",
            "UPSTREAM_URL": str(self.upstream),
            "SYNC_GIT_NAME": "Sync",
            "SYNC_GIT_EMAIL": "sync@example.com",
            "SYNC_TOKEN": self.token,
            **extra,
        }
        return subprocess.run(["bash", str(SYNC), "--runner", "github"], cwd=job, env=env,
                              capture_output=True, text=True, check=False)

    def fail_before_any_push(self) -> list[dict[str, str]]:
        return [{"GITHUB_REF_NAME": "main"}, {"UPSTREAM_URL": ""}, {"SYNC_GIT_EMAIL": ""}, NO_TOKEN]

    def conflict(self) -> subprocess.CompletedProcess[str]:
        self.private_commit("shared.txt", "private edit\n")
        commit(self.upstream, "shared.txt", "upstream edit\n")
        return self.run_sync()

    def test_a_missing_token_names_the_secret(self) -> None:
        commit(self.upstream, "upstream.txt", "new\n")
        result = self.run_sync(**NO_TOKEN)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("SYNC_TOKEN", result.stderr)
        self.assertFalse(self.push_log.exists())

    def test_a_conflict_opens_a_pull_request_with_the_token_and_never_prints_it(self) -> None:
        result = self.conflict()
        self.assertEqual(result.returncode, 1)
        calls = self.gh_log.read_text(encoding="utf-8")
        self.assertRegex(calls, r"pr create --base priv --head upstream-sync/\S+ .*token=set repo=origin")
        self.assertIn("actions/runs/42", calls)
        self.assertIn("opened a pull request into priv", result.stdout)
        pushes = self.push_log.read_text(encoding="utf-8")
        self.assertNotIn("ci.skip", pushes)
        for text in (result.stdout, result.stderr, pushes, calls):
            self.assertNotIn(self.token, text)
        self.assertNotIn(self.token, (self.tmp / "job" / ".git" / "config").read_text(encoding="utf-8"))

    def test_a_failing_gh_still_pushes_the_branch_and_says_so(self) -> None:
        self.private_commit("shared.txt", "private edit\n")
        commit(self.upstream, "shared.txt", "upstream edit\n")
        result = self.run_sync(GH_EXIT="1")
        self.assertEqual(result.returncode, 1)
        self.assertIn("gh could not open the pull request", result.stdout)
        self.assertEqual(len(self.sync_branches()), 1)

    def test_pushes_ask_the_credential_helper_for_the_token(self) -> None:
        # Before the private-branch push, ask git for a credential with the push's own options, as an HTTPS push does.
        probe = self.tmp / "probe"
        probe.mkdir()
        (probe / "git").write_text(
            '#!/usr/bin/env bash\nopts=()\nfor arg in "$@"; do [ "$arg" = push ] && break; opts+=("$arg"); done\n'
            'case "$*" in *HEAD:refs/heads/priv*)\n'
            f'  printf "protocol=https\\nhost=example\\n\\n" | GIT_TERMINAL_PROMPT=0 "{self.bin / "git"}" '
            f'"${{opts[@]}}" credential fill > "{self.tmp / "credential.log"}" ;;\nesac\n'
            f'exec "{self.bin / "git"}" "$@"\n', encoding="utf-8")
        (probe / "git").chmod(0o755)
        commit(self.upstream, "upstream.txt", "new\n")
        result = self.run_sync((probe,))
        self.assertEqual(result.returncode, 0, result.stderr)
        credential = (self.tmp / "credential.log").read_text(encoding="utf-8").splitlines()
        self.assertIn("username=x-access-token", credential)
        self.assertIn(f"password={self.token}", credential)


@unittest.skipUnless(shutil.which("git") and shutil.which("bash"), "needs git and bash")
class LocalRunnerTest(SyncCases, unittest.TestCase):
    """The local runner syncs in its own work clone with the user's identity."""

    committer = "Test <test@example.com>"

    def setUp(self) -> None:
        super().setUp()
        self.checkout = make_checkout(self.tmp, self.origin, self.upstream)
        self.home = self.tmp / "home"
        self.home.mkdir()

    def run_sync(self, path_dirs: tuple[Path, ...] = (), **extra: str) -> subprocess.CompletedProcess[str]:
        for key, value in extra.items():
            if value:
                git(self.checkout, "config", f"dotagents.privateFork.{key}", value)
            else:
                subprocess.run(["git", "config", "--unset", f"dotagents.privateFork.{key}"], cwd=self.checkout,
                               env=git_env(), check=False)
        env = {**self.base_env(path_dirs), "HOME": str(self.home), "XDG_CACHE_HOME": str(self.tmp / "cache")}
        return subprocess.run(["bash", str(self.checkout / "scripts" / SYNC.name), "--runner", "local", "run"],
                              cwd=self.tmp, env=env, capture_output=True, text=True, check=False)

    def fail_before_any_push(self) -> list[dict[str, str]]:
        return [{"branch": "main"}, {"branch": "priv", "publicUrl": ""}]

    def test_a_conflict_without_a_provider_asks_for_the_request_by_hand(self) -> None:
        self.private_commit("shared.txt", "private edit\n")
        commit(self.upstream, "shared.txt", "upstream edit\n")
        result = self.run_sync()
        self.assertIn("open a request from it into priv by hand", result.stdout)
        self.assertNotIn("ci.skip", self.push_log.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
