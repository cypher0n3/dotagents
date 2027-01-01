"""Herdr workspace labels and seats across a fleet's listed workspaces (spec: docs/specs/fleet-config.md)."""

from __future__ import annotations

from collections.abc import Iterable, Mapping

from .layout import FleetConfigError


class DuplicateSeatError(FleetConfigError):
    """One agent name sits in two listed workspaces; a usage error, exit code 2."""

    exit_code = 2


def workspace_of(seat: Mapping) -> str:
    """Return the seat's workspace ID, else the pane ID's prefix before ':'."""
    return str(seat.get("workspace_id") or seat.get("workspace") or str(seat.get("pane_id", "")).split(":", 1)[0])


def workspace_id(row: Mapping) -> str:
    """Return the ID of a `herdr workspace list` row, which carries it as workspace_id or id."""
    return str(row.get("workspace_id") or row.get("id") or "")


def resolve_labels(labels: Iterable[str], rows: Iterable[Mapping]) -> tuple[dict[str, str], list[str]]:
    """Return each live workspace's ID mapped to the label it matched, ignoring case, and the labels none matched."""
    wanted = {label.casefold(): label for label in labels}
    rows = list(rows)
    found = {workspace_id(row): wanted[str(row["label"]).casefold()]
             for row in rows if workspace_id(row) and str(row.get("label") or "").casefold() in wanted}
    matched = set(found.values())
    return found, [label for label in wanted.values() if label not in matched]


def refuse_duplicate(seats: Iterable[Mapping], workspaces: Mapping[str, str], name: str | None = None) -> None:
    """Raise DuplicateSeatError naming both workspaces when a name sits in two of them; workspaces maps ID to label.

    With name, only that agent name is checked; the comparison ignores case.
    """
    first: dict[str, tuple[str, str]] = {}
    for seat in seats:
        space, found = workspace_of(seat), str(seat.get("name") or "")
        if not found or space not in workspaces or (name and found.casefold() != name.casefold()):
            continue
        previous = first.setdefault(found.casefold(), (found, space))
        if previous[1] != space:
            raise DuplicateSeatError(f"agent {previous[0]} is in workspaces {workspaces[previous[1]]} and "
                                     f"{workspaces[space]}; rename one")
