"""Keep the skills checkout current by fast-forward only (spec: docs/specs/fleet-setup-check.md#skills-sync)."""

from __future__ import annotations

import hashlib
import re
import subprocess
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import TextIO

from .errors import FleetError
from .hygiene import GitRunner

ANSWERS = ("scheduled", "kickoff", "manual")
TIME_PATTERN = re.compile(r"^([01][0-9]|2[0-3]):[0-5][0-9]$")
# A standalone captain's daily pull time when setup records none (spec: fleet-roles.md, Standalone Captain).
STANDALONE_AT = "05:00"
_CRON = re.compile(r"cron:\s*[\"']?([0-5]?[0-9])\s+([01]?[0-9]|2[0-3])\s")
_PLIST_TIME = re.compile(r"<key>Hour</key>\s*<integer>(\d+)</integer>\s*<key>Minute</key>\s*<integer>(\d+)</integer>")
_TIMER_TIME = re.compile(r"^OnCalendar=\*-\*-\* (\d\d):(\d\d)", re.MULTILINE)
SCRIPTS = Path(__file__).resolve().parents[1]
SCRIPT = SCRIPTS / "skills_sync.py"
REFERENCES = SCRIPTS.parent / "references"
# The scheduled run's bound on scripts/install.sh (spec: fleet-setup-check.md#the-command).
INSTALL_TIMEOUT_SECONDS = 600
SchedulerRunner = Callable[[list[str]], tuple[int, str, str]]


def default_checkout() -> Path:
    """Return the dotagents clone that holds this skill: four levels above this file."""
    return Path(__file__).resolve().parents[4]


@dataclass(frozen=True)
class Target:
    """The remote branch the checkout follows, the local branch that must be checked out, and any Note or Warning."""

    remote: str
    branch: str
    note: str = ""
    warning: str = ""
    fallback: bool = False
    local: str = ""

    @property
    def ref(self) -> str:
        """Return the remote-tracking ref name, such as origin/main."""
        return f"{self.remote}/{self.branch}"


def _config(git: GitRunner, checkout: Path, key: str) -> str:
    """Return a git config value, or '' when it is unset."""
    try:
        return git(["config", "--get", key], checkout).strip()
    except FleetError:
        return ""


def _upstream(git: GitRunner, checkout: Path, branch: str) -> Target | None:
    """Return the branch's upstream on a remote with a Note naming how to make it explicit, or None."""
    remote = _config(git, checkout, f"branch.{branch}.remote")
    merge = _config(git, checkout, f"branch.{branch}.merge")
    if not remote or remote == "." or not merge.startswith("refs/heads/"):
        return None
    name = merge.removeprefix("refs/heads/")
    note = (f"Note: following {remote}/{name}, the upstream of branch {branch}, because "
            "dotagents.privateFork.remote is unset; to make it explicit, run "
            f"git config dotagents.privateFork.remote {remote} and "
            f"git config dotagents.privateFork.branch {name}, or just private-fork-setup <private-remote-url>")
    return Target(remote, name, note=note, local=branch)


def _branch(git: GitRunner, checkout: Path) -> str:
    """Return the checked-out branch, or '' when HEAD is detached."""
    try:
        return git(["symbolic-ref", "--quiet", "--short", "HEAD"], checkout).strip()
    except FleetError:
        return ""


def target(git: GitRunner, checkout: Path) -> Target:
    """Return the target: the private fork setting, else a non-main branch's upstream, else origin/main."""
    remote = _config(git, checkout, "dotagents.privateFork.remote")
    if remote:
        return Target(remote, _config(git, checkout, "dotagents.privateFork.branch") or "priv")
    branch = _branch(git, checkout)
    if branch == "main":
        return Target("origin", "main")
    upstream = _upstream(git, checkout, branch) if branch else None
    if upstream:
        return upstream
    where = f"branch {branch} is" if branch else "a detached HEAD is"
    return Target("origin", "main", fallback=True,
                  warning=f"Warning: {where} checked out, but the count compares with origin/main, the fallback "
                          "target, so it may not say how far behind this checkout is")


def is_clone(checkout: Path) -> bool:
    """Return whether the checkout is a git clone."""
    return (checkout / ".git").exists()


def local_changes(git: GitRunner, checkout: Path) -> str:
    """Return a short count of tracked and untracked local changes from git status --porcelain, or ''."""
    lines = git(["status", "--porcelain"], checkout).splitlines()
    untracked = sum(line.startswith("??") for line in lines)
    if not lines:
        return ""
    return f"{len(lines) - untracked} tracked, {untracked} untracked"


def head(git: GitRunner, checkout: Path) -> str:
    """Return the checkout's HEAD commit."""
    return git(["rev-parse", "HEAD"], checkout).strip()


def run_install(checkout: Path, stdout: TextIO | None = None) -> int:
    """Run the checkout's scripts/install.sh, what just install runs; return its exit.

    Its output goes to this process's, or its standard output to stdout when given, as kickoff keeps its YAML clean.
    """
    try:
        return subprocess.run(["bash", str(checkout / "scripts" / "install.sh")], cwd=checkout, check=False,
                              stdout=stdout, timeout=INSTALL_TIMEOUT_SECONDS).returncode
    except subprocess.TimeoutExpired as error:
        raise FleetError(f"{checkout / 'scripts' / 'install.sh'} did not finish within "
                         f"{INSTALL_TIMEOUT_SECONDS} seconds; run just install by hand to see why") from error


def _count(git: GitRunner, checkout: Path, revisions: str) -> int:
    """Return `git rev-list --count revisions`."""
    return int(git(["rev-list", "--count", revisions], checkout).strip())


def behind(git: GitRunner, checkout: Path, goal: Target) -> int:
    """Return how many commits HEAD is behind the last fetched target; nothing is fetched."""
    try:
        git(["rev-parse", "--verify", "--quiet", f"refs/remotes/{goal.ref}"], checkout)
    except FleetError as error:
        raise FleetError(f"{goal.ref} was never fetched in {checkout}; run skills_sync.py pull") from error
    return _count(git, checkout, f"HEAD..refs/remotes/{goal.ref}")


def pull(git: GitRunner, checkout: Path) -> str:
    """Fetch the target and fast-forward to it; raise FleetError naming the remedy when that cannot happen."""
    goal = target(git, checkout)
    branch = _branch(git, checkout)
    local = goal.local or goal.branch
    if branch != local:
        where = f"on branch {branch}" if branch else "on a detached HEAD"
        remedy = f"run git switch {local} there"
        if goal.fallback:
            remedy += (", or, if this clone is a private fork, run git config dotagents.privateFork.remote "
                       "<remote> and git config dotagents.privateFork.branch <branch> (or just private-fork-setup "
                       "<private-remote-url>), or give the branch an upstream with git branch --set-upstream-to")
        raise FleetError(f"the skills checkout {checkout} is {where}, not {local}; {remedy}, then pull again")
    git(["fetch", "--quiet", goal.remote, goal.branch], checkout)
    ahead = _count(git, checkout, f"refs/remotes/{goal.ref}..HEAD")
    if ahead:
        raise FleetError(f"the skills checkout {checkout} has {ahead} local commit(s) not on {goal.ref}, so it "
                         f"cannot fast-forward; push or move them to a branch, reset to {goal.ref}, then pull again")
    count = behind(git, checkout, goal)
    if not count:
        return f"the skills checkout {checkout} is current with {goal.ref}"
    try:
        git(["merge", "--ff-only", "--quiet", f"refs/remotes/{goal.ref}"], checkout)
    except FleetError as error:
        raise FleetError(f"{error}; commit or discard the local changes to the files the pull updates, "
                         "then pull again") from error
    return f"fast-forwarded the skills checkout {checkout} by {count} commit(s) to {goal.ref}"


def recorded(setup: Mapping) -> tuple[str, str, str]:
    """Return the recorded answer, its time, and what is wrong with them ('' when valid or unset)."""
    answer = setup.get("skills_sync")
    at = setup.get("skills_sync_at")
    if answer is None:
        return "", "", ""
    if answer not in ANSWERS:
        return str(answer), "", f"setup.skills_sync is {answer!r}, not one of {', '.join(ANSWERS)}"
    if answer == "scheduled" and not (isinstance(at, str) and TIME_PATTERN.match(at)):
        return answer, "", f"setup.skills_sync_at is {at!r}, not a 24-hour HH:MM time"
    return answer, at if answer == "scheduled" else "", ""


def effective(setup: Mapping, standalone: bool, default_at: str = STANDALONE_AT) -> tuple[str, str, str]:
    """Return recorded() for the answer in force: a standalone captain with no answer is scheduled daily."""
    if not standalone or setup.get("skills_sync") is not None:
        return recorded(setup)
    return recorded({"skills_sync": "scheduled", "skills_sync_at": setup.get("skills_sync_at", default_at)})


def standalone_at(checkout: Path, system: str, env: Mapping[str, str]) -> str:
    """Return 30 minutes after the private-fork sync's daily time, in local time, else STANDALONE_AT.

    The fork sync's time is the checkout's GitHub workflow cron, in UTC, else the local runner's installed time.
    """
    workflow = checkout / ".github" / "workflows" / "private-fork-sync.yml"
    found = _CRON.search(workflow.read_text(encoding="utf-8")) if workflow.is_file() else None
    if found:
        minute, hour = int(found[1]), int(found[2])
        start = datetime.now(timezone.utc).replace(hour=hour, minute=minute, second=0, microsecond=0).astimezone()
    else:
        local = _runner_time(system, env)
        if local is None:
            return STANDALONE_AT
        start = datetime.now().replace(hour=local[0], minute=local[1], second=0, microsecond=0)
    return (start + timedelta(minutes=30)).strftime("%H:%M")


def _runner_time(system: str, env: Mapping[str, str]) -> tuple[int, int] | None:
    """Return the hour and minute of the installed local private-fork runner, read from its scheduler file."""
    if not env.get("HOME"):
        return None
    if system == "Darwin":
        for path in sorted((Path(env["HOME"]) / "Library" / "LaunchAgents").glob(
                "com.dotagents.private-fork-sync.*.plist")):
            found = _PLIST_TIME.search(path.read_text(encoding="utf-8"))
            if found:
                return int(found[1]), int(found[2])
    if system == "Linux":
        base = Path(env.get("XDG_CONFIG_HOME") or Path(env["HOME"]) / ".config") / "systemd" / "user"
        for path in sorted(base.glob("dotagents-private-fork-sync-*.timer")):
            found = _TIMER_TIME.search(path.read_text(encoding="utf-8"))
            if found:
                return int(found[1]), int(found[2])
    return None


@dataclass(frozen=True)
class Scheduler:
    """Where the scheduler files for one checkout live on one system."""

    system: str
    env: Mapping[str, str]
    checkout: Path

    @property
    def job_id(self) -> str:
        """Return the first 12 hex digits of the SHA-1 of the checkout's absolute path."""
        return hashlib.sha1(str(self.checkout.resolve()).encode(), usedforsecurity=False).hexdigest()[:12]

    @property
    def label(self) -> str:
        """Return the launchd label."""
        return f"com.dotagents.skills-sync.{self.job_id}"

    @property
    def unit(self) -> str:
        """Return the systemd unit name without its suffix."""
        return f"dotagents-skills-sync-{self.job_id}"

    @property
    def log(self) -> Path:
        """Return the macOS log file."""
        return Path(self.env["HOME"]) / "Library" / "Logs" / f"dotagents-skills-sync.{self.job_id}.log"

    def files(self) -> list[Path]:
        """Return the files install writes; none on a system with no supported scheduler."""
        if self.system == "Darwin":
            return [Path(self.env["HOME"]) / "Library" / "LaunchAgents" / f"{self.label}.plist"]
        if self.system == "Linux":
            base = Path(self.env.get("XDG_CONFIG_HOME") or Path(self.env["HOME"]) / ".config") / "systemd" / "user"
            return [base / f"{self.unit}.service", base / f"{self.unit}.timer"]
        return []

    def installed(self) -> bool:
        """Return whether every scheduler file exists."""
        files = self.files()
        return bool(files) and all(path.is_file() for path in files)


def hand_made_jobs(system: str, env: Mapping[str, str]) -> list[Path]:
    """Return user scheduler jobs named for dotagents that install did not write (docs/specs/fleet-setup-check.md)."""
    home = Path(env["HOME"])
    if system == "Darwin":
        folder, suffix, own = home / "Library" / "LaunchAgents", ".plist", "com.dotagents.skills-sync."
    elif system == "Linux":
        folder = Path(env.get("XDG_CONFIG_HOME") or home / ".config") / "systemd" / "user"
        suffix, own = ".timer", "dotagents-skills-sync-"
    else:
        return []
    if not folder.is_dir():
        return []
    return sorted(path for path in folder.iterdir() if path.suffix == suffix and "dotagents" in path.name
                  and not path.name.startswith(own))


def _template(path: Path) -> Path:
    """Return the template a scheduler file is rendered from."""
    return REFERENCES / "skills-sync" / f"{path.suffix[1:]}.tmpl"


@dataclass(frozen=True)
class Job:
    """What one install writes and runs."""

    scheduler: Scheduler
    at: str
    python: str
    run: SchedulerRunner
    uid: int

    def render(self, path: Path) -> str:
        """Return one scheduler file's text."""
        hour, minute = self.at.split(":")
        if path.suffix == ".plist":
            hour, minute = str(int(hour)), str(int(minute))
        values = {"LABEL": self.scheduler.label, "PYTHON": self.python, "SCRIPT": str(SCRIPT),
                  "PATH": self.scheduler.env.get("PATH", ""), "HOUR": hour, "MINUTE": minute,
                  "LOG": str(self.scheduler.log)}
        text = _template(path).read_text(encoding="utf-8")
        for key, value in values.items():
            text = text.replace("{{" + key + "}}", value)
        return text

    def _call(self, argv: list[str], check: bool = True) -> None:
        """Run one scheduler command; a failure raises FleetError when check is set."""
        code, _, err = self.run(argv)
        if code and check:
            raise FleetError(f"{' '.join(argv)} failed: {err.strip() or f'exit {code}'}")

    def install(self, out: TextIO, dry_run: bool) -> None:
        """Write the scheduler files and start the job, replacing an earlier install."""
        files = self.scheduler.files()
        if not files:
            raise FleetError(f"scheduling is not supported on {self.scheduler.system}; "
                             f"schedule {SCRIPT} pull by hand")
        if not TIME_PATTERN.match(self.at):
            raise FleetError(f"--at {self.at!r} is not a 24-hour HH:MM time")
        for path in files:
            if dry_run:
                print(f"would: write {path}", file=out)
                continue
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(self.render(path), encoding="utf-8")
            print(f"wrote {path}", file=out)
        if dry_run:
            print(f"would: pull and reinstall the skills checkout daily at {self.at}", file=out)
            return
        if self.scheduler.system == "Darwin":
            self.scheduler.log.parent.mkdir(parents=True, exist_ok=True)
            self._call(["launchctl", "bootout", f"gui/{self.uid}/{self.scheduler.label}"], check=False)
            self._call(["launchctl", "bootstrap", f"gui/{self.uid}", str(files[0])])
        else:
            self._call(["systemctl", "--user", "daemon-reload"])
            self._call(["systemctl", "--user", "enable", "--now", f"{self.scheduler.unit}.timer"])
        print(f"Installed the skills checkout sync, daily at {self.at}.", file=out)

    def uninstall(self, out: TextIO, dry_run: bool) -> None:
        """Stop the job and remove only the files install writes."""
        files = self.scheduler.files()
        if dry_run:
            for path in files:
                print(f"would: remove {path}", file=out)
            return
        if self.scheduler.system == "Darwin":
            self._call(["launchctl", "bootout", f"gui/{self.uid}/{self.scheduler.label}"], check=False)
        elif self.scheduler.system == "Linux":
            self._call(["systemctl", "--user", "disable", "--now", f"{self.scheduler.unit}.timer"], check=False)
        for path in files:
            if path.exists():
                path.unlink()
                print(f"removed {path}", file=out)
        if self.scheduler.system == "Linux":
            self._call(["systemctl", "--user", "daemon-reload"], check=False)
        print("The skills checkout sync is not scheduled.", file=out)
