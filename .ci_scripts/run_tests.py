#!/usr/bin/env python3
"""Run the Python test modules in this directory in parallel, one `python3 -m unittest` process per module.

The PowerShell installer tests are left out; `just test-powershell` runs them.
The modules in REAL_HERDR_MODULES start a real herdr server. CI runs them in their own job, which has herdr, and
every other module in the main job, which does not. The main subset sets SUBSET_ENV, so a module that starts real
herdr without being listed fails there instead of skipping.
"""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from pathlib import Path

HERE = Path(__file__).resolve().parent
JOBS_ENV = "DOTAGENTS_TEST_JOBS"
SUBSET_ENV = "DOTAGENTS_TEST_SUBSET"
MAIN = "main"
REAL_HERDR = "real-herdr"
SUBSETS = ("all", MAIN, REAL_HERDR)
EXCLUDED_PREFIX = "test_install_powershell_"
# The modules whose tests start a real herdr server; see fleet_herdr_test_support.Session.
REAL_HERDR_MODULES = frozenset({
    "test_fleet_agent_claude",
    "test_fleet_agent_codex_quit",
    "test_fleet_agent_exit_prompt",
    "test_fleet_agent_exited",
    "test_fleet_agent_home_move",
    "test_fleet_agent_launch_session",
    "test_fleet_agent_matrix",
    "test_fleet_agent_polling",
    "test_fleet_agent_rest",
    "test_fleet_agent_run",
    "test_fleet_agent_runtime",
    "test_fleet_agent_send",
    "test_fleet_agent_stop_carry",
    "test_fleet_agent_trust",
    "test_fleet_trust_switch_run",
})
RAN = re.compile(r"^Ran (\d+) tests? in ", re.MULTILINE)
# unittest's closing line, such as "OK (skipped=2)" or "FAILED (failures=1, skipped=2)".
VERDICT = re.compile(r"^(?:OK|FAILED)(?: \((.*)\))?$", re.MULTILINE)
SKIPPED = re.compile(r"\bskipped=(\d+)")


@dataclass(frozen=True)
class Outcome:
    """One module's exit code, combined output, and wall time."""

    module: str
    code: int
    output: str
    seconds: float

    @property
    def tests(self) -> int:
        """Return the number of tests unittest reports it ran."""
        found = RAN.findall(self.output)
        return int(found[-1]) if found else 0

    @property
    def skipped(self) -> int:
        """Return the number of skipped tests from unittest's closing line."""
        verdicts = VERDICT.findall(self.output)
        found = SKIPPED.search(verdicts[-1]) if verdicts else None
        return int(found.group(1)) if found else 0


def discover(folder: Path) -> list[str]:
    """Return the test modules in folder, without the PowerShell installer tests."""
    return sorted(path.stem for path in folder.glob("test_*.py") if not path.name.startswith(EXCLUDED_PREFIX))


def partition(modules: list[str], real_herdr: frozenset[str]) -> dict[str, list[str]]:
    """Return each subset's modules. A listed real-herdr module that does not exist raises ValueError."""
    missing = sorted(real_herdr - set(modules))
    if missing:
        raise ValueError("REAL_HERDR_MODULES lists modules that do not exist: " + ", ".join(missing))
    return {
        "all": list(modules),
        MAIN: [module for module in modules if module not in real_herdr],
        REAL_HERDR: [module for module in modules if module in real_herdr],
    }


def schedule(modules: list[str], folder: Path, real_herdr: frozenset[str]) -> list[str]:
    """Order modules to start the slow real-herdr ones first, then the largest files, which run longest."""
    return sorted(modules, key=lambda module: (module not in real_herdr, -(folder / (module + ".py")).stat().st_size,
                                               module))


def usable_cpus() -> int:
    """Return the CPUs this process may use (affinity and quota aware where Python reports it), at least 1."""
    counter = getattr(os, "process_cpu_count", None)
    if counter is not None:
        return counter() or 1
    affinity = getattr(os, "sched_getaffinity", None)
    if affinity is not None:
        return len(affinity(0)) or 1
    return os.cpu_count() or 1


def job_count(env: dict[str, str]) -> int:
    """Return the worker count from JOBS_ENV, or the usable CPU count; anything but a positive integer is an error."""
    value = env.get(JOBS_ENV, "").strip()
    if not value:
        return usable_cpus()
    if not value.isdigit() or int(value) < 1:
        raise ValueError(f"{JOBS_ENV} must be a positive integer, not {value!r}")
    return int(value)


def run_module(module: str, folder: Path, env: dict[str, str]) -> Outcome:
    """Run one module in its own unittest process and return its outcome."""
    started = time.monotonic()
    result = subprocess.run([sys.executable, "-m", "unittest", module], cwd=folder, env=env, check=False,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors="replace")
    return Outcome(module, result.returncode, result.stdout, time.monotonic() - started)


def report(outcome: Outcome, out) -> None:
    """Print one line per module, and the whole output of a module that failed or skipped tests."""
    status = f"FAILED (exit {outcome.code})" if outcome.code else "ok"
    skipped = f", {outcome.skipped} skipped" if outcome.skipped else ""
    print(f"{status:<18} {outcome.seconds:7.1f}s  {outcome.module} ({outcome.tests} tests{skipped})", file=out,
          flush=True)
    if outcome.code or outcome.skipped:
        print(outcome.output.rstrip(), file=out, flush=True)


def summarize(outcomes: list[Outcome], seconds: float, out) -> int:
    """Print the totals and the failed modules; return 1 when any module failed, else 0."""
    failed = sorted(outcome.module for outcome in outcomes if outcome.code)
    tests = sum(outcome.tests for outcome in outcomes)
    skipped = sum(outcome.skipped for outcome in outcomes)
    print(f"\nRan {tests} tests in {len(outcomes)} modules in {seconds:.1f}s; {skipped} skipped, "
          f"{len(failed)} modules failed.", file=out, flush=True)
    for module in failed:
        print(f"FAILED: {module}", file=out, flush=True)
    return 1 if failed else 0


def run(modules: list[str], folder: Path, env: dict[str, str], jobs: int, out) -> int:
    """Run modules across jobs workers, report each as it ends, and return the exit code."""
    started = time.monotonic()
    outcomes = []
    with ThreadPoolExecutor(max_workers=jobs) as pool:
        futures = [pool.submit(run_module, module, folder, env) for module in modules]
        for future in as_completed(futures):
            outcomes.append(future.result())
            report(outcomes[-1], out)
    return summarize(outcomes, time.monotonic() - started, out)


def main(argv: list[str] | None = None, folder: Path = HERE) -> int:
    """Run the chosen subset of test modules and return 0 only when every module passed."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--subset", choices=SUBSETS, default="all",
                        help=f"all modules, the {MAIN} CI job's, or the {REAL_HERDR} CI job's (default: all)")
    options = parser.parse_args(argv)
    try:
        jobs = job_count(dict(os.environ))
        modules = partition(discover(folder), REAL_HERDR_MODULES)[options.subset]
    except ValueError as error:
        print(f"Error: {error}", file=sys.stderr)
        return 2
    print(f"Running {len(modules)} test modules ({options.subset}) with {jobs} workers.", flush=True)
    env = dict(os.environ, **{SUBSET_ENV: options.subset})
    return run(schedule(modules, folder, REAL_HERDR_MODULES), folder, env, jobs, sys.stdout)


if __name__ == "__main__":
    sys.exit(main())
