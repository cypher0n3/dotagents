"""Point XDG_STATE_HOME and TMPDIR at one scratch directory for the test run, so no test writes a last good copy or
a repair copy under the user's real state or temporary directory."""

from __future__ import annotations

import atexit
import os
import shutil
import tempfile
import unittest
from pathlib import Path


def isolate() -> str:
    """Set XDG_STATE_HOME and TMPDIR to directories in one scratch directory, once per process; return it."""
    scratch = os.environ.get("DOTAGENTS_TEST_SCRATCH")
    if scratch and os.path.isdir(scratch):
        return scratch
    scratch = tempfile.mkdtemp(prefix="dotagents-tests-")
    atexit.register(shutil.rmtree, scratch, True)
    os.environ["DOTAGENTS_TEST_SCRATCH"] = scratch
    for name in ("XDG_STATE_HOME", "TMPDIR"):
        os.environ[name] = os.path.join(scratch, name.lower())
        os.makedirs(os.environ[name], exist_ok=True)
    tempfile.tempdir = None
    return scratch


def make_temp_dir(test: unittest.TestCase, prefix: str | None = None) -> Path:
    """Create a temporary directory that is removed when the test ends."""
    path = Path(tempfile.mkdtemp(prefix=prefix)).resolve()
    test.addCleanup(shutil.rmtree, path, ignore_errors=True)
    return path
