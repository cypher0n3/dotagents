"""Shared document-format help; each CLI owns its executable YAML example."""

from __future__ import annotations

import argparse
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .parser import TolerantParser

HEADING = "Input example (YAML):"


def add_input_help(parser: TolerantParser) -> None:
    """Append the input format and preserve the tool's block YAML and existing epilog."""
    if not parser.input_example or HEADING in (parser.epilog or ""):
        return
    shape = ("Map subcommand names to their options; nest mappings for nested subcommands."
             if parser.subcommands() else "This tool has no subcommands: give a mapping of options alone.")
    text = ("Input document format:\n"
            "Read YAML or JSON with --input FILE, --input - or a pipe.\n"
            f"{shape}\n"
            "Use option names without -- and positional argument names as keys.\n"
            "Use a list of operation mappings to repeat a command, in order.\n"
            "Every operation is checked before any runs.\n\n"
            f"{HEADING}\n{parser.input_example.strip()}\n")
    parser.epilog = (parser.epilog + "\n\n" if parser.epilog else "") + text
    parser.formatter_class = argparse.RawDescriptionHelpFormatter
