"""Join raw herdr calls to documented last-resort events (spec: Safe-Send Integration)."""

from __future__ import annotations

import re
from pathlib import Path
from typing import TextIO

from . import eventlog, fleet_config, yaml_lite
from .errors import FleetError

RAW_SEND = re.compile(r"herdr\s+agent\s+prompt|send-text|herdr\s+pane\s+run")
MARKER = re.compile(r"fleet-send-exception: (\S+)")
QUOTED = r'"(?:[^"\\]|\\.)*"'
EVENT = re.compile(r'^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ fleet-send-exception: (' + QUOTED +
                   r'); target: (' + QUOTED + r'); wrapper_error: (' + QUOTED + r'); result: (' + QUOTED + r')$')
MAX_FILE_BYTES = 1_000_000


def _file_hits(path: Path, work_root: Path) -> list[tuple[str, str]]:
    """Return raw send locations and marker ids; a wrapper name on that line proves nothing."""
    try:
        if path.stat().st_size > MAX_FILE_BYTES:
            return []
        text = path.read_text(encoding="utf-8")
    except (UnicodeDecodeError, OSError):
        return []
    hits = []
    for number, line in enumerate(text.splitlines(), start=1):
        if RAW_SEND.search(line):
            marker = MARKER.search(line)
            hits.append((f"{path.relative_to(work_root)}:{number}", marker[1] if marker else ""))
    return hits


def _records(log: Path | None) -> dict[str, str]:
    """Read complete four-field events from current and retained logs, newest observation winning."""
    records = {}
    if log is None:
        return records
    for path in [*eventlog.backups(log), log]:
        try:
            lines = eventlog.entries(path.read_text(encoding="utf-8"))
        except (OSError, FleetError):
            continue
        for line in lines:
            found = EVENT.fullmatch(line)
            if found:
                try:
                    fields = [yaml_lite.loads(f'value: {value}\n')['value'] for value in found.groups()]
                except yaml_lite.YamlLiteError:
                    continue
                if all(isinstance(value, str) and value.strip() for value in fields):
                    records[fields[0]] = fields[3]
    return records


def raw_herdr_hits(config: fleet_config.FleetConfig, log: Path | None = None,
                   notes: TextIO | None = None) -> dict[str, list[dict]]:
    """Keep every exceptional call visible, classifying only matching final records as documented."""
    config.ensure_agents(notes, dry_run=True)
    work_root = config.require_work_root()
    records = _records(log)
    result: dict[str, list[dict]] = {'unexplained': [], 'documented_exceptions': []}
    for _, home in config.agents():
        for path in sorted(home.rglob("*")):
            if "_inbox" in path.relative_to(home).parts or not path.is_file() or path.is_symlink():
                continue
            for location, marker in _file_hits(path, work_root):
                documented = records.get(marker) in ('delivered', 'not-delivered')
                hit = {'path:line': location,
                       'reason': 'matching final event' if documented else 'missing or nonfinal exception event'}
                if marker:
                    hit['id'] = marker
                result['documented_exceptions' if documented else 'unexplained'].append(hit)
    return result
