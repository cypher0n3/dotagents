"""The kickoff ritual: live state as YAML, one top-level key per section (spec: Kickoff Ritual)."""

from __future__ import annotations

import argparse
import sys
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import TextIO

from fleet_config import unique_named

from . import board, cli_tolerance, eventlog, fleet_config, hygiene, skills_sync, skills_sync_run
from .audit import raw_herdr_hits
from .errors import FleetError
from .herdr import Herdr, seats
from .kinds import load_kinds
from .names import FLEET_SYNONYMS, require_name
from .paths import agents_root, config_dir, state_dir, user_home
from .policy import PolicyStore
from .wakefile import NO_IDLE
from .workroot import resolve_config
from .yamlio import dump_yaml

MAX_STATUS_LINES = 10
TODOS_CLI = "python3 ~/.agents/skills/task-management/scripts/todos.py"
MAIL_CLI = "python3 ~/.agents/skills/agent-fleet/scripts/agent_mail.py"
FLEET_LOG_INIT = "python3 ~/.agents/skills/decision-log/scripts/decision_log.py init --fleet"

RULES = {
    "sources_of_truth": (
        "Liveness: herdr agent list (liveness key). Work: the todo board (todos key), pool tasks included.\n"
        "Standing rules: the work-area AGENTS.md and your home AGENTS.md.\n"
        "Dispatch mechanics: ~/.agents/skills/agent-fleet/references/fleet-rules.md#lane-limits "
        "through #no-idle-protocol.\n"
        "No fleet.yaml or other status mirror exists: a second copy of state is a stale copy.\n"),
    "submitted_only": "Every message lands submitted, through the wrapper's submitting send for the target kind.\n",
    "safe_send_gate": (
        "Follow ~/.agents/skills/agent-fleet/references/fleet-rules.md#safe-send-integration "
        "for routing, content placement, headers, delivery outcomes, and documented exceptions.\n"),
    "persistence": "Durable artifacts land in their final location incrementally; never stage them in scratch.\n",
    "commit_style": "Imperative one-sentence subject, explicit pathspec (never git add -A), no trailers.\n",
    "gates": "Run the narrowest gate covering the touched file types before every commit.\n",
}

CAPTAIN_PROCEDURE = (
    "1. Mine the board, blocked items and pool tasks included, FIRST.\n"
    "2. Dispatch ungated work within backend limits this wake; give the top pool unit to an eligible idle agent.\n"
    "3. Ledger each remaining item with a specific existing blocker (a decision-log letter checked with\n"
    "   decision-log check --fleet <letter>, or a named artifact); an unnamable blocker means dispatch now.\n"
    "4. Below gates.min_other_agents_working plus zero dispatch: write ALARM: under-dispatch unless full.\n"
    "5. Resource caps get explicit GO-pings, never silent holds.\n"
    "6. Every operator answer landing triggers a blocker-staleness scan.\n"
    f"7. {NO_IDLE}\n")


@dataclass
class Context:
    """Everything kickoff reads, injected so tests run offline."""

    config: fleet_config.FleetConfig
    work_root: Path
    agent: str
    identity_from: str
    captain_name: str
    herdr: Herdr
    git: hygiene.GitRunner
    env: Mapping[str, str]
    now: Callable[[], datetime]
    kinds: dict[str, dict]
    board: str
    errors: list[str] = field(default_factory=list)
    event_log: Path | None = None
    notes: TextIO | None = None
    skills_checkout: Path | None = None
    skills_installer: Callable[[Path], int] | None = None
    show_all: bool = False
    unread: int = 0


INPUT_EXAMPLE = """fleet: "alpha"
"""


def _relative(ctx: Context, path: Path) -> str:
    """Return path relative to the work root, as the kickoff output shows paths."""
    return path.relative_to(ctx.work_root).as_posix()


def identity_section(ctx: Context) -> dict:
    """Return who is running kickoff, when, how the name was found, and where its AGENTS.md is."""
    return {"agent": ctx.agent, "when": ctx.now().strftime("%Y-%m-%d %H:%M"), "identity_from": ctx.identity_from,
            "work_root": str(ctx.work_root),
            "home_agents_md": _relative(ctx, ctx.config.agents_file_path(ctx.agent)),
            "instructions": [str(path) for path in ctx.config.instruction_paths(
                ctx.agent, agents_root(ctx.env, user_home(ctx.env)) / "AGENTS.md")]}


def liveness_section(ctx: Context) -> dict:
    """Return the live herdr agent list, marking the caller; outside herdr it is skipped."""
    section: dict = {"source": "herdr agent list (authoritative, live)"}
    if ctx.env.get("HERDR_ENV") != "1":
        section["agents"] = "(not inside herdr - skipped)"
        return section
    try:
        found = seats(ctx.herdr.agents(), ctx.kinds)
    except FleetError as error:
        ctx.errors.append(f"herdr agent list failed: {error}")
        section["error"] = str(error)
        return section
    section["agents"] = [{"pane": seat.pane, "state": seat.state, "name": seat.name,
                          **({"you": True} if seat.name.casefold() == ctx.agent.casefold() else {})} for seat in found]
    return section


def _task_item(task: dict) -> dict:
    """Return the fields of one board task that kickoff shows."""
    item = {"status": board.status(task), "id": str(task.get("id", "")), "title": str(task.get("title", ""))}
    for key in ("repos", "lands_together"):
        if key in task:
            item[key] = task[key]
    return item


def todos_section(ctx: Context, tasks: list[dict] | None) -> dict:
    """Return the caller's open board tasks, with counts; tasks is None when the board could not be read."""
    section: dict = {"source": ctx.board}
    if tasks is None:
        section["error"] = "todo board unreadable; see the Error: line"
        return section
    lane = ctx.config.entries.get(ctx.agent, {}).get("lane")
    names = {ctx.agent.casefold(), str(lane or "").casefold()} - {""}
    mine = [task for task in tasks if board.assignee_name(task).casefold() in names]
    open_mine = [task for task in mine if board.is_open(task)]
    section.update(open=len(open_mine), mine=len(mine),
                   items=cli_tolerance.output.cap([_task_item(t) for t in open_mine], ctx.show_all, ctx.board))
    return section


def inbox_section(ctx: Context) -> dict:
    """Return the caller's inbox path, its drain convention, and the unread file names."""
    inbox = ctx.config.inbox_dir(ctx.agent)
    relative = _relative(ctx, inbox) + "/"
    section: dict = {"path": relative,
                     "convention": f"drain with {MAIL_CLI} drain, which moves each printed item to {relative}read/"}
    try:
        ctx.config.ensure_inbox(ctx.agent, ctx.notes)
        unread = sorted(path.name for path in inbox.iterdir() if path.is_file() and not path.name.startswith("."))
    except (OSError, fleet_config.FleetConfigError) as error:
        ctx.errors.append(f"inbox unreadable: {inbox}: {error}")
        section["error"] = f"unreadable: {error}"
        return section
    section["unread"] = cli_tolerance.output.cap(unread, ctx.show_all, relative)
    ctx.unread = len(unread)
    return section


def rules_section(ctx: Context) -> dict:
    """Return the standing rules, with the caller's board and AGENTS.md filled in."""
    ritual = ("THIS SCRIPT replaces memory. Re-read your own AGENTS.md if compaction dropped it:\n"
              f"{_relative(ctx, ctx.config.agents_file_path(ctx.agent))}\n")
    hygiene_rule = f"Update {ctx.board} with {TODOS_CLI} at pickup and at completion.\n"
    return {**RULES, "todo_hygiene": hygiene_rule, "task_start_ritual": ritual}


def _collisions(repo: str, agent: str, tasks: list[dict]) -> list[str] | str:
    """Return other agents' in-progress tasks that name the same repository."""
    hits = [f"{task.get('id', '?')} ({board.assignee_name(task) or 'unassigned'})" for task in tasks
            if board.status(task) == "in_progress" and repo in (task.get("repos") or [])
            and board.assignee_name(task) != agent]
    return hits or "none"


def _repo_entry(ctx: Context, repo: Path, tasks: list[dict]) -> dict:
    """Return one repository's git status, branch and worktree counts, and other agents' work in it."""
    entry: dict = {"name": repo.name, "path": f"repos/{repo.name}"}
    try:
        lines = hygiene.status_lines(ctx.git, repo)
        entry["branches"] = hygiene.count_branches(ctx.git, repo)
        entry["worktrees"] = hygiene.count_worktrees(ctx.git, repo)
    except FleetError as error:
        ctx.errors.append(str(error))
        entry["error"] = str(error)
        return entry
    if not lines:
        entry["status"] = "clean"
    elif len(lines) > MAX_STATUS_LINES:
        entry["status"] = [*lines[:MAX_STATUS_LINES],
                           f"... {len(lines) - MAX_STATUS_LINES} more; run git status in repos/{repo.name}"]
    else:
        entry["status"] = lines
    entry["collisions"] = _collisions(repo.name, ctx.agent, tasks)
    return entry


def repos_section(ctx: Context, tasks: list[dict] | None) -> list[dict]:
    """Return one entry per repository the work root declares."""
    return [_repo_entry(ctx, repo, tasks or []) for repo in hygiene.declared_repos(ctx.work_root)]


def evergreen_section(ctx: Context, tasks: list[dict] | None) -> dict:
    """Return the captain's procedure, the pool command and count, and the raw-herdr audit; the captain only."""
    pool = [task for task in tasks or [] if board.is_unstarted_pool(task)]
    return {"procedure": CAPTAIN_PROCEDURE, "pool": f"{TODOS_CLI} list unassigned --tag pool --file {ctx.board}",
            "pool_unstarted": len(pool), "audit": raw_herdr_hits(ctx.config, ctx.event_log, ctx.notes)}


def decision_log_section(ctx: Context) -> dict | None:
    """Return the missing fleet decision log and the command that creates it, or None when it exists."""
    fleet_log = f"{ctx.config.root}/_data/decisions.yaml"
    if (ctx.work_root / fleet_log).is_file():
        return None
    return {"missing": fleet_log, "fix": f"run from the work root: {FLEET_LOG_INIT}"}


def skills_checkout_section(ctx: Context, checkout: Path) -> dict:
    """Return the skills checkout's target, recorded answer, and behind count; the captain pulls for `kickoff`."""
    answer, _, problem = skills_sync.effective(ctx.config.setup, _standalone(ctx))
    section: dict = {"path": str(checkout), "sync": problem or answer or "not recorded; run fleet_setup_check.py"}
    if not skills_sync.is_clone(checkout):
        section["behind"] = "not a git clone; nothing to sync"
        return section
    goal = skills_sync.target(ctx.git, checkout)
    section["target"] = goal.ref
    for line in (goal.note, goal.warning):
        if line and ctx.notes:
            print(line, file=ctx.notes)
    if answer == "kickoff" and ctx.agent.casefold() == ctx.captain_name.casefold():
        try:
            section["pull"] = _sync(ctx, checkout)
        except FleetError as error:
            section["pull"] = f"not pulled: {error}"
            if ctx.notes:
                print(f"Note: skills checkout not pulled: {error}", file=ctx.notes)
    try:
        section["behind"] = skills_sync.behind(ctx.git, checkout, goal)
    except FleetError as error:
        section["behind"] = f"unknown: {error}"
    return section


def _sync(ctx: Context, checkout: Path) -> str:
    """Run the scheduled job's sync at kickoff, installing only when the pull moved the checkout."""
    if ctx.skills_installer is None:
        raise FleetError("no installer was given to kickoff, so it cannot rerun scripts/install.sh after a pull")
    notes = ctx.notes or sys.stderr
    io = skills_sync_run.SyncIo(ctx.env, checkout, ctx.git, ctx.skills_installer, lambda: ctx.now().timestamp(),
                                notes, notes)
    return skills_sync_run.run(io, "kickoff", install_unmoved=False)


def _standalone(ctx: Context) -> bool:
    """Return whether the fleet is a standalone captain: its agents map holds only the captain."""
    return fleet_config.standalone_captain(ctx.config.entries) is not None


def _is_captain(ctx: Context) -> bool:
    return ctx.agent.casefold() == ctx.captain_name.casefold()


def relays_section(ctx: Context) -> dict:
    """Return who may hand the captain routine work and what that work may be (Trusted Relays and Routine Work)."""
    return {"relays": list(ctx.config.relays), "routine_work": list(ctx.config.routine_work),
            "otherwise": "ask the owner; a relay never grants an approval"}


def _load_tasks(ctx: Context) -> list[dict] | None:
    """Return the board's tasks, or None after recording why they could not be read.

    A standalone captain's absent board is no tasks, not an error, since it needs none.
    """
    if _standalone(ctx) and not (ctx.work_root / ctx.board).exists():
        return []
    try:
        return board.load_board(ctx.work_root / ctx.board)
    except FleetError as error:
        ctx.errors.append(str(error))
        return None


def build(ctx: Context) -> dict:
    """Return the kickoff document, recording each section's failure in ctx.errors."""
    tasks = _load_tasks(ctx)
    document = {"kickoff": identity_section(ctx), "liveness": liveness_section(ctx),
                "todos": todos_section(ctx, tasks), "inbox": inbox_section(ctx), "rules": rules_section(ctx),
                "repos": repos_section(ctx, tasks)}
    if _is_captain(ctx):
        document["relays"] = relays_section(ctx)
    if _is_captain(ctx) and not _standalone(ctx):
        document["evergreen"] = evergreen_section(ctx, tasks)
    missing_log = decision_log_section(ctx)
    if missing_log:
        document["decision_log"] = missing_log
    if ctx.skills_checkout is not None:
        document["skills_checkout"] = skills_checkout_section(ctx, ctx.skills_checkout)
    document["done"] = "work the highest-priority open item; update the board at pickup."
    return document


def build_parser() -> cli_tolerance.TolerantParser:
    """Return the kickoff.py parser."""
    parser = cli_tolerance.TolerantParser(
        input_example=INPUT_EXAMPLE, prog="kickoff.py", description="Print live fleet state as YAML.", synonyms={
            **FLEET_SYNONYMS, "--fleet-config": "--config"})
    parser.add_argument("--config", help="Project fleet-config.yaml (default: $AGENT_FLEET_CONFIG, else discovered)")
    parser.add_argument("--captain-name", "--lead-name",
                        help="Captain name (default: fleet policy for this work root, else captain)")
    parser.add_argument("--fleet", help="Fleet whose policy names the captain and the board (default: "
                                        "$FLEET_MONITOR_FLEET; without either, the defaults apply)")
    cli_tolerance.output.add_output_switches(parser)
    return parser


@dataclass(frozen=True)
class FleetSettings:
    """What the fleet policy says about one work root: the fleet found, its captain's name, and the board path."""

    fleet: str = ""

    captain_name: str = "captain"
    board: str = ""


def fleet_settings(name: str, env: Mapping[str, str], work_root: Path) -> FleetSettings:
    """Return the fleet and the captain and board for work_root from the named fleet's policy, else the defaults.

    The defaults apply when name is empty or no captain of the fleet works there; an unusable policy raises
    FleetError.
    """
    if not name:
        return FleetSettings()
    policy = PolicyStore(config_dir(env, user_home(env), name)).load_valid()
    for captain in policy["captains"]:
        if Path(captain["work_area"]).resolve() == work_root.resolve():
            return FleetSettings(name, captain_name=captain["name"], board=policy["work"].get("todos", ""))
    return FleetSettings(name)


def _fleet_name(named: str | None, config: fleet_config.FleetConfig, errors: list[str]) -> str:
    """Return the named fleet, else the loaded configuration's fleet key, or "" when neither is set or usable.

    named is --fleet, which _default_from_env has already filled from $FLEET_MONITOR_FLEET.
    """
    name = named or config.fleet
    try:
        return require_name("fleet", name) if name else ""
    except FleetError as error:
        errors.append(f"fleet name or configuration unusable, using the defaults: {error}")
        return ""


@dataclass
class Io:
    """Process inputs and outputs for main, injected so tests run offline."""

    env: Mapping[str, str]
    cwd: Path
    herdr: Herdr
    git: hygiene.GitRunner
    now: Callable[[], datetime]
    out: TextIO
    err: TextIO
    skills_checkout: Path | None = None
    skills_installer: Callable[[Path], int] | None = None


def _default_from_env(args: argparse.Namespace, io: Io) -> None:
    """Fill --fleet from $FLEET_MONITOR_FLEET and --config from $AGENT_FLEET_CONFIG, reporting each one used."""
    for switch, variable in (("--fleet", "FLEET_MONITOR_FLEET"), ("--config", "AGENT_FLEET_CONFIG")):
        dest = switch[2:]
        if getattr(args, dest) is None and io.env.get(variable):
            setattr(args, dest, io.env[variable])
            cli_tolerance.note_default(io.err, switch, io.env[variable])


def _identify(args: argparse.Namespace, io: Io) -> tuple[fleet_config.FleetConfig, str]:
    """Return the configuration and the known agent whose folder holds cwd."""
    env = {**io.env, **({"FLEET_MONITOR_FLEET": args.fleet} if args.fleet else {})}
    config = resolve_config(env, io.cwd, args.config)
    agent = config.infer_agent(io.cwd)
    if agent is None or unique_named(config.entries, agent, error=FleetError) is None:
        raise FleetError(f"cwd is outside a known agent folder; known agents: {', '.join(config.entries)}")
    return config, config.message_agent(agent)


def _write(document: dict, ctx: Context, io: Io) -> None:
    """Write the kickoff YAML and its summary line, or the saved-output pointer when it is long."""
    open_tasks = document["todos"].get("open", 0)
    line = cli_tolerance.output.summary(f"{open_tasks} open tasks; {ctx.unread} unread; {len(ctx.errors)} errors")
    cli_tolerance.output.emit(f"{dump_yaml(document)}{line}\n", io.out, io.err, "kickoff.py", io.env)


def main(argv: list[str], io: Io) -> int:
    """Print the kickoff YAML; return 1 when any section could not be read."""
    parser = build_parser()
    args = cli_tolerance.parse(parser, argv)
    _default_from_env(args, io)
    try:
        config, agent = _identify(args, io)
        kinds = load_kinds(config.kinds)
    except FleetError as error:
        print(f"Error: {error}", file=io.err)
        return error.exit_code
    work_root = config.require_work_root()
    errors = []
    name = _fleet_name(args.fleet, config, errors)
    try:
        settings = fleet_settings(name, io.env, work_root)
    except FleetError as error:
        errors.append(f"fleet policy unusable, using the defaults: {error}")
        settings = FleetSettings(name)
    fleet = settings.fleet
    event_log = state_dir(io.env, user_home(io.env), fleet) / eventlog.EVENT_LOG if fleet else None
    ctx = Context(config=config, work_root=work_root, agent=agent, identity_from="cwd",
                  captain_name=args.captain_name or settings.captain_name, herdr=io.herdr, git=io.git, env=io.env,
                  now=io.now, kinds=kinds, board=settings.board or f"{config.root}/_data/todos.yaml", errors=errors,
                  event_log=event_log, notes=io.err, skills_checkout=io.skills_checkout,
                  skills_installer=io.skills_installer, show_all=args.all)
    try:
        document = build(ctx)
    except fleet_config.FleetConfigError as error:
        print(f"Error: {error}", file=io.err)
        return 1
    _write(document, ctx, io)
    for message in ctx.errors:
        print(f"Error: {message}", file=io.err)
    return 1 if ctx.errors else 0
