#!/usr/bin/env python3
"""Tests for the shipped systemd user unit templates: they parse, and every ExecStart names a shipped script."""

from __future__ import annotations

import configparser
import re
import unittest
from pathlib import Path
from unittest import mock

from agent_fleet_test_support import lib

bounded = lib("bounded")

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

    def test_leader_wake_unit(self) -> None:
        unit = parse(UNITS / "leader-wake@.service")
        self.assertEqual(unit["Unit"]["After"], "herdr.service")
        self.assertEqual(unit["Service"]["Restart"], "on-failure")
        self.assertEqual(unit["Service"]["RestartPreventExitStatus"], "78")
        self.assertNotIn("HERDR_ENV", (UNITS / "leader-wake@.service").read_text(encoding="utf-8"))

    def test_hygiene_unit_treats_over_cap_as_success(self) -> None:
        unit = parse(UNITS / "coordinator-hygiene@.service")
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


if __name__ == "__main__":
    unittest.main()
