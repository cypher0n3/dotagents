"""Fleet content placement; spec: Safe-Send Integration."""

from __future__ import annotations

import sys

from herdr_lib.message import MULTI_LINE_KINDS, fit_line_breaks

from .errors import FleetError

SHORT_LIMIT = 2000


def inline(text: str, kind: dict, channel_limit: int | None = None, *,
           sender_header: str | None = None) -> str | None:
    """Return the complete normalized short body, or None when it requires a notified file."""
    multi_line = ((kind.get('delivery') or {}).get('mode') != 'run'
                  and kind.get('name', 'pi') in MULTI_LINE_KINDS)
    fitted = fit_line_breaks(text.strip(), multi_line, sys.stderr)
    bound = SHORT_LIMIT
    if channel_limit is not None:
        if sender_header is None:
            raise FleetError('a channel limit needs the actual sender header')
        overhead = len(sender_header)
        bound = min(bound, channel_limit - overhead)
    return fitted if len(fitted) <= bound else None


def pointer(text: str, kind: dict) -> str:
    """Validate a file pointer before any send, failing visibly rather than truncating it."""
    fitted = inline(text, kind)
    if fitted is None:
        raise FleetError('file notification exceeds the channel limit; shorten the inbox path')
    return fitted
