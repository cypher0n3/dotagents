#!/usr/bin/env python3
"""Tests for the scheduled skills sync's notices to the admiral and captains (R-SETUP-008).

The checkout is a temporary clone of a temporary bare repository; fleets live under a temporary config root with
work areas in the temp dir; scripts/install.sh is a fake, so no test runs the real install or touches a real inbox.
"""

from __future__ import annotations

import io
import unittest
from pathlib import Path

from agent_fleet_test_support import NO_XDG_ENV, lib, make_work_root
from fleet_budget_test_support import base_policy, pool_entry
from git_test_support import git, scrubbed_os_environ
from scratch_env import make_temp_dir
from test_agent_fleet_skills_sync import FakeInstaller, FakeScheduler, Upstream

cli = lib("skills_sync_cli")
hygiene = lib("hygiene")
notice = lib("skills_sync_notice")
sync_run = lib("skills_sync_run")
policy = lib("policy")
yamlio = lib("yamlio")


class NoticeCase(unittest.TestCase):
    def setUp(self) -> None:
        self.enterContext(scrubbed_os_environ())
        self.base = make_temp_dir(self)
        self.up = Upstream(self.base)
        self.cfg = self.base / "cfg"
        self.env = {"HOME": str(self.base / "home"), "XDG_CONFIG_HOME": str(self.cfg),
                    "XDG_STATE_HOME": str(self.base / "state"), "PATH": "/usr/bin:/bin"}
        self.installer = FakeInstaller()

    def write_fleet(self, fleet: str, captains: tuple[str, ...], admiral: str = "") -> None:
        """Write a fleet policy with one work area per captain, and an admiral when one is named."""
        data = base_policy(pool_entry())
        data["work"].pop("todos", None)
        data["captains"] = []
        for name in captains:
            work = make_work_root(self.base / f"{fleet}-{name}", (name, *([admiral] if admiral else [])))
            self.write_agents(work, (name, *([admiral] if admiral else [])))
            captain = policy.new_captain("work_area", str(work), NO_XDG_ENV)
            captain.update(name=name, workspace_id=f"ws-{name}", worker_workspace_id=f"ws-{name}")
            data["captains"].append(captain)
        if admiral:
            data.pop("quartermaster", None)
            data["admiral"] = {"name": admiral, "inbox": str(self.base / "admiral-inbox"),
                               "operator_inbox": str(self.base / "operator-inbox"), "urgent_push": []}
        path = self.cfg / "agent-fleet" / "fleets" / fleet / "policy.yaml"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(yamlio.dump_yaml(data), encoding="utf-8")

    @staticmethod
    def write_agents(work: Path, names: tuple[str, ...]) -> None:
        """Write the work root's fleet configuration naming each agent."""
        entries = "".join(f"  {name}:\n    purpose: Leads.\n    kind: pi\n" for name in names)
        (work / "agents" / "fleet-config.yaml").write_text(f"root: agents\nagents:\n{entries}", encoding="utf-8")

    def inbox(self, fleet: str, captain: str, agent: str) -> list[str]:
        """Return the texts in agent's inbox under the work area of fleet's captain."""
        folder = self.base / f"{fleet}-{captain}" / "work" / "agents" / agent / "_inbox"
        return [path.read_text(encoding="utf-8") for path in sorted(folder.glob("*.md"))]

    def sync(self) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        code = cli.main(["pull", "--install"], cli.Io(
            env=self.env, checkout=self.up.checkout, git=hygiene.git_runner, scheduler_run=FakeScheduler(),
            system="Linux", python="/usr/bin/python3", uid=0, out=out, err=err, installer=self.installer,
            now=lambda: 1_800_000_000.0))
        return code, out.getvalue(), err.getvalue()


class UpdateNoticeTest(NoticeCase):
    def test_a_moved_checkout_notifies_the_admiral_and_every_captain_once(self) -> None:
        self.write_fleet("alpha", ("cap-a",), admiral="boss")
        self.write_fleet("beta", ("cap-b1", "cap-b2"), admiral="boss")
        (self.up.writer / "skills" / "herdr").mkdir(parents=True)
        (self.up.writer / "docs").mkdir()
        self.up.commit("skills/herdr/SKILL.md", "new\n")
        self.up.commit("docs/guide.md", "guide\n")
        git(self.up.writer, "push", "-q", "origin", "main")
        old = self.up.head()
        code, out, err = self.sync()
        self.assertEqual(code, 0, err)
        new = self.up.head()
        boss = self.inbox("alpha", "cap-a", "boss")
        self.assertEqual(len(boss), 1)
        self.assertEqual(self.inbox("beta", "cap-b1", "boss"), [])
        for fleet, captain in (("alpha", "cap-a"), ("beta", "cap-b1"), ("beta", "cap-b2")):
            texts = self.inbox(fleet, captain, captain)
            self.assertEqual(len(texts), 1, captain)
            text = texts[0]
            self.assertIn(f"{old[:12]}..{new[:12]}", text)
            self.assertIn("change skills/herdr/SKILL.md", text)
            self.assertIn("skills/herdr", text)
            self.assertIn("docs/guide.md", text)
            self.assertIn("tell your fleet what matters", text)
            self.assertIn(notice.UPDATE_SUBJECT, text)
        self.assertEqual(out.count("notified "), 4)

    def test_no_notice_when_nothing_changed(self) -> None:
        self.write_fleet("alpha", ("cap-a",), admiral="boss")
        code, out, _ = self.sync()
        self.assertEqual(code, 0)
        self.assertNotIn("notified", out)
        self.assertEqual(self.inbox("alpha", "cap-a", "cap-a"), [])
        self.assertEqual(self.installer.calls, [self.up.checkout])

    def test_long_commit_lists_are_capped_with_a_pointer(self) -> None:
        self.write_fleet("alpha", ("cap-a",))
        self.up.push_commits(25)
        code, out, err = self.sync()
        self.assertEqual(code, 0, err)
        self.assertEqual(len(self.inbox("alpha", "cap-a", "cap-a")), 1, out + err)
        text = self.inbox("alpha", "cap-a", "cap-a")[0]
        self.assertIn("... 5 more", text)
        self.assertIn(f"git -C {self.up.checkout} log", text)

    def test_no_fleet_on_the_host_is_a_note(self) -> None:
        self.up.push_commits(1)
        code, _, err = self.sync()
        self.assertEqual(code, 0)
        self.assertIn("Note: no admiral or captain is configured", err)

    def test_an_unreadable_fleet_is_a_warning_and_the_others_are_notified(self) -> None:
        self.write_fleet("alpha", ("cap-a",))
        broken = self.cfg / "agent-fleet" / "fleets" / "broken" / "policy.yaml"
        broken.parent.mkdir(parents=True)
        broken.write_text("captains: 3\n", encoding="utf-8")
        self.up.push_commits(1)
        code, _, err = self.sync()
        self.assertEqual(code, 0)
        self.assertIn("Warning: cannot read fleet broken", err)
        self.assertEqual(len(self.inbox("alpha", "cap-a", "cap-a")), 1)

    def test_an_unknown_lead_is_a_warning(self) -> None:
        self.write_fleet("alpha", ("cap-a",), admiral="boss")
        self.write_agents(self.base / "alpha-cap-a" / "work", ("cap-a",))
        self.up.push_commits(1)
        code, _, err = self.sync()
        self.assertEqual(code, 0)
        self.assertIn("Warning: cannot notify boss", err)
        self.assertEqual(len(self.inbox("alpha", "cap-a", "cap-a")), 1)


class FailureNoticeTest(NoticeCase):
    def assert_admiral_only(self, reason: str) -> None:
        boss = self.inbox("alpha", "cap-a", "boss")
        self.assertEqual(len(boss), 1)
        self.assertIn(notice.FAILURE_SUBJECT, boss[0])
        self.assertRegex(boss[0], reason)
        self.assertEqual(self.inbox("alpha", "cap-a", "cap-a"), [])

    def test_a_failed_install_tells_only_the_admiral(self) -> None:
        self.write_fleet("alpha", ("cap-a",), admiral="boss")
        self.installer.code = 2
        self.up.push_commits(1)
        code, _, err = self.sync()
        self.assertEqual(code, 1)
        self.assertIn("install.sh failed with exit 2", err)
        self.assert_admiral_only(r"install\.sh failed with exit 2")

    def test_a_guarded_or_failed_pull_tells_only_the_admiral(self) -> None:
        self.write_fleet("alpha", ("cap-a",), admiral="boss")
        (self.up.checkout / "stray.txt").write_text("x\n", encoding="utf-8")
        self.assertEqual(self.sync()[0], 1)
        self.assert_admiral_only(r"local changes \(0 tracked, 1 untracked\)")
        self.assertEqual(self.installer.calls, [])

    def test_a_failure_with_no_admiral_is_a_note(self) -> None:
        self.write_fleet("alpha", ("cap-a",))
        self.installer.code = 1
        code, _, err = self.sync()
        self.assertEqual(code, 1)
        self.assertIn("Note: no admiral is configured", err)
        self.assertEqual(self.inbox("alpha", "cap-a", "cap-a"), [])


class KickoffNoticeTest(NoticeCase):
    """A captain's kickoff runs the scheduled job's sync, but installs only when the pull moved the checkout."""

    def kickoff_sync(self) -> tuple[str, str]:
        out, err = io.StringIO(), io.StringIO()
        sync_run.run(sync_run.SyncIo(self.env, self.up.checkout, hygiene.git_runner, self.installer,
                                     lambda: 1_800_000_000.0, out, err), "kickoff", install_unmoved=False)
        return out.getvalue(), err.getvalue()

    def test_a_moved_kickoff_pull_installs_and_sends_the_same_update_notice(self) -> None:
        self.write_fleet("alpha", ("cap-a",), admiral="boss")
        self.up.push_commits(1)
        out, err = self.kickoff_sync()
        self.assertEqual(self.installer.calls, [self.up.checkout])
        self.assertEqual(out.count("notified "), 2, err)
        self.assertIn(notice.UPDATE_SUBJECT, self.inbox("alpha", "cap-a", "cap-a")[0])

    def test_an_unmoved_kickoff_pull_neither_installs_nor_notifies(self) -> None:
        self.write_fleet("alpha", ("cap-a",), admiral="boss")
        out, _ = self.kickoff_sync()
        self.assertEqual(self.installer.calls, [])
        self.assertNotIn("notified", out)

    def test_a_failed_kickoff_sync_tells_only_the_admiral(self) -> None:
        self.write_fleet("alpha", ("cap-a",), admiral="boss")
        self.installer.code = 2
        self.up.push_commits(1)
        with self.assertRaisesRegex(sync_run.FleetError, "install.sh failed with exit 2"):
            self.kickoff_sync()
        boss = self.inbox("alpha", "cap-a", "boss")
        self.assertEqual(len(boss), 1)
        self.assertIn(notice.FAILURE_SUBJECT, boss[0])
        self.assertIn("The kickoff sync of", boss[0])
        self.assertEqual(self.inbox("alpha", "cap-a", "cap-a"), [])


if __name__ == "__main__":
    unittest.main()
