"""One skills sync run, for the scheduled job and a captain's kickoff.

Spec: docs/specs/fleet-setup-check.md#the-command.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import TextIO

from . import skills_sync_notice
from .errors import FleetError
from .hygiene import GitRunner
from .skills_sync import head, is_clone, local_changes, pull


@dataclass
class SyncIo:
    """What one run reads and writes, injected so tests use temp clones and a fake installer."""

    env: Mapping[str, str]
    checkout: Path
    git: GitRunner
    installer: Callable[[Path], int]
    now: Callable[[], float]
    out: TextIO
    err: TextIO


def run(io: SyncIo, how: str, install_unmoved: bool) -> str:
    """Guard, pull, install, then notify the leads; return the pull's message.

    how names the run in messages ("scheduled" or "kickoff"); install_unmoved also installs when the pull moved
    nothing. A failure tells the admiral and raises FleetError.
    """
    try:
        old, message = _pull(io, how)
        moved = head(io.git, io.checkout) != old
        if moved or install_unmoved:
            _install(io)
    except FleetError as error:
        skills_sync_notice.send(io.env, skills_sync_notice.FAILURE_SUBJECT,
                                skills_sync_notice.failure_text(io.checkout, str(error), how), now=io.now(),
                                out=io.out, err=io.err, admiral_only=True)
        raise
    if moved:
        skills_sync_notice.send(io.env, skills_sync_notice.UPDATE_SUBJECT,
                                skills_sync_notice.update_text(io.git, io.checkout, old, head(io.git, io.checkout)),
                                now=io.now(), out=io.out, err=io.err)
    return message


def _pull(io: SyncIo, how: str) -> tuple[str, str]:
    """Refuse a checkout with local changes, then pull; return the old HEAD and the pull's message."""
    if not is_clone(io.checkout):
        raise FleetError(f"the skills checkout {io.checkout} is not a git clone; nothing to sync")
    changes = local_changes(io.git, io.checkout)
    if changes:
        raise FleetError(f"the skills checkout {io.checkout} has local changes ({changes}), so the {how} "
                         "sync left it untouched; commit or discard them, then run again")
    old = head(io.git, io.checkout)
    message = pull(io.git, io.checkout)
    print(message, file=io.out)
    io.out.flush()
    return old, message


def _install(io: SyncIo) -> None:
    """Run the checkout's install; a non-zero exit raises FleetError naming it."""
    code = io.installer(io.checkout)
    if code:
        raise FleetError(f"{io.checkout / 'scripts' / 'install.sh'} failed with exit {code} after the pull; "
                         "read its output above, fix the cause, then run just install")
