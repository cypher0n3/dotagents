"""The file areas of the fleet setup check: work root, agent folders, and inboxes.

Spec: docs/draft_specs/fleet-setup-check.md (Areas items 5 to 7) and docs/draft_specs/peer-agents.md.
"""

from __future__ import annotations

from .setup_config import Settings
from .setup_layout import Layout
from .setup_report import INFO, MISSING, PRESENT, WRONG, Report, step


def check_work_root(layout: Layout, report: Report) -> None:
    """Report agents/ and agents/_data/."""
    for item_id, path in (("agents-folder", layout.agents_dir), ("data-folder", layout.data_dir)):
        relative = layout.relative(path)
        if path.is_dir():
            report.add("work-root", item_id, PRESENT, f"{relative} exists")
        else:
            report.add("work-root", item_id, MISSING, f"{relative} is missing",
                       step("Agent folders and shared records live here.", f"Create {relative}?", "Yes", "No"))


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
    names = {name.lower() for name in settings.agents}
    problems = [(lane, f"lane {lane} has the same name as an agent") for lane in layout.lanes if lane in names]
    for lane in layout.lanes:
        captains = {str(settings.agents[name].get("captain")) for name in settings.agents
                    if layout.folders.get(name.lower()) and layout.folders[name.lower()].lane == lane}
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
    """Report each known agent's inbox; create a missing one, the one safe fix, only inside an existing folder."""
    agents_dir = layout.agents_dir.resolve()
    for name, entry in settings.agents.items():
        folder = layout.agent_folder(name, entry.get("lane"))
        inbox = folder / "_inbox"
        read = inbox / "read"
        if not all(path.resolve().is_relative_to(agents_dir) for path in (folder, inbox, read)):
            report.add("inboxes", name, WRONG, f"refused: the inbox of {name} is outside agents/")
            continue
        if read.is_dir():
            report.add("inboxes", name, PRESENT, f"{layout.relative(inbox)} exists")
            continue
        if not folder.is_dir():
            report.add("inboxes", name, MISSING, f"inbox {layout.relative(read)} is missing; its agent folder is "
                                                 "missing too (see agent-homes)")
            continue
        created = layout.relative(read if inbox.is_dir() else inbox)
        if dry_run:
            report.notes.append(f"Note: would create {created}")
            report.add("inboxes", name, MISSING, f"inbox {layout.relative(read)} is missing")
            continue
        read.mkdir(parents=True, exist_ok=True)
        report.notes.append(f"Note: created {created}")
        report.add("inboxes", name, PRESENT, f"created {created}")


def check_meta(layout: Layout, settings: Settings, report: Report) -> None:
    """Report the meta area: skipped until fleet_meta.py exists (spec: Areas item 12)."""
    if settings.has_meta or (layout.work_root / ".gitmodules").is_file():
        report.add("meta", "meta-check", INFO, "meta repository found; fleet_meta.py is not built yet, so the "
                                               "meta checks were skipped")
