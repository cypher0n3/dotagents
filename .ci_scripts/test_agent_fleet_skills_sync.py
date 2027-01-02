#!/usr/bin/env python3
"""Tests for the skills checkout sync: pull, behind count, scheduling, the setup-check item, and kickoff.

Every checkout is a temporary clone of a temporary bare repository, so a fetch reads a local path and never the
network; the scheduler runner is a fake that records commands, so no test touches launchd or systemd.
"""

from __future__ import annotations

import io
import unittest
from datetime import datetime
from pathlib import Path

from agent_fleet_setup_support import World, item
from agent_fleet_test_support import NO_XDG_ENV, FakeHerdrRun, agent, agent_list_json, call_main, lib, make_work_root
from git_test_support import git, scrubbed_os_environ
from scratch_env import make_temp_dir

sync = lib("skills_sync")
cli = lib("skills_sync_cli")
hygiene = lib("hygiene")
kickoff = lib("kickoff")
herdr = lib("herdr")
yamlio = lib("yamlio")
NOW = datetime(2026, 12, 18, 9, 0)


class Upstream:
    """A bare upstream, a writer clone that pushes to it, and the checkout under test."""

    def __init__(self, base: Path) -> None:
        self.bare = base / "upstream.git"
        self.pushed = 0
        git(base, "init", "-q", "--bare", "-b", "main", str(self.bare))
        self.writer = base / "writer"
        git(base, "clone", "-q", str(self.bare), str(self.writer))
        git(self.writer, "switch", "-q", "-c", "main")
        self.commit("README.md", "one\n")
        git(self.writer, "push", "-q", "origin", "main")
        self.checkout = base / "checkout"
        git(base, "clone", "-q", str(self.bare), str(self.checkout))

    def commit(self, name: str, text: str, repo: Path | None = None) -> None:
        """Write one file and commit it in repo (default the writer clone)."""
        repo = repo or self.writer
        (repo / name).write_text(text, encoding="utf-8")
        git(repo, "add", name)
        git(repo, "commit", "-q", "-m", f"change {name}")

    def push_commits(self, count: int, branch: str = "main") -> None:
        """Push count new commits to the upstream branch."""
        for _ in range(count):
            self.pushed += 1
            self.commit(f"file{self.pushed}.txt", f"{self.pushed}\n")
        git(self.writer, "push", "-q", "origin", f"HEAD:{branch}")

    def head(self) -> str:
        """Return the checkout's HEAD commit."""
        return git(self.checkout, "rev-parse", "HEAD")


class RecordingGit:
    """The real git runner, recording each call so a test can prove kickoff never fetched."""

    def __init__(self) -> None:
        self.calls: list[list[str]] = []

    def __call__(self, argv: list[str], repo: Path) -> str:
        self.calls.append(list(argv))
        return hygiene.git_runner(argv, repo)

    def fetched(self) -> bool:
        """Return whether any call was a fetch."""
        return any(call[0] == "fetch" for call in self.calls)


class SyncCase(unittest.TestCase):
    def setUp(self) -> None:
        self.enterContext(scrubbed_os_environ())
        self.base = make_temp_dir(self)
        self.up = Upstream(self.base)
        self.git = hygiene.git_runner


class PullTest(SyncCase):
    def test_the_target_is_origin_main_without_a_private_fork(self) -> None:
        self.assertEqual(sync.target(self.git, self.up.checkout).ref, "origin/main")

    def test_the_target_is_the_private_forks_branch_when_one_is_configured(self) -> None:
        git(self.up.checkout, "config", "dotagents.privateFork.remote", "fork")
        self.assertEqual(sync.target(self.git, self.up.checkout).ref, "fork/priv")
        git(self.up.checkout, "config", "dotagents.privateFork.branch", "mine")
        self.assertEqual(sync.target(self.git, self.up.checkout).ref, "fork/mine")

    def test_behind_counts_the_last_fetched_target_without_fetching(self) -> None:
        self.up.push_commits(3)
        goal = sync.target(self.git, self.up.checkout)
        self.assertEqual(sync.behind(self.git, self.up.checkout, goal), 0)
        git(self.up.checkout, "fetch", "-q", "origin")
        self.assertEqual(sync.behind(self.git, self.up.checkout, goal), 3)

    def test_behind_on_a_target_never_fetched_names_the_remedy(self) -> None:
        with self.assertRaisesRegex(sync.FleetError, "never fetched.*skills_sync.py pull"):
            sync.behind(self.git, self.up.checkout, sync.Target("fork", "priv"))

    def test_pull_fast_forwards_and_keeps_local_changes(self) -> None:
        self.up.push_commits(2)
        (self.up.checkout / "README.md").write_text("edited\n", encoding="utf-8")
        (self.up.checkout / "untracked.txt").write_text("mine\n", encoding="utf-8")
        message = sync.pull(self.git, self.up.checkout)
        self.assertIn("by 2 commit(s) to origin/main", message)
        self.assertEqual(self.up.head(), git(self.up.writer, "rev-parse", "HEAD"))
        self.assertEqual((self.up.checkout / "README.md").read_text(encoding="utf-8"), "edited\n")
        self.assertTrue((self.up.checkout / "untracked.txt").is_file())

    def test_pull_when_current_changes_nothing(self) -> None:
        before = self.up.head()
        self.assertIn("is current with origin/main", sync.pull(self.git, self.up.checkout))
        self.assertEqual(self.up.head(), before)

    def test_pull_refuses_local_commits_and_names_the_remedy(self) -> None:
        self.up.push_commits(1)
        self.up.commit("local.txt", "local\n", self.up.checkout)
        before = self.up.head()
        with self.assertRaisesRegex(sync.FleetError, "1 local commit.*cannot fast-forward.*pull again"):
            sync.pull(self.git, self.up.checkout)
        self.assertEqual(self.up.head(), before)

    def test_pull_refuses_another_branch_and_a_detached_head(self) -> None:
        git(self.up.checkout, "switch", "-q", "-c", "work")
        with self.assertRaisesRegex(sync.FleetError, "on branch work, not main; run git switch main there, "
                                    "or.*git config dotagents.privateFork.remote.*just private-fork-setup.*"
                                    "upstream.*then pull again"):
            sync.pull(self.git, self.up.checkout)
        git(self.up.checkout, "switch", "-q", "--detach", "main")
        with self.assertRaisesRegex(sync.FleetError, "detached HEAD"):
            sync.pull(self.git, self.up.checkout)

    def test_pull_refuses_local_changes_to_files_it_updates(self) -> None:
        self.up.commit("README.md", "upstream\n")
        git(self.up.writer, "push", "-q", "origin", "main")
        (self.up.checkout / "README.md").write_text("local\n", encoding="utf-8")
        before = self.up.head()
        with self.assertRaisesRegex(sync.FleetError, "commit or discard the local changes"):
            sync.pull(self.git, self.up.checkout)
        self.assertEqual(self.up.head(), before)
        self.assertEqual((self.up.checkout / "README.md").read_text(encoding="utf-8"), "local\n")

    def test_pull_follows_the_private_forks_branch(self) -> None:
        git(self.up.checkout, "remote", "add", "fork", str(self.up.bare))
        git(self.up.checkout, "config", "dotagents.privateFork.remote", "fork")
        git(self.up.checkout, "switch", "-q", "-c", "priv")
        self.up.push_commits(2, branch="priv")
        self.up.push_commits(1)
        self.assertIn("to fork/priv", sync.pull(self.git, self.up.checkout))
        self.assertEqual(self.up.head(), git(self.up.bare, "rev-parse", "priv"))


class UpstreamTargetTest(SyncCase):
    """A clone on a non-main branch with an upstream and no private-fork keys follows that upstream."""

    def setUp(self) -> None:
        super().setUp()
        self.up.push_commits(1, branch="priv")
        git(self.up.checkout, "fetch", "-q", "origin")
        git(self.up.checkout, "switch", "-q", "-c", "local-priv", "--track", "origin/priv")

    def test_the_target_is_the_branchs_upstream_with_a_note(self) -> None:
        goal = sync.target(self.git, self.up.checkout)
        self.assertEqual(goal.ref, "origin/priv")
        self.assertIn("Note: following origin/priv, the upstream of branch local-priv", goal.note)
        self.assertIn("git config dotagents.privateFork.remote origin", goal.note)
        self.assertIn("git config dotagents.privateFork.branch priv", goal.note)
        self.assertIn("just private-fork-setup", goal.note)
        self.assertEqual(goal.warning, "")

    def test_behind_and_pull_use_the_upstream_and_pull_fast_forwards(self) -> None:
        self.up.push_commits(2, branch="priv")
        self.up.push_commits(1)
        goal = sync.target(self.git, self.up.checkout)
        git(self.up.checkout, "fetch", "-q", "origin")
        self.assertEqual(sync.behind(self.git, self.up.checkout, goal), 2)
        self.assertIn("by 2 commit(s) to origin/priv", sync.pull(self.git, self.up.checkout))
        self.assertEqual(self.up.head(), git(self.up.bare, "rev-parse", "priv"))

    def test_the_private_fork_setting_wins_over_the_upstream(self) -> None:
        git(self.up.checkout, "config", "dotagents.privateFork.remote", "fork")
        goal = sync.target(self.git, self.up.checkout)
        self.assertEqual((goal.ref, goal.note, goal.warning), ("fork/priv", "", ""))

    def test_main_with_an_upstream_targets_origin_main_without_a_note(self) -> None:
        git(self.up.checkout, "switch", "-q", "main")
        goal = sync.target(self.git, self.up.checkout)
        self.assertEqual((goal.ref, goal.note, goal.warning), ("origin/main", "", ""))

    def test_a_branch_without_an_upstream_falls_back_with_a_warning(self) -> None:
        git(self.up.checkout, "switch", "-q", "-c", "loose")
        goal = sync.target(self.git, self.up.checkout)
        self.assertEqual((goal.ref, goal.note), ("origin/main", ""))
        self.assertRegex(goal.warning, r"^Warning: branch loose is checked out.*origin/main.*may not")
        git(self.up.checkout, "switch", "-q", "--detach", "main")
        self.assertIn("a detached HEAD is checked out", sync.target(self.git, self.up.checkout).warning)

    def test_a_local_upstream_is_not_a_target(self) -> None:
        git(self.up.checkout, "switch", "-q", "-c", "child", "--track", "main")
        self.assertEqual(sync.target(self.git, self.up.checkout).ref, "origin/main")


class RecordedTest(unittest.TestCase):
    def test_recorded_answers(self) -> None:
        cases = [({}, ("", "", "")),
                 ({"skills_sync": "manual"}, ("manual", "", "")),
                 ({"skills_sync": "kickoff", "skills_sync_at": "07:30"}, ("kickoff", "", "")),
                 ({"skills_sync": "scheduled", "skills_sync_at": "07:30"}, ("scheduled", "07:30", ""))]
        for setup, expected in cases:
            with self.subTest(setup=setup):
                self.assertEqual(sync.recorded(setup), expected)
        for setup, problem in (({"skills_sync": "daily"}, "not one of scheduled, kickoff, manual"),
                               ({"skills_sync": "scheduled"}, "skills_sync_at is None"),
                               ({"skills_sync": "scheduled", "skills_sync_at": "7:30"}, "not a 24-hour")):
            with self.subTest(setup=setup):
                self.assertIn(problem, sync.recorded(setup)[2])


class FakeScheduler:
    """Stands in for launchctl and systemctl, which a test must never run for real."""

    def __init__(self, code: int = 0) -> None:
        self.calls: list[str] = []
        self.code = code

    def __call__(self, argv: list[str]) -> tuple[int, str, str]:
        self.calls.append(" ".join(argv))
        return self.code, "", "refused" if self.code else ""


class FakeInstaller:
    """Stands in for scripts/install.sh, which changes the user's home and must never run in a test."""

    def __init__(self, code: int = 0) -> None:
        self.calls: list[Path] = []
        self.code = code

    def __call__(self, checkout: Path) -> int:
        self.calls.append(checkout)
        return self.code


class CommandTest(SyncCase):
    def setUp(self) -> None:
        super().setUp()
        self.home = self.base / "home"
        self.env = {"HOME": str(self.home), "XDG_CONFIG_HOME": str(self.base / "cfg"), "PATH": "/usr/bin:/bin"}
        self.scheduler = FakeScheduler()
        self.installer = FakeInstaller()

    def run_cli(self, *argv: str, system: str = "Darwin", checkout: Path | None = None) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        code = cli.main(list(argv), cli.Io(env=self.env, checkout=checkout or self.up.checkout, git=self.git,
                                           scheduler_run=self.scheduler, system=system, python="/usr/bin/python3",
                                           uid=501, out=out, err=err, installer=self.installer,
                                           now=lambda: 1_800_000_000.0))
        return code, out.getvalue(), err.getvalue()

    def test_pull_and_behind_from_the_command_line(self) -> None:
        self.up.push_commits(2)
        self.assertEqual(self.run_cli("behind")[1], "0 commit(s) behind origin/main as last fetched\n")
        code, out, _ = self.run_cli("pull")
        self.assertEqual(code, 0)
        self.assertIn("by 2 commit(s)", out)

    def test_pull_and_behind_on_a_tracking_branch_print_the_note(self) -> None:
        self.up.push_commits(2, branch="priv")
        git(self.up.checkout, "fetch", "-q", "origin")
        git(self.up.checkout, "switch", "-q", "-c", "priv", "--track", "origin/priv")
        self.up.push_commits(1, branch="priv")
        code, out, err = self.run_cli("behind")
        self.assertEqual((code, out), (0, "0 commit(s) behind origin/priv as last fetched\n"))
        self.assertRegex(err, r"^Note: following origin/priv, the upstream of branch priv.*\n$")
        code, out, err = self.run_cli("pull")
        self.assertEqual(code, 0)
        self.assertIn("by 1 commit(s) to origin/priv", out)
        self.assertRegex(err, r"^Note: following origin/priv")

    def test_behind_on_the_fallback_from_another_branch_warns(self) -> None:
        git(self.up.checkout, "switch", "-q", "-c", "loose")
        code, out, err = self.run_cli("behind")
        self.assertEqual((code, out), (0, "0 commit(s) behind origin/main as last fetched\n"))
        self.assertRegex(err, r"^Warning: branch loose is checked out.*origin/main.*\n$")
        code, _, err = self.run_cli("pull")
        self.assertEqual(code, 1)
        self.assertRegex(err, r"^Error: .*run git switch main there, or.*privateFork.*\n$")

    def test_a_refused_pull_is_one_error_line_and_exit_1(self) -> None:
        self.up.commit("local.txt", "local\n", self.up.checkout)
        self.up.push_commits(1)
        code, _, err = self.run_cli("pull")
        self.assertEqual(code, 1)
        self.assertRegex(err, r"^Error: .*cannot fast-forward.*pull again\n$")

    def test_a_folder_that_is_not_a_clone_has_nothing_to_sync(self) -> None:
        code, _, err = self.run_cli("pull", checkout=self.base)
        self.assertEqual(code, 1)
        self.assertIn("is not a git clone", err)

    def test_install_on_macos_renders_the_agent_and_replaces_it(self) -> None:
        code, out, _ = self.run_cli("install", "--at", "06:05")
        self.assertEqual(code, 0, out)
        plist = next((self.home / "Library" / "LaunchAgents").glob("com.dotagents.skills-sync.*.plist"))
        text = plist.read_text(encoding="utf-8")
        self.assertIn("<integer>6</integer>", text)
        self.assertIn("<integer>5</integer>", text)
        self.assertIn(str(sync.SCRIPT), text)
        self.assertIn("<string>pull</string>\n    <string>--install</string>", text)
        self.assertIn("/usr/bin:/bin", text)
        self.assertNotIn("{{", text)
        self.assertEqual(self.scheduler.calls[1], f"launchctl bootstrap gui/501 {plist}")
        self.run_cli("install", "--at", "06:05")
        self.assertEqual(self.scheduler.calls[2], f"launchctl bootout gui/501/{plist.stem}")

    def test_install_repairs_a_time_without_its_leading_zero_or_colon_with_a_note(self) -> None:
        for given in ("9:30", "0930"):
            with self.subTest(given=given):
                code, out, err = self.run_cli("install", "--at", given, "--dry-run", system="Linux")
                self.assertEqual(code, 0, err)
                self.assertIn(f"Note: read {given} as 09:30", err)
                self.assertIn("daily at 09:30", out)

    def test_install_on_linux_writes_a_service_and_a_persistent_timer(self) -> None:
        self.assertEqual(self.run_cli("install", "--at", "23:59", system="Linux")[0], 0)
        units = self.base / "cfg" / "systemd" / "user"
        timer = next(units.glob("dotagents-skills-sync-*.timer")).read_text(encoding="utf-8")
        self.assertIn("OnCalendar=*-*-* 23:59:00", timer)
        self.assertIn("Persistent=true", timer)
        service = next(units.glob("dotagents-skills-sync-*.service")).read_text(encoding="utf-8")
        self.assertIn(f'"{sync.SCRIPT}" pull --install', service)
        self.assertIn("systemctl --user enable --now", self.scheduler.calls[-1])

    def test_install_needs_a_valid_time_and_a_supported_system_and_writes_nothing_otherwise(self) -> None:
        for argv, system, message in ((["install", "--at", "24:00"], "Darwin", "not a 24-hour"),
                                      (["install", "--at", "07:30"], "Windows", "schedule .* pull by hand")):
            with self.subTest(argv=argv, system=system):
                code, _, err = self.run_cli(*argv, system=system)
                self.assertEqual(code, 1)
                self.assertRegex(err, message)
        self.assertFalse(self.home.exists())
        self.assertEqual(self.scheduler.calls, [])

    def test_install_without_at_defaults_after_the_fork_sync_else_five(self) -> None:
        code, out, _ = self.run_cli("install", "--dry-run")
        self.assertEqual(code, 0)
        self.assertIn("daily at 05:00", out)
        workflows = self.up.checkout / ".github" / "workflows"
        workflows.mkdir(parents=True)
        (workflows / "private-fork-sync.yml").write_text('    - cron: "15 4 * * *"\n', encoding="utf-8")
        code, out, _ = self.run_cli("install", "--dry-run")
        self.assertEqual(code, 0)
        self.assertIn(f"daily at {sync.standalone_at(self.up.checkout, 'Darwin', self.env)}", out)
        self.assertNotIn("daily at 05:00", out)

    def test_pull_install_runs_the_install_after_every_successful_pull(self) -> None:
        self.up.push_commits(1)
        code, out, _ = self.run_cli("pull", "--install")
        self.assertEqual(code, 0)
        self.assertIn("by 1 commit(s)", out)
        code, out, _ = self.run_cli("pull", "--install")
        self.assertEqual(code, 0)
        self.assertIn("is current", out)
        self.assertEqual(self.installer.calls, [self.up.checkout, self.up.checkout])
        self.assertEqual(self.run_cli("pull")[0], 0)
        self.assertEqual(len(self.installer.calls), 2)

    def test_a_failed_pull_skips_the_install(self) -> None:
        self.up.commit("local.txt", "local\n", self.up.checkout)
        self.up.push_commits(1)
        code, _, err = self.run_cli("pull", "--install")
        self.assertEqual(code, 1)
        self.assertIn("cannot fast-forward", err)
        self.assertEqual(self.installer.calls, [])

    def test_a_failed_install_fails_the_run_and_names_it(self) -> None:
        self.installer.code = 3
        code, _, err = self.run_cli("pull", "--install")
        self.assertEqual(code, 1)
        self.assertRegex(err, r"(?m)^Error: .*scripts/install\.sh.*exit 3.*\n$")

    def test_local_changes_or_another_branch_leave_the_checkout_untouched(self) -> None:
        self.up.push_commits(1)
        before = self.up.head()
        for name in ("README.md", "untracked.txt"):
            with self.subTest(name=name):
                (self.up.checkout / name).write_text("mine\n", encoding="utf-8")
                code, _, err = self.run_cli("pull", "--install")
                self.assertEqual(code, 1)
                self.assertRegex(err, r"(?m)^Error: .*local changes.*commit or discard them.*\n$")
                self.assertEqual(self.up.head(), before)
                self.assertEqual((self.up.checkout / name).read_text(encoding="utf-8"), "mine\n")
                git(self.up.checkout, "checkout", "-q", "--", ".")
                (self.up.checkout / "untracked.txt").unlink(missing_ok=True)
        git(self.up.checkout, "switch", "-q", "-c", "loose")
        code, _, err = self.run_cli("pull", "--install")
        self.assertEqual(code, 1)
        self.assertIn("run git switch main there", err)
        self.assertEqual(self.installer.calls, [])

    def test_the_real_installer_runs_the_checkouts_install_script(self) -> None:
        scripts = self.base / "fake" / "scripts"
        scripts.mkdir(parents=True)
        (scripts / "install.sh").write_text('pwd -P > ran.txt\nexit "${CODE:-0}"\n', encoding="utf-8")
        self.assertEqual(sync.run_install(self.base / "fake"), 0)
        self.assertEqual((self.base / "fake" / "ran.txt").read_text(encoding="utf-8").strip(),
                         str((self.base / "fake").resolve()))
        (scripts / "install.sh").write_text("exit 4\n", encoding="utf-8")
        self.assertEqual(sync.run_install(self.base / "fake"), 4)

    def test_dry_run_writes_and_runs_nothing(self) -> None:
        for argv in (["install", "--at", "07:30", "--dry-run"], ["uninstall", "--dry-run"]):
            code, out, _ = self.run_cli(*argv)
            self.assertEqual(code, 0)
            self.assertIn("would:", out)
        self.assertFalse(self.home.exists())
        self.assertEqual(self.scheduler.calls, [])

    def test_a_failing_scheduler_is_an_error(self) -> None:
        self.scheduler.code = 5
        code, _, err = self.run_cli("install", "--at", "07:30", system="Linux")
        self.assertEqual(code, 1)
        self.assertIn("systemctl --user daemon-reload failed: refused", err)

    def test_uninstall_removes_only_its_own_files(self) -> None:
        self.run_cli("install", "--at", "07:30", system="Linux")
        units = self.base / "cfg" / "systemd" / "user"
        other = units / "other.timer"
        other.write_text("keep\n", encoding="utf-8")
        code, out, _ = self.run_cli("uninstall", system="Linux")
        self.assertEqual(code, 0)
        self.assertEqual(sorted(path.name for path in units.iterdir()), ["other.timer"])
        self.assertIn("is not scheduled", out)
        self.assertIn("systemctl --user disable --now", " ".join(self.scheduler.calls))


class SetupCheckTest(SyncCase):
    def setUp(self) -> None:
        super().setUp()
        self.world = World(self.base / "world")
        self.world.skills_checkout = self.up.checkout

    def config_with(self, setup: str) -> None:
        text = (self.world.agents / "fleet-config.yaml").read_text(encoding="utf-8")
        self.world.write_config(text + "setup:\n" + setup)

    def found(self) -> dict:
        return item(self.world.run("--fleet", "demo")[1], "skills-sync", "skills-sync")

    def test_no_answer_asks_how_to_keep_the_checkout_current(self) -> None:
        entry = self.found()
        self.assertEqual(entry["status"], "missing")
        self.assertIn(str(self.up.checkout), entry["step"]["question"])
        options = entry["step"]["options"]
        self.assertTrue(options["A"].startswith("Scheduled") and options["A"].endswith("(recommended)"))
        self.assertIn("skills_sync: kickoff", options["B"])
        self.assertIn("skills_sync: manual", options["C"])

    def test_a_recorded_manual_or_kickoff_answer_is_present(self) -> None:
        for answer in ("manual", "kickoff"):
            with self.subTest(answer=answer):
                self.world.write_config((self.world.agents / "fleet-config.yaml").read_text(encoding="utf-8")
                                        .split("setup:")[0] + f"setup:\n  skills_sync: {answer}\n")
                self.assertEqual(self.found()["status"], "present")

    def test_an_unknown_answer_is_wrong(self) -> None:
        self.config_with("  skills_sync: hourly\n")
        self.assertEqual(self.found()["status"], "wrong")

    def test_a_scheduled_answer_is_missing_until_the_job_file_exists(self) -> None:
        self.config_with('  skills_sync: scheduled\n  skills_sync_at: "07:30"\n')
        entry = self.found()
        self.assertEqual(entry["status"], "missing")
        self.assertIn("install --at 07:30", entry["step"]["question"])
        scheduler = sync.Scheduler("Linux", self.world.env, self.up.checkout)
        for path in scheduler.files():
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("", encoding="utf-8")
        self.assertEqual(self.found()["status"], "present")

    def write_job(self, name: str) -> Path:
        path = Path(self.world.env["XDG_CONFIG_HOME"]) / "systemd" / "user" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("", encoding="utf-8")
        return path

    def test_a_scheduled_answer_lists_hand_made_jobs_and_asks_to_replace_them(self) -> None:
        self.config_with('  skills_sync: scheduled\n  skills_sync_at: "07:30"\n')
        handmade = self.write_job("dotagents-sync.timer")
        self.write_job("other.timer")
        entry = self.found()
        self.assertEqual(entry["status"], "missing")
        self.assertIn(str(handmade), entry["detail"])
        self.assertNotIn("other.timer", entry["detail"])
        self.assertIn("Replace", entry["step"]["question"])
        self.assertIn("install --at 07:30", entry["step"]["question"])

    def test_no_answer_lists_hand_made_jobs(self) -> None:
        handmade = self.write_job("dotagents-sync.timer")
        self.assertIn(str(handmade), self.found()["detail"])

    def test_a_folder_that_is_not_a_clone_is_information(self) -> None:
        self.world.skills_checkout = self.base
        self.assertEqual(self.found()["status"], "info")


class HandMadeJobsTest(unittest.TestCase):
    def test_hand_made_jobs_on_linux_and_macos_skip_installs_own_files(self) -> None:
        home = make_temp_dir(self)
        env = {"HOME": str(home), "XDG_CONFIG_HOME": str(home / "cfg")}
        units = home / "cfg" / "systemd" / "user"
        agents = home / "Library" / "LaunchAgents"
        for path in (units / "dotagents-sync.timer", units / "dotagents-sync.service", units / "unrelated.timer",
                     units / "dotagents-skills-sync-0123456789ab.timer", agents / "local.dotagents.pull.plist",
                     agents / "com.dotagents.skills-sync.0123456789ab.plist", agents / "other.plist"):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("", encoding="utf-8")
        self.assertEqual(sync.hand_made_jobs("Linux", env), [units / "dotagents-sync.timer"])
        self.assertEqual(sync.hand_made_jobs("Darwin", env), [agents / "local.dotagents.pull.plist"])
        self.assertEqual(sync.hand_made_jobs("Windows", env), [])
        self.assertEqual(sync.hand_made_jobs("Linux", {"HOME": str(home / "none")}), [])


class KickoffTest(SyncCase):
    def setUp(self) -> None:
        super().setUp()
        self.root = make_work_root(self.base / "world")
        (self.root / "agents" / "_data" / "decisions.yaml").write_text("", encoding="utf-8")
        self.run_herdr = FakeHerdrRun({("agent", "list"): agent_list_json(agent("w1:p1", "captain"))})
        self.recording = RecordingGit()
        self.installer = FakeInstaller()

    def kick(self, answer: str | None, agent_name: str) -> tuple[int, dict, str]:
        config = {"agents": {name: {"purpose": "Works.", "kind": "pi"} for name in ("captain", "coder")}}
        if answer:
            config["setup"] = {"skills_sync": answer}
        (self.root / "agents" / "fleet-config.yaml").write_text(yamlio.dump_yaml(config), encoding="utf-8")
        code, out, err = call_main(kickoff.main, [], lambda out, err: kickoff.Io(
            env={"HERDR_ENV": "1", "HOME": str(self.base / "home"), **NO_XDG_ENV},
            cwd=self.root / "agents" / agent_name,
            herdr=herdr.Herdr(self.run_herdr), git=self.recording, now=lambda: NOW, out=out, err=err,
            skills_checkout=self.up.checkout, skills_installer=self.installer))
        return code, yamlio.yaml_lite.loads(out)["skills_checkout"], err

    def test_the_captain_pulls_at_kickoff_when_that_is_the_answer(self) -> None:
        self.up.push_commits(2)
        code, section, _ = self.kick("kickoff", "captain")
        self.assertEqual(code, 0)
        self.assertIn("by 2 commit(s)", section["pull"])
        self.assertEqual(section["behind"], 0)
        self.assertEqual(self.up.head(), git(self.up.writer, "rev-parse", "HEAD"))
        self.assertEqual(self.installer.calls, [self.up.checkout])

    def test_a_kickoff_pull_that_moved_nothing_does_not_install(self) -> None:
        code, section, err = self.kick("kickoff", "captain")
        self.assertEqual(code, 0, err)
        self.assertIn("is current with origin/main", section["pull"])
        self.assertEqual(self.installer.calls, [])
        self.assertNotIn("Note: no admiral", err)

    def test_a_checkout_with_local_changes_is_neither_pulled_nor_installed_at_kickoff(self) -> None:
        self.up.push_commits(1)
        git(self.up.checkout, "fetch", "-q", "origin")
        before = self.up.head()
        (self.up.checkout / "stray.txt").write_text("x\n", encoding="utf-8")
        code, section, err = self.kick("kickoff", "captain")
        self.assertEqual(code, 0)
        self.assertRegex(section["pull"], r"not pulled: .*local changes \(0 tracked, 1 untracked\).*kickoff sync")
        self.assertEqual(self.up.head(), before)
        self.assertEqual(self.installer.calls, [])
        self.assertIn("Note: no admiral is configured", err)

    def test_a_failed_install_at_kickoff_is_reported_and_kickoff_goes_on(self) -> None:
        self.installer.code = 3
        self.up.push_commits(1)
        code, section, _ = self.kick("kickoff", "captain")
        self.assertEqual(code, 0)
        self.assertIn("install.sh failed with exit 3", section["pull"])

    def test_other_answers_and_agents_report_the_behind_count_without_fetching(self) -> None:
        self.up.push_commits(2)
        git(self.up.checkout, "fetch", "-q", "origin")
        for answer, name in (("kickoff", "coder"), ("manual", "captain"), ("scheduled", "captain"),
                             (None, "captain")):
            with self.subTest(answer=answer, name=name):
                self.recording.calls.clear()
                _, section, _ = self.kick(answer, name)
                self.assertEqual(section["behind"], 2)
                self.assertEqual(section["target"], "origin/main")
                self.assertNotIn("pull", section)
                self.assertFalse(self.recording.fetched())
                self.assertEqual(self.installer.calls, [])

    def test_the_target_note_is_printed_with_kickoffs_notes(self) -> None:
        self.up.push_commits(1, branch="priv")
        git(self.up.checkout, "fetch", "-q", "origin")
        git(self.up.checkout, "switch", "-q", "-c", "priv", "--track", "origin/priv")
        _, section, err = self.kick("manual", "captain")
        self.assertEqual(section["target"], "origin/priv")
        self.assertIn("Note: following origin/priv", err)

    def test_an_unrecorded_answer_points_to_the_setup_check(self) -> None:
        self.assertIn("fleet_setup_check.py", self.kick(None, "coder")[1]["sync"])

    def test_a_pull_that_cannot_fast_forward_is_a_note_and_kickoff_goes_on(self) -> None:
        self.up.commit("local.txt", "local\n", self.up.checkout)
        self.up.push_commits(1)
        code, section, err = self.kick("kickoff", "captain")
        self.assertEqual(code, 0)
        self.assertIn("not pulled", section["pull"])
        self.assertEqual(section["behind"], 1)
        self.assertRegex(err, r"Note: skills checkout not pulled: .*pull again")


if __name__ == "__main__":
    unittest.main()
