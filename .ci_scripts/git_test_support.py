"""Shared helpers that keep tests' git calls away from any repository named by inherited GIT_* variables."""

from __future__ import annotations

import os
from collections.abc import Mapping
from pathlib import Path
from unittest import mock

# One name per pattern of tracked_skills.STRAY_FILES, in another letter case where a system may write one.
STRAY_NAMES = (".DS_Store", "._SKILL.md", ".localized", ".directory", ".nfs0001", ".fuse_hidden0001", "thumbs.db",
               "ehthumbs.db", "Desktop.ini", "draft.TMP", "a.bak", "a.backup-1", "SKILL.md~", ".SKILL.md.swp")


def clean_git_env(base: Mapping[str, str] | None = None) -> dict[str, str]:
    """Return a copy of base (default os.environ) without any inherited GIT_* variable, and with git reading no
    global or system configuration, so a user's settings such as commit signing never reach a test."""
    source = os.environ if base is None else base
    env = {key: value for key, value in source.items() if not key.startswith("GIT_")}
    return {**env, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}


def scrubbed_os_environ() -> mock._patch_dict:
    """Return a patcher that clears every GIT_* variable from os.environ while it is active."""
    return mock.patch.dict(os.environ, clean_git_env(), clear=True)


def write_strays(*folders: Path) -> None:
    """Put one file for every name that systems drop into folders in each folder."""
    for folder in folders:
        for name in STRAY_NAMES:
            (folder / name).write_bytes(b"\xff")
