#!/usr/bin/env python3
"""Plan and install the external skills an untracked configuration file adds.

Both installers run this helper so the rules live in one place; see
docs/specs/external-skills.md. It is standard library only and reads the
configuration with the YAML subset parser in .ci_scripts/agent_front_matter.py.

Commands:

  plan          Print the plan, one tab-separated action per line:
                  warn<TAB>message      something the user should know
                  note<TAB>message      information, such as a source that moved to new commits
                  error<TAB>message     a configuration error; nothing is installed
                  skip<TAB>name<TAB>reason  another tool manages this link; leave it
                  keep<TAB>name<TAB>path    another tool's link to a configured skill;
                                            tools link it, and it is never removed
                  ok<TAB>name<TAB>path  skills/<name> already links path
                  link<TAB>name<TAB>path    link skills/<name> to path
                  copy<TAB>name<TAB>path    copy path to skills/<name>, renamed
                  leftover<TAB>name     skills/<name> holds, or will hold, only stray
                                        files: no skill, and nothing to report
                  remove<TAB>name<TAB>kind  remove the installer-made link or copy
                  problem<TAB>message   a private skill that is skipped; others go on
                  hold<TAB>name         the private version of this tracked skill has
                                        a problem; keep its existing private links
                  unplanned             private skills could not be planned at all;
                                        keep every existing private link
                  lib-link<TAB>link<TAB>target  link skills/_lib beside private
                                        skills or merged copies, replacing at most
                                        a link whose target is gone
                  override<TAB>name<TAB>path  link tools to private-skills/<name>
                  extend<TAB>name<TAB>path    build the merged copy at path and
                                              link tools to it
                  cache-remove<TAB>name<TAB>path  delete a stale merged copy
                  xorc-dir<TAB>path             Xorc's native skills root
                  xorc-ok<TAB>name<TAB>target   the Xorc link is in place
                  xorc-link<TAB>name<TAB>target link <xorc-dir>/<name> to target
                  xorc-remove<TAB>name<TAB>target  remove the installer-made link
                A copy line also refreshes an existing copy, so no remove line
                precedes it. Exit status 2 means errors; private skills are then
                still planned, unless the plan says unplanned, and external
                skills stay as they are. --fetch first clones or updates the repository of
                each `url:` source, and a failure there is a warning; without it nothing
                touches the network. Names are valid skill names, and any
                character that could split a line is escaped. --record first
                records the planned entries in the managed block, so that they
                stay the installer's when it is interrupted. With --no-xorc the plan
                has no xorc lines; without Xorc's configuration folder neither.
                See docs/specs/private-forks.md for private skills.
  copy NAME SOURCE
                Copy SOURCE to skills/NAME, set its SKILL.md name to NAME, and
                mark the copy as installer-made. The copy is built under
                .cache/ and swapped in only once complete, so a failure
                leaves any earlier copy in place. Exit status 1 on failure.
  remove NAME   Delete the installer-made copy skills/NAME without following
                links inside it. Exit status 1 when it is not such a copy, or
                was changed since it was installed; copy refuses that too.
  make-way NAME Move skills/NAME, a folder with nothing but stray files, to
                .cache/kept-files/ so that a link can take its place. Exit
                status 1 when it holds anything else.
  build NAME    Build the merged copy .cache/private-skills/NAME from the tracked
                skill and private-skills/NAME/SKILL.addendum.md. Exit status 1 on
                failure, leaving any earlier copy in place.
  remove-cache NAME
                Delete the generated copy .cache/private-skills/NAME. Exit status
                1 when it is not such a copy.
  write-block NAME...
                Record these skills/ entries as installed by this checkout in the
                managed block of .git/info/exclude, with the links other tools
                manage, and drop an earlier installer's blocks. Exit status 1
                when the file cannot be written.
                Give names after --, here and for the commands above.
  refresh-block Like write-block for the entries already recorded as installed.
"""

from __future__ import annotations

import argparse
import importlib
import os
import re
import subprocess
import sys
from collections.abc import Collection
from dataclasses import dataclass, field
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
CONFIG_NAME = "external-skills.yaml"
SCHEMA = 1
TOP_KEYS = ("schema", "sources", "clone_dir")
SOURCE_KEYS = ("name", "path", "url", "ref", "subdir", "prefix", "exclude")
URL_ONLY_KEYS = ("ref", "subdir")
# Characters that would split or forge a line of the plan or of the exclude file, or that cannot be printed.
UNSAFE = re.compile("[\x00-\x1f\x7f-\x9f\u2028\u2029\ud800-\udfff]")


def load_ci_module(name: str):
    """Import a module from .ci_scripts/, which is not a package."""
    if str(REPO_ROOT / ".ci_scripts") not in sys.path:
        sys.path.insert(0, str(REPO_ROOT / ".ci_scripts"))
    return importlib.import_module(name)


front_matter = load_ci_module("agent_front_matter")
tracked_skills = load_ci_module("tracked_skills")
list_entries = tracked_skills.list_entries
if str(REPO_ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "scripts"))
private_skills = importlib.import_module("private_skills")
git_sources = importlib.import_module("git_sources")
exclude_block = importlib.import_module("exclude_block")
skill_copies = importlib.import_module("skill_copies")
is_link, link_target = private_skills.is_link, private_skills.link_target


class ConfigError(Exception):
    """Problems in the configuration file; each line of the message is one problem.

    sources holds the entries that are valid by themselves.
    """

    def __init__(self, message: str, sources: list[Source] | None = None) -> None:
        super().__init__(message)
        self.sources = sources or []


def plan_line(*fields: object) -> str:
    """Return one line of the plan. Escaping keeps a name or message from adding fields or lines to it."""
    return "\t".join(UNSAFE.sub(lambda match: match.group().encode("unicode_escape").decode(), str(value))
                     for value in fields)


@dataclass(frozen=True)
class Source:
    """One validated source from the configuration.

    A `url:` source has its repository's URL, its ref, and the folder of its clone; its path is the
    folder inside that clone that holds the skills.
    """

    name: str
    path: Path
    prefix: str
    exclude: frozenset[str]
    url: str = ""
    ref: str = ""
    clone: Path | None = None


def config_candidates(repo: Path) -> list[Path]:
    """Return the configuration paths in precedence order."""
    xdg = os.environ.get("XDG_CONFIG_HOME", "").strip()
    base = Path(xdg) if xdg else Path.home() / ".config"
    return [base / "dotagents" / CONFIG_NAME, repo / CONFIG_NAME]


def find_config(repo: Path, warnings: list[str]) -> Path | None:
    """Return the configuration file in use, warning when a second one is ignored."""
    existing = [path for path in config_candidates(repo) if path.is_file()]
    if len(existing) > 1:
        warnings.append(f"{existing[1]} is ignored because {existing[0]} exists")
    return existing[0] if existing else None


def expand_path(raw: str, config_path: Path) -> Path:
    """Expand ~ and environment variables; resolve a relative path against the config's folder."""
    path = Path(os.path.expanduser(os.path.expandvars(raw)))
    return path if path.is_absolute() else config_path.parent / path


def is_string_list(value: object) -> bool:
    """Return whether value is a list of nonempty strings."""
    return isinstance(value, list) and all(isinstance(item, str) and item for item in value)


def source_errors(entry: dict, where: str) -> list[str]:
    """Return every problem with one source mapping."""
    errors = [f"{where}: unknown key '{key}'" for key in entry if key not in SOURCE_KEYS]
    name = entry.get("name")
    if not isinstance(name, str) or not name:
        errors.append(f"{where}: 'name' is required and must be a string")
    has_path, has_url = "path" in entry, "url" in entry
    if has_path == has_url:
        errors.append(f"{where}: give exactly one of 'path' or 'url'")
    elif has_url:
        errors.extend(git_sources.url_source_errors(entry, where))
    elif not isinstance(entry["path"], str) or not entry["path"]:
        errors.append(f"{where}: 'path' must be a string")
    else:
        errors.extend(f"{where}: '{key}' applies to 'url' sources only" for key in URL_ONLY_KEYS if key in entry)
    if "prefix" in entry and (not isinstance(entry["prefix"], str) or not entry["prefix"]):
        errors.append(f"{where}: 'prefix' must be a string")
    if "exclude" in entry and not is_string_list(entry["exclude"]):
        errors.append(f"{where}: 'exclude' must be a list of skill names")
    return errors


def make_source(entry: dict, config_path: Path, clones: Path) -> Source:
    """Return the Source for a valid entry; a `url:` source's path is its subdir inside its clone."""
    prefix, exclude = entry.get("prefix", ""), frozenset(entry.get("exclude", []))
    if "url" not in entry:
        return Source(entry["name"], expand_path(entry["path"], config_path), prefix, exclude)
    clone = clones / entry["name"]
    return Source(entry["name"], clone / entry.get("subdir", ""), prefix, exclude, entry["url"],
                  entry.get("ref", ""), clone)


def parse_sources(data: dict, config_path: Path) -> list[Source]:
    """Validate the parsed configuration and return its sources, or raise ConfigError."""
    where = str(config_path)
    errors = [f"{where}: unknown key '{key}'" for key in data if key not in TOP_KEYS]
    if data.get("schema") != SCHEMA:
        errors.append(f"{where}: 'schema' must be {SCHEMA}")
    entries = data.get("sources")
    if not isinstance(entries, list):
        raise ConfigError("\n".join([*errors, f"{where}: 'sources' must be a list"]))

    sources: list[Source] = []
    seen: set[str] = set()
    clones = git_sources.clone_root(data, os.environ, lambda raw: expand_path(raw, config_path),
                                    where, errors)
    for index, entry in enumerate(entries, start=1):
        label = f"{where}: source {index}"
        if not isinstance(entry, dict):
            errors.append(f"{label}: must be a mapping with 'name' and 'path'")
            continue
        problems = source_errors(entry, label)
        name = entry.get("name")
        if isinstance(name, str) and name in seen:
            problems.append(f"{label}: duplicate name '{name}'")
        seen.add(name if isinstance(name, str) else "")
        errors.extend(problems)
        if not problems:
            sources.append(make_source(entry, config_path, clones))
    if errors:
        raise ConfigError("\n".join(errors), sources)
    return sources


def load_sources(config_path: Path) -> list[Source]:
    """Read, parse, and validate the configuration file."""
    try:
        text = config_path.read_text(encoding="utf-8")
        data = front_matter.parse_yaml_document(text, str(config_path))
    except (OSError, UnicodeDecodeError, front_matter.SourceError) as error:
        raise ConfigError(str(error)) from error
    return parse_sources(data, config_path)


def git_output(repo: Path, *args: str) -> str | None:
    """Run git in the repository and return its output, or None when git is unavailable or fails."""
    try:
        result = subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True, text=True)
    except (OSError, subprocess.CalledProcessError):
        return None
    return result.stdout


def exclude_file(repo: Path) -> Path | None:
    """Return the repository's .git/info/exclude, also for a worktree, or None outside a clone."""
    output = git_output(repo, "rev-parse", "--git-path", "info/exclude")
    if output and output.strip():
        return repo / output.strip()
    if (repo / ".git").is_dir():
        return repo / ".git" / "info" / "exclude"
    return None


def read_managed(repo: Path, exclude_path: Path | None, warnings: list[str],
                 tracked: Collection[str] = ()) -> list[str]:
    """Return the untracked skills/ entries of this checkout that the installer made.

    They are the entries the managed block records for this checkout. A link whose target is no
    longer a recorded one was replaced by someone else, so it is not listed. A link to the private
    folder of its own name needs no record. Without a section for this checkout, the clone may have
    been moved, so the links that a checkout which no longer exists recorded count as well. A copy
    nobody recorded counts only while its name and contents are the ones it was installed with; any
    other may be the user's, whatever its marker says, so it is reported and left alone.
    """
    if exclude_path is None:
        return []
    block = exclude_block.parse(exclude_block.read_text(exclude_path), warnings)
    checkout = os.path.realpath(repo)
    section = block.sections.get(checkout, exclude_block.Section())
    moved = {} if checkout in block.sections else exclude_block.vanished_targets(block)
    skills_dir = repo / "skills"
    managed = []
    for name, targets in section.installed.items():
        path = skills_dir / name
        if UNSAFE.search(name):
            continue
        if not is_link(path) or link_target(path) in targets.split("\n"):
            managed.append(name)
    for entry in list_entries(skills_dir) if skills_dir.is_dir() else ():
        name = entry.name
        if name in managed or name in tracked or UNSAFE.search(name):
            continue
        kind, targets = skill_copies.entry_kind(entry), moved.get(name, set())
        if kind == "link" and link_target(entry) in private_skills.own_targets(repo, name) | targets:
            managed.append(name)
        elif kind == "copy" and skill_copies.is_untouched(entry):
            managed.append(name)
        elif kind == "copy":
            warnings.append(f"{entry} looks like an installer-made copy but is not recorded as one; left in place."
                            f" Delete it, or delete its {skill_copies.COPY_MARKER} to keep it as your own")
    return managed


@dataclass
class Planner:
    """Resolve names and decide each action, starting from the current skills/ contents."""

    skills_dir: Path
    warnings: list[str]
    taken: dict[str, Path]
    desired: dict[str, tuple[str, Path]]
    foreign: frozenset[str] = frozenset()
    kept: set[str] = field(default_factory=set)

    def claim(self, source: Source, skill: Path) -> None:
        """Give the skill its own name, its prefixed name when that is taken, or warn and skip it."""
        name = skill.name
        if UNSAFE.search(str(skill)):
            self.warnings.append(f"source {source.name}: skipped {skill}; its path has a control character or"
                                 " cannot be decoded")
            return
        if name in self.foreign and os.path.realpath(self.taken[name]) == os.path.realpath(skill):
            # Someone else linked this very skill: use the link, but never claim it as the installer's.
            self.kept.add(name)
            return
        final = name if name not in self.taken else source.prefix + name
        if not tracked_skills.SKILL_NAME.fullmatch(final):
            self.warnings.append(f"source {source.name}: skipped {skill}; {final} is not a valid skill name"
                                 " (lowercase letters, digits, and single hyphens)")
            return
        if name not in self.taken:
            self.taken[name] = skill
            self.desired[name] = ("link", skill)
            return
        owner = self.taken[name]
        if not source.prefix:
            self.warnings.append(f"source {source.name}: skipped {skill}; the name {name} is taken by {owner}")
            return
        renamed = source.prefix + name
        if renamed in self.taken:
            self.warnings.append(f"source {source.name}: skipped {skill}; the name {name} is taken by {owner}"
                                 f" and {renamed} by {self.taken[renamed]}")
            return
        self.taken[renamed] = skill
        self.desired[renamed] = ("copy", skill)

    def add_source(self, source: Source, skip: frozenset[str] = frozenset()) -> None:
        """Claim a name for each skill in the source, except excluded names and those in skip."""
        if not source.path.is_dir():
            if source.clone is None or source.clone.is_dir():
                self.warnings.append(f"source {source.name}: {source.path} is not a folder; skipped")
            return
        if source.clone is not None and not git_sources.inside(source.path, source.clone):
            self.warnings.append(f"source {source.name}: {source.path} leads outside its clone; skipped")
            return
        for skill in list_entries(source.path):
            if source.clone is not None and not git_sources.inside(skill, source.clone):
                self.warnings.append(f"source {source.name}: skipped {skill}; it leads outside the clone")
                continue
            try:
                wanted = (skill / "SKILL.md").is_file() and skill.name not in source.exclude and skill.name not in skip
            except OSError as error:
                self.warnings.append(f"source {source.name}: skipped {skill}: {error}")
                continue
            if wanted:
                self.claim(source, skill)


def with_private_source(repo: Path, sources: list[Source]) -> list[Source]:
    """Put the private-skills source first: the implicit one, or a configured source of that name."""
    configured = [source for source in sources if source.name == private_skills.PRIVATE_DIR]
    others = [source for source in sources if source.name != private_skills.PRIVATE_DIR]
    if configured:
        return configured + others
    folder = repo / private_skills.PRIVATE_DIR
    if folder.is_dir():
        return [Source(private_skills.PRIVATE_DIR, folder, "", frozenset()), *others]
    return others


def private_plan(repo: Path, sources: list[Source], tracked: set[str]) -> private_skills.PrivatePlan:
    """Return the overrides and addenda of the private-skills source.

    A prefixed source has none, and neither has one configured with a folder other than this
    repository's private-skills/, because only checked-in content may replace a tracked skill.
    """
    source = next((source for source in sources if source.name == private_skills.PRIVATE_DIR), None)
    folder = repo / private_skills.PRIVATE_DIR
    if source is None or source.prefix or not folder.is_dir() or source.path.resolve() != folder.resolve():
        return private_skills.PrivatePlan()
    return private_skills.plan_private(repo, source.path, tracked, source.exclude)


def foreign_links(repo: Path) -> dict[str, str]:
    """Return each skills/ link that dangles, loops, or resolves outside the repository, with the reason."""
    skills_dir = repo / "skills"
    root = Path(os.path.realpath(repo))
    reasons: dict[str, str] = {}
    for entry in list_entries(skills_dir) if skills_dir.is_dir() else ():
        if not is_link(entry):
            continue
        if not os.path.exists(entry):
            reasons[entry.name] = "dangling link"
        elif not Path(os.path.realpath(entry)).is_relative_to(root):
            has_skill = (entry / "SKILL.md").is_file()
            reasons[entry.name] = "external link" if has_skill else "external link without SKILL.md"
    return reasons


def skip_lines(repo: Path, managed: list[str], kept: set[str]) -> list[str]:
    """Return a skip line for each link another tool manages that no configured source names."""
    return [plan_line("skip", name, f"{reason} -> {os.readlink(repo / 'skills' / name)}")
            for name, reason in foreign_links(repo).items() if name not in managed and name not in kept]


def recorded_entries(skills_dir: Path, managed: list[str], tracked: set[str], taken: dict[str, Path],
                     warnings: list[str]) -> dict[str, str]:
    """Return the recorded entries that are still the installer's, with each one's kind."""
    installed: dict[str, str] = {}
    for name in managed:
        path = skills_dir / name
        kind = skill_copies.entry_kind(path)
        if name in tracked:
            warnings.append(f"{path} is tracked by git; left in place and dropped from the managed block")
        elif kind == "other":
            warnings.append(f"{path} is no longer an installer-made link or copy; left in place and dropped"
                            " from the managed block")
            taken.setdefault(name, path)
        elif kind == "copy" and not skill_copies.is_untouched(path):
            warnings.append(f"{path} was changed since it was installed; left in place and dropped from the managed"
                            " block. Delete it to get a fresh copy")
            taken.setdefault(name, path)
        elif kind != "missing":
            installed[name] = kind
    return installed


def plan_actions(skills_dir: Path, sources: list[Source], managed: list[str], tracked: set[str],
                 warnings: list[str], *, private: frozenset[str] = frozenset()) -> list[tuple[str, str, str]]:
    """Return the remove, keep, ok, link, and copy actions that bring skills/ in line with the sources."""
    taken = {name: skills_dir / name for name in sorted(tracked)}
    if skills_dir.is_dir():
        for entry in list_entries(skills_dir):
            if entry.name not in managed and not private_skills.is_leftover(entry):
                taken.setdefault(entry.name, entry)
    installed = recorded_entries(skills_dir, managed, tracked, taken, warnings)
    foreign = frozenset(foreign_links(skills_dir.parent)) - frozenset(managed) - tracked
    planner = Planner(skills_dir, warnings, taken, {}, foreign)
    for source in sources:
        planner.add_source(source, private if source.name == private_skills.PRIVATE_DIR else frozenset())

    actions = [("remove", name, kind) for name, kind in installed.items() if name not in planner.desired]
    actions += [("keep", name, str(taken[name])) for name in sorted(planner.kept)]
    for name, (kind, skill) in planner.desired.items():
        current = installed.get(name)
        if kind == "link" and current == "link" and os.path.realpath(skills_dir / name) == os.path.realpath(skill):
            actions.append(("ok", name, str(skill)))
            continue
        if current and not (kind == "copy" and current == "copy"):
            actions.append(("remove", name, current))
        actions.append((kind, name, str(skill)))
    return actions


def leftover_lines(skills_dir: Path, actions: list[tuple[str, str, str]]) -> list[str]:
    """Return a leftover line for each skills/ folder that holds, or will hold, only stray files."""
    made = {name for action, name, _ in actions if action != "remove"}
    removed = {name for action, name, kind in actions
               if action == "remove" and kind == "copy" and private_skills.contents(skills_dir / name)[0]}
    found = {entry.name for entry in list_entries(skills_dir) if private_skills.is_leftover(entry)}
    return [plan_line("leftover", name) for name in sorted((removed | found) - made)]


def private_lines(repo: Path, plan: private_skills.PrivatePlan, xorc: Path | None,
                  warnings: list[str]) -> list[str]:
    """Return the problem, hold, lib-link, override, extend, cache-remove, and xorc lines of the plan."""
    lines = [plan_line("problem", problem) for problem in plan.problems]
    lines += [plan_line("hold", name) for name in sorted(plan.held)]
    lines += [plan_line("lib-link", link, target)
              for link, target in private_skills.library_links(repo, bool(plan.extends))]
    lines += [plan_line("override", name, path) for name, path in plan.overrides.items()]
    lines += [plan_line("extend", name, private_skills.cache_path(repo, name)) for name in plan.extends]
    lines += [plan_line("cache-remove", path.name, path)
              for path in private_skills.stale_copies(repo, set(plan.extends) | plan.held, warnings)]
    if xorc is not None and xorc.is_dir():
        root = xorc / "skills"
        lines.append(plan_line("xorc-dir", root))
        lines += [plan_line(*action)
                  for action in private_skills.plan_xorc(root, repo, plan.targets(repo), plan.held, warnings)]
    return lines


def configured_sources(repo: Path, warnings: list[str]) -> tuple[Path | None, list[Source], list[str]]:
    """Return the configuration file in use, its sources, and its errors.

    With errors, only a valid private-skills entry is left, because it can exclude private skills.
    """
    config_path = find_config(repo, warnings)
    if config_path is None:
        return None, [], []
    try:
        return config_path, load_sources(config_path), []
    except ConfigError as error:
        private = [source for source in error.sources if source.name == private_skills.PRIVATE_DIR]
        return config_path, private, str(error).splitlines()


def without_removals(actions: list[tuple[str, str, str]]) -> list[tuple[str, str, str]]:
    """Drop every removal that does not make way for a new entry."""
    replaced = {name for action, name, _ in actions if action != "remove"}
    return [action for action in actions if action[0] != "remove" or action[1] in replaced]


def build_plan(repo: Path, xorc: Path | None = None, fetch: bool = False) -> tuple[list[str], int]:
    """Return the plan's output lines and the exit status for the plan command.

    xorc is Xorc's configuration folder, or None to leave Xorc's native skills root alone. With an
    invalid configuration the private skills, which need none, are still planned, and the external
    entries stay as they are. An unplanned line says that nothing was decided about private skills.
    """
    warnings: list[str] = []
    notes: list[str] = []
    warnings += [f"an interrupted install left an earlier copy in {path}; delete it if you do not need it"
                 for path in private_skills.interrupted_copies(repo)]
    exclude_path = exclude_file(repo)
    tracked = tracked_skills.tracked_names(repo / "skills")
    managed = read_managed(repo, exclude_path, warnings, tracked or ())
    config_path, sources, errors = configured_sources(repo, warnings)
    sources = with_private_source(repo, sources)
    if tracked is None or exclude_path is None:
        skipped = skip_lines(repo, managed, set())
        if config_path is None and not sources and not managed:
            return [plan_line("warn", line) for line in warnings] + skipped, 0
        errors = errors or [f"{repo} is not a git clone git can read, so external skills cannot be kept out of git"]
        return skipped + [plan_line("error", line) for line in errors] + ["unplanned"], 2
    git_sources.update_clones([] if errors else sources, warnings, notes, fetch)
    private = private_plan(repo, sources, tracked)
    warnings.extend(private.warnings)
    actions = plan_actions(repo / "skills", sources, managed, tracked, warnings, private=frozenset(private.handled))
    if errors:
        actions = without_removals(actions)
    kept = {name for action, name, _ in actions if action == "keep"} | set(private.targets(repo))
    extra = private_lines(repo, private, xorc, warnings)
    planned = [plan_line(*action) for action in actions] + leftover_lines(repo / "skills", actions)
    return ([plan_line("warn", line) for line in warnings] + [plan_line("note", line) for line in notes]
            + skip_lines(repo, managed, kept)
            + [plan_line("error", line) for line in errors]
            + planned + extra), 2 if errors else 0


def planned_entries(skills_dir: Path, lines: list[str]) -> dict[str, str]:
    """Return every entry that carrying out the plan makes or removes, with each link's targets.

    Recorded before the installer acts, they stay the installer's when it is interrupted.
    """
    entries: dict[str, str] = {}
    for action, name, value in (line.split("\t") for line in lines if line.count("\t") == 2):
        targets = [entries[name]] if entries.get(name) else []
        if action in ("ok", "remove") and is_link(skills_dir / name):
            targets.append(link_target(skills_dir / name))
        elif action == "link":
            targets.append(value)
        elif action not in ("ok", "remove", "copy"):
            continue
        entries[name] = "\n".join(dict.fromkeys(targets))
    return entries


def record_plan(repo: Path, lines: list[str]) -> list[str]:
    """Record the planned entries in the managed block; return the plan with a warning when that fails."""
    if not any(line.startswith(("link\t", "copy\t")) for line in lines):
        return lines
    try:
        _, _, warnings = update_block(repo, planned_entries(repo / "skills", lines))
    except OSError as error:
        return [plan_line("warn", f"could not record external skills before installing them: {error}"), *lines]
    return [line for line in (plan_line("warn", warning) for warning in warnings) if line not in lines] + lines


def update_block(repo: Path, installed: dict[str, str], dry_run: bool = False) -> tuple[Path, bool, list[str]]:
    """Rewrite this checkout's part of the managed block; return the file, whether it changed, and warnings."""
    exclude_path = exclude_file(repo)
    if exclude_path is None:
        raise OSError(f"{repo} is not a git clone")
    tracked = tracked_skills.tracked_names(repo / "skills") or set()
    others = [name for name in foreign_links(repo)
              if name not in installed and name not in tracked and not UNSAFE.search(name)]
    text = exclude_block.read_text(exclude_path)
    warnings: list[str] = []
    section = exclude_block.Section(installed, others, private_skills.has_library_link(repo))
    updated = exclude_block.updated_text(text, os.path.realpath(repo), section, warnings)
    if updated != text and not dry_run:
        exclude_block.write_text(exclude_path, updated)
    return exclude_path, updated != text, warnings


def write_block(repo: Path, names: list[str], dry_run: bool = False) -> int:
    """Rewrite this checkout's part of the managed block; return the exit status."""
    if not names and exclude_file(repo) is None:
        return 0
    skills_dir = repo / "skills"
    installed = {name: link_target(skills_dir / name) if is_link(skills_dir / name) else "" for name in names
                 if not private_skills.is_leftover(skills_dir / name)}
    try:
        exclude_path, changed, warnings = update_block(repo, installed, dry_run)
    except OSError as error:
        print(f"error: cannot record external skills: {error}", file=sys.stderr)
        return 1
    for warning in warnings:
        print(f"warning: {warning}", file=sys.stderr)
    if changed:
        print(f"{'would update' if dry_run else 'updated'} the managed block in {exclude_path}")
    return 0


def main(argv: list[str] | None = None) -> int:
    """Run one command; see the module docstring for each command's output and exit status."""
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--repo", type=Path, default=REPO_ROOT, help="repository root (default: this clone)")
    commands = parser.add_subparsers(dest="command", required=True)
    plan = commands.add_parser("plan", help="print the plan")
    plan.add_argument("--no-xorc", action="store_true", help="leave Xorc's native skills root alone")
    plan.add_argument("--fetch", action="store_true", help="clone or update the repositories of 'url' sources")
    plan.add_argument("--record", action="store_true", help="record the planned entries in the managed block")
    build = commands.add_parser("build", help="build a merged copy")
    build.add_argument("name")
    cache = commands.add_parser("remove-cache", help="delete a generated merged copy")
    cache.add_argument("name")
    copy = commands.add_parser("copy", help="install a renamed copy")
    copy.add_argument("name")
    copy.add_argument("source", type=Path)
    remove = commands.add_parser("remove", help="delete an installer-made copy")
    remove.add_argument("name")
    way = commands.add_parser("make-way", help="move stray files out of the place of a new link")
    way.add_argument("name")
    block = commands.add_parser("write-block", help="rewrite the managed block")
    block.add_argument("names", nargs="*")
    block.add_argument("--dry-run", action="store_true", help="say whether the block would change")
    refresh = commands.add_parser("refresh-block", help="update the block for links other tools manage")
    refresh.add_argument("--dry-run", action="store_true", help="say whether the block would change")
    args = parser.parse_args(argv)

    # Not resolved: links must name the path the installer runs from, so a later install knows them as its own.
    repo = Path(os.path.abspath(args.repo))
    if args.command == "plan":
        lines, status = build_plan(repo, None if args.no_xorc else private_skills.xorc_config_dir(dict(os.environ)),
                                   args.fetch)
        for line in record_plan(repo, lines) if args.record and not status else lines:
            print(line)
        return status
    try:
        if args.command == "copy":
            skill_copies.install_copy(repo / "skills", args.name, args.source)
            return 0
        if args.command == "remove":
            skill_copies.remove_copy(repo / "skills", args.name)
            return 0
        if args.command == "make-way":
            skill_copies.make_way(repo / "skills", args.name)
            return 0
        if args.command == "build":
            private_skills.build_merged(repo, args.name)
            return 0
        if args.command == "remove-cache":
            private_skills.remove_copy(repo, args.name)
            return 0
    except (skill_copies.CopyError, private_skills.BuildError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    names = args.names if args.command == "write-block" else read_managed(
        repo, exclude_file(repo), [], tracked_skills.tracked_names(repo / "skills") or ())
    return write_block(repo, names, args.dry_run)


if __name__ == "__main__":
    sys.exit(main())
