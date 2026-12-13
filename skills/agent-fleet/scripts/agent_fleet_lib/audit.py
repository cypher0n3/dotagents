"""The raw-herdr audit across agent homes, printed as path:line hits (R-FLEET-027)."""

from __future__ import annotations

import re
from pathlib import Path

from . import fleet_config

RAW_SEND = re.compile(r"herdr agent prompt|send-text|herdr pane run")
WRAPPER = "herdr_send.py"
MAX_FILE_BYTES = 1_000_000


def _file_hits(path: Path, work_root: Path) -> list[str]:
    """Return path:line for each raw herdr send on a line that does not use the wrapper."""
    if path.stat().st_size > MAX_FILE_BYTES:
        return []
    try:
        text = path.read_text(encoding="utf-8")
    except (UnicodeDecodeError, OSError):
        return []
    relative = path.relative_to(work_root)
    return [f"{relative}:{number}" for number, line in enumerate(text.splitlines(), start=1)
            if RAW_SEND.search(line) and WRAPPER not in line]


def raw_herdr_hits(config: fleet_config.FleetConfig) -> list[str]:
    """Return every raw herdr send outside the wrapper in the agent homes the layout finds (R-FLEET-072)."""
    work_root = config.require_work_root()
    hits: list[str] = []
    for _, home in config.agents():
        for path in sorted(home.rglob("*")):
            if path.is_file() and not path.is_symlink():
                hits.extend(_file_hits(path, work_root))
    return hits
