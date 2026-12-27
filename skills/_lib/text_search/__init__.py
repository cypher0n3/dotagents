"""rg-style text matching shared by the `list --search` options and fleet_search.py, standard library only.

docs/specs/fleet-search.md, is the contract; skills/agent-fleet/references/fleet-search-usage.md tells
agents how to use it.
"""

from __future__ import annotations

from .arguments import add_arguments, from_args
from .matcher import Line, Match, Matcher, Options, PatternError

__all__ = ["Line", "Match", "Matcher", "Options", "PatternError", "add_arguments", "from_args"]
