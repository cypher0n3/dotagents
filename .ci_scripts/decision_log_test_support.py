"""Shared setup for the decision-log tests: imports, a fixed clock, and a CLI runner."""

from __future__ import annotations

import contextlib
import importlib
import io
import os
import shutil
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

import scratch_env

scratch_env.isolate()

SCRIPTS = Path(__file__).resolve().parent.parent / "skills" / "decision-log" / "scripts"
ENTRY = SCRIPTS / "decision_log.py"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

cards = importlib.import_module("decision_log_lib.cards")
cli = importlib.import_module("decision_log_lib.cli")
store = importlib.import_module("decision_log_lib.store")
yaml_lite = importlib.import_module("decision_log_lib").yaml_lite

NOW = datetime(2026, 12, 11, 10, 0, 0, tzinfo=timezone.utc)
EVIDENCE = ("--evidence", "Go with it.", "--evidence-where", "operator session", "--evidence-when",
            "2026-12-11T09:59:00Z")


class LogTestCase(unittest.TestCase):
    """A test case with a fresh decision log path and a CLI runner."""

    def setUp(self) -> None:
        self.root = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.root)
        self.path = self.root / "decisions.yaml"
        self.adds = 0
        env = {f"XDG_{name}_HOME": str(self.root / "xdg" / name.lower()) for name in ("DATA", "STATE", "CONFIG")}
        env["HOME"] = str(self.root / "home")
        patcher = mock.patch.dict(os.environ, env)
        patcher.start()
        self.addCleanup(patcher.stop)
        for name in ("DECISION_LOG_FILE", "AGENT_WORK_ROOT", "DECISION_LOG_FLEET", "HERDR_PANE_ID",
                     "FLEET_MONITOR_FLEET"):
            os.environ.pop(name, None)

    def run_cli(self, *argv: str, now: datetime = NOW) -> tuple[int, str, str]:
        """Run the CLI in process against self.path; return the exit code, stdout, and stderr."""
        if argv[:1] == ("answer",) and "--evidence" not in argv:
            argv = (*argv, *EVIDENCE)
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cli.main([*argv, "--file", str(self.path)], now=now)
        return code, out.getvalue(), err.getvalue()

    def ok(self, *argv: str, now: datetime = NOW) -> object:
        """Run a command that must succeed; return its parsed YAML output."""
        code, out, err = self.run_cli(*argv, now=now)
        self.assertEqual(code, 0, err)
        result = yaml_lite.loads(out)
        self.assertEqual(result.pop("file"), str(self.path.resolve()))
        self.assertEqual(result.pop("log"), self.data()["meta"]["id"])
        return result

    def fails(self, *argv: str, message: str) -> None:
        """Run a command that must exit 1 with message on stderr and leave the file unchanged."""
        before = self.path.read_text(encoding="utf-8") if self.path.exists() else None
        code, out, err = self.run_cli(*argv)
        self.assertEqual(code, 1, out)
        self.assertIn(message, err)
        self.assertTrue(err.startswith("Error: "), err)
        after = self.path.read_text(encoding="utf-8") if self.path.exists() else None
        self.assertEqual(before, after)

    def usage_fails(self, *argv: str, code: int, message: str) -> str:
        """Run a command that must stop with a usage error: code, message, and an example; return stderr."""
        if argv[:1] == ("answer",) and "--evidence" not in argv:
            argv = (*argv, *EVIDENCE)
        before = self.path.read_text(encoding="utf-8") if self.path.exists() else None
        err = io.StringIO()
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err), \
                self.assertRaises(SystemExit) as caught:
            cli.main([*argv, "--file", str(self.path)], now=NOW)
        self.assertEqual(caught.exception.code, code, err.getvalue())
        self.assertIn(message, err.getvalue())
        self.assertIn("\nExample: decision_log.py ", err.getvalue())
        after = self.path.read_text(encoding="utf-8") if self.path.exists() else None
        self.assertEqual(before, after)
        return err.getvalue()

    def arg_fails(self, *argv: str, message: str) -> str:
        """Run a command whose arguments are refused: a usage error that keeps exit code 1."""
        return self.usage_fails(*argv, code=1, message=message)

    def add(self, *args: str) -> object:
        """Add a two-option card recommending A, with an optional question and extra flags; return the result."""
        self.adds += 1
        question, *extra = args or ("Which way?" if self.adds == 1 else f"Which way {self.adds}?",)
        return self.ok("add", question, "--option", "Left", "--option", "Right",
                       "--recommend", "A", "--reason", "Shorter.", "--default", "Go left.", *extra)

    def cards(self, *argv: str, now: datetime = NOW) -> list:
        """Run list and return its cards."""
        return self.ok(*argv, now=now)["cards"]

    def data(self) -> dict:
        """Return the log as stored."""
        return yaml_lite.load(self.path)
