"""The read-only repo-hygiene command: branch and worktree counts against caps (R-FLEET-033)."""

from __future__ import annotations

import argparse
from collections.abc import Mapping
from pathlib import Path
from typing import TextIO

from . import admiral_role, cli_tolerance, fleet_config
from .errors import FleetError
from .hygiene import GitRunner, hygiene_entry, hygiene_report
from .lockfile import locked
from .meta_repo import Git, inventory
from .names import FLEET_SYNONYMS, require_name
from .paths import config_dir, state_home, user_home
from .policy import PolicyStore
from .workroot import resolve_work_root
from .tools import REPO_HYGIENE
from .yamlio import atomic_write, dump_file, dump_yaml

DEFAULT_BRANCH_CAP = 20
DEFAULT_WORKTREE_CAP = 20
OVER_CAP_EXIT = 3


INPUT_EXAMPLE = """branch-cap: 20
worktree-cap: 20
"""


def _cap(text: str) -> int:
    """Parse a --branch-cap or --worktree-cap value, which must be zero or more."""
    value = int(text)
    if value < 0:
        raise argparse.ArgumentTypeError("a cap must be zero or more")
    return value


def parse_args(argv: list[str]) -> argparse.Namespace:
    """Parse the repo-hygiene command line."""
    synonyms = {**FLEET_SYNONYMS, "--max-branches": "--branch-cap", "--max-worktrees": "--worktree-cap",
                "--output": "--result"}
    parser = cli_tolerance.TolerantParser(
        input_example=INPUT_EXAMPLE, prog="repo_hygiene.py", synonyms=synonyms,
                                          description="Count branches and worktrees per declared repository.",
                                          epilog=f"Exit status: 0 when every repository is within its caps, 1 "
                                                 f"when a repository could not be counted or on any other error, and "
                                                 f"{OVER_CAP_EXIT} when a repository is over a cap.")
    parser.add_argument("--branch-cap", type=_cap, help=f"Branch cap (default: policy, else {DEFAULT_BRANCH_CAP})")
    parser.add_argument("--worktree-cap", type=_cap,
                        help=f"Worktree cap (default: policy, else {DEFAULT_WORKTREE_CAP})")
    parser.add_argument("--fleet", help="Count every captain's work area from this fleet's policy")
    parser.add_argument("--result", help="Also write the YAML here; a relative path is under $XDG_STATE_HOME")
    return cli_tolerance.parse(parser, argv)


def fleet_report(args: argparse.Namespace, env: Mapping[str, str], home: Path, git: GitRunner) -> dict:
    """Count the repositories of every captain in the fleet policy, with caps from quartermaster.hygiene."""
    policy = PolicyStore(config_dir(env, home, require_name("fleet", args.fleet))).load_valid()
    caps = admiral_role.infrastructure(policy).get("hygiene") or {}
    branch_cap = caps.get("branch_cap", DEFAULT_BRANCH_CAP) if args.branch_cap is None else args.branch_cap
    worktree_cap = caps.get("worktree_cap", DEFAULT_WORKTREE_CAP) if args.worktree_cap is None else args.worktree_cap
    repos = []
    for captain in policy["captains"]:
        report = work_root_report(Path(captain["work_area"]), env, args.fleet, git, caps=(branch_cap, worktree_cap))
        repos.extend({"captain": captain["name"], **entry} for entry in report["repos"])
    return {"repos": repos}


def work_root_report(work_root: Path, env: Mapping[str, str], fleet: str | None, git: GitRunner, *,
                     caps: tuple[int, int]) -> dict:
    """Count a work root's repositories: a meta fleet's children, else the checkouts under repos/.

    Spec: docs/specs/agent-fleet.md (Tooling Placement), docs/specs/meta-repos.md (Inventory).
    """
    config_env = {**env, **({"FLEET_MONITOR_FLEET": fleet} if fleet else {})}
    try:
        meta = fleet_config.load(config_env, work_root, work_root=work_root).meta
    except cli_tolerance.ToolError as error:
        raise FleetError(f"cannot read the fleet configuration of {work_root}: {error}") from error
    branch_cap, worktree_cap = caps
    if meta is None:
        return hygiene_report(work_root, git, branch_cap, worktree_cap)
    repos = []
    for child in inventory(Git(), meta.checkout(work_root)):
        if child.initialized:
            repos.append({**hygiene_entry(git, child.checkout, branch_cap, worktree_cap), "name": child.name})
        else:
            repos.append({"name": child.name, "error": f"child {child.name} is not initialized at {child.checkout}; "
                                                       "run `just sync` in the meta checkout"})
    return {"repos": repos}


def build_report(args: argparse.Namespace, env: Mapping[str, str], cwd: Path, git: GitRunner) -> dict:
    """Return the hygiene report for the fleet, or for the work root above cwd."""
    if args.fleet:
        return fleet_report(args, env, user_home(env), git)
    branch_cap = DEFAULT_BRANCH_CAP if args.branch_cap is None else args.branch_cap
    worktree_cap = DEFAULT_WORKTREE_CAP if args.worktree_cap is None else args.worktree_cap
    return work_root_report(resolve_work_root(env, cwd), env, None, git, caps=(branch_cap, worktree_cap))


def write_result(report: dict, result: str, env: Mapping[str, str]) -> None:
    """Write the result file the quartermaster wake instance reads, under the lock."""
    path = Path(result)
    if not path.is_absolute():
        path = state_home(env, user_home(env)) / path
    with locked(path):
        atomic_write(path, dump_file(report, REPO_HYGIENE))


def main(argv: list[str], *, env: Mapping[str, str], cwd: Path, git: GitRunner, out: TextIO, err: TextIO) -> int:
    """Print the hygiene YAML; return 1 when a repository could not be counted, else 3 when one is over a cap."""
    args = parse_args(argv)
    try:
        report = build_report(args, env, cwd, git)
        text = dump_yaml(report)
        if args.result:
            write_result(report, args.result, env)
    except FleetError as error:
        print(f"Error: {error}", file=err)
        return error.exit_code
    out.write(text)
    failures = [entry["error"] for entry in report["repos"] if "error" in entry]
    for message in failures:
        print(f"Error: {message}", file=err)
    if failures:
        return 1
    return OVER_CAP_EXIT if any(entry.get("over_cap") for entry in report["repos"]) else 0
