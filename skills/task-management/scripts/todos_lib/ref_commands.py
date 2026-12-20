"""The refs and config commands (spec: task-management.md, Refs Command and Config Command)."""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path
from typing import Any

from . import cli_tolerance, ref_config, refs, schema_lite, yaml_lite
from .errors import TodosError
from .io_ops import write_data
from .loading import editing, load_view
from .models import OPEN_STATUSES
from .mutations import touch_meta

_TOOL = "todos.py"


def _walk(tasks: list[dict[str, Any]], inherited: list[tuple[dict, str]]) -> Any:
    """Yield each task at any depth, in tree order, with its effective refs."""
    for task in tasks:
        yield task, refs.effective(task, inherited)
        yield from _walk(task.get("subtasks") or [], refs.passed_down(task, inherited))


def _counts(statuses: list[str]) -> dict[str, int]:
    return {"open": sum(status in OPEN_STATUSES for status in statuses),
            "done": sum(status == "done" for status in statuses)}


def refs_command(file_path: Path, spec: refs.Spec | None, show_all: bool) -> int:
    """Print every ref in use with its counts, or, for spec, the rollup of every task carrying a matching ref."""
    data = load_view(file_path)
    settings = ref_config.load(data)
    tasks = list(_walk(data["todos"], []))
    if spec is None:
        document, line = _listing(tasks, show_all, file_path)
    else:
        try:
            spec = refs.resolve_spec(spec, settings, sys.stderr)
        except ValueError as error:
            raise TodosError(str(error)) from error
        document, line = _rollup(tasks, spec, settings, show_all, file_path)
    cli_tolerance.output.emit(f"{yaml_lite.dumps(document)}{line}\n", sys.stdout, sys.stderr, _TOOL, os.environ)
    return 0


def _listing(tasks: list, show_all: bool, file_path: Path) -> tuple[dict, str]:
    """Return every ref in use with the open and done counts of the tasks carrying it, and the summary."""
    statuses: dict[str, list[str]] = {}
    for task, held in tasks:
        for ref, _ in held:
            statuses.setdefault(refs.label(ref), []).append(task.get("status", "pending"))
    rows = [{"ref": name, **_counts(statuses[name])} for name in sorted(statuses)]
    summary = f"{len(rows)} refs in use" if rows else "no refs in use"
    return {"refs": cli_tolerance.output.cap(rows, show_all, str(file_path))}, cli_tolerance.output.summary(summary)


def _rollup(tasks: list, spec: refs.Spec, settings: ref_config.Settings, show_all: bool,
            file_path: Path) -> tuple[dict, str]:
    """Return every task carrying a ref that spec matches, with the counts, and the summary."""
    items = []
    for task, held in tasks:
        holder = next((holder for ref, holder in held if refs.matches(spec, ref)), False)
        if holder is False:
            continue
        item = {"id": task.get("id", "?"), "status": task.get("status", "pending"), "title": task.get("title", "")}
        if holder:
            item["from"] = holder
        items.append(item)
    counts = _counts([item["status"] for item in items])
    document: dict[str, Any] = {"ref": spec.text()}
    if spec.id is not None and not spec.prefix:
        found = refs.link({"kind": spec.kind, "id": spec.id, **({"tracker": spec.tracker} if spec.tracker else {})},
                          settings)
        if found:
            document["link"] = found
    document.update({"tasks": len(items), **{key: counts[key] for key in ("done", "open")},
                     "items": cli_tolerance.output.cap(items, show_all, str(file_path))})
    return document, cli_tolerance.output.summary(f"{spec.text()} has {len(items)} tasks, {counts['done']} done")


def config_command(file_path: Path, args: argparse.Namespace) -> int:
    """Print the effective settings, or apply the change flags to the board or, with --user, the user file."""
    if not any(getattr(args, name) for name in ("ref_kind", "remove_ref_kind", "tracker", "remove_tracker")):
        data = load_view(file_path)
        settings = ref_config.load(data)
        line = cli_tolerance.output.summary(f"{len(settings.kinds)} ref kinds, {len(settings.trackers)} trackers")
        print(f"{yaml_lite.dumps(ref_config.describe(settings, file_path))}{line}")
        return 0
    try:
        if args.user:
            target = "user"
            changes = ref_config.write_user(ref_config.user_path(os.environ), args)
        else:
            target = "board"
            changes = _change_board(file_path, args)
    except (ValueError, schema_lite.SchemaValidationError) as error:
        raise TodosError(str(error)) from error
    except (OSError, yaml_lite.YamlLiteError) as error:
        raise TodosError(f"cannot write {ref_config.user_path(os.environ)}: {error}") from error
    print(f"Updated {target} config: {', '.join(changes)}" if changes else "No config changes")
    return 0


def _change_board(file_path: Path, args: argparse.Namespace) -> list[str]:
    """Apply the change flags to the board's config section under its lock and write it."""
    with editing(file_path) as data:
        section = dict(data.get("config") or {})
        changes = ref_config.apply_changes(section, args, "board config")
        if not changes:
            return []
        if section:
            data["config"] = section
        else:
            data.pop("config", None)
        touch_meta(data)
        write_data(data, file_path)
    return changes
