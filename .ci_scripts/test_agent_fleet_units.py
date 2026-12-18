#!/usr/bin/env python3
"""Tests for the shipped systemd user unit templates and the time-bounded child processes the fleet tools run."""

from __future__ import annotations

import configparser
import re
import subprocess
import unittest
from pathlib import Path
from unittest import mock

from agent_fleet_test_support import lib

bounded = lib("bounded")
errors = lib("errors")
hygiene = lib("hygiene")

SKILL = Path(__file__).resolve().parent.parent / "skills" / "agent-fleet"
UNITS = SKILL / "references" / "systemd"
EXEC = re.compile(r"^/usr/bin/env python3 %h/\.agents/skills/agent-fleet/scripts/(\S+\.py) --fleet %i(?: |$)")


def parse(path: Path) -> configparser.ConfigParser:
    parser = configparser.ConfigParser(interpolation=None, strict=True)
    parser.optionxform = str
    parser.read_string(path.read_text(encoding="utf-8"))
    return parser


class UnitTemplateTests(unittest.TestCase):
    def test_every_service_runs_a_shipped_script_for_its_fleet(self) -> None:
        services = sorted(UNITS.glob("*@.service"))
        self.assertTrue(services)
        for path in services:
            match = EXEC.match(parse(path)["Service"]["ExecStart"])
            self.assertIsNotNone(match, path.name)
            self.assertTrue((SKILL / "scripts" / match.group(1)).is_file(), path.name)

    def test_every_timer_has_a_service(self) -> None:
        for path in UNITS.glob("*@.timer"):
            self.assertTrue(path.with_suffix(".service").is_file(), path.name)
            self.assertIn("OnCalendar", parse(path)["Timer"])

    def test_fleet_monitor_unit(self) -> None:
        unit = parse(UNITS / "fleet-monitor@.service")
        self.assertEqual(unit["Unit"]["After"], "herdr.service")
        self.assertEqual(unit["Service"]["Restart"], "on-failure")
        self.assertEqual(unit["Service"]["RestartPreventExitStatus"], "78")
        self.assertEqual(unit["Service"]["Environment"], "DBUS_SESSION_BUS_ADDRESS=unix:path=%t/bus")
        self.assertNotIn("HERDR_ENV", (UNITS / "fleet-monitor@.service").read_text(encoding="utf-8"))

    def test_hygiene_unit_treats_over_cap_as_success(self) -> None:
        unit = parse(UNITS / "quartermaster-hygiene@.service")
        self.assertEqual(unit["Service"]["SuccessExitStatus"], "3")

    def test_templates_say_they_are_not_installed(self) -> None:
        for path in UNITS.iterdir():
            self.assertIn("never installed by a tool", path.read_text(encoding="utf-8"), path.name)


class KillGroupTests(unittest.TestCase):
    def test_without_process_groups_only_the_child_is_killed(self) -> None:
        proc = mock.Mock(pid=4242)
        with mock.patch.object(bounded.os, "killpg", None, create=True):
            bounded._kill_group(proc)
        proc.kill.assert_called_once_with()

    def test_a_group_that_already_exited_is_ignored(self) -> None:
        proc = mock.Mock(pid=4242)
        with mock.patch.object(bounded.os, "killpg", side_effect=ProcessLookupError, create=True) as killpg:
            bounded._kill_group(proc)
        killpg.assert_called_once()
        proc.kill.assert_not_called()


class GitRunnerTests(unittest.TestCase):
    def test_a_hung_git_call_is_killed_and_reported(self) -> None:
        hung = subprocess.TimeoutExpired(["git"], hygiene.GIT_TIMEOUT_SECONDS)
        with mock.patch.object(hygiene, "run_bounded", side_effect=hung) as run:
            with self.assertRaisesRegex(errors.FleetError, r"git status timed out after 60 s in /repo"):
                hygiene.git_runner(["status"], Path("/repo"))
        self.assertEqual(run.call_args.args[2], hygiene.GIT_TIMEOUT_SECONDS)

    def test_a_failed_git_call_names_the_repository(self) -> None:
        failed = (128, "", "fatal: not a git repository\n")
        with mock.patch.object(hygiene, "run_bounded", return_value=failed):
            with self.assertRaisesRegex(errors.FleetError, r"^git status failed in /repo: fatal: not a git repo"):
                hygiene.git_runner(["status"], Path("/repo"))


class SkillUsesTheToolTest(unittest.TestCase):
    """R-FLEET-139: launch, relaunch, and stop go through the agent tool, and kickoff runs agent check."""

    def test_the_skill_directs_the_agent_tool_and_checks_at_kickoff(self) -> None:
        text = (SKILL / "SKILL.md").read_text(encoding="utf-8")
        self.assertIn("Launch, relaunch, and stop configured persistent and on-call agents only with "
                      "`fleet_agents.py agent`; never hand-edit its commands.", text)
        kickoff = text.split("## Kickoff", 1)[1].split("## ", 1)[0]
        self.assertIn("fleet_agents.py agent check", kickoff)
        self.assertIn("- Intended setup: the `agents` map in `fleet-config.yaml`; it is not a live roster.", text)


class NoIdleSingleHomeTest(unittest.TestCase):
    """R-FLEET-047: the full "No idleness" wording lives once, in the skill; everything else carries the short form."""

    RULE_LINE = "A captain, quartermaster, or admiral never ends a wake with nothing in motion"

    def test_full_rule_lives_once_in_the_skill(self) -> None:
        repo = SKILL.parent.parent
        homes = [path.relative_to(repo).as_posix()
                 for root in (repo / "skills", repo / "agent_sources", repo / "docs")
                 for path in sorted(root.rglob("*")) if path.is_file() and "__pycache__" not in path.parts
                 for _ in range(path.read_text(encoding="utf-8", errors="ignore").count(self.RULE_LINE))]
        self.assertEqual(homes, ["skills/agent-fleet/SKILL.md"])

    def test_example_agents_md_carries_the_short_form(self) -> None:
        text = (SKILL / "references" / "example-agents-md.md").read_text(encoding="utf-8")
        self.assertIn(lib("wakefile").NO_IDLE, text)


class CrossHostRelayDocsTest(unittest.TestCase):
    def test_cross_host_relay_is_absent_from_r_fleet_039_and_the_skill_docs(self) -> None:
        reqs = (SKILL.parents[1] / "docs" / "specs" / "agent-fleet-requirements.md").read_text(encoding="utf-8")
        r039_start = reqs.index("### R-FLEET-039:")
        r040_start = reqs.index("### R-FLEET-040:")
        self.assertNotIn("cross-host relay", reqs[r039_start:r040_start].lower())
        interfaces = (SKILL / "references" / "quartermaster-interfaces.md").read_text(encoding="utf-8")
        self.assertNotIn("cross-host relay", interfaces.lower())
        skill_text = (SKILL / "SKILL.md").read_text(encoding="utf-8")
        self.assertNotIn("cross-host relay", skill_text.lower())


if __name__ == "__main__":
    unittest.main()
