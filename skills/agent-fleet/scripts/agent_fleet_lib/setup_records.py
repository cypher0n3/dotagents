"""The shared-record areas of the fleet setup check: task board, decision log, and work log.

Spec: docs/specs/fleet-setup-check.md (Areas items 8 to 10) and docs/draft_specs/work-log.md (Time Zone).
"""

from __future__ import annotations

import importlib
import sys
from collections.abc import Mapping
from pathlib import Path
from types import ModuleType
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from . import board
from .errors import FleetError
from .paths import DECISION_LOG, agents_root, installed_tool, user_home
from .setup_layout import Layout
from .setup_report import INFO, MISSING, PRESENT, WRONG, Report, step
from .yamlio import load_mapping

WORK_LOG_ROOT_FILE = "work-log.yaml"


def check_task_board(layout: Layout, report: Report, standalone: bool = False) -> None:
    """Report agents/_data/todos.yaml: present when it parses as a task file, optional for a standalone captain."""
    path = layout.data_dir / "todos.yaml"
    relative = path.relative_to(layout.work_root).as_posix()
    if not path.is_file() and standalone:
        report.add("task-board", "todos", INFO, f"{relative} is absent; a standalone captain needs no board")
        return
    if not path.is_file():
        report.add("task-board", "todos", MISSING, f"{relative} is missing",
                   step("The captain dispatches work from the task board.", "Create the task board now?",
                        "Yes, with todos.py init", "No, not now"))
        return
    try:
        board.load_board(path)
    except FleetError as error:
        report.add("task-board", "todos", WRONG, str(error),
                   step("Tools cannot read a broken board.", "Repair the board now?", "Yes, show the change first",
                        "No, not now"))
        return
    report.add("task-board", "todos", PRESENT, f"{relative} parses")


def _decision_store(env: Mapping[str, str]) -> ModuleType | None:
    """Return the installed decision-log skill's store module, or None when the skill is not installed."""
    tool = installed_tool(agents_root(env, user_home(env)), *DECISION_LOG)
    if not tool.is_file():
        return None
    if str(tool.parent) not in sys.path:
        sys.path.insert(0, str(tool.parent))
    return importlib.import_module("decision_log_lib.store")


def _decision_error(store: ModuleType) -> type[Exception]:
    """Return the error class the decision-log store raises for a missing or invalid log."""
    return store.DecisionLogError


def check_decision_log(layout: Layout, env: Mapping[str, str], report: Report) -> None:
    """Report agents/_data/decisions.yaml, validated by the decision-log skill when it is installed."""
    path = layout.data_dir / "decisions.yaml"
    relative = path.relative_to(layout.work_root).as_posix()
    store = _decision_store(env)
    if store is None:
        state = "exists" if path.is_file() else "is missing"
        report.add("decision-log", "decisions", INFO, f"{relative} {state}; not validated, the decision-log skill "
                                                      "is not installed")
        return
    if not path.is_file():
        report.add("decision-log", "decisions", MISSING, f"{relative} is missing",
                   step("Decisions the user owes are recorded here.", "Create the decision log now?",
                        "Yes, with decision_log.py init", "No, not now"))
        return
    try:
        store.load(path)
    except _decision_error(store) as error:
        report.add("decision-log", "decisions", WRONG, f"{relative}: {error}",
                   step("Tools cannot read a broken decision log.", "Repair the decision log now?",
                        "Yes, show the change first", "No, not now"))
        return
    report.add("decision-log", "decisions", PRESENT, f"{relative} is valid")


def _zone_problem(root_file: Path) -> str:
    """Return why the root file's time zone is unusable, or '' when it names a known IANA zone."""
    try:
        zone = load_mapping(root_file).get("timezone")
    except FleetError as error:
        return str(error)
    try:
        ZoneInfo(str(zone))
    except (ZoneInfoNotFoundError, ValueError, OSError):
        return f"timezone {zone!r} is not a known IANA zone"
    return ""


def check_work_log(layout: Layout, report: Report) -> None:
    """Report the work log root agents/_data/worklog/ and its root file."""
    root = layout.data_dir / "worklog"
    root_file = root / WORK_LOG_ROOT_FILE
    relative = root_file.relative_to(layout.work_root).as_posix()
    repair = step("Day boundaries come from the root's time zone.", "Repair the root file now?",
                  "Yes, with the work-log repair", "No, not now")
    if root_file.is_file():
        problem = _zone_problem(root_file)
        if problem:
            report.add("work-log", "root-file", WRONG, f"{relative}: {problem}", repair)
        else:
            report.add("work-log", "root-file", PRESENT, f"{relative} has a known time zone")
        return
    days = list(root.glob("*/*.yaml")) if root.is_dir() else []
    if days:
        report.add("work-log", "root-file", WRONG, f"{relative} is missing beside {len(days)} day files", repair)
    else:
        report.add("work-log", "root-file", PRESENT, f"no day files yet; the first entry creates {relative}")
