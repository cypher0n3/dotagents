"""Match each policy captain with the agents map of its work area (R-FLEET-222).

Spec: docs/specs/fleet-setup-check.md, Policy Captains.
The policy's own validation cannot do this, since the daemon must start and `set` must write before a map exists.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path

from fleet_config import captain_name

from . import armada_policy, fleet_config
from .errors import FleetError
from .paths import find_config_dir, user_home
from .policy import PolicyStore, require_valid
from .setup_report import INFO, PRESENT, WRONG, Report, step

# The names a new captain is seeded with: captain, captain2, and so on.
PLACEHOLDER = re.compile(r"captain[0-9]*", re.IGNORECASE)
Entries = Callable[[Path], Mapping[str, Mapping]]


@dataclass(frozen=True)
class Match:
    """What the agents map says about one policy captain; status is a setup report status."""

    key: str
    status: str
    detail: str


def map_entries(env: Mapping[str, str], fleet: str) -> Entries:
    """Return the reader of a work area's agents map for fleet."""
    def entries(work_area: Path) -> Mapping[str, Mapping]:
        return fleet_config.load({**env, "FLEET_MONITOR_FLEET": fleet}, work_area, work_root=work_area).entries
    return entries


def matches(policy: Mapping, fleet: str, entries: Entries) -> list[Match]:
    """Return one match per captain of policy as stored, the acting captain included."""
    configured = bool(policy.get("captains"))
    return [_match(f"captains.{index}.name" if configured else "admiral.name", captain, fleet, entries)
            for index, captain in enumerate(armada_policy.captains(dict(policy)))]


def _match(key: str, captain: Mapping, fleet: str, entries: Entries) -> Match:
    """Compare one captain's name with its map; with no map to compare, only a placeholder is worth a word."""
    name = str(captain["name"])
    placeholder = PLACEHOLDER.fullmatch(name) is not None
    try:
        known = entries(Path(captain["work_area"]))
    except (FleetError, fleet_config.FleetConfigError) as error:
        return Match(key, INFO, f"{key} {name!r} is not checked: {error}")
    if name.casefold() in {str(entry).casefold() for entry in known}:
        return Match(key, PRESENT, f"{key} {name} is in the agents map")
    fix = f"fleet_monitor_policy.py --fleet {fleet} set {key} {captain_name(known) or '<seat>'}"
    if known:
        what = "is the seeded placeholder and has" if placeholder else "has"
        return Match(key, WRONG, f"{key} {name!r} {what} no entry in the agents map of {captain['work_area']}; "
                                 f"name the captain's seat: {fix}")
    if placeholder:
        return Match(key, INFO, f"{key} {name!r} may be the seeded placeholder, and {captain['work_area']} has no "
                                f"agents map to check it against; if the captain's seat has another name: {fix}")
    return Match(key, PRESENT, f"{key} {name}; no agents map to check it against")


def check_policy(policy: Mapping, fleet: str, env: Mapping[str, str]) -> list[str]:
    """Return the warnings of `fleet_monitor_policy.py check`; a captain with no map entry is a FleetError."""
    found = matches(policy, fleet, map_entries(env, fleet))
    wrong = [match.detail for match in found if match.status == WRONG]
    if wrong:
        raise FleetError("; ".join(wrong))
    return [f"Warning: {match.detail}" for match in found if match.status == INFO]


def check_setup(env: Mapping[str, str], fleet: str | None, work_root: Path, agents: Mapping[str, Mapping],
                report: Report) -> None:
    """Report each policy captain in the names area; agents is the map the setup check already chose for work_root.

    An invalid policy is reported by the daemon area, and an absent one has no captain to check.
    """
    if not fleet:
        return
    store = PolicyStore(find_config_dir(env, user_home(env), fleet))
    try:
        policy = store.load()
        require_valid(policy, str(store.policy_path))
    except FleetError:
        return
    other = map_entries(env, fleet)

    def entries(work_area: Path) -> Mapping[str, Mapping]:
        return agents if work_area.resolve() == work_root.resolve() else other(work_area)
    for match in matches(policy, fleet, entries):
        question = step("The fleet tools and the fleet monitor find the captain by its policy name, so a name with no "
                        "seat behind it gets launches refused.", "Which agent is the fleet's captain?",
                        "Set the policy name to that agent's name in the agents map",
                        "Add the policy's name to the agents map") if match.status == WRONG else None
        report.add("names", f"policy-{match.key}", match.status, match.detail, question)
