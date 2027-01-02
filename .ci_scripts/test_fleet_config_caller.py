"""Unit tests for the shared caller resolver in fleet_config.caller."""

from __future__ import annotations

import json
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from yaml_lite_test_support import import_lib

fleet_config = import_lib("fleet_config")
caller = import_lib("fleet_config.caller")

HOMES = {Path("/work/agents/captain"): "captain", Path("/work/agents/oak"): "oak"}


def config(work_root: Path | None = Path("/work")) -> SimpleNamespace:
    """Return a stand-in configuration with two agents and their homes."""
    entries = {"captain": {}, "oak": {}}
    return SimpleNamespace(
        work_root=work_root,
        entry_key=lambda name: next((key for key in entries if key.casefold() == name.casefold()), None),
        agent_at=lambda cwd: next((name for home, name in HOMES.items() if cwd == home or home in cwd.parents),
                                  None))


def panes(table: dict[str, str | None]):
    """Return a pane-name lookup that answers from table."""
    return lambda pane: table.get(pane)


class ResolveTest(unittest.TestCase):

    def test_each_source_alone_names_the_caller(self) -> None:
        cases = (
            ({"AGENT_FLEET_AGENT": "Oak"}, Path("/elsewhere"), "AGENT_FLEET_AGENT"),
            ({"HERDR_PANE_ID": "w1:p2"}, Path("/elsewhere"), "herdr pane w1:p2"),
            ({}, Path("/work/agents/oak/sub"), "agent folder"),
        )
        for env, cwd, source in cases:
            with self.subTest(source=source):
                found = caller.resolve(config(), env, cwd, panes({"w1:p2": "oak"}))
                self.assertEqual((found.name, list(found.sources)), ("oak", [source]))

    def test_agreeing_sources_are_all_recorded(self) -> None:
        found = caller.resolve(config(), {"AGENT_FLEET_AGENT": "oak", "HERDR_PANE_ID": "p"},
                               Path("/work/agents/oak"), panes({"p": "OAK"}))
        self.assertEqual(found.name, "oak")
        self.assertEqual(len(found.sources), 3)

    def test_disagreeing_sources_are_refused_naming_each(self) -> None:
        with self.assertRaises(fleet_config.FleetConfigError) as raised:
            caller.resolve(config(), {"HERDR_PANE_ID": "p"}, Path("/work/agents/captain"), panes({"p": "oak"}))
        self.assertIn("herdr pane p: oak", str(raised.exception))
        self.assertIn("agent folder: captain", str(raised.exception))

    def test_unknown_names_and_silent_herdr_are_skipped_with_notes(self) -> None:
        found = caller.resolve(config(), {"AGENT_FLEET_AGENT": "ghost", "HERDR_PANE_ID": "p"},
                               Path("/work/agents/captain"), panes({}))
        self.assertEqual(found.name, "captain")
        self.assertIn("Note: AGENT_FLEET_AGENT names 'ghost', which is not in the agents map; skipped", found.notes)
        self.assertIn("Note: herdr could not name pane p; skipped", found.notes)

    def test_no_source_gives_no_caller(self) -> None:
        found = caller.resolve(config(work_root=None), {}, Path("/anywhere"), panes({}))
        self.assertIsNone(found.name)


class HerdrPaneNameTest(unittest.TestCase):

    def run_with(self, returncode: int, stdout: str):
        done = SimpleNamespace(returncode=returncode, stdout=stdout)
        with mock.patch.object(caller.shutil, "which", return_value="/bin/herdr"), \
                mock.patch.object(caller.subprocess, "run", return_value=done) as run:
            name = caller.herdr_pane_name("w1:p2")
        return name, run

    def test_reads_the_agent_name(self) -> None:
        name, run = self.run_with(0, json.dumps({"result": {"agent": {"name": "oak"}}}))
        self.assertEqual(name, "oak")
        self.assertEqual(run.call_args.args[0], ["/bin/herdr", "agent", "get", "w1:p2"])

    def test_failures_give_none(self) -> None:
        for returncode, stdout in ((1, ""), (0, "not json"), (0, "[]"), (0, '{"result": {"agent": {}}}')):
            with self.subTest(stdout=stdout):
                self.assertIsNone(self.run_with(returncode, stdout)[0])

    def test_missing_herdr_or_timeout_gives_none(self) -> None:
        with mock.patch.object(caller.shutil, "which", return_value=None):
            self.assertIsNone(caller.herdr_pane_name("p"))
        with mock.patch.object(caller.shutil, "which", return_value="/bin/herdr"), \
                mock.patch.object(caller.subprocess, "run", side_effect=caller.subprocess.TimeoutExpired("h", 5)):
            self.assertIsNone(caller.herdr_pane_name("p"))


class InsideHerdrTests(unittest.TestCase):
    def test_a_pane_id_or_herdr_env_one_is_inside(self) -> None:
        self.assertTrue(fleet_config.inside_herdr({"HERDR_PANE_ID": "w:1"}))
        self.assertTrue(fleet_config.inside_herdr({"HERDR_ENV": "1"}))

    def test_nothing_set_or_blank_values_are_outside(self) -> None:
        for env in ({}, {"HERDR_PANE_ID": " ", "HERDR_ENV": "0"}):
            self.assertFalse(fleet_config.inside_herdr(env))


if __name__ == "__main__":
    unittest.main()
