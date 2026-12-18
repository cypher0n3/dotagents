"""Run every check, collect every error, and print them all at the end, standard library only.

docs/draft_specs/meta-repos.md (Reporting Every Error) describes the contract, and
skills/agent-fleet/references/check-report-usage.md tells agents how to use it.
"""

from __future__ import annotations

from .collector import SUMMARY, UNNAMED, Collector
from .runner import DEFAULT_TIMEOUT, main, parse_checks, run_check, run_command

__all__ = ["DEFAULT_TIMEOUT", "SUMMARY", "UNNAMED", "Collector", "main", "parse_checks", "run_check", "run_command"]
