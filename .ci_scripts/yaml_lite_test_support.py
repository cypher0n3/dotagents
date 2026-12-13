"""Import the shared skills/_lib packages for the tests that use them."""

from __future__ import annotations

import importlib
import sys
from pathlib import Path
from types import ModuleType

import scratch_env

scratch_env.isolate()

REPO = Path(__file__).resolve().parent.parent
LIB = REPO / "skills" / "_lib"


def import_lib(name: str) -> ModuleType:
    """Import a package from skills/_lib, the way a skill reaches it at runtime."""
    if str(LIB) not in sys.path:
        sys.path.insert(0, str(LIB))
    return importlib.import_module(name)


yaml_lite = import_lib("yaml_lite")
schema_lite = import_lib("schema_lite")
