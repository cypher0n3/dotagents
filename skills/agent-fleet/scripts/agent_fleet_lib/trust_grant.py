"""The --trust switch of launch and relaunch (spec: docs/specs/fleet-config.md, The Trust Switch).

The switch lets a home of a repository the operator already trusts start without the trust dialog. It is
decided from the kind's own record before anything starts or exits, and it never answers a dialog.
"""

from __future__ import annotations

import shlex
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from . import command_gen, trust, trust_records, trust_repo
from .agent_target import Target
from .errors import FleetError

NONE_NEEDED = "none needed"
ALREADY = "already trusted"
FLAG = "flag"
WRITE = "write"


@dataclass(frozen=True)
class Grant:
    """What --trust does for one start. Without --trust it only adds the switch to refusals that it would clear."""

    action: str = ""
    home: str = ""
    main: str = ""
    record: str = ""
    writer: trust_records.Record | None = None

    @property
    def writes(self) -> bool:
        """Whether this start writes a trust record."""
        return self.action == WRITE

    def checks(self) -> dict:
        """Return the grant for a preview or a result, or nothing when --trust was not given."""
        shown = {"action": self.action, "home": self.home, "main_checkout": self.main, "record": self.record}
        return {"trust_grant": {key: value for key, value in shown.items() if value}} if self.action else {}

    def require_listed(self, io, target: Target, command: str) -> None:
        """Refuse an unlisted trusted_workspaces home, unless this grant lists it."""
        if self.writes:
            return
        try:
            trust.refuse_unlisted(io, target)
        except FleetError as error:
            raise FleetError(with_switch(io, target, command, str(error))) from error

    def before_exit(self, io, target: Target, live) -> str | None:
        """Return the trust result for an up relaunch, or refuse; a grant that writes stands in for the check."""
        if self.writes:
            return None
        try:
            return trust.before_exit(io, target, live)
        except FleetError as error:
            raise FleetError(with_switch(io, target, "relaunch", str(error))) from error

    def apply(self, io, api, fleet: str, target: Target) -> None:
        """Write the record and log it. Everything that can refuse has already run."""
        if self.writer is None or not self.writes:
            return
        self.writer.add(Path(self.home))
        api.append(io, fleet, f"agents trust {target.name} home={self.home} record={self.record}")


def plan(io, args, target: Target) -> Grant:
    """Return the grant --trust makes for this start, or refuse. It reads files and runs git, and writes nothing."""
    if not getattr(args, "trust", False):
        return Grant()
    return _decide(io, target)


def with_switch(io, target: Target, command: str, message: str) -> str:
    """Add the sentence that names --trust to a refusal, only when --trust would clear it."""
    sentence = _would_apply(io, target, command)
    return f"{message.rstrip('.')}. {sentence}" if sentence else message


def stop_fields(io, args, command: str, load: Callable[[], Target]) -> dict:
    """Return the needs_trust field that names --trust, only when it would apply."""
    if getattr(args, "trust", False):
        return {}
    try:
        sentence = _would_apply(io, load(), command)
    except FleetError:
        return {}
    return {"trust_switch": sentence} if sentence else {}


def _would_apply(io, target: Target, command: str) -> str:
    try:
        grant = _decide(io, target)
    except FleetError:
        return ""
    if not grant.writes:
        return ""
    return (f"With --trust, agent {command} {target.name} would trust this home, because its repository's "
            f"main checkout {grant.main} is already trusted")


def _decide(io, target: Target) -> Grant:
    kind = str(target.entry.get("kind") or "")
    spec = target.spec.get("trust") or {}
    record = trust_records.for_target(io, target)
    if record is None:
        if spec.get("step") in {"prompt_per_folder", "trusted_workspaces"}:
            raise FleetError(f"--trust cannot read the trust record of kind {kind} ({spec.get('record') or 'none'}), "
                             "so it cannot prove that the main checkout is trusted")
        return Grant(NONE_NEEDED)
    home = Path(target.home).resolve()
    main = _proven_main(io, record, home, kind)
    shown = {"home": str(home), "main": str(main), "record": record.shown(), "writer": record}
    if record.blocked(home):
        raise FleetError(f"{record.shown()} holds an explicit entry for {home} that is not trusted; "
                         "change it by hand if the operator means to trust it")
    if "--trust" in (target.spec.get("start_args") or []):
        return Grant(FLAG, **shown)
    if trust.home_trusted(io, target):
        return Grant(ALREADY, **shown)
    if record.unwritable:
        raise FleetError(f"--trust cannot trust {home}: {record.unwritable}")
    return Grant(WRITE, **shown)


def _proven_main(io, record: trust_records.Record, home: Path, kind: str) -> Path:
    """Return the main checkout of home's repository once the kind's record trusts it, or refuse naming it."""
    try:
        main = trust_repo.main_checkout(io, home)
    except FleetError as error:
        raise FleetError(f"--trust refused: {home} is in no repository whose main checkout can be found ({error}); "
                         f"trust {home} in {kind} yourself and run again without --trust") from error
    if not record.proves(main):
        exe = command_gen.executable(kind)
        raise FleetError(f"--trust refused: {kind} does not trust {main}, the main checkout of the repository "
                         f"that holds {home}, in {record.shown()}, or the record cannot be read. "
                         f"The operator must trust {main} first: in another pane run "
                         f"cd {shlex.quote(str(main))} && {exe}, accept its trust dialog, exit it, "
                         "and run this command again")
    return main
