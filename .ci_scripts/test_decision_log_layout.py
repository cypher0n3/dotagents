#!/usr/bin/env python3
"""Decision-log location under a configured fleet layout (R-FLEET-074, R-FLEET-075, fleet-config.md)."""

from __future__ import annotations

import contextlib
import importlib
import io
import os
import unittest
from pathlib import Path

from decision_log_test_support import LogTestCase, cli

location = importlib.import_module("decision_log_lib.location")
errors = importlib.import_module("decision_log_lib.errors")

LAYOUT = """agents:
  Coder:
    purpose: Codes.
    kind: pi
root: agents/data
layout:
  agents_file: "agents/{Name}/AGENTS.md"
  inbox: "agents/data/{name}/_inbox/"
"""


class LayoutLocationTests(LogTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.fleet = self.root / "fleet"
        (self.fleet / "agents" / "data" / "captain").mkdir(parents=True)
        (self.fleet / "agents" / "Coder" / "work").mkdir(parents=True)
        (self.fleet / "agents" / "_shared").mkdir()
        (self.fleet / "agents" / "fleet-config.yaml").write_text(LAYOUT, encoding="utf-8")
        self.log = self.fleet.resolve() / "agents" / "data" / "_data" / "decisions.yaml"

    def context(self, cwd: Path, strict: bool = False, config_file: str | None = None, **env: str):
        return location.Context({"XDG_CONFIG_HOME": os.environ["XDG_CONFIG_HOME"], **env}, cwd, strict, config_file)

    def test_default_log_lives_under_the_configured_root(self) -> None:
        self.assertEqual(self.context(self.fleet / "agents" / "Coder").log_path(None), self.log)
        self.assertEqual(self.context(self.root, AGENT_WORK_ROOT=str(self.fleet)).log_path(None), self.log)

    def test_file_and_env_still_win(self) -> None:
        self.assertEqual(self.context(self.fleet).log_path(Path("/x.yaml")), Path("/x.yaml"))
        self.assertEqual(self.context(self.fleet, DECISION_LOG_FILE="/y.yaml").log_path(None), Path("/y.yaml"))

    def test_recorded_agent_follows_the_agents_file_template(self) -> None:
        for cwd, expected in ((self.fleet / "agents" / "Coder" / "work", {"pane": "outside herdr", "agent": "Coder"}),
                              (self.fleet / "agents" / "_shared", {"pane": "outside herdr"}),
                              (self.fleet / "agents" / "data" / "captain", {"pane": "outside herdr"})):
            with self.subTest(cwd=cwd):
                self.assertEqual(self.context(cwd).recorded_by(), expected)

    def test_user_wide_file_sets_the_root(self) -> None:
        (self.fleet / "agents" / "fleet-config.yaml").unlink()
        user = Path(os.environ["XDG_CONFIG_HOME"]) / "agent-fleet" / "fleet-config.yaml"
        user.parent.mkdir(parents=True)
        user.write_text("root: agents/data\n", encoding="utf-8")
        self.assertEqual(self.context(self.fleet / "agents" / "data").log_path(None), self.log)

    def test_config_flag_and_env_name_the_file(self) -> None:
        (self.fleet / "agents" / "fleet-config.yaml").unlink()
        named = self.root / "named.yaml"
        named.write_text("root: agents/data\n", encoding="utf-8")
        pinned = {"AGENT_WORK_ROOT": str(self.fleet)}
        self.assertEqual(self.context(self.root, config_file=str(named), **pinned).log_path(None), self.log)
        self.assertEqual(self.context(self.root, AGENT_FLEET_CONFIG=str(named), **pinned).log_path(None), self.log)
        self.assertEqual(self.context(self.root, config_file=str(named)).log_path(None),
                         self.root.resolve() / "agents" / "data" / "_data" / "decisions.yaml")

    def test_agent_work_root_must_hold_the_configured_root(self) -> None:
        (self.fleet / "agents" / "data" / "captain").rmdir()
        (self.fleet / "agents" / "data").rmdir()
        with self.assertRaisesRegex(errors.DecisionLogError, "holds no agents/data/ directory"):
            self.context(self.root, AGENT_WORK_ROOT=str(self.fleet)).log_path(None)

    def test_strict_error_names_the_config_and_root(self) -> None:
        with self.assertRaisesRegex(errors.DecisionLogError, "no fleet-config.yaml or agents/ found above"):
            self.context(self.root, strict=True).log_path(None)

    def test_legacy_kinds_file_is_refused_by_the_cli(self) -> None:
        (self.fleet / "agent-kinds.yaml").write_text("agent_kinds: {}\n", encoding="utf-8")
        out, err = io.StringIO(), io.StringIO()
        with (contextlib.chdir(self.fleet), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err)):
            code = cli.main(["list", "--fleet"])
        self.assertEqual(code, 1)
        self.assertIn("Error:", err.getvalue())
        self.assertIn("move", err.getvalue())
        self.assertIn("fleet-config.yaml", err.getvalue())
        self.assertFalse(self.log.exists())

    def test_invalid_config_is_a_decision_log_error(self) -> None:
        (self.fleet / "agents" / "fleet-config.yaml").write_text("bogus: 1\n", encoding="utf-8")
        with self.assertRaisesRegex(errors.DecisionLogError, "unknown key bogus"):
            self.context(self.fleet).log_path(None)

    def test_cli_config_flag_reaches_the_log(self) -> None:
        (self.fleet / "agents" / "fleet-config.yaml").unlink()
        named = self.root / "named.yaml"
        named.write_text("root: agents/data\n", encoding="utf-8")
        os.environ["AGENT_WORK_ROOT"] = str(self.fleet)
        out, err = io.StringIO(), io.StringIO()
        with (contextlib.chdir(self.fleet / "agents" / "data"),
              contextlib.redirect_stdout(out), contextlib.redirect_stderr(err)):
            code = cli.main(["init", "--fleet", "--config", str(named)])
        self.assertEqual(code, 0, err.getvalue())
        self.assertTrue(self.log.is_file())


if __name__ == "__main__":
    unittest.main()
