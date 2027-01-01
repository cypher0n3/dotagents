"""A captain's listed herdr workspaces, taken from its IDs and resolved from its labels.

Spec: Captain Workspace Lists (docs/specs/fleet-config.md). Labels resolve through the shared `resolve_labels`.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping, Sequence
from typing import NamedTuple

from . import fleet_config
from .errors import FleetError
from .wakefile import one_line

Spaces = dict[str, str]


def listed(captain: Mapping, key: str) -> list[str]:
    """Return the strings a captain lists under key, a single string counting as a list of one."""
    value = captain.get(key) or []
    return [value] if isinstance(value, str) else list(value)


def _resolved(labels: Sequence[str], rows: Iterable[Mapping], error: str, kind: str) -> tuple[Spaces, list[str]]:
    """Return the workspaces the labels name, and one note for each label herdr does not list."""
    if not labels:
        return {}, []
    if error:
        return {}, [f"{UNREADABLE}: {one_line(error)}"]
    found, missing = fleet_config.resolve_labels(labels, rows)
    return found, [f"degraded: {kind} label {label} not in herdr workspace list" for label in missing]


def own(captain: Mapping, rows: Iterable[Mapping], error: str = "") -> tuple[Spaces, list[str]]:
    """Return the workspaces the captain runs in, each ID mapped to its label, and the notes.

    The labels win when set, and the captain's workspace_id serves only when no label is.
    """
    labels = listed(captain, "workspace_label")
    if not labels:
        return {captain["workspace_id"]: captain["workspace_id"]}, []
    return _resolved(labels, rows, error, "workspace")


def workers(captain: Mapping, rows: Iterable[Mapping], error: str = "") -> tuple[Spaces, list[str]]:
    """Return the workspaces the captain's workers run in: every listed ID and every label that resolves."""
    found, notes = _resolved(listed(captain, "worker_workspace_label"), rows, error, "worker workspace")
    return {**{space: space for space in listed(captain, "worker_workspace_id")}, **found}, notes


UNREADABLE = "degraded: herdr workspace list unreadable"


class Owners(NamedTuple):
    """Who owns each worker workspace: ID to (captain name, label), the notes and conflicts by captain name, and the
    names of the captains whose worker labels could not be resolved because the workspace list was unreadable."""

    owners: dict[str, tuple[str, str]]
    notes: dict[str, list[str]]
    conflicts: dict[str, str]
    unreadable: frozenset[str] = frozenset()


class Notes(list):
    """What a view found while it counted workers: the note texts, and whether the workspace list was unreadable or
    a workspace had two captains, so no caller reads the note text to decide."""

    def __init__(self) -> None:
        super().__init__()
        self.unreadable = False
        self.conflicts = False


def captain_note(name: str, text: str) -> str:
    """Return the note text for one captain."""
    return f"captain {name}: {text}"


def mine(owners: Mapping[str, tuple[str, str]], name: str) -> Spaces:
    """Return the worker workspaces one captain owns, each ID mapped to its label."""
    return {space: label for space, (owner, label) in owners.items() if owner == name}


def worker_owners(captains: Iterable[Mapping], rows: Iterable[Mapping], error: str = "") -> Owners:
    """Return each worker workspace ID mapped to its captain's name and label, the notes by captain name, and the
    conflicts by captain name.

    A workspace that two captains list, by ID or by label, is owned by neither: each captain it names gets a
    conflict that names them all, so only those captains are blocked (fleet-config.md, Captain Workspace Lists).
    """
    rows, captains = list(rows), list(captains)
    claims: dict[str, dict[str, str]] = {}
    notes: dict[str, list[str]] = {}
    for captain in captains:
        name = captain["name"]
        spaces, notes[name] = workers(captain, rows, error)
        for space, label in spaces.items():
            claims.setdefault(space, {}).setdefault(name, label)
    owners: dict[str, tuple[str, str]] = {}
    conflicts: dict[str, list[str]] = {}
    for space, named in claims.items():
        if len(named) == 1:
            ((name, label),) = named.items()
            owners[space] = (name, label)
            continue
        label = next(iter(named.values()))
        for name in named:
            conflicts.setdefault(name, []).append(f"worker workspace {label} is listed under captains "
                                                  f"{' and '.join(named)}; a workspace has one captain")
    unreadable = frozenset(captain["name"] for captain in captains
                           if error and listed(captain, "worker_workspace_label"))
    return Owners(owners, notes, {name: "; ".join(items) for name, items in conflicts.items()}, unreadable)


class Rows:
    """The herdr workspace list, read at most once through read, which returns the rows or raises a FleetError."""

    def __init__(self, read: Callable[[], Sequence[Mapping]]) -> None:
        self._read = read
        self._found: tuple[list[Mapping], str] | None = None

    def get(self) -> tuple[list[Mapping], str]:
        """Return the rows and the error text, which is empty when the list was read."""
        if self._found is None:
            try:
                self._found = (list(self._read()), "")
            except FleetError as error:
                self._found = ([], str(error))
        return self._found


def watched(captains: Sequence[Mapping], rows: Rows | None, notes: Notes) -> dict[str, set[str]]:
    """Return each captain's worker workspace IDs, listed and resolved, and add a note for whatever did not resolve.

    Every view that counts workers calls this, so the views count the workers the daemon watches. The list is read
    only when a captain lists worker labels; with no reader it counts as unreadable.
    """
    labelled = any(listed(captain, "worker_workspace_label") for captain in captains)
    found, error = rows.get() if labelled and rows is not None else ([], "no herdr workspace list was read")
    found_owners = worker_owners(captains, found, error)
    for name, items in found_owners.notes.items():
        notes.extend(text for text in (captain_note(name, item) for item in items) if text not in notes)
    notes.extend(captain_note(name, text) for name, text in found_owners.conflicts.items())
    notes.unreadable = notes.unreadable or bool(found_owners.unreadable)
    notes.conflicts = notes.conflicts or bool(found_owners.conflicts)
    return {captain["name"]: set(mine(found_owners.owners, captain["name"])) for captain in captains}
