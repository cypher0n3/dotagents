"""The read-only repo-hygiene command: branch and worktree counts against caps (R-FLEET-033)."""

from __future__ import annotations

import argparse
from collections.abc import Mapping
from pathlib import Path
from typing import TextIO

from . import admiral_role, cli_tolerance
from .errors import FleetError
from .hygiene import GitRunner, hygiene_report
from .lockfile import locked
from .names import FLEET_SYNONYMS, require_name
from .paths import config_dir, state_home
from .policy import PolicyStore
from .workroot import resolve_work_root
from .yamlio import atomic_write, dump_yaml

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
        for entry in hygiene_report(Path(captain["work_area"]), git, branch_cap, worktree_cap)["repos"]:
            repos.append({"captain": captain["name"], **entry})
    return {"repos": repos}


def build_report(args: argparse.Namespace, env: Mapping[str, str], cwd: Path, git: GitRunner) -> dict:
    """Return the hygiene report for the fleet, or for the work root above cwd."""
    if args.fleet:
        return fleet_report(args, env, Path(env.get("HOME") or Path.home()), git)
    branch_cap = DEFAULT_BRANCH_CAP if args.branch_cap is None else args.branch_cap
    worktree_cap = DEFAULT_WORKTREE_CAP if args.worktree_cap is None else args.worktree_cap
    return hygiene_report(resolve_work_root(env, cwd), git, branch_cap, worktree_cap)


def write_result(text: str, result: str, env: Mapping[str, str]) -> None:
    """Write the result file the quartermaster wake instance reads, under the lock."""
    path = Path(result)
    if not path.is_absolute():
        path = state_home(env, Path(env.get("HOME") or Path.home())) / path
    with locked(path):
        atomic_write(path, text)


def main(argv: list[str], *, env: Mapping[str, str], cwd: Path, git: GitRunner, out: TextIO, err: TextIO) -> int:
    """Print the hygiene YAML; return 1 when a repository could not be counted, else 3 when one is over a cap."""
    args = parse_args(argv)
    try:
        report = build_report(args, env, cwd, git)
        text = dump_yaml(report)
        if args.result:
            write_result(text, args.result, env)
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
