#!/usr/bin/env python3
"""Offline tests for yaml_lite.dump_checked, the one writer of the board and the daemon state (R-FLEET-066)."""

from __future__ import annotations

import hashlib
import os
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path
from unittest import mock

from yaml_lite_test_support import LIB, import_lib, yaml_lite
from scratch_env import make_temp_dir

locked_file = import_lib("locked_file")
TOOL = yaml_lite.Tool("checked-skill", "checked.py")

# Many processes rewrite one file under the lock through dump_checked, each adding its own key.
WRITER = textwrap.dedent("""
    import sys
    from pathlib import Path
    sys.path.insert(0, sys.argv[1])
    import locked_file, yaml_lite
    path = Path(sys.argv[2])
    for index in range(int(sys.argv[3])):
        with locked_file.locked(path):
            data = yaml_lite.load(path)
            data[f"{sys.argv[4]}{index}"] = index
            yaml_lite.dump_checked(data, path, yaml_lite.Tool("writer", "writer.py"))
""")


class DumpCheckedTest(unittest.TestCase):
    def setUp(self) -> None:
        self.root = make_temp_dir(self)
        self.path = self.root / "todos.yaml"

    def good(self) -> Path:
        return yaml_lite.checked.good_path(self.path)

    def test_the_good_copy_lives_in_the_state_directory_named_by_the_path_hash(self) -> None:
        digest = hashlib.sha256(str(self.path.resolve()).encode()).hexdigest()[:12]
        with mock.patch.dict(os.environ, {"XDG_STATE_HOME": str(self.root / "state")}):
            self.assertEqual(self.good(), self.root / "state" / "agent-tool-good" / f"{digest}-todos.yaml")
            yaml_lite.dump_checked({"n": 1}, self.path, TOOL)
            self.assertEqual(yaml_lite.load(self.good()), {"n": 1})
        for blank in ("", "  "):
            with mock.patch.dict(os.environ, {"XDG_STATE_HOME": blank, "HOME": str(self.root)}):
                self.assertEqual(self.good().parent, self.root / ".local" / "state" / "agent-tool-good")
        self.assertEqual(sorted(p.name for p in self.root.iterdir()), ["state", "todos.yaml"])

    def test_first_write_creates_the_file_and_its_good_copy(self) -> None:
        yaml_lite.dump_checked({"todos": [{"id": "a"}]}, self.path, TOOL)
        self.assertEqual(yaml_lite.load(self.path), {"todos": [{"id": "a"}]})
        self.assertEqual(self.good().read_text(encoding="utf-8"), self.path.read_text(encoding="utf-8"))

    def test_a_legacy_good_copy_is_read_when_the_new_one_is_missing_and_deleted_by_the_next_write(self) -> None:
        legacy = self.root / "todos.yaml.good"
        legacy.write_text("n: 0\n", encoding="utf-8")
        self.assertEqual(yaml_lite.checked.readable_good_path(self.path), legacy)
        yaml_lite.dump_checked({"n": 1}, self.path, TOOL)
        self.assertFalse(legacy.exists())
        self.assertEqual(yaml_lite.checked.readable_good_path(self.path), self.good())

    def test_the_good_copy_is_the_newest_write(self) -> None:
        yaml_lite.dump_checked({"n": 1}, self.path, TOOL)
        yaml_lite.dump_checked({"n": 2}, self.path, TOOL)
        self.path.write_text("n: [unclosed\n", encoding="utf-8")
        self.assertEqual(yaml_lite.load(self.good()), {"n": 2})
        yaml_lite.dump_checked({"n": 3}, self.path, TOOL)
        self.assertEqual(yaml_lite.load(self.good()), {"n": 3})
        self.assertEqual(yaml_lite.load(self.path), {"n": 3})

    def test_a_parse_back_mismatch_leaves_the_target_and_the_good_copy_unchanged(self) -> None:
        yaml_lite.dump_checked({"n": 1}, self.path, TOOL)
        with mock.patch.object(yaml_lite.checked, "loads", return_value={"n": "other"}):
            with self.assertRaises(yaml_lite.YamlLiteError):
                yaml_lite.dump_checked({"n": 2}, self.path, TOOL)
        self.assertEqual(yaml_lite.load(self.path), {"n": 1})
        self.assertEqual(yaml_lite.load(self.good()), {"n": 1})
        self.assertEqual(sorted(p.name for p in self.root.iterdir()), ["todos.yaml"])

    def test_a_temporary_file_that_does_not_parse_is_refused(self) -> None:
        with mock.patch.object(yaml_lite.checked, "loads", side_effect=yaml_lite.YamlLiteError("bad")):
            with self.assertRaises(yaml_lite.YamlLiteError):
                yaml_lite.dump_checked({"n": 2}, self.path, TOOL)
        self.assertFalse(self.path.exists())

    def test_concurrent_writers_lose_no_update_and_leave_a_good_copy(self) -> None:
        yaml_lite.dump_checked({"start": 0}, self.path, TOOL)
        procs = [subprocess.Popen([sys.executable, "-c", WRITER, str(LIB), str(self.path), "15", name])
                 for name in ("a", "b", "c")]
        for proc in procs:
            self.assertEqual(proc.wait(120), 0)
        data = yaml_lite.load(self.path)
        self.assertEqual(len(data), 46)
        self.assertEqual(yaml_lite.load(self.good()), data)


class CheckHookTest(unittest.TestCase):
    def test_check_runs_on_the_temporary_file_before_the_rename(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "f"
            path.write_text("old")
            seen = []

            def check(tmp: Path) -> None:
                seen.append((tmp.read_text(), path.read_text()))
                raise ValueError("refused")

            with self.assertRaises(ValueError):
                locked_file.write_text_atomic(path, "new", check)
            self.assertEqual(seen, [("new", "old")])
            self.assertEqual(path.read_text(), "old")
            self.assertEqual([p.name for p in Path(temp).iterdir()], ["f"])


if __name__ == "__main__":
    unittest.main()
