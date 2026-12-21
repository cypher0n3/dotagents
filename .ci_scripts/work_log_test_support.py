"""Shared setup for the work-log tests: imports, a fixed clock, a scratch root, and a CLI runner."""

from __future__ import annotations

import contextlib
import importlib
import io
import os
import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

import scratch_env
from scratch_env import make_temp_dir

scratch_env.isolate()

SCRIPTS = Path(__file__).resolve().parent.parent / "skills" / "work-log" / "scripts"
ENTRY = SCRIPTS / "work_log.py"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

cli = importlib.import_module("work_log_lib.cli")
zones = importlib.import_module("work_log_lib.zones")
store = importlib.import_module("work_log_lib.store")
yaml_lite = importlib.import_module("work_log_lib").yaml_lite

# 09:30 in New York on 2026-12-17.
NOW = datetime(2026, 12, 17, 14, 30, 0, tzinfo=timezone.utc)
DAY = "2026-12-17"


class WorkLogTestCase(unittest.TestCase):
    """A test case with a fresh work log root, a host zone of America/New_York, and a CLI runner."""

    def setUp(self) -> None:
        self.base = make_temp_dir(self)
        self.root = self.base / "worklog"
        env = {f"XDG_{name}_HOME": str(self.base / "xdg" / name.lower()) for name in ("DATA", "CONFIG")}
        env.update({"HOME": str(self.base / "home"), "TZ": "America/New_York"})
        patcher = mock.patch.dict(os.environ, env)
        patcher.start()
        self.addCleanup(patcher.stop)
        for name in ("WORK_LOG_ROOT", "WORK_LOG_FLEET", "AGENT_WORK_ROOT", "AGENT_FLEET_CONFIG",
                     "FLEET_MONITOR_FLEET"):
            os.environ.pop(name, None)
        localtime = mock.patch.object(zones, "LOCALTIME", self.base / "no-localtime")
        localtime.start()
        self.addCleanup(localtime.stop)

    def run_cli(self, *argv: str, now: datetime = NOW, root: bool = True) -> tuple[int, str, str]:
        """Run the CLI in process against self.root; return the exit code, stdout, and stderr."""
        out, err = io.StringIO(), io.StringIO()
        extra = ["--root", str(self.root)] if root else []
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = cli.main([*argv, *extra], now=now)
            except SystemExit as stop:
                code = stop.code
        return code, out.getvalue(), err.getvalue()

    def ok(self, *argv: str, now: datetime = NOW, root: bool = True) -> dict:
        """Run a command that must succeed; return its parsed YAML output."""
        code, out, err = self.run_cli(*argv, now=now, root=root)
        self.assertEqual(code, 0, err)
        return yaml_lite.loads(out)

    def all_entries(self, *argv: str, now: datetime = NOW) -> list:
        """Run list --all and return every entry, reading the saved file when the output was too long to print."""
        code, out, err = self.run_cli("list", "--all", *argv, now=now)
        self.assertEqual(code, 0, err)
        first = out.splitlines()[0]
        if first.startswith("Output: "):
            out = Path(first.split(" saved to ", 1)[1]).read_text(encoding="utf-8")
        return yaml_lite.loads(out)["entries"]

    def fails(self, *argv: str, message: str, now: datetime = NOW) -> str:
        """Run a command that must exit 1 with message on stderr and change no file; return stderr."""
        before = self.snapshot()
        code, out, err = self.run_cli(*argv, now=now)
        self.assertEqual(code, 1, out)
        self.assertIn(message, err)
        self.assertEqual(before, self.snapshot())
        return err

    def snapshot(self) -> dict[str, bytes]:
        """Return every file under the root, lock files aside, with its bytes."""
        if not self.root.exists():
            return {}
        return {str(path.relative_to(self.root)): path.read_bytes() for path in sorted(self.root.rglob("*"))
                if path.is_file() and path.suffix != ".lock"}

    def add(self, *args: str, now: datetime = NOW) -> dict:
        """Add a done entry by coder, titled by the first argument or "Built it"; return the output."""
        title, *extra = args or ("Built it",)
        return self.ok("add", title, "--kind", "done", "--agent", "coder", *extra, now=now)

    def day_file(self, date: str = DAY, folder: str = "2026-12-usnyc") -> dict:
        """Return a day file as stored."""
        return yaml_lite.load(self.root / folder / f"{date}.yaml")
