#!/usr/bin/env python3
"""Regenerate assets/timezone-codes.yaml from a local copy of CLDR's common/bcp47/timezone.xml.

Spec: docs/specs/work-log.md, Zone Codes. It reads no network: download the CLDR release and pass its
common/bcp47/timezone.xml, with the release's common/dtd/ folder where the file's DOCTYPE points.
"""

from __future__ import annotations

import html
import importlib
import re
import sys
from pathlib import Path

# Run as a script, this directory is not on the import path, so add it for work_log_lib.
if not __package__:
    sys.path.insert(0, str(Path(__file__).parent))

library = importlib.import_module("work_log_lib")
zones = importlib.import_module("work_log_lib.zones")
WorkLogError = importlib.import_module("work_log_lib.errors").WorkLogError
cli_tolerance = library.cli_tolerance
yaml_lite = library.yaml_lite

TOOL = yaml_lite.Tool("work-log", "refresh_timezone_codes.py")
INPUT_EXAMPLE = """path: "cldr-49/common/bcp47/timezone.xml"
"""
_TYPE = re.compile(r"<type\b([^>]*)/?>")
_ATTRIBUTE = re.compile(r'([A-Za-z_:][\w:.-]*)\s*=\s*"([^"]*)"')
_VERSION_ELEMENT = re.compile(r'<cldrVersion\s+version="([^"]+)"')
_DOCTYPE = re.compile(r'<!DOCTYPE\s+\w+\s+SYSTEM\s+"([^"]+)"')
_FIXED_VERSION = re.compile(r'<!ATTLIST\s+version\s+cldrVersion\s+CDATA\s+#FIXED\s+"([^"]+)"')


def read_cldr(path: Path) -> tuple[str, dict[str, str]]:
    """Return the CLDR version and a map from each IANA name and alias to its code, read from timezone.xml."""
    text = _read(path)
    table: dict[str, str] = {}
    for match in _TYPE.finditer(text):
        attributes = {name: html.unescape(value) for name, value in _ATTRIBUTE.findall(match.group(1))}
        code = attributes.get("name", "").lower()
        for name in attributes.get("alias", "").split():
            zones.check_code(name, code, path)
            if table.setdefault(name, code) != code:
                raise WorkLogError(f"{path}: {name} has two codes, {table[name]} and {code}")
    if not table:
        raise WorkLogError(f"{path} holds no time zone types; pass CLDR's common/bcp47/timezone.xml")
    return _version(path, text), dict(sorted(table.items()))


def _read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as error:
        raise WorkLogError(f"cannot read {path}: {error}") from error


def _version(path: Path, text: str) -> str:
    """Return the CLDR version the file names, else the one its DOCTYPE's DTD fixes."""
    element = _VERSION_ELEMENT.search(text)
    if element:
        return element.group(1)
    doctype = _DOCTYPE.search(text)
    dtd = path.parent / doctype.group(1) if doctype else None
    fixed = _FIXED_VERSION.search(_read(dtd)) if dtd is not None and dtd.is_file() else None
    if fixed is None:
        raise WorkLogError(f"cannot find the CLDR version of {path}: keep the release's common/dtd/ folder "
                           "where the DOCTYPE points")
    return fixed.group(1)


def build_parser() -> cli_tolerance.TolerantParser:
    """Return the parser of the refresh script."""
    parser = cli_tolerance.TolerantParser(
        prog="refresh_timezone_codes.py", input_example=INPUT_EXAMPLE,
        description="Regenerate the work log's time zone code table from CLDR's bcp47/timezone.xml.")
    parser.add_argument("path", type=Path, help="A local copy of CLDR's common/bcp47/timezone.xml")
    return parser


def main(argv: list[str] | None = None, table: Path = zones.TABLE_PATH) -> int:
    """Write the table at table from the file argv names; return the exit code."""
    args = cli_tolerance.parse(build_parser(), argv)
    try:
        version, found = read_cldr(args.path)
        library.locked_file.write_text_atomic(
            table, yaml_lite.dumps_stamped({"cldr_version": version, "zones": found}, TOOL))
    except (WorkLogError, OSError) as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1
    print(yaml_lite.dumps({"file": str(table), "cldr_version": version, "zones": len(found)}), end="")
    return 0


if __name__ == "__main__":
    sys.exit(cli_tolerance.run_with_input(main, sys.argv[1:]))
