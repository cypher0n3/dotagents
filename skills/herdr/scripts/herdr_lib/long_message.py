"""Content over the channel limit goes to the recipient's inbox through agent_mail's send path.

Spec: docs/specs/agent-mail.md, Long Messages From herdr_send.py; docs/specs/agent-fleet.md, Safe-Send Integration.
"""

from __future__ import annotations

import importlib
import os
import sys
import time
from dataclasses import dataclass
from pathlib import Path

from . import address, fleet_config
from .errors import SendError
from .exit_codes import EXIT_INVALID_INPUT, EXIT_USAGE_ERROR

# The most characters of body sent inline, without the sender header.
LIMIT = 2000
# agent_mail lives in the agent-fleet skill, beside this one.
AGENT_FLEET_SCRIPTS = Path(__file__).resolve().parents[3] / "agent-fleet" / "scripts"


def is_long(text: str) -> bool:
    """Return whether text, as its delivery path will send it, is over the limit."""
    return len(text) > LIMIT


@dataclass(frozen=True)
class Recipient:
    """A recipient whose fleet and inbox configuration have been resolved before writing."""

    name: str
    fleet: str
    config: fleet_config.FleetConfig

    @property
    def identity(self) -> str:
        """Return the recipient key used to match a saved long-message pointer."""
        return f"{self.name}@{self.fleet}".casefold()


def destination(target, own_pane: str | None) -> Recipient:
    """Resolve the target fleet, refusing an unavailable remote inbox before any local write or retry reuse."""
    try:
        config = fleet_config.load(os.environ, Path.cwd())
        if config.work_root is None or not config.entries:
            raise SendError(EXIT_INVALID_INPUT, f"the message is over {LIMIT} characters and {target.name!r} has no "
                                                "fleet inbox to hold it; shorten it or send it inside a fleet")
        local = _local_fleet(target, config, own_pane)
        fleet = _recipient_fleet(target, config, local, own_pane)
        if not fleet or not local or fleet.casefold() != local.casefold():
            raise SendError(EXIT_INVALID_INPUT, f"no resolved fleet inbox for {target.name}@{fleet or '?'} in "
                                                f"the selected fleet {local or '?'}; use that fleet's configuration")
        return Recipient(target.name, fleet, config)
    except fleet_config.FleetConfigError as error:
        raise SendError(EXIT_INVALID_INPUT, str(error)) from error


def _in_home(config, name: str, seat: dict) -> bool:
    """Verify that this live recipient is in its configured home, rather than a foreign namesake's."""
    key = next((key for key in config.entries if key.casefold() == name.casefold()), None)
    return bool(key and seat.get("cwd") and Path(seat["cwd"]).resolve() == config.home(key).resolve())


def _local_fleet(target, config, own_pane: str | None) -> str | None:
    """Use verified recipient context when an external caller has no workspace of its own."""
    local = address.local_fleet(target.runner, config, own_pane)
    if local or own_pane:
        return local
    seats = target.runner.run(["agent", "list"]).get("result", {}).get("agents", [])
    seat = next((row for row in seats if row.get("pane_id") == target.pane_id), {})
    if _in_home(config, target.name, seat):
        return address.local_fleet(target.runner, config, target.pane_id)
    return None


def _recipient_fleet(target, config, local: str | None, own_pane: str | None) -> str | None:
    """Use a qualified address or prove local membership before falling back to the pane's workspace."""
    if "@" in target.requested:
        return target.requested.partition("@")[2]
    if own_pane and own_pane.split(":", 1)[0] == target.pane_id.split(":", 1)[0]:
        return local
    seats = target.runner.run(["agent", "list"]).get("result", {}).get("agents", [])
    seat = next((row for row in seats if row.get("pane_id") == target.pane_id), {})
    if _in_home(config, target.name, seat):
        return local
    result = target.runner.run(["workspace", "list"]).get("result", {})
    workspaces = result.get("workspaces", []) if isinstance(result, dict) else result
    workspace = str(seat.get("workspace_id") or seat.get("workspace") or target.pane_id.split(":", 1)[0])
    return next((str(row["name"]).lower() for row in workspaces if row.get("name") and
                 str(row.get("id") or row.get("workspace_id")) == workspace), None)


def store(recipient: Recipient, sender: str | None, text: str, dry_run: bool) -> str:
    """Write to the resolved recipient's inbox and return the REPORT pointer for its pane."""
    if not sender:
        raise SendError(EXIT_USAGE_ERROR, f"a message over {LIMIT} characters is written to the recipient's inbox, "
                                          "which needs --from to name its sender")
    mail = _mail()
    try:
        path = mail.deliver(recipient.config, recipient.name, sender, text, subject=None, now=time.time(),
                            notes=sys.stderr, dry_run=dry_run)
    except (fleet_config.FleetConfigError, mail.MailError) as error:
        raise SendError(EXIT_INVALID_INPUT, str(error)) from error
    return f"REPORT: {path}"


def _mail():
    """Return agent_fleet_lib.mail, or refuse the long message when the agent-fleet skill is missing."""
    if str(AGENT_FLEET_SCRIPTS) not in sys.path and AGENT_FLEET_SCRIPTS.is_dir():
        sys.path.insert(0, str(AGENT_FLEET_SCRIPTS))
    try:
        return importlib.import_module("agent_fleet_lib.mail")
    except ImportError as error:
        raise SendError(EXIT_INVALID_INPUT, f"a message over {LIMIT} characters needs the agent-fleet skill's "
                                            f"agent_mail to write it to an inbox: {error}") from error
