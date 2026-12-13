"""Point XDG_STATE_HOME and TMPDIR at one scratch directory for the test run, so no test writes a last good copy or
a repair copy under the user's real state or temporary directory."""

from __future__ import annotations

import atexit
import os
import shutil
import tempfile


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
