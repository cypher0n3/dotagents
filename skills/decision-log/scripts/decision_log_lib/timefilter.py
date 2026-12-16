"""The --since and --until bounds of list (spec: docs/specs/decision-log.md, list; R-FLEET-121)."""

from __future__ import annotations

import re
from datetime import datetime, timezone

from . import cli_tolerance
from .cards import parse_duration
from .errors import ArgumentError

DATE = re.compile(r'\d{4}-\d\d-\d\d')


def parse_bound(value: str, now: datetime, *, until: bool = False) -> str:
    """Return an inclusive bound as a UTC timestamp, or raise ArgumentError listing the accepted forms.

    A plain date is the start of that UTC day, or its end when until is set; a duration such as 24h is that long
    before now; anything else goes through the shared timestamp parser.
    """
    text = value.strip()
    try:
        if DATE.fullmatch(text):
            moment = datetime.fromisoformat(text).replace(tzinfo=timezone.utc)
            if until:
                moment = moment.replace(hour=23, minute=59, second=59)
        else:
            delta = parse_duration(text)
            reference = now.astimezone(timezone.utc).replace(microsecond=0)
            moment = reference - delta if delta is not None else cli_tolerance.parse_timestamp(text)
        if moment is not None:
            return moment.isoformat(timespec="seconds").replace("+00:00", "Z")
    except (ValueError, OverflowError):
        pass
    raise ArgumentError(f"invalid bound {value!r}: use a timestamp such as YYYY-MM-DDTHH:MM:SSZ, "
                        "a UTC date YYYY-MM-DD, or a duration such as 24h")
