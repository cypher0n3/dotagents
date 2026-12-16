#!/usr/bin/env python3
"""Create private-skills/<name>/SKILL.md from the shipped skeleton.

`just private-skill-new <name>` runs this; see docs/specs/private-forks.md.
It writes only under private-skills/ and .ci_scripts/extra_python_roots, and
never overwrites an existing skill. Standard library only.
"""

from __future__ import annotations

import argparse
import importlib
import sys
from pathlib import Path
from typing import TextIO

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT / ".ci_scripts") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / ".ci_scripts"))
tracked_skills = importlib.import_module("tracked_skills")
TEMPLATE = Path("templates") / "private-fork" / "SKILL.md.tmpl"
EXTRA_ROOTS = Path(".ci_scripts") / "extra_python_roots"
PRIVATE_ROOT = "private-skills"
PLACEHOLDER_DESCRIPTION = "Replace this line with what the skill is for. Use this skill when it applies."
SMALL_WORDS = frozenset({"a", "an", "and", "as", "at", "but", "by", "for", "in", "of", "on", "or", "the", "to",
                         "with"})


class ScaffoldError(Exception):
    """A request the scaffold refuses, with nothing created."""


def title_for(name: str) -> str:
    """Return the skill name as a title-case heading."""
    words = name.split("-")
    return " ".join(word if index and word in SMALL_WORDS else word.capitalize()
                    for index, word in enumerate(words))


def render(template: str, name: str, description: str = PLACEHOLDER_DESCRIPTION) -> str:
    """Fill the skeleton's placeholders."""
    return (template.replace("{{name}}", name).replace("{{description}}", description)
            .replace("{{title}}", title_for(name)))


def ensure_extra_root(repo: Path) -> bool:
    """List private-skills in .ci_scripts/extra_python_roots; return whether the file changed."""
    path = repo / EXTRA_ROOTS
    text = path.read_text(encoding="utf-8") if path.is_file() else ""
    if any(line.split("#", 1)[0].strip() == PRIVATE_ROOT for line in text.splitlines()):
        return False
    if text and not text.endswith("\n"):
        text += "\n"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"{text}{PRIVATE_ROOT}\n", encoding="utf-8")
    return True


def create_skill(repo: Path, name: str, out: TextIO | None = None) -> Path:
    """Create the skill folder and its SKILL.md, reporting to out; raise ScaffoldError without creating anything."""
    out = out or sys.stdout
    if not tracked_skills.SKILL_NAME.fullmatch(name):
        raise ScaffoldError(f"'{name}' is not a valid skill name: use lowercase letters, digits, and single hyphens")
    folder = repo / PRIVATE_ROOT / name
    if folder.is_symlink() or (folder.exists() and (not folder.is_dir() or tracked_skills.list_entries(folder))):
        raise ScaffoldError(f"{folder} already exists; not overwritten")
    skills_root = repo / "skills"
    if skills_root.is_dir() and skills_root / name in tracked_skills.tracked_entries(skills_root):
        print(f"notice: skills/{name} is a tracked skill; private-skills/{name} will override it", file=out)
    template = (REPO_ROOT / TEMPLATE).read_text(encoding="utf-8")
    folder.mkdir(parents=True, exist_ok=True)
    skill_file = folder / "SKILL.md"
    skill_file.write_text(render(template, name), encoding="utf-8")
    if ensure_extra_root(repo):
        print(f"added {PRIVATE_ROOT} to {EXTRA_ROOTS}", file=out)
    print(f"created {skill_file}", file=out)
    print("Replace the placeholder description, then run `just install` and `just ci`.", file=out)
    return skill_file


def main(argv: list[str] | None = None) -> int:
    """Create the named private skill; return 1 with a message when it is refused or fails."""
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("name", help="the new skill's folder name")
    parser.add_argument("--repo", type=Path, default=REPO_ROOT, help="repository root (default: this clone)")
    args = parser.parse_args(argv)
    try:
        create_skill(args.repo.resolve(), args.name)
    except (ScaffoldError, OSError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
