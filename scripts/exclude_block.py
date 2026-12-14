#!/usr/bin/env python3
"""The managed block of .git/info/exclude that keeps untracked skills/ entries out of git status.

scripts/external_skills.py imports this module; see docs/draft_specs/external-skills.md,
"Git Hygiene". Every worktree of a clone shares the file, so the one block has sections per
checkout: the entries the installer made, and the links other tools manage. An installed link is
recorded with its target, so a link another tool later puts at the same name is never taken for
the installer's. Standard library only.
"""

from __future__ import annotations

import os
import re
import shutil
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

BLOCK_START = "# >>> dotagents external skills (managed by the installer; do not edit)"
BLOCK_END = "# <<< dotagents external skills"
INSTALLED_HEADER = "# installed in checkout: "
OTHERS_HEADER = "# managed by other tools in checkout: "
TARGET_PREFIX = "#   link target: "
ENTRY_PREFIX = "/skills/"
# The link to skills/_lib that the installer makes beside full private skills.
LIBRARY_ENTRY = "/private-skills/_lib"
# An earlier installer wrote one block per checkout with these markers, optionally followed by ": <path>".
LEGACY_START = "# >>> dotagents external skill links"
LEGACY_END = "# <<< dotagents external skill links"


@dataclass
class Section:
    """One checkout's entries; an installed name maps to its link target, or to "" for a copy.

    While an install replaces a link, the name has the old and the new target, one per line.
    """

    installed: dict[str, str] = field(default_factory=dict)
    others: list[str] = field(default_factory=list)
    library: bool = False


@dataclass
class Block:
    """The parsed file: the lines outside the block, its position, and its sections."""

    lines: list[str]
    position: int | None = None
    sections: dict[str, Section] = field(default_factory=dict)


def read_text(path: Path) -> str:
    """Return the file's text with every byte and line ending preserved; empty when it does not exist."""
    return path.read_bytes().decode("utf-8", "surrogateescape") if path.is_file() else ""


def write_text(path: Path, text: str) -> None:
    """Replace the file in one step, so an interrupted write never leaves half of it."""
    path = Path(os.path.realpath(path))
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, temporary = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        with os.fdopen(handle, "wb") as stream:
            stream.write(text.encode("utf-8", "surrogateescape"))
        if path.exists():
            shutil.copymode(path, temporary)
        else:
            os.chmod(temporary, 0o644)
        os.replace(temporary, path)
    except OSError:
        os.unlink(temporary)
        raise


def entry_line(name: str) -> str:
    """Return the ignore line for one name, with the characters git reads as a pattern escaped."""
    return ENTRY_PREFIX + re.sub(r"([\\*?\[ ])", r"\\\1", name)


def entry_name(line: str) -> str:
    """Return the name an ignore line stands for."""
    return re.sub(r"\\(.)", r"\1", line[len(ENTRY_PREFIX):])


def parse_sections(block: Block, lines: list[str]) -> None:
    """Fill the block's sections from the lines between its markers."""
    section = Section()
    name = ""
    in_installed = False
    for line in lines:
        if line.startswith(INSTALLED_HEADER):
            section = block.sections.setdefault(line[len(INSTALLED_HEADER):], Section())
            in_installed = True
        elif line.startswith(OTHERS_HEADER):
            section = block.sections.setdefault(line[len(OTHERS_HEADER):], Section())
            in_installed = False
        elif line.startswith(TARGET_PREFIX) and in_installed and name in section.installed:
            target = line[len(TARGET_PREFIX):]
            earlier = section.installed[name]
            section.installed[name] = f"{earlier}\n{target}" if earlier else target
        elif line == LIBRARY_ENTRY:
            section.library = True
        elif line.startswith(ENTRY_PREFIX) and line != ENTRY_PREFIX:
            name = entry_name(line)
            if in_installed:
                section.installed[name] = ""
            else:
                section.others.append(name)


def parse(text: str, warnings: list[str]) -> Block:
    """Split the file into the managed block and everything else.

    Without an end marker nothing shows where the block stops, so only the start marker and the
    section headers are dropped: every other line is kept, and no entry counts as installed.
    """
    lines = text.split("\n")
    if not lines[-1]:
        lines.pop()
    if BLOCK_START not in lines:
        return Block(lines)
    start = lines.index(BLOCK_START)
    if BLOCK_END not in lines[start + 1:]:
        warnings.append("the managed block in .git/info/exclude has no end marker; kept the lines after it")
        comments = (INSTALLED_HEADER, OTHERS_HEADER, TARGET_PREFIX)
        rest = [line for line in lines[start + 1:] if not line.startswith(comments)]
        return Block(lines[:start] + rest)
    end = lines.index(BLOCK_END, start + 1)
    block = Block(lines[:start] + lines[end + 1:], start)
    parse_sections(block, lines[start + 1:end])
    return block


def drop_legacy(block: Block, checkout: str, warnings: list[str]) -> None:
    """Remove the earlier installer's blocks of this checkout, of no checkout, and of missing checkouts.

    Another live checkout's block stays until that checkout installs again.
    """
    index = 0
    while index < len(block.lines):
        line = block.lines[index]
        suffix = line[len(LEGACY_START):]
        keyed = suffix.startswith(": ")
        ours = line.startswith(LEGACY_START) and (
            not suffix or (keyed and (suffix[2:] == checkout or not os.path.exists(suffix[2:]))))
        if not ours:
            index += 1
            continue
        stop = index + 1
        if LEGACY_END + suffix in block.lines[index:]:
            stop = block.lines.index(LEGACY_END + suffix, index) + 1
        else:
            warnings.append("an earlier git exclude block has no end marker; kept the lines after it")
        del block.lines[index:stop]
        if block.position is not None and block.position > index:
            block.position -= stop - index


def render(block: Block) -> str:
    """Return the file text; without any entry there is no block."""
    body: list[str] = []
    for checkout, section in sorted(block.sections.items()):
        if section.installed or section.library:
            body.append(INSTALLED_HEADER + checkout)
        if section.library:
            body.append(LIBRARY_ENTRY)
        for name, target in sorted(section.installed.items()):
            body.append(entry_line(name))
            body += [TARGET_PREFIX + line for line in target.split("\n") if line]
        if section.others:
            body += [OTHERS_HEADER + checkout, *(entry_line(name) for name in sorted(set(section.others)))]
    managed = [BLOCK_START, *body, BLOCK_END] if body else []
    position = len(block.lines) if block.position is None else block.position
    lines = [*block.lines[:position], *managed, *block.lines[position:]]
    return "\n".join(lines) + "\n" if lines else ""


def vanished_targets(block: Block) -> dict[str, set[str]]:
    """Return the link targets recorded for each name by checkouts that no longer exist.

    A clone that was moved or renamed finds its own links in such a section.
    """
    targets: dict[str, set[str]] = {}
    for checkout, section in block.sections.items():
        if not os.path.exists(checkout):
            for name, target in section.installed.items():
                targets.setdefault(name, set()).update(target.split("\n"))
    return targets


def updated_text(text: str, checkout: str, section: Section, warnings: list[str]) -> str:
    """Return the file text with this checkout's section replaced and missing checkouts' sections dropped."""
    block = parse(text, warnings)
    drop_legacy(block, checkout, warnings)
    block.sections = {path: entry for path, entry in block.sections.items()
                      if path != checkout and os.path.exists(path)}
    block.sections[checkout] = section
    updated = render(block)
    return text if updated.rstrip("\n") == text.rstrip("\n") else updated
