#!/usr/bin/env python3
"""Offline tests for scratch_env, which keeps the test run out of the user's state and temporary directories."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

import scratch_env


class IsolateTests(unittest.TestCase):
    def test_state_and_temporary_directories_sit_in_one_scratch_directory(self) -> None:
        scratch = scratch_env.isolate()
        for name in ("XDG_STATE_HOME", "TMPDIR"):
            self.assertEqual(Path(os.environ[name]).parent, Path(scratch))
            self.assertTrue(Path(os.environ[name]).is_dir())
        self.assertTrue(tempfile.gettempdir().startswith(scratch))

    def test_a_second_call_keeps_the_same_directory(self) -> None:
        self.assertEqual(scratch_env.isolate(), scratch_env.isolate())


if __name__ == "__main__":
    unittest.main()
