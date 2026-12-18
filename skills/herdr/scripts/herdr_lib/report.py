"""Structured result reports for herdr_send: one JSON line by default, YAML on request."""

from __future__ import annotations

import json
from typing import Any

from . import yaml_lite


def render(report: dict[str, Any], yaml: bool) -> str:
    """Render the report as a block YAML document when yaml is set, else as one JSON line."""
    return yaml_lite.dumps(report).removesuffix("\n") if yaml else json.dumps(report, ensure_ascii=False)
