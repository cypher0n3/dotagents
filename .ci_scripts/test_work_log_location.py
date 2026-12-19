#!/usr/bin/env python3
"""Offline tests for the work log root and the recorded agent (docs/specs/work-log.md, Storage)."""

from __future__ import annotations

import contextlib
import importlib
import os
from pathlib import Path
from unittest import mock

from work_log_test_support import DAY, WorkLogTestCase

location = importlib.import_module("work_log_lib.location")
errors = importlib.import_module("work_log_lib.errors")


class RootTests(WorkLogTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.fleet = self.base / "fleet"
        (self.fleet / "agents" / "coder" / "work").mkdir(parents=True)
        (self.fleet / "agents" / "fleet-config.yaml").write_text(
            "agents:\n  Coder:\n    purpose: Codes.\n    kind: pi\n", encoding="utf-8")
        self.outside = self.base / "elsewhere"
        self.outside.mkdir()

    def context(self, cwd: Path, strict: bool = False, **env: str):
        return location.Context({"XDG_CONFIG_HOME": os.environ["XDG_CONFIG_HOME"], **env}, cwd, strict)

    def test_the_root_comes_from_the_flag_the_variable_the_fleet_then_the_user_folder(self) -> None:
        inside = self.fleet / "agents" / "coder" / "work"
        self.assertEqual(self.context(inside).root(Path("/flag")), Path("/flag"))
        self.assertEqual(self.context(inside, WORK_LOG_ROOT="/env").root(None), Path("/env"))
        self.assertEqual(self.context(inside).root(None), self.fleet / "agents" / "_data" / "worklog")
        self.assertEqual(self.context(self.outside, AGENT_WORK_ROOT=str(self.fleet)).root(None),
                         self.fleet / "agents" / "_data" / "worklog")
        self.assertEqual(self.context(self.outside, XDG_DATA_HOME="/data").root(None), Path("/data/work-log"))
        self.assertEqual(self.context(self.outside, HOME="/home/me").root(None),
                         Path("/home/me/.local/share/work-log"))
        self.assertEqual(self.context(self.outside, XDG_DATA_HOME=" ", HOME="/home/me").root(None),
                         Path("/home/me/.local/share/work-log"))

    def test_the_config_key_sits_between_the_variable_and_the_defaults(self) -> None:
        config = self.base / "named.yaml"
        config.write_text("work_log:\n  root: /configured\n", encoding="utf-8")
        for cwd in (self.fleet / "agents" / "coder" / "work", self.outside):
            with self.subTest(cwd=cwd):
                self.assertEqual(self.context(cwd, AGENT_FLEET_CONFIG=str(config)).root(None), Path("/configured"))
                self.assertEqual(self.context(cwd, AGENT_FLEET_CONFIG=str(config), WORK_LOG_ROOT="/env").root(None),
                                 Path("/env"))
                self.assertEqual(self.context(cwd, AGENT_FLEET_CONFIG=str(config)).root(Path("/flag")),
                                 Path("/flag"))
        self.assertEqual(self.context(self.outside, strict=True, AGENT_FLEET_CONFIG=str(config)).root(None),
                         Path("/configured"))

    def test_the_project_file_sets_the_root_for_the_fleet(self) -> None:
        (self.fleet / "agents" / "fleet-config.yaml").write_text("work_log:\n  root: /team-log\n", encoding="utf-8")
        self.assertEqual(self.context(self.fleet / "agents" / "coder" / "work").root(None), Path("/team-log"))

    def test_a_home_relative_config_root_is_expanded(self) -> None:
        config = self.fleet / "agents" / "fleet-config.yaml"
        config.write_text("work_log:\n  root: ~/team-log\n", encoding="utf-8")
        with mock.patch.dict(os.environ, {"HOME": "/home/tester"}):
            root = self.context(self.fleet).root(None)
        self.assertEqual(root, Path("/home/tester/team-log"))

    def test_a_bad_config_root_is_an_error_naming_the_key(self) -> None:
        for text, fragment in (("work_log:\n  root: rel/log\n", "work_log.root must be an absolute path or start with '~/'"),
                               ("work_log:\n  root: ~other/log\n", "work_log.root must be an absolute path"),
                               ("work_log:\n  root: \"\"\n", "root must be a non-empty string"),
                               ("work_log:\n  dir: /x\n", "work_log"),
                               ("work_log: [1]\n", "work_log")):
            with self.subTest(text=text):
                (self.fleet / "agents" / "fleet-config.yaml").write_text(text, encoding="utf-8")
                with self.assertRaisesRegex(errors.WorkLogError, fragment):
                    self.context(self.fleet).root(None)

    def test_legacy_fleet_configuration_stays_refused(self) -> None:
        legacy = self.fleet / "agents" / "agent-kinds.yaml"
        legacy.write_text("agent_kinds: {}\n", encoding="utf-8")
        context = self.context(self.fleet, AGENT_FLEET_CONFIG=str(legacy))
        with self.assertRaisesRegex(errors.WorkLogError, "legacy .*agent-kinds.yaml is no longer supported"):
            context.root(None)

    def test_strict_fleet_mode_fails_outside_a_fleet(self) -> None:
        with self.assertRaisesRegex(errors.WorkLogError, "strict fleet mode"):
            self.context(self.outside, strict=True).root(None)
        self.assertEqual(self.context(self.outside, strict=True).root(Path("/flag")), Path("/flag"))

    def test_the_agent_is_inferred_from_its_home(self) -> None:
        self.assertEqual(self.context(self.fleet / "agents" / "coder" / "work").agent(), "Coder")
        self.assertIsNone(self.context(self.fleet).agent())
        self.assertIsNone(self.context(self.outside).agent())

    def test_a_fleet_add_lands_in_the_fleet_root_with_the_inferred_agent(self) -> None:
        with contextlib.chdir(self.fleet / "agents" / "coder" / "work"):
            result = self.ok("add", "Built it", "--kind", "done", root=False)
            self.ok("append", "1", "--text", "Merged.", root=False)
        path = self.fleet.resolve() / "agents" / "_data" / "worklog" / "2026-12-usnyc" / f"{DAY}.yaml"
        self.assertEqual(result["file"], str(path))
        self.assertIn("agent: Coder", path.read_text(encoding="utf-8"))
        self.assertIn("by: Coder", path.read_text(encoding="utf-8"))

    def test_fleet_switch_and_variable_are_strict(self) -> None:
        with contextlib.chdir(self.outside):
            code, _, err = self.run_cli("list", "--fleet", root=False)
            self.assertEqual(code, 1)
            self.assertIn("strict fleet mode", err)
            with mock.patch.dict(os.environ, {"WORK_LOG_FLEET": "1"}):
                self.assertEqual(self.run_cli("list", root=False)[0], 1)
