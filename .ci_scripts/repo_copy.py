"""A disposable copy of this checkout for the installer tests.

The installers change the skills/ folder and .git/info/exclude of the checkout they run from, so a test that ran
the checkout's own installer with a throwaway home would remove the user's external skills from it.
"""

from __future__ import annotations

import atexit
import functools
import os
import shutil
import subprocess
import tempfile
from pathlib import Path
from unittest import mock

from git_test_support import clean_git_env

CHECKOUT = Path(__file__).resolve().parents[1]
# Untracked or per-machine content the tests must not depend on.
LEFT_OUT = frozenset((".git", ".venv", ".cache", "generated", "private-skills", "external-skills.yaml",
                      "node_modules", "__pycache__"))
EXTERNAL_COPY_MARKER = ".dotagents-external-copy"
# Variables that point an installer at the user's real configuration or state.
USER_LOCATIONS = ("CURSOR_CONFIG_DIR", "XDG_CONFIG_HOME", "XDG_STATE_HOME", "XORC_ROOT")


def isolated_environ(home: Path) -> mock._patch_dict:
    """Return a patcher that gives os.environ this home and nothing that leads git or an installer to the user's."""
    env = {key: value for key, value in clean_git_env().items() if key not in USER_LOCATIONS}
    return mock.patch.dict(os.environ, {**env, "HOME": str(home)}, clear=True)


def _left_out(folder: str, names: list[str]) -> set[str]:
    """Return the names copytree skips in folder: LEFT_OUT everywhere, and external skills in skills/."""
    skip = {name for name in names if name in LEFT_OUT}
    if Path(folder) == CHECKOUT / "skills":
        skip |= {name for name in names if os.path.islink(os.path.join(folder, name))
                 or os.path.isfile(os.path.join(folder, name, EXTERNAL_COPY_MARKER))}
    return skip


@functools.lru_cache(maxsize=None)
def repo_copy() -> Path:
    """Return this process's copy of the checkout, a git clone of its own when git is available."""
    root = Path(tempfile.mkdtemp(prefix="dotagents-repo-")).resolve()
    atexit.register(shutil.rmtree, root, True)
    repo = root / "dotagents"
    shutil.copytree(CHECKOUT, repo, symlinks=True, ignore=_left_out)
    if shutil.which("git"):
        for args in (("init", "--quiet"), ("add", "--all")):
            subprocess.run(["git", "-C", str(repo), *args], check=True, env=clean_git_env(), capture_output=True)
    return repo


def xorc_cases(home: Path) -> list[tuple[dict[str, str], Path | None]]:
    """Return environments with the configuration folder Xorc uses for each, or None where Xorc refuses to start."""
    default, other = home / ".config/xorc", str(home / "xdg")
    return [
        ({}, default),
        ({"XORC_ROOT": "", "XDG_CONFIG_HOME": ""}, default),
        ({"XDG_CONFIG_HOME": other}, home / "xdg/xorc"),
        ({"XDG_CONFIG_HOME": "relative"}, default),
        ({"XDG_CONFIG_HOME": "~/xdg"}, default),
        ({"XORC_ROOT": str(home / "root"), "XDG_CONFIG_HOME": other}, home / "root/config"),
        ({"XORC_ROOT": "relative", "XDG_CONFIG_HOME": other}, None),
        ({"XORC_ROOT": " ", "XDG_CONFIG_HOME": other}, None),
    ]
