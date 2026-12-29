"""The file areas of the fleet setup check: work root, agent folders, and inboxes.

Spec: docs/specs/fleet-setup-check.md (Areas items 5 to 7) and docs/draft_specs/peer-agents.md.
"""

from __future__ import annotations

import io
from pathlib import Path

from . import fleet_config, meta_check
from .meta_repo import Git
from .setup_config import Settings
from .setup_layout import Layout
from .setup_report import INFO, MISSING, PRESENT, WRONG, Report, step


# The standard ignore file every fleet's agents/ folder holds; it covers all folders below it.
GITIGNORE_TEMPLATE = Path(__file__).resolve().parents[2] / "assets" / "gitignore"


def template_entries(template: Path = GITIGNORE_TEMPLATE) -> list[str]:
    """Return the template's entries, without comments or blank lines."""
    lines = template.read_text(encoding="utf-8").splitlines()
    return [line.strip() for line in lines if line.strip() and not line.lstrip().startswith("#")]


def check_work_root(layout: Layout, report: Report, dry_run: bool = False) -> None:
    """Report agents/ and agents/_data/, and add any missing template entry to agents/.gitignore."""
    for item_id, path in (("agents-folder", layout.agents_dir), ("data-folder", layout.data_dir)):
        relative = layout.relative(path)
        if path.is_dir():
            report.add("work-root", item_id, PRESENT, f"{relative} exists")
        else:
            report.add("work-root", item_id, MISSING, f"{relative} is missing",
                       step("Agent folders and shared records live here.", f"Create {relative}?", "Yes", "No"))
    if layout.agents_dir.is_dir():
        _ensure_gitignore(layout, report, dry_run)


def _ensure_gitignore(layout: Layout, report: Report, dry_run: bool) -> None:
    """Append the template entries agents/.gitignore lacks; existing lines stay unchanged."""
    target = layout.agents_dir / ".gitignore"
    relative = layout.relative(target).rstrip("/")
    try:
        existing = target.read_text(encoding="utf-8") if target.exists() else ""
    except (OSError, UnicodeError) as error:
        report.add("work-root", "gitignore", WRONG, f"{relative} is unreadable: {error}")
        return
    # Git keeps a leading space as part of the pattern and drops trailing spaces, so only the right side is trimmed.
    have = {line.rstrip() for line in existing.splitlines()}
    missing = [entry for entry in template_entries() if entry not in have]
    if not missing:
        report.add("work-root", "gitignore", PRESENT, f"{relative} holds the standard entries")
        return
    if dry_run:
        report.notes.append(f"Note: would add {', '.join(missing)} to {relative}")
        report.add("work-root", "gitignore", MISSING, f"{relative} lacks {', '.join(missing)}")
        return
    try:
        prefix = "" if not existing or existing.endswith("\n") else "\n"
        with target.open("a", encoding="utf-8") as handle:
            handle.write(prefix + "".join(f"{entry}\n" for entry in missing))
    except OSError as error:
        report.add("work-root", "gitignore", WRONG, f"{relative} could not be written: {error}")
        return
    report.notes.append(f"Note: added {', '.join(missing)} to {relative}")
    report.add("work-root", "gitignore", PRESENT, f"{relative} holds the standard entries")


def _home(layout: Layout, name: str, entry: dict, report: Report) -> None:
    """Report one agent's folder and whether its lane key matches the folder."""
    lane = entry.get("lane")
    found = layout.folders.get(name.lower())
    if found is None:
        relative = layout.relative(layout.agent_folder(name, lane))
        report.add("agent-homes", name, MISSING, f"folder {relative} is missing",
                   step("Each agent works from its own folder, which holds its inbox and instructions.",
                        f"Create {relative} for {name}?", "Yes, create it", f"No, remove {name} from the agents map"))
        return
    relative = layout.relative(found.path)
    if lane and str(lane).lower() != found.lane:
        report.add("agent-homes", name, WRONG, f"lane: {lane} does not match folder {relative}",
                   step("The folder is the truth for a peer's lane.", f"Where does {name} belong?",
                        f"Move the folder to lane {lane}", "Change the lane key to match the folder"))
        return
    detail = f"{relative}" + (f"; lane {found.lane}, from the folder" if found.lane and not lane else "")
    report.add("agent-homes", name, PRESENT, detail)


def _lane_problems(layout: Layout, settings: Settings) -> list[tuple[str, str]]:
    """Return (lane, problem) for a lane named like an agent and a lane whose peers name different captains."""
    names = {name.lower(): name for name in settings.agents}
    problems = [(lane, f"lane {lane!r} conflicts with agent {names[lane]!r}")
                for lane in layout.lanes if lane in names]
    for lane in layout.lanes:
        captains = {str(settings.agents[name].get("captain")).casefold() for name in settings.agents
                    if layout.folders.get(name.lower()) and layout.folders[name.lower()].lane == lane}
        roles = {settings.agents[name].get("role") for name in settings.agents
                 if layout.folders.get(name.lower()) and layout.folders[name.lower()].lane == lane}
        if len(roles) > 1:
            problems.append((lane, f"peers of lane {lane} have different roles"))
        if len(captains) > 1:
            problems.append((lane, f"peers of lane {lane} name different captains: {', '.join(sorted(captains))}"))
    return problems


def check_homes(layout: Layout, settings: Settings, report: Report) -> None:
    """Report each agent's folder, folders with no agents map entry, and lane rules."""
    for name, entry in settings.agents.items():
        _home(layout, name, entry, report)
    known = {name.lower() for name in settings.agents}
    for folder_name, folder in sorted(layout.folders.items()):
        if folder_name not in known:
            report.add("agent-homes", f"folder-{folder_name}", WRONG,
                       f"{layout.relative(folder.path)} has no agents map entry",
                       step("Tools only know agents in the agents map.", f"What is {folder_name}?",
                            "Add it to the agents map", "Remove the folder"))
    for lane, problem in _lane_problems(layout, settings):
        report.add("agent-homes", f"lane-{lane}", WRONG, problem,
                   step("A lane must be addressable and dispatched by one captain.", f"How should lane {lane} change?",
                        "Rename the lane or the agent, or align the captains", "Leave it for now"))


def check_inboxes(layout: Layout, settings: Settings, dry_run: bool, report: Report) -> None:
    """Complete known homes and inboxes through the shared reader; dry runs report each missing path."""
    for name in settings.agents:
        notes = io.StringIO()
        try:
            inbox = layout.config.ensure_inbox(name, notes, dry_run, create_home=True)
        except (fleet_config.FleetConfigError, OSError) as error:
            report.add("inboxes", name, WRONG, f"refused: {error}")
            continue
        action = "would create" if dry_run else "created"
        for line in notes.getvalue().splitlines():
            path = line.removeprefix(f"Note: {action} ")
            relative = path.removeprefix(str(layout.work_root) + "/")
            suffix = "" if relative.endswith("/.gitignore") else "/"
            report.notes.append(f"Note: {action} {relative}{suffix}")
        status = MISSING if dry_run and notes.getvalue() else PRESENT
        detail = f"inbox {layout.relative(inbox / 'read')} is missing" if status == MISSING else \
            f"{layout.relative(inbox)} exists"
        report.add("inboxes", name, status, detail)


def check_meta(layout: Layout, settings: Settings, report: Report, git: Git) -> None:
    """Report the meta area: each finding of the fleet_meta.py check, with its id (spec: Areas item 12).

    The inboxes area already creates missing inboxes, so the meta check's inbox step is skipped here.
    """
    config = settings.paths
    if config is not None and config.meta is not None:
        result, _, _ = meta_check.needs(git, config, inboxes=False, dry_run=False)
        for finding in result.findings:
            report.add("meta", finding["id"], finding["status"], f"{finding['path']}: {finding['detail']}",
                       step("A meta fleet needs these to land children and pins safely.",
                            f"Fix {finding['id']} now?", "Yes, show the change first", "No, not now"))
        for warning in result.warnings:
            report.add("meta", "warning", INFO, warning)
        if not result.findings:
            report.add("meta", "meta-check", PRESENT, "fleet_meta.py check found nothing missing")
    elif not settings.has_meta and (layout.work_root / ".gitmodules").is_file():
        report.add("meta", "meta-block", MISSING, "the work root holds submodules, but the configuration has no "
                                                  "meta block",
                   step("A meta block lets the tools read the children, pins, and worktree layout.",
                        "Is this a meta repository fleet?", "Yes, add the meta block", "No, leave it"))
