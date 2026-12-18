"""A hung captain's pane excerpt for its notification: its last real lines, with anything that looks like a secret
masked, short enough to leave room for the rest.

Spec: Desktop Notifications, Notifications Carry Detail (R-FLEET-170).
"""

from __future__ import annotations

import re

EXCERPT_MAX = 120
EXCERPT_LINES = 2
ELLIPSIS = "…"
BOX_ONLY = re.compile(r"[─-╿\s]+")
BARE_PROMPT = re.compile(r"[>❯›»$#%]\s*")
MASK = "[masked]"
# A NAME=value or NAME: value whose name holds KEY, TOKEN, SECRET, PASSWORD, or PASSWD; the name stays.
NAMED_SECRET = re.compile(r"(?i)\b([\w.-]*(?:key|token|secret|passwd|password)[\w.-]*\s*[=:]\s*)"
                          r"(\"[^\"]*\"|'[^']*'|\S+)")
TOKEN_FORMS = re.compile(r"sk-[A-Za-z0-9_-]{8,}|gh[opsu]_[A-Za-z0-9]{8,}|github_pat_\w{8,}|glpat-[\w-]{8,}"
                         r"|xox[abp]-[\w-]{8,}|AKIA[0-9A-Z]{12,}|-----BEGIN [A-Z ]*KEY-----")
BEARER = re.compile(r"(?i)\b(bearer\s+)[\w.~+/=-]+")
# A base64 or hex run of 32 characters or more.
LONG_RUN = re.compile(r"[A-Za-z0-9+/=_-]{32,}")


def redact(text: str) -> str:
    """Return text with anything that looks like a secret replaced by MASK."""
    text = NAMED_SECRET.sub(lambda match: match.group(1) + MASK, text)
    text = TOKEN_FORMS.sub(MASK, text)
    text = BEARER.sub(lambda match: match.group(1) + MASK, text)
    return LONG_RUN.sub(_redact_run, text)


def _redact_run(match: re.Match) -> str:
    run = match.group()
    if run.startswith(("/home/", "/Users/")) and all(0 < len(part) < 32 for part in run.split("/")[1:]):
        return run
    return MASK


def excerpt(lines: list[str]) -> str:
    """Return the last EXCERPT_LINES lines that are not screen chrome, joined by " / ", redacted, then cut to
    EXCERPT_MAX, so a cut never leaves part of a secret unmasked."""
    kept = [line.strip() for line in lines if not is_chrome(line)]
    text = redact(" / ".join(kept[-EXCERPT_LINES:]))
    return text if len(text) <= EXCERPT_MAX else text[:EXCERPT_MAX - len(ELLIPSIS)] + ELLIPSIS


def is_chrome(line: str) -> bool:
    """Return whether a line is blank, made only of box-drawing characters, or a bare prompt."""
    stripped = line.strip()
    return not stripped or bool(BOX_ONLY.fullmatch(stripped)) or bool(BARE_PROMPT.fullmatch(stripped))
