"""Shared helpers that keep tests' git calls away from any repository named by inherited GIT_* variables."""

from __future__ import annotations

import os
from collections.abc import Mapping
from unittest import mock


def clean_git_env(base: Mapping[str, str] | None = None) -> dict[str, str]:
    """Return a copy of base (default os.environ) without any GIT_* variable."""
    source = os.environ if base is None else base
    return {key: value for key, value in source.items() if not key.startswith("GIT_")}


def scrubbed_os_environ() -> mock._patch_dict:
    """Return a patcher that clears every GIT_* variable from os.environ while it is active."""
    return mock.patch.dict(os.environ, clean_git_env(), clear=True)
