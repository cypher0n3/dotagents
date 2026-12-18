#!/usr/bin/env python3
"""Offline tests for the shared locked_file package: locking, the no-flock fallback, and atomic writes."""

from __future__ import annotations

import os
import subprocess
import sys
import textwrap
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from yaml_lite_test_support import LIB, REPO, import_lib
from scratch_env import make_temp_dir

locked_file = import_lib("locked_file")
TODOS = REPO / "skills" / "task-management" / "scripts" / "todos.py"

# Increment a counter file under the lock, many times, optionally without flock.
COUNTER = textwrap.dedent("""
    import sys
    from pathlib import Path
    sys.path.insert(0, sys.argv[1])
    import locked_file
    if sys.argv[4] == "fallback":
        locked_file.fcntl = None
    path = Path(sys.argv[2])
    for _ in range(int(sys.argv[3])):
        with locked_file.locked(path):
            value = int(path.read_text())
            locked_file.write_text_atomic(path, str(value + 1))
""")


class TempDirCase(unittest.TestCase):
    def setUp(self) -> None:
        self.root = make_temp_dir(self)


class ConcurrencyTest(TempDirCase):
    def run_counters(self, mode: str) -> int:
        path = self.root / "counter"
        path.write_text("0")
        procs = [subprocess.Popen([sys.executable, "-c", COUNTER, str(LIB), str(path), "40", mode])
                 for _ in range(2)]
        for proc in procs:
            self.assertEqual(proc.wait(60), 0)
        return int(path.read_text())

    def test_two_writers_lose_no_updates_with_flock(self) -> None:
        self.assertEqual(self.run_counters("flock"), 80)

    def test_two_writers_lose_no_updates_with_the_fallback(self) -> None:
        self.assertEqual(self.run_counters("fallback"), 80)
        self.assertFalse((self.root / "counter.lock").exists())

    def test_two_todos_writers_lose_no_tasks(self) -> None:
        path = self.root / "todos.yaml"
        subprocess.run([sys.executable, str(TODOS), "init", "--file", str(path)], check=True, capture_output=True)
        script = textwrap.dedent("""
            import subprocess, sys
            for i in range(8):
                subprocess.run([sys.executable, sys.argv[1], "add", f"{sys.argv[3]} {i}", "--id", f"{sys.argv[3]}-{i}",
                                "--file", sys.argv[2]], check=True, capture_output=True)
        """)
        procs = [subprocess.Popen([sys.executable, "-c", script, str(TODOS), str(path), name]) for name in ("a", "b")]
        for proc in procs:
            self.assertEqual(proc.wait(120), 0)
        text = path.read_text(encoding="utf-8")
        for name in ("a", "b"):
            for i in range(8):
                self.assertIn(f"id: {name}-{i}\n", text)


class LockTest(TempDirCase):
    def test_flock_times_out_while_held(self) -> None:
        path = self.root / "f"
        with locked_file.locked(path):
            with self.assertRaises(locked_file.LockTimeout):
                with locked_file.locked(path, timeout=0.1):
                    pass

    def test_fallback_times_out_then_takes_a_stale_lock(self) -> None:
        path = self.root / "f"
        sidecar = self.root / "f.lock"
        sidecar.write_text("999999\n")
        with mock.patch.object(locked_file, "fcntl", None):
            with self.assertRaises(locked_file.LockTimeout):
                with locked_file.locked(path, timeout=0.1, stale_after=60):
                    pass
            old = time.time() - 120
            os.utime(sidecar, (old, old))
            with locked_file.locked(path, timeout=1, stale_after=60):
                self.assertTrue(sidecar.exists())
        self.assertFalse(sidecar.exists())

    def test_two_fallback_waiters_never_both_take_a_stale_lock(self) -> None:
        path = self.root / "f"
        sidecar = self.root / "f.lock"
        sidecar.write_text("999999\n")
        old = time.time() - 120
        os.utime(sidecar, (old, old))
        first_inside = threading.Event()
        state = {"inside": 0, "most": 0}
        real_stat = Path.stat

        def stat(self_path: Path, *args, **kwargs):
            """Let the late waiter see the stale lock, then act on that view after the first waiter holds a new one."""
            result = real_stat(self_path, *args, **kwargs)
            if self_path == sidecar and threading.current_thread().name == "late" and not first_inside.is_set():
                first_inside.wait(5)
            return result

        def waiter() -> None:
            with locked_file.locked(path, timeout=5, stale_after=60):
                state["inside"] += 1
                state["most"] = max(state["most"], state["inside"])
                first_inside.set()
                time.sleep(0.2)
                state["inside"] -= 1

        with mock.patch.object(locked_file, "fcntl", None), mock.patch.object(Path, "stat", stat):
            threads = [threading.Thread(target=waiter, name=name) for name in ("late", "early")]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(10)
        self.assertEqual(state["most"], 1)
        self.assertEqual(sorted(entry.name for entry in self.root.iterdir()), [])

    def test_fallback_waiter_survives_a_stale_lock_vanishing_under_it(self) -> None:
        path = self.root / "f"
        sidecar = self.root / "f.lock"
        sidecar.write_text("999999\n")
        old = time.time() - 120
        os.utime(sidecar, (old, old))
        real_stat = Path.stat
        vanished: list[bool] = []

        def stat(self_path: Path, *args, **kwargs):
            """Report the stale lock, then let another waiter remove it before this one acts."""
            result = real_stat(self_path, *args, **kwargs)
            if self_path == sidecar and not vanished:
                vanished.append(True)
                sidecar.unlink()
            return result

        with mock.patch.object(locked_file, "fcntl", None), mock.patch.object(Path, "stat", stat):
            with locked_file.locked(path, timeout=1, stale_after=60):
                self.assertTrue(sidecar.exists())
        self.assertFalse(sidecar.exists())

    def test_fallback_release_leaves_a_lock_another_writer_took_over(self) -> None:
        path = self.root / "f"
        sidecar = self.root / "f.lock"
        with mock.patch.object(locked_file, "fcntl", None):
            with locked_file.locked(path, timeout=1, stale_after=60):
                token = sidecar.read_text()
                sidecar.write_text("other writer\n")
        self.assertEqual(sidecar.read_text(), "other writer\n")
        self.assertRegex(token, r"^\d+ [0-9a-f]{32}\n$")

    def test_fallback_waiter_never_breaks_a_stale_lock_while_another_breaks_it(self) -> None:
        path = self.root / "f"
        sidecar = self.root / "f.lock"
        breaker = self.root / "f.lock.break"
        sidecar.write_text("999999\n")
        old = time.time() - 120
        os.utime(sidecar, (old, old))
        breaker.write_text("")
        with mock.patch.object(locked_file, "fcntl", None):
            with self.assertRaises(locked_file.LockTimeout):
                with locked_file.locked(path, timeout=0.2, stale_after=60):
                    pass
            self.assertTrue(sidecar.exists())
            os.utime(breaker, (old, old))
            with locked_file.locked(path, timeout=1, stale_after=60):
                self.assertFalse(breaker.exists())
        self.assertEqual(sorted(entry.name for entry in self.root.iterdir()), [])

    def test_lock_follows_symlinks(self) -> None:
        target = self.root / "real.yaml"
        target.write_text("a\n")
        link = self.root / "link.yaml"
        link.symlink_to(target)
        self.assertEqual(locked_file.lock_path(link), self.root / "real.yaml.lock")
        with locked_file.locked(link) as real:
            self.assertEqual(real, target)
            locked_file.write_text_atomic(link, "b\n")
        self.assertTrue(link.is_symlink())
        self.assertEqual(target.read_text(), "b\n")

    def test_stale_temp_files_are_swept_under_the_lock(self) -> None:
        path = self.root / "f.yaml"
        leftover = self.root / ".f.yaml.abc.tmp"
        other = self.root / ".g.yaml.abc.tmp"
        leftover.write_text("x")
        other.write_text("x")
        with locked_file.locked(path):
            pass
        self.assertFalse(leftover.exists())
        self.assertTrue(other.exists())


class WriteTest(TempDirCase):
    def test_write_creates_and_replaces_keeping_mode(self) -> None:
        path = self.root / "f"
        locked_file.write_text_atomic(path, "one\r\n")
        self.assertEqual(path.read_bytes(), b"one\r\n")
        path.chmod(0o600)
        locked_file.write_text_atomic(path, "two\n")
        self.assertEqual((path.read_text(), path.stat().st_mode & 0o777), ("two\n", 0o600))

    def test_write_with_mode_sets_that_mode_on_new_and_existing_files(self) -> None:
        path = self.root / "f"
        locked_file.write_text_atomic(path, "one", mode=0o600)
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        path.chmod(0o644)
        locked_file.write_text_atomic(path, "two", mode=0o600)
        self.assertEqual((path.read_text(), path.stat().st_mode & 0o777), ("two", 0o600))

    def test_failed_sync_or_rename_keeps_original_and_no_temp(self) -> None:
        path = self.root / "f"
        path.write_text("orig")
        for target in ("os.fsync", "os.replace"):
            with self.subTest(target=target), mock.patch(target, side_effect=OSError("boom")):
                with self.assertRaises(OSError):
                    locked_file.write_text_atomic(path, "new")
            self.assertEqual(path.read_text(), "orig")
            self.assertEqual([p.name for p in self.root.iterdir()], ["f"])

    def test_directory_sync_is_skipped_without_o_directory(self) -> None:
        path = self.root / "f"
        with mock.patch.object(os, "O_DIRECTORY", None):
            locked_file.write_text_atomic(path, "x")
        self.assertEqual(path.read_text(), "x")


if __name__ == "__main__":
    unittest.main()
