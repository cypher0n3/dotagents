"""Offline tests for the local runner of scripts/private_fork_sync.sh: its work clone, lock,
requests, scheduling, and notifications.

The algorithm cases both runners share are in test_private_fork_sync.py. Here stub `uname`,
`launchctl`, `systemctl`, `gh`, `osascript`, and `notify-send` commands stand in for the
system, and HOME and XDG_CACHE_HOME point into the temporary directory.
"""

from __future__ import annotations

import os
import plistlib
import shutil
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

from private_fork_test_support import SYNC, commit, git, git_env
from test_private_fork_sync import make_checkout

STUB = '#!/bin/sh\necho "$(basename "$0") $*" >> "$STUB_LOG"\nexit "${STUB_EXIT:-0}"\n'


@unittest.skipUnless(shutil.which("git") and shutil.which("bash"), "needs git and bash")
class LocalRunnerTest(unittest.TestCase):
    """The local runner works in its own clone, takes a lock, and manages its own scheduler files only."""

    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.upstream = self.tmp / "upstream"
        git(self.tmp, "init", "--quiet", "--initial-branch=main", str(self.upstream))
        commit(self.upstream, "shared.txt", "base\n")
        self.origin = self.new_origin("origin.git")
        self.checkout = make_checkout(self.tmp, self.origin, self.upstream)
        self.home = self.tmp / "home"
        self.home.mkdir()
        self.cache = self.tmp / "cache"
        self.bin = self.tmp / "bin"
        self.bin.mkdir()
        self.stub_log = self.tmp / "stub.log"
        for tool in ("launchctl", "systemctl", "gh", "osascript", "notify-send", "journalctl"):
            self.stub(tool)
        self.set_system("Darwin")

    def new_origin(self, name: str) -> Path:
        origin = self.tmp / "private" / name
        git(self.tmp, "init", "--quiet", "--bare", str(origin))
        git(origin, "config", "receive.advertisePushOptions", "true")
        git(self.upstream, "push", "--quiet", str(origin), "main:main", "main:priv")
        return origin

    def stub(self, name: str, text: str = STUB) -> None:
        (self.bin / name).write_text(text, encoding="utf-8")
        (self.bin / name).chmod(0o755)

    def set_system(self, system: str) -> None:
        self.stub("uname", f"#!/bin/sh\necho {system}\n")

    def run_local(self, *args: str, checkout: Path | None = None, **extra: str) -> subprocess.CompletedProcess[str]:
        script = (checkout or self.checkout) / "scripts" / SYNC.name
        env = {
            **git_env(),
            "PATH": f"{self.bin}{os.pathsep}{os.environ['PATH']}",
            "HOME": str(self.home),
            "XDG_CACHE_HOME": str(self.cache),
            "XDG_CONFIG_HOME": str(self.home / ".config"),
            "STUB_LOG": str(self.stub_log),
            **extra,
        }
        return subprocess.run(["bash", str(script), "--runner", "local", *args], cwd=self.tmp, env=env,
                              capture_output=True, text=True, check=False)

    def stub_calls(self) -> str:
        return self.stub_log.read_text(encoding="utf-8") if self.stub_log.exists() else ""

    def wait_for_call(self, text: str) -> str:
        """The macOS alert runs detached, so its stub may write after the run exits."""
        deadline = time.monotonic() + 5
        while text not in self.stub_calls() and time.monotonic() < deadline:
            time.sleep(0.05)
        return self.stub_calls()

    def work_clones(self) -> list[Path]:
        root = self.cache / "dotagents" / "private-fork-sync"
        return sorted(path for path in root.iterdir() if path.is_dir() and not path.name.endswith(".lock"))

    def conflict(self) -> None:
        work = self.tmp / "private-work"
        git(self.tmp, "clone", "--quiet", "--branch", "priv", str(self.origin), str(work))
        commit(work, "shared.txt", "private edit\n")
        git(work, "push", "--quiet", "origin", "priv")
        shutil.rmtree(work)
        commit(self.upstream, "shared.txt", "upstream edit\n")

    # Work clone and lock.

    def test_the_users_clone_is_never_touched(self) -> None:
        commit(self.checkout, "tracked.txt", "one\n")
        git(self.checkout, "switch", "--quiet", "-c", "elsewhere")
        (self.checkout / "tracked.txt").write_text("edited, not staged\n", encoding="utf-8")
        (self.checkout / "untracked.txt").write_text("loose\n", encoding="utf-8")
        before = (git(self.checkout, "status", "--porcelain"), git(self.checkout, "rev-parse", "HEAD"),
                  git(self.checkout, "branch", "--show-current"))
        new = commit(self.upstream, "upstream.txt", "new\n")
        result = self.run_local("run")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(git(self.origin, "rev-parse", "priv"), new)
        after = (git(self.checkout, "status", "--porcelain"), git(self.checkout, "rev-parse", "HEAD"),
                 git(self.checkout, "branch", "--show-current"))
        self.assertEqual(after, before)

    def test_two_forks_get_two_work_clones_and_a_broken_one_is_cloned_again(self) -> None:
        self.assertEqual(self.run_local("run").returncode, 0)
        other = make_checkout(self.tmp, self.new_origin("other.git"), self.upstream, name="other-checkout")
        self.assertEqual(self.run_local("run", checkout=other).returncode, 0)
        clones = self.work_clones()
        self.assertEqual(len(clones), 2)
        for clone in clones:
            shutil.rmtree(clone / ".git")
            (clone / "junk.txt").write_text("left behind\n", encoding="utf-8")
        result = self.run_local("run")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("cloning again", result.stderr)
        self.assertEqual(len(self.work_clones()), 2)

    def test_a_held_lock_exits_zero_and_a_stale_lock_is_removed(self) -> None:
        self.assertEqual(self.run_local("run").returncode, 0)
        lock = Path(f"{self.work_clones()[0]}.lock")
        lock.mkdir()
        (lock / "pid").write_text(f"{os.getpid()}\n", encoding="utf-8")
        new = commit(self.upstream, "upstream.txt", "new\n")
        held = self.run_local("run")
        self.assertEqual(held.returncode, 0, held.stderr)
        self.assertIn("will finish the work", held.stdout)
        self.assertNotEqual(git(self.origin, "rev-parse", "priv"), new)
        (lock / "pid").write_text("999999\n", encoding="utf-8")
        stale = self.run_local("run")
        self.assertEqual(stale.returncode, 0, stale.stderr)
        self.assertIn("stale lock", stale.stderr)
        self.assertEqual(git(self.origin, "rev-parse", "priv"), new)
        self.assertFalse(lock.exists())

    def test_dry_run_changes_nothing(self) -> None:
        commit(self.upstream, "upstream.txt", "new\n")
        before = git(self.origin, "show-ref")
        result = self.run_local("run", "--dry-run")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("would: move main", result.stdout)
        self.assertEqual(git(self.origin, "show-ref"), before)
        self.assertFalse(self.cache.exists())

    # Requests.

    def test_a_conflict_on_github_opens_a_pull_request_with_gh(self) -> None:
        git(self.checkout, "config", "dotagents.privateFork.provider", "github")
        self.conflict()
        result = self.run_local("run")
        self.assertEqual(result.returncode, 1)
        self.assertIn("opened a pull request into priv", result.stdout)
        self.assertRegex(self.stub_calls(), r"gh pr create --base priv --head upstream-sync/")

    def test_a_failing_gh_still_pushes_the_branch_and_says_so(self) -> None:
        git(self.checkout, "config", "dotagents.privateFork.provider", "github")
        self.conflict()
        result = self.run_local("run", STUB_EXIT="1")
        self.assertEqual(result.returncode, 1)
        self.assertIn("gh could not open the pull request", result.stdout)
        self.assertEqual(len(git(self.origin, "for-each-ref", "refs/heads/upstream-sync").splitlines()), 1)

    def test_a_conflict_on_gitlab_opens_a_merge_request_by_push_options(self) -> None:
        git(self.checkout, "config", "dotagents.privateFork.provider", "gitlab")
        self.conflict()
        result = self.run_local("run")
        self.assertEqual(result.returncode, 1)
        self.assertIn("opened a merge request into priv", result.stdout)
        self.assertNotIn("gh ", self.stub_calls())

    def test_an_unknown_provider_fails_before_any_push(self) -> None:
        git(self.checkout, "config", "dotagents.privateFork.provider", "bitbucket")
        before = git(self.origin, "show-ref")
        result = self.run_local("run")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("provider", result.stderr)
        self.assertEqual(git(self.origin, "show-ref"), before)

    # Notifications.

    def test_a_failed_scheduled_run_notifies_and_a_failing_notifier_keeps_the_status(self) -> None:
        self.conflict()
        interactive = self.run_local("run")
        self.assertEqual(interactive.returncode, 1)
        self.assertNotIn("osascript", self.stub_calls())
        scheduled = self.run_local("run", DOTAGENTS_PRIVATE_FORK_SYNC_SCHEDULED="1", STUB_EXIT="7")
        self.assertEqual(scheduled.returncode, 1)
        alert = "osascript -e display alert \"dotagents\""
        self.assertIn(alert, self.wait_for_call(alert))
        self.set_system("Linux")
        self.run_local("run", DOTAGENTS_PRIVATE_FORK_SYNC_SCHEDULED="1")
        self.assertIn("notify-send --urgency critical dotagents", self.stub_calls())

    def test_a_scheduled_run_missing_a_key_notifies(self) -> None:
        git(self.checkout, "config", "--unset", "dotagents.privateFork.privateUrl")
        result = self.run_local("run", DOTAGENTS_PRIVATE_FORK_SYNC_SCHEDULED="1")
        self.assertEqual(result.returncode, 1)
        self.assertIn("just private-fork-setup", result.stderr)
        self.assertIn("osascript", self.wait_for_call("osascript"))

    # Scheduling.

    def plist(self) -> Path:
        agents = self.home / "Library" / "LaunchAgents"
        files = list(agents.glob("com.dotagents.private-fork-sync.*.plist"))
        self.assertEqual(len(files), 1)
        return files[0]

    def test_install_on_macos_renders_the_agent_and_replaces_it(self) -> None:
        result = self.run_local("install")
        self.assertEqual(result.returncode, 0, result.stderr)
        data = plistlib.loads(self.plist().read_bytes())
        script = str(self.checkout / "scripts" / SYNC.name)
        self.assertEqual(data["ProgramArguments"], ["/bin/bash", script, "--runner", "local", "run"])
        self.assertEqual(data["StartCalendarInterval"], {"Hour": 7, "Minute": 30})
        self.assertIn(str(self.bin), data["EnvironmentVariables"]["PATH"])
        self.assertTrue(data["AbandonProcessGroup"])
        self.assertIn("launchctl bootstrap", self.stub_calls())
        again = self.run_local("install", "--at", "18:05")
        self.assertEqual(again.returncode, 0, again.stderr)
        self.assertEqual(plistlib.loads(self.plist().read_bytes())["StartCalendarInterval"], {"Hour": 18, "Minute": 5})
        self.assertIn("launchctl bootout", self.stub_calls())

    def test_the_time_comes_from_the_flag_then_the_environment_then_the_default(self) -> None:
        cases = ((("--at", "06:15"), {"DOTAGENTS_PRIVATE_FORK_SYNC_AT": "21:40"}, {"Hour": 6, "Minute": 15}),
                 ((), {"DOTAGENTS_PRIVATE_FORK_SYNC_AT": "21:40"}, {"Hour": 21, "Minute": 40}),
                 ((), {}, {"Hour": 7, "Minute": 30}))
        for args, env, expected in cases:
            with self.subTest(args=args, env=env):
                result = self.run_local("install", *args, **env)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(plistlib.loads(self.plist().read_bytes())["StartCalendarInterval"], expected)

    def test_a_malformed_time_from_either_source_writes_nothing(self) -> None:
        for args, env, source in ((("--at", "7:30"), {}, "--at"), (("--at", "24:00"), {}, "--at"),
                                  ((), {"DOTAGENTS_PRIVATE_FORK_SYNC_AT": "noon"}, "DOTAGENTS_PRIVATE_FORK_SYNC_AT")):
            with self.subTest(args=args, env=env):
                result = self.run_local("install", *args, **env)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(source, result.stderr)
                self.assertFalse((self.home / "Library").exists())

    def test_install_on_linux_writes_a_service_and_a_persistent_timer(self) -> None:
        self.set_system("Linux")
        result = self.run_local("install", "--at", "05:00")
        self.assertEqual(result.returncode, 0, result.stderr)
        units = self.home / ".config" / "systemd" / "user"
        service = next(units.glob("dotagents-private-fork-sync-*.service")).read_text(encoding="utf-8")
        timer = next(units.glob("dotagents-private-fork-sync-*.timer")).read_text(encoding="utf-8")
        self.assertIn(f'"{self.checkout / "scripts" / SYNC.name}" --runner local run', service)
        self.assertIn("OnCalendar=*-*-* 05:00:00", timer)
        self.assertIn("Persistent=true", timer)
        self.assertIn("systemctl --user enable --now", self.stub_calls())

    def test_uninstall_removes_only_its_own_files(self) -> None:
        self.assertEqual(self.run_local("install").returncode, 0)
        neighbor = self.home / "Library" / "LaunchAgents" / "com.example.other.plist"
        neighbor.write_text("someone else's\n", encoding="utf-8")
        result = self.run_local("uninstall")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(list(neighbor.parent.glob("com.dotagents.*")), [])
        self.assertTrue(neighbor.exists())
        self.assertEqual(self.run_local("uninstall").returncode, 0)

    def test_any_other_system_and_dry_run_write_nothing(self) -> None:
        dry = self.run_local("install", "--dry-run")
        self.assertEqual(dry.returncode, 0, dry.stderr)
        self.assertIn("would: write", dry.stdout)
        self.assertFalse((self.home / "Library").exists())
        self.set_system("FreeBSD")
        other = self.run_local("install")
        self.assertNotEqual(other.returncode, 0)
        self.assertIn("by hand", other.stderr)
        self.assertEqual(list(self.home.iterdir()), [])

    def test_status_reports_whether_the_job_is_scheduled(self) -> None:
        self.assertIn("not scheduled", self.run_local("status").stdout)
        self.assertEqual(self.run_local("install", "--at", "09:45").returncode, 0)
        status = self.run_local("status")
        self.assertEqual(status.returncode, 0, status.stderr)
        self.assertIn("scheduled by:", status.stdout)
        self.assertIn("daily at 09:45", status.stdout)

    def test_status_reports_a_linux_install_missing_its_timer(self) -> None:
        self.set_system("Linux")
        self.assertEqual(self.run_local("install").returncode, 0)
        units = self.home / ".config" / "systemd" / "user"
        next(units.glob("dotagents-private-fork-sync-*.timer")).unlink()
        status = self.run_local("status")
        self.assertEqual(status.returncode, 0, status.stderr)
        self.assertIn("timer is missing", status.stdout)


if __name__ == "__main__":
    unittest.main()
