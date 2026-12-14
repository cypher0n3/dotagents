"""Offline tests for templates/private-fork/gitlab/sync-upstream.sh.

Each test builds a throwaway upstream repository and a bare stand-in for the private
project, then runs the script in a clone of the latter. Fake `just` and `pip` commands
stand in for the CI run, and a `git` wrapper logs every push, so nothing leaves the
temporary directory.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from private_fork_test_support import GUARD, SYNC, commit, git, git_env

MERGE_MESSAGE = "Merge upstream main into priv"
FAKE_JUST = """#!/bin/sh
echo "$*" >> "$FAKE_JUST_LOG"
[ "$1" = ci ] || exit 0
if [ -n "${FAKE_CI_PUSH_FROM:-}" ]; then
    git -C "$FAKE_CI_PUSH_FROM" push --quiet origin HEAD:refs/heads/priv || exit 1
fi
[ -z "${FAKE_CI_FAIL:-}" ]
"""


@unittest.skipUnless(shutil.which("git") and shutil.which("bash"), "needs git and bash")
class SyncUpstreamTest(unittest.TestCase):
    """The sync fast-forwards or merges, falls back to a merge request branch, and never forces the private branch."""

    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.upstream = self.tmp / "upstream"
        self.origin = self.tmp / "private" / "origin.git"
        git(self.tmp, "init", "--quiet", "--initial-branch=main", str(self.upstream))
        commit(self.upstream, "shared.txt", "base\n")
        git(self.tmp, "init", "--quiet", "--bare", str(self.origin))
        git(self.origin, "config", "receive.advertisePushOptions", "true")
        git(self.upstream, "push", "--quiet", str(self.origin), "main:main", "main:priv")
        self.bin = self.tmp / "bin"
        self.bin.mkdir()
        (self.bin / "just").write_text(FAKE_JUST, encoding="utf-8")
        (self.bin / "pip").write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        real_git = shutil.which("git")
        (self.bin / "git").write_text(
            '#!/bin/sh\ncase " $* " in *" push "*) echo "$*" >> "$PUSH_LOG";; esac\n'
            f'exec "{real_git}" "$@"\n', encoding="utf-8")
        for tool in ("just", "pip", "git"):
            (self.bin / tool).chmod(0o755)
        self.push_log = self.tmp / "push.log"
        # Setup puts both scripts in .private-fork/.
        self.scripts = self.tmp / ".private-fork"
        self.scripts.mkdir()
        for script in (SYNC, GUARD):
            shutil.copy(script, self.scripts)

    def clone(self, name: str, branch: str = "priv") -> Path:
        path = self.tmp / name
        git(self.tmp, "clone", "--quiet", "--branch", branch, str(self.origin), str(path))
        return path

    def private_commit(self, name: str, text: str) -> str:
        work = self.clone("private-work")
        sha = commit(work, name, text)
        git(work, "push", "--quiet", "origin", "priv")
        shutil.rmtree(work)
        return sha

    def ref(self, name: str) -> str:
        return git(self.origin, "rev-parse", name)

    def sync_branches(self) -> list[str]:
        return git(self.origin, "for-each-ref", "--format=%(refname)", "refs/heads/upstream-sync").split()

    def run_sync(self, path_dirs: tuple[Path, ...] = (), **extra: str) -> subprocess.CompletedProcess[str]:
        job = self.tmp / "job"
        if job.exists():
            shutil.rmtree(job)
        job = self.clone("job")
        dirs = [*path_dirs, self.bin]
        env = {
            **git_env(),
            "PATH": os.pathsep.join([*map(str, dirs), os.environ["PATH"]]),
            "CI_COMMIT_BRANCH": "priv",
            "CI_SERVER_URL": f"file://{self.origin.parent}",
            "CI_PROJECT_PATH": "origin",
            "UPSTREAM_URL": str(self.upstream),
            "SYNC_GIT_NAME": "Sync",
            "SYNC_GIT_EMAIL": "sync@example.com",
            "FAKE_JUST_LOG": str(self.tmp / "just.log"),
            "PUSH_LOG": str(self.push_log),
            **extra,
        }
        return subprocess.run(["bash", str(self.scripts / SYNC.name)], cwd=job, env=env,
                              capture_output=True, text=True, check=False)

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
        self.assertIn("ci", (self.tmp / "just.log").read_text(encoding="utf-8").split())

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
                         "Sync <sync@example.com>|Sync <sync@example.com>")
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

    def test_failed_ci_after_merge_pushes_a_sync_branch(self) -> None:
        private = self.private_commit("private.txt", "mine\n")
        commit(self.upstream, "upstream.txt", "new\n")
        result = self.run_sync(FAKE_CI_FAIL="1")
        self.assertEqual(result.returncode, 1)
        self.assertEqual(self.ref("priv"), private)
        branches = self.sync_branches()
        self.assertEqual(len(branches), 1)
        self.assertEqual(git(self.origin, "log", "-1", "--format=%s", branches[0]), MERGE_MESSAGE)

    def test_failed_ci_with_nothing_new_opens_no_branch(self) -> None:
        result = self.run_sync(SYNC_SIMULATE_CI_FAILURE="true")
        self.assertEqual(result.returncode, 1)
        self.assertEqual(self.sync_branches(), [])

    def test_moved_private_branch_rejects_the_plain_push(self) -> None:
        self.private_commit("private.txt", "mine\n")
        commit(self.upstream, "upstream.txt", "new\n")
        racer = self.clone("racer")
        raced = commit(racer, "race.txt", "pushed during the run\n")
        result = self.run_sync(FAKE_CI_PUSH_FROM=str(racer))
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
        wrapper = self.tmp / "racebin"
        wrapper.mkdir()
        (wrapper / "git").write_text(
            "#!/bin/sh\n"
            f'case "$*" in *--force-with-lease*) "{self.bin / "git"}" -C "{racer}" push --quiet origin '
            "HEAD:refs/heads/main || exit 1;; esac\n"
            f'exec "{self.bin / "git"}" "$@"\n', encoding="utf-8")
        (wrapper / "git").chmod(0o755)
        result = self.run_sync((wrapper,))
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

    def test_mirror_target_and_missing_variables_fail_before_any_push(self) -> None:
        commit(self.upstream, "upstream.txt", "new\n")
        for extra in ({"CI_COMMIT_BRANCH": "main"}, {"UPSTREAM_URL": ""}, {"SYNC_GIT_EMAIL": ""}):
            with self.subTest(extra=extra):
                self.assertNotEqual(self.run_sync(**extra).returncode, 0)
        self.assertFalse(self.push_log.exists())


if __name__ == "__main__":
    unittest.main()
