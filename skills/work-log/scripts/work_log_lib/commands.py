"""The work-log commands over one root (spec: docs/specs/work-log.md, Commands)."""

from __future__ import annotations

import argparse
import os
import shlex
import sys
from collections.abc import Callable
from dataclasses import dataclass, field
from functools import partial
from datetime import datetime
from pathlib import Path
from typing import Any

from . import cli_tolerance, entries, file_repair, store, text_search, yaml_lite, zones
from .entries import Citation, Day, DayFile, Filters
from .errors import ArgumentError, WorkLogError
from .export import export
from .location import Context
from .rootfile import Root

TOOL = "work_log"
FALLBACK_ZONE = "UTC"


@dataclass
class Run:
    """One command's parsed arguments, context, clock, code table, root, and rewritten command line."""

    args: argparse.Namespace
    context: Context
    now: datetime
    codes: zones.Codes
    root_path: Path
    vector: list[str]
    notes: list[Callable[[], object]] = field(default_factory=list)

    def note(self, fix: Callable[..., object], *words: str) -> None:
        """Hold the Note that fix(stream, *words) prints until the command has succeeded."""
        self.notes.append(partial(fix, sys.stderr, *words))

    def print_notes(self) -> None:
        """Print the held Notes, once the command has written or validated what it was asked to."""
        for note in self.notes:
            note()
        self.notes.clear()

    @property
    def root(self) -> Root:
        """Return the root, its notes going to standard error."""
        return Root(self.root_path, self.codes, sys.stderr)

    def read_zone(self) -> str:
        """Return the zone that dates are read in: the root's, else the host's, else UTC; nothing is written."""
        zone = self.root.zone(self._stamp(FALLBACK_ZONE), write=False)
        return zone or zones.host_zone(self.context.env) or FALLBACK_ZONE

    def write_zone(self) -> str:
        """Return the root's zone, creating or repairing the root file; fail when no zone can be found."""
        zone = self.root.zone(self._stamp(FALLBACK_ZONE), write=True)
        if zone is not None:
            return zone
        host = zones.host_zone(self.context.env)
        if host is None:
            raise WorkLogError("cannot find the host's IANA time zone from $TZ or /etc/localtime; run "
                               "work_log.py timezone NAME with a name such as America/New_York, then add again")
        return self.root.create(self.codes.canonical(host), self._stamp(host))

    def existing_zone(self) -> str:
        """Return the zone of a root that already holds entries, repairing its root file; else the read zone."""
        return self.root.zone(self._stamp(FALLBACK_ZONE), write=True) or self.read_zone()

    def _stamp(self, zone: str) -> str:
        return zones.timestamp(self.now, zone)

    def today(self, zone: str) -> str:
        """Return today's date in zone."""
        return zones.today(self.now, zone)

    def day(self, text: str | None, zone: str) -> Day:
        """Return the day --date names, or today."""
        return entries.parse_day(text, self.today(zone)) if text else Day(self.today(zone))

    def days(self, first: str, last: str | None = None, *, write: bool = False) -> list[DayFile]:
        """Load every day file from first to last (default: first), in date order and, within a date, in order of
        their created times."""
        found = [self.load(path, write=write) for path in store.files_between(self.root_path, first, last or first)]
        return sorted(found, key=lambda day: (day.date, store.instant(day.data["meta"]["created"])))

    def load(self, path: Path, *, write: bool) -> DayFile:
        """Return a day file with drift repaired: rewritten for a writer, which holds the file's lock, and in memory
        only for a reader."""
        kind = store.repair_kind(path, self.codes)
        if write:
            data = file_repair.load_held(path, kind, TOOL, sys.stderr)
        else:
            data = file_repair.load_repaired(path, kind, TOOL, sys.stderr, dry_run=True)
        store.validate(data, path, self.codes)
        return DayFile(path, data)

    def emit(self, used: list[DayFile], body: dict[str, Any], line: str = "") -> None:
        """Print the file and log of one day's file, or the files of several, then body and the summary line."""
        if len(used) == 1:
            head: dict[str, Any] = {"file": str(used[0].path.resolve()), "log": used[0].date}
        else:
            head = {"files": [str(day.path.resolve()) for day in used]}
        text = yaml_lite.dumps({**head, **body})
        if not line:
            print(text, end="")
            return
        cli_tolerance.output.emit(f"{text}{line}\n", sys.stdout, sys.stderr, "work_log.py", os.environ)

    def corrected(self, *extra: str) -> str:
        """Return the command as given, with extra words added."""
        return shlex.join(["work_log.py", *self.vector, *extra])


def _shared_dates(days: list[DayFile]) -> set[str]:
    """Return the dates that have more than one file, whose entries are cited in the full form."""
    dates = [day.date for day in days]
    return {date for date in dates if dates.count(date) > 1}


def _add(run: Run) -> int:
    zone = run.write_zone()
    return _add_entry(run, zone, run.today(zone), None, None)


def _add_history(run: Run) -> int:
    today = run.today(run.read_zone())
    named = entries.parse_day(run.args.date, today)
    date = named.date
    if named.code is not None:
        run.note(cli_tolerance.note_fix, f"ignored @{named.code} in the date; the entry goes to the root's zone")
    if date > today:
        raise WorkLogError(f"{date} is in the future, after today, {today}; add-history only backfills past days, "
                           "so use add for something happening now, or give a day up to today; nothing was written")
    clock = "00:00" if run.args.time is None else entries.parse_history_time(run.args.time)
    if run.args.time is not None and clock != run.args.time.strip():
        run.note(cli_tolerance.note_fix, f"read --time {run.args.time.strip()} as {clock}")
    zone = run.write_zone()
    return _add_entry(run, zone, date, zones.utc_timestamp(run.now), zones.at_time(date, clock, zone))


def _add_entry(run: Run, zone: str, date: str, recorded_at: str | None, created: str | None) -> int:
    """Add the entry the arguments describe to the file of date; a recorded_at marks it historical."""
    args = run.args
    path = store.day_path(run.root_path, date, run.codes.code(zone))
    new = entries.NewEntry(kind=args.kind, title=args.title, body=args.body, agent=args.agent or run.context.agent(),
                           task=args.task, repos=args.repo, refs=args.ref, key=args.key, recorded_at=recorded_at)
    with store.locked(path):
        stamp = zones.timestamp(run.now, zone)
        day = run.load(path, write=True) if path.is_file() else DayFile(path, store.new_day(date, zone, stamp))
        entry, created = entries.add(day, new, created or stamp)
        if created:
            store.write(day.data, path, run.codes)
    full = len(store.files_on(run.root_path, date)) > 1
    run.emit([day], {"citation": day.cite(entry["id"], full), "created": created})
    return 0


def _locate(run: Run, text: str, default: Day) -> tuple[Citation, DayFile, bool]:
    """Return the citation, the one file holding it, and whether its date has other files."""
    citation = entries.parse_citation(text, default)
    days = run.days(citation.day.date)
    return citation, entries.find(days, citation, text), len(days) > 1


def _append(run: Run) -> int:
    args = run.args
    zone = run.existing_zone()
    citation, found, full = _locate(run, args.citation, Day(run.today(zone)))
    with store.locked(found.path):
        day = run.load(found.path, write=True)
        entry = day.entry(citation.number)
        if entry is None:
            raise WorkLogError(f"no entry {args.citation}")
        given = args.agent or run.context.agent()
        by = given or entry.get("agent")
        stamp = zones.timestamp(run.now, zone)
        item = entries.append(entry, by, args.text, args.kind, stamp)
        _note_append(run, given, by, item, stamp)
        store.write(day.data, day.path, run.codes)
    run.emit([day], {"citation": day.cite(citation.number, full), "at": item["at"]})
    return 0


def _note_append(run: Run, given: str | None, by: str | None, item: dict[str, Any], stamp: str) -> None:
    """Hold the Notes for what append repaired: an agent taken from the entry or missing, and a clock behind."""
    if by is None:
        run.note(cli_tolerance.note_fix, "no agent found, so the append has no by; give --agent to name one")
    elif given is None:
        run.note(cli_tolerance.note_default, "--agent", by)
    if item["at"] != stamp:
        run.note(cli_tolerance.note_fix, f"the clock is behind the entry's last time; used {item['at']} "
                                         f"instead of {stamp}")


def _selected_days(run: Run) -> list[DayFile]:
    args = run.args
    zone = run.read_zone()
    if args.first is None:
        day = run.day(args.date, zone)
        return [found for found in run.days(day.date)
                if day.code is None or store.code_of(found.path) == day.code]
    first = run.day(args.first, zone).date
    if args.last is None:
        args.last = run.today(zone)
        run.note(cli_tolerance.note_default, "--to", args.last)
    last = run.day(args.last, zone).date
    if last < first:
        run.note(cli_tolerance.note_fix, f"swapped --from and --to: read {last} to {first}")
        first, last = last, first
    return run.days(first, last)


def _filters(args: argparse.Namespace) -> Filters:
    try:
        search = text_search.from_args(args)
    except text_search.PatternError as error:
        raise ArgumentError(str(error)) from error
    return Filters(agent=args.agent, task=args.task, repo=args.repo, kind=args.kind, append_kind=args.append_kind,
                   search=search, limit=args.limit)


def _list(run: Run) -> int:
    days = _selected_days(run)
    full = _shared_dates(days)
    chosen = entries.select(days, _filters(run.args))
    listed = [entries.summary(day, entry, day.date in full) for day, entry in chosen]
    line = cli_tolerance.output.summary(f"{len(listed)} entries listed" if listed else "no entries match")
    run.emit(days, {"entries": cli_tolerance.output.cap(listed, run.args.all)}, line)
    return 0


def _show(run: Run) -> int:
    citation, day, full = _locate(run, run.args.citation, run.day(run.args.date, run.read_zone()))
    run.emit([day], {"citation": day.cite(citation.number, full), "timezone": day.data["meta"]["timezone"],
                     "entry": day.entry(citation.number)})
    return 0


def _export(run: Run) -> int:
    days = _selected_days(run)
    print(export(entries.select(days, _filters(run.args)), _shared_dates(days)), end="")
    return 0


def _require_force(run: Run, what: str) -> None:
    if not run.args.force:
        raise WorkLogError(f"{what} needs --force, given only with the user's explicit approval; nothing was "
                           f"changed. Corrected command: {run.corrected('--force')}")


def _delete(run: Run) -> int:
    _require_force(run, "a delete is permanent and")
    if run.args.log:
        return _delete_log(run)
    default = run.day(run.args.date, run.existing_zone())
    targets: dict[Path, list[int]] = {}
    cited: list[str] = []
    for text in run.args.citations:
        citation, day, full = _locate(run, text, default)
        targets.setdefault(day.path, []).append(citation.number)
        cited.append(day.cite(citation.number, full))
    used = []
    for path, numbers in targets.items():
        with store.locked(path):
            day = run.load(path, write=True)
            missing = [number for number in numbers if day.entry(number) is None]
            if missing:
                raise WorkLogError(f"{path}: no entry {missing[0]}; nothing more was deleted")
            entries.remove(day, numbers)
            store.write(day.data, path, run.codes)
        used.append(day)
    run.emit(used, {"deleted": cited})
    return 0


def _delete_log(run: Run) -> int:
    day = run.day(run.args.date, run.read_zone())
    paths = [path for path in store.files_on(run.root_path, day.date)
             if day.code is None or store.code_of(path) == day.code]
    if not paths:
        raise WorkLogError(f"no day file for {day.date} under {run.root_path}")
    if len(paths) > 1:
        forms = ", ".join(f"{day.date}@{store.code_of(path)}" for path in paths)
        raise ArgumentError(f"{day.date} has more than one file; pass --date with one of {forms}")
    path = paths[0]
    found = DayFile(path, {"meta": {"id": day.date}})
    with store.locked(path):
        try:
            path.unlink()
        except OSError as error:
            raise WorkLogError(f"Cannot delete {path}: {error}") from error
    run.emit([found], {"deleted_log": True})
    return 0


def _timezone(run: Run) -> int:
    root = run.root
    if run.args.name is None:
        zone = root.zone(zones.timestamp(run.now, FALLBACK_ZONE), write=False)
        print(yaml_lite.dumps({"file": str(root.file.resolve()), "timezone": zone,
                               "host_timezone": zones.host_zone(run.context.env)}), end="")
        return 0
    name = run.codes.canonical(run.args.name)
    if name != run.args.name:
        cli_tolerance.note_fix(sys.stderr, f"read time zone {run.args.name} as {name}")
    zones.zone_info(name)
    current, used = root.current()
    if used and current != name:
        _require_force(run, f"changing the root's time zone from {current or 'an unknown zone'} to {name} moves "
                            "every future day boundary, so it")
    if current != name or not root.file.is_file():
        root.change(name, zones.timestamp(run.now, name))
    print(yaml_lite.dumps({"file": str(root.file.resolve()), "old_timezone": current, "timezone": name}), end="")
    return 0


HANDLERS = {"add": _add, "add-history": _add_history, "append": _append, "list": _list, "show": _show,
            "export": _export, "delete": _delete, "timezone": _timezone}
