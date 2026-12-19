"""fleet-monitor: the daemon's command line, run as fleet-monitor@<fleet>.service (spec: Fleet Monitor Daemon)."""

from __future__ import annotations

import contextlib
import platform
import signal
import sys
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import TextIO

from . import cli_tolerance, lockfile, notify, sender, status, units
from .daemon import Daemon, Deps, StopFlag, load_profiles
from .errors import EXIT_ERROR, ConfigFatal, FleetError
from .herdr import Herdr, Runner, inside
from .names import FLEET_SYNONYMS, default_fleet, require_fleet
from .paths import DECISION_LOG, HERDR_SEND, agents_root, config_dir, resolve_tool, state_dir
from .policy import PolicyStore
from .yamlio import dump_yaml

INSTANCE_LOCK = "daemon"
STOP_SIGNALS = (signal.SIGTERM, signal.SIGINT)


@dataclass
class Io:
    """Process edges for the daemon, injected so tests run offline with a fake clock."""

    env: Mapping[str, str]
    home: Path
    herdr_run: Runner
    proc: sender.ProcRunner
    now: Callable[[], float]
    sleep: Callable[[float], None]
    err: TextIO
    stop: StopFlag = field(default_factory=StopFlag)
    out: TextIO = field(default_factory=lambda: sys.stdout)
    notify_host: notify.Host | None = None
    system: str = field(default_factory=platform.system)
    units: units.Runner = units.real_runner


INPUT_EXAMPLE = """fleet: "alpha"
command: "status"
"""


def build_daemon(fleet: str, io: Io, root: Path | None = None) -> Daemon:
    """Resolve every tool path once and build the daemon; a missing tool is configuration-fatal (R-FLEET-024)."""
    io = replace(io, env={**io.env, "FLEET_MONITOR_FLEET": fleet})
    tools = agents_root(io.env, io.home, root)
    herdr_send = resolve_tool(tools, *HERDR_SEND)
    decision_log = resolve_tool(tools, *DECISION_LOG)
    deps = Deps(herdr=Herdr(io.herdr_run), gate=sender.Gate(herdr_send, io.proc, fleet),
                decisions=sender.DecisionLog(decision_log, io.proc, io.env), profiles=load_profiles(herdr_send),
                now=io.now, sleep=io.sleep, env=io.env, stop=io.stop, notify_host=io.notify_host)
    directory = config_dir(io.env, io.home, fleet, adopt=True)
    return Daemon(fleet, PolicyStore(directory), state_dir(io.env, io.home, fleet), deps)


def single_instance(directory: Path) -> contextlib.AbstractContextManager[None]:
    """Hold <directory>/daemon.lock for the daemon's lifetime; a second instance is configuration-fatal."""
    return lockfile.single_instance(
        directory / INSTANCE_LOCK,
        lambda reason: ConfigFatal(f"another fleet-monitor daemon already runs this fleet: {reason}"))


@contextlib.contextmanager
def stop_signals(stop: StopFlag) -> Iterator[None]:
    """Let SIGTERM and SIGINT only request a stop while the daemon runs, then restore the previous handlers."""
    def request(signum: int, _frame: object) -> None:
        stop.request(signal.Signals(signum).name)

    previous = {signum: signal.signal(signum, request) for signum in STOP_SIGNALS}
    try:
        yield
    finally:
        for signum, handler in previous.items():
            signal.signal(signum, handler)


def serve(daemon: Daemon, max_ticks: int | None) -> None:
    """Run the daemon as the fleet's one instance until max_ticks or a stop signal, which it logs and saves."""
    stop = daemon.deps.stop
    with single_instance(daemon.state_path.parent), stop_signals(stop):
        daemon.run(max_ticks)
        if stop:
            daemon.stop(stop.reason)


def build_parser() -> cli_tolerance.TolerantParser:
    """Return the fleet-monitor command-line parser."""
    parser = cli_tolerance.TolerantParser(
        input_example=INPUT_EXAMPLE, prog="fleet_monitor.py", description="Wake the fleet's captains when they "
                                          "should act.", synonyms={**FLEET_SYNONYMS, "--agents-dir": "--agents-root"},
                                          checks_after_parse=True)
    parser.add_argument("command", nargs="?", choices=("status",),
                        help="status: print the daemon's heartbeat as YAML and exit 3 when it is stale")
    parser.add_argument("--fleet", help="Fleet name (default: $FLEET_MONITOR_FLEET)")
    parser.add_argument("--agents-root", type=Path,
                        help="Root holding skills/herdr and skills/decision-log (default: $AGENTS_HOME, else this "
                             "checkout when it holds them, else ~/.agents)")
    parser.add_argument("--launchd", action="store_true",
                        help="launchd plist only: log configuration-fatal errors but exit 0 to prevent restart")
    return parser


def main(argv: list[str], io: Io, max_ticks: int | None = None) -> int:
    """Run the daemon; preserve fatal diagnostics, with launchd-specific restart prevention (R-FLEET-122)."""
    parser = build_parser()
    args = cli_tolerance.parse(parser, argv)
    fatal_exit = 0 if args.launchd else ConfigFatal.exit_code
    default_fleet(parser, args, io.env, io.err, EXIT_ERROR if args.command == "status" else fatal_exit)
    cli_tolerance.arguments_checked()
    try:
        fleet = require_fleet(args.fleet, io.env)
    except FleetError as error:
        print(f"Error: {error}", file=io.err)
        return EXIT_ERROR if args.command == "status" else fatal_exit
    if args.command == "status":
        return print_status(fleet, io)
    if inside(io.env):
        print("Error: fleet-monitor cannot send from inside a herdr pane, which refuses --external-caller; "
              "run it as a service or outside herdr", file=io.err)
        return fatal_exit
    try:
        serve(build_daemon(fleet, io, args.agents_root), max_ticks)
    except FleetError as error:
        print(f"Error: {error}", file=io.err)
        return fatal_exit if error.exit_code == ConfigFatal.exit_code else error.exit_code
    except OSError as error:
        print(f"Error: {error}", file=io.err)
        return EXIT_ERROR
    return 0


def print_status(fleet: str, io: Io) -> int:
    """Print `fleet-monitor status` YAML; exit 0 when fresh, 3 when stale, and 1 on a bad policy."""
    daemon_unit = units.daemon_state(io.system, io.units, fleet) if io.system == "Darwin" else None
    try:
        report, code = status.status(fleet, io.env, io.home, io.now(), io.notify_host or notify.real_host(io.env),
                                     herdr_unit=units.herdr_unit_info(io.system, io.units),
                                     daemon_check=units.daemon_check_note(io.system, daemon_unit))
    except FleetError as error:
        print(f"Error: {error}", file=io.err)
        return EXIT_ERROR
    io.out.write(dump_yaml(report))
    return code
