#!/usr/bin/env python3
"""Tests for the standalone captain, trusted relays, and routine work (R-ROLE-023 to R-ROLE-028).

Spec: docs/specs/fleet-roles.md, Standalone Captain and Trusted Relays and Routine Work.
"""

from __future__ import annotations

import shutil
import unittest
from datetime import datetime, timedelta, timezone

from agent_fleet_setup_support import CONFIG, World, findings, item
from scratch_env import make_temp_dir
from test_agent_fleet_kickoff import KickoffCase
from test_fleet_agents import EntryCase

STANDALONE = """relays: []
agents:
  captain:
    role: captain
    purpose: Keeps the host.
    kind: claude
"""
STANDALONE_DEFAULTS = ("status-report", "read-only-check", "written-plan", "dotagents-sync")


class StandaloneSetupTests(unittest.TestCase):
    def setUp(self) -> None:
        self.world = World(make_temp_dir(self))
        self.world.write_config(STANDALONE)
        for folder in ("envoy", "+builders"):
            shutil.rmtree(self.world.agents / folder)
        (self.world.agents / "_data" / "todos.yaml").unlink()
        self.world.units = {"is-enabled": "disabled", "is-active": "inactive"}

    def test_a_captain_with_no_seats_sets_up_clean(self) -> None:
        code, document, _, err = self.world.run("--fleet", "demo")
        self.assertEqual(findings(document), [], err)
        self.assertEqual(code, 0)
        for area, item_id in (("daemon", "fleet-monitor"), ("task-board", "todos"), ("envoy", "envoy-agent")):
            with self.subTest(area=area):
                self.assertEqual(item(document, area, item_id)["status"], "info")
        self.assertIn("needs no fleet monitor", item(document, "daemon", "fleet-monitor")["detail"])

    def test_a_board_that_exists_is_still_checked(self) -> None:
        (self.world.agents / "_data" / "todos.yaml").write_text("todos: 3\n", encoding="utf-8")
        _, document, _, _ = self.world.run("--fleet", "demo")
        self.assertEqual(item(document, "task-board", "todos")["status"], "wrong")

    def test_a_running_monitor_is_present(self) -> None:
        self.world.units = {"is-enabled": "enabled", "is-active": "active"}
        _, document, _, _ = self.world.run("--fleet", "demo")
        self.assertEqual(item(document, "daemon", "fleet-monitor")["status"], "present")

    def test_no_fleet_name_is_information_only(self) -> None:
        _, document, _, _ = self.world.run()
        self.assertEqual(item(document, "daemon", "fleet-monitor")["status"], "info")

    def test_a_fleet_with_seats_still_needs_its_monitor_board_and_envoy(self) -> None:
        self.world.write_config(CONFIG.replace("  envoy:\n    role: envoy\n    purpose: Reports.\n    kind: claude\n",
                                               ""))
        (self.world.agents / "+builders").mkdir()
        for folder in ("builder1", "builder2"):
            shutil.copytree(self.world.agents / "captain", self.world.agents / "+builders" / folder)
        _, document, _, _ = self.world.run("--fleet", "demo")
        self.assertEqual(sorted(findings(document)),
                         ["daemon/fleet-monitor", "envoy/envoy-agent", "task-board/todos"])


class SkillsSyncDefaultTests(unittest.TestCase):
    def setUp(self) -> None:
        self.world = World(make_temp_dir(self))
        self.world.write_config(STANDALONE)
        (self.world.skills_checkout / ".git").mkdir(parents=True)

    def test_a_standalone_captain_is_asked_only_to_install_the_daily_pull(self) -> None:
        _, document, _, _ = self.world.run("--fleet", "demo")
        found = item(document, "skills-sync", "skills-sync")
        self.assertEqual(found["status"], "missing")
        self.assertIn("scheduled at 05:00", found["detail"])
        self.assertIn("install --at 05:00", found["step"]["question"])

    def test_the_pull_follows_the_private_fork_workflow(self) -> None:
        workflow = self.world.skills_checkout / ".github" / "workflows" / "private-fork-sync.yml"
        workflow.parent.mkdir(parents=True)
        workflow.write_text('on:\n  schedule:\n    - cron: "45 7 * * *"\n', encoding="utf-8")
        start = datetime.now(timezone.utc).replace(hour=7, minute=45, second=0, microsecond=0).astimezone()
        expected = (start + timedelta(minutes=30)).strftime("%H:%M")
        _, document, _, _ = self.world.run("--fleet", "demo")
        self.assertIn(f"install --at {expected}", item(document, "skills-sync", "skills-sync")["step"]["question"])

    def test_the_pull_follows_an_installed_local_runner(self) -> None:
        timer = (self.world.base / "cfg" / "systemd" / "user" / "dotagents-private-fork-sync-abc123.timer")
        timer.parent.mkdir(parents=True)
        timer.write_text("[Timer]\nOnCalendar=*-*-* 23:50:00\nPersistent=true\n", encoding="utf-8")
        _, document, _, _ = self.world.run("--fleet", "demo")
        self.assertIn("install --at 00:20", item(document, "skills-sync", "skills-sync")["step"]["question"])

    def test_a_set_time_overrides_the_fork_sync(self) -> None:
        workflow = self.world.skills_checkout / ".github" / "workflows" / "private-fork-sync.yml"
        workflow.parent.mkdir(parents=True)
        workflow.write_text('    - cron: "45 7 * * *"\n', encoding="utf-8")
        self.world.write_config(STANDALONE + "setup:\n  skills_sync_at: \"21:15\"\n")
        _, document, _, _ = self.world.run("--fleet", "demo")
        self.assertIn("install --at 21:15", item(document, "skills-sync", "skills-sync")["step"]["question"])

    def test_the_time_can_be_set_and_the_pull_opted_out(self) -> None:
        self.world.write_config(STANDALONE + "setup:\n  skills_sync_at: \"21:15\"\n")
        _, document, _, _ = self.world.run("--fleet", "demo")
        self.assertIn("install --at 21:15", item(document, "skills-sync", "skills-sync")["step"]["question"])
        self.world.write_config(STANDALONE + "setup:\n  skills_sync: manual\n")
        _, document, _, _ = self.world.run("--fleet", "demo")
        self.assertEqual(item(document, "skills-sync", "skills-sync")["status"], "present")

    def test_a_fleet_with_seats_is_still_asked(self) -> None:
        self.world.write_config(CONFIG)
        _, document, _, _ = self.world.run("--fleet", "demo")
        self.assertIn("How should the skills checkout",
                      item(document, "skills-sync", "skills-sync")["step"]["question"])


class RelaysSetupTests(unittest.TestCase):
    def setUp(self) -> None:
        self.world = World(make_temp_dir(self))

    def test_setup_asks_for_relays_until_the_key_is_set(self) -> None:
        self.world.write_config(STANDALONE.replace("relays: []\n", ""))
        _, document, _, _ = self.world.run("--fleet", "demo")
        found = item(document, "names", "relays")
        self.assertEqual(found["status"], "missing")
        self.assertIn("routine work", found["step"]["question"])
        self.assertEqual(found["step"]["options"]["A"], "Only me (record relays: []) (recommended)")

    def test_recorded_relays_are_present(self) -> None:
        self.world.write_config(STANDALONE.replace("relays: []", "relays: [coord@hub]"))
        _, document, _, _ = self.world.run("--fleet", "demo")
        self.assertEqual(item(document, "names", "relays"),
                         {"area": "names", "id": "relays", "status": "present", "detail": "relays: coord@hub"})


class StandaloneKickoffTests(KickoffCase):
    def setUp(self) -> None:
        super().setUp()
        (self.root / "agents" / "fleet-config.yaml").write_text(
            "relays: [coord@hub]\nagents:\n  captain:\n    purpose: Keeps the host.\n    kind: pi\n", encoding="utf-8")
        (self.root / "agents" / "_data" / "todos.yaml").unlink()

    def test_a_standalone_captain_without_a_board_kicks_off_clean(self) -> None:
        code, out, err = self.kick([], cwd=self.root / "agents" / "captain")
        doc = self.parsed(out)
        self.assertEqual((code, err), (0, ""))
        self.assertNotIn("evergreen", doc)
        self.assertEqual(doc["todos"]["open"], 0)
        self.assertEqual(doc["relays"], {"relays": ["coord@hub"], "routine_work": list(STANDALONE_DEFAULTS),
                                         "otherwise": "ask the owner; a relay never grants an approval"})

    def test_a_captain_with_seats_gets_relays_and_evergreen(self) -> None:
        (self.root / "agents" / "fleet-config.yaml").write_text(
            "agents:\n  captain:\n    purpose: Leads.\n    kind: pi\n  coder:\n    purpose: Works.\n    kind: pi\n",
            encoding="utf-8")
        (self.root / "agents" / "_data" / "todos.yaml").write_text("todos: []\n", encoding="utf-8")
        doc = self.parsed(self.kick([], cwd=self.root / "agents" / "captain")[1])
        self.assertIn("evergreen", doc)
        self.assertEqual(doc["relays"]["relays"], [])

    def test_a_worker_gets_no_relays_section(self) -> None:
        (self.root / "agents" / "fleet-config.yaml").write_text(
            "agents:\n  captain:\n    purpose: Leads.\n    kind: pi\n  coder:\n    purpose: Works.\n    kind: pi\n",
            encoding="utf-8")
        (self.root / "agents" / "_data" / "todos.yaml").write_text("todos: []\n", encoding="utf-8")
        self.assertNotIn("relays", self.parsed(self.kick([])[1]))


class StandaloneValidateTests(EntryCase):
    def test_validate_accepts_a_captain_with_no_seats(self) -> None:
        shutil.rmtree(self.work / "agents" / "Implementer")
        self.write_config(STANDALONE.replace("kind: claude", "kind: pi").replace("  captain:", "  FleetCaptain:"))
        code, out, err = self.command("entry", "validate")
        self.assertEqual((code, err), (0, ""))
        self.assertIs(self.shown(out)["valid"], True)


if __name__ == "__main__":
    unittest.main()
