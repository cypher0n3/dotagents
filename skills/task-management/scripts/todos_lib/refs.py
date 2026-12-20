"""Refs: parsing, kind and tracker resolution, inheritance, matching, and links (spec: task-management.md, Refs)."""

from __future__ import annotations

import argparse
import json
import re
from dataclasses import dataclass
from typing import Any, TextIO

from . import cli_tolerance
from .ref_config import Settings

REF_KEYS = ("kind", "tracker", "id", "url")
_FORGE_ID = re.compile(r"^(?P<repo>[\w.-]+(?:/[\w.-]+)+)#(?P<number>\d+)$")
_JIRA_ID = re.compile(r"^[A-Z][A-Z0-9]+-\d+$")
_CANDIDATE_TYPES = {"forge": ("github", "gitlab"), "jira": ("jira",)}


@dataclass
class Spec:
    """A query over refs: a kind, an optional tracker, and an exact ID, an ID prefix, or any ID."""
    kind: str
    tracker: str | None = None
    id: str | None = None
    prefix: bool = False

    def text(self) -> str:
        head = f"{self.kind}@{self.tracker}" if self.tracker else self.kind
        return head if self.id is None else f"{head}:{self.id}{'*' if self.prefix else ''}"


def _split(text: str) -> tuple[str, str | None, str | None]:
    """Split KIND[@TRACKER][:ID] into its parts; ID is None when there is no colon."""
    head, sep, ref_id = text.partition(":")
    kind, at, tracker = head.partition("@")
    return kind.strip(), (tracker.strip() if at else None), (ref_id.strip() if sep else None)


def parse_ref(text: str) -> dict[str, str]:
    """Return the ref mapping a short form or JSON mapping text gives; the argparse type of the ref switches."""
    if text.lstrip().startswith("{"):
        return _mapping(text)
    kind, tracker, ref_id = _split(text)
    if not kind or not ref_id or (tracker is not None and not tracker):
        raise argparse.ArgumentTypeError(f"invalid ref '{text}', expected KIND:ID or KIND@TRACKER:ID")
    ref = {"kind": kind, "id": ref_id}
    if tracker:
        ref["tracker"] = tracker
    return ref


def _mapping(text: str) -> dict[str, str]:
    """Return the ref a JSON mapping gives, refusing a missing or unknown key or a value that is not text."""
    try:
        value = json.loads(text)
    except ValueError as error:
        raise argparse.ArgumentTypeError(f"invalid ref mapping '{text}': {error}") from error
    if not isinstance(value, dict) or not {"kind", "id"} <= set(value) or not set(value) <= set(REF_KEYS):
        raise argparse.ArgumentTypeError(f"invalid ref mapping '{text}': needs kind and id, and takes only "
                                         f"{', '.join(REF_KEYS)}")
    return {key: str(value[key]) for key in REF_KEYS if key in value}


def parse_spec(text: str) -> Spec:
    """Return the query a KIND[@TRACKER][:ID[*]] text gives; the argparse type of list --ref and refs."""
    kind, tracker, ref_id = _split(text)
    if not kind or any(part is not None and not part for part in (tracker, ref_id)):
        raise argparse.ArgumentTypeError(f"invalid ref query '{text}', expected KIND, KIND:ID, or KIND:PREFIX*")
    prefix = ref_id is not None and ref_id.endswith("*")
    return Spec(kind, tracker or None, ref_id[:-1] if prefix and ref_id else ref_id, prefix)


def label(ref: dict[str, Any]) -> str:
    """Return a ref's short form, KIND[@TRACKER]:ID."""
    head = f"{ref['kind']}@{ref['tracker']}" if ref.get("tracker") else ref["kind"]
    return f"{head}:{ref['id']}"


def key(ref: dict[str, Any]) -> tuple[str, str, str]:
    """Return what identifies a ref: its kind, tracker, and ID."""
    return ref["kind"], ref.get("tracker", ""), ref["id"]


def resolve_kind(kind: str, settings: Settings, err: TextIO) -> str:
    """Return the known kind that kind names, noting a fix; raise ValueError for an unknown or ambiguous kind."""
    found = cli_tolerance.correct_choice(kind, list(settings.kinds), err, "ref kind")
    if found is None:
        raise ValueError(f"Unknown ref kind '{kind}'; add it with 'todos.py config --ref-kind {kind}' (board config) "
                         f"or 'config --user --ref-kind {kind}' ({settings.user_file}), or use 'other'")
    return found


def resolve_tracker(tracker: str, settings: Settings, err: TextIO) -> str:
    """Return the defined tracker that tracker names, noting a fix; raise ValueError for an unknown one."""
    found = cli_tolerance.correct_choice(tracker, list(settings.trackers), err, "tracker")
    if found is None:
        raise ValueError(f"Unknown tracker '{tracker}'; add it with 'todos.py config --tracker {tracker} --type TYPE'")
    return found


def resolve_ref(ref: dict[str, str], settings: Settings, err: TextIO, infer: bool = True) -> dict[str, str]:
    """Return ref with its kind and tracker resolved and, when infer is set and it has none, its tracker inferred."""
    resolved = dict(ref)
    resolved["kind"] = resolve_kind(ref["kind"], settings, err)
    if ref.get("tracker"):
        resolved["tracker"] = resolve_tracker(ref["tracker"], settings, err)
    elif infer:
        tracker = _infer_tracker(resolved, settings, err)
        if tracker:
            resolved["tracker"] = tracker
    return {name: resolved[name] for name in REF_KEYS if name in resolved}


def resolve_spec(spec: Spec, settings: Settings, err: TextIO) -> Spec:
    """Return spec with its kind and tracker resolved."""
    tracker = resolve_tracker(spec.tracker, settings, err) if spec.tracker else None
    return Spec(resolve_kind(spec.kind, settings, err), tracker, spec.id, spec.prefix)


def _infer_tracker(ref: dict[str, str], settings: Settings, err: TextIO) -> str | None:
    """Return the one tracker the user's or board's settings define for the ID's form; raise ValueError for two."""
    form = "forge" if _FORGE_ID.match(ref["id"]) else "jira" if _JIRA_ID.match(ref["id"]) else None
    if form is None:
        return None
    candidates = [name for name, (definition, layer) in settings.trackers.items()
                  if layer != "built-in" and definition.get("type") in _CANDIDATE_TYPES[form]]
    if len(candidates) > 1:
        raise ValueError(f"Ref '{ref['kind']}:{ref['id']}' fits trackers {', '.join(candidates)}; give one as "
                         f"{ref['kind']}@TRACKER:{ref['id']}")
    if candidates:
        cli_tolerance.note_fix(err, f"inferred tracker {candidates[0]} for {ref['kind']}:{ref['id']}")
        return candidates[0]
    return None


def effective(task: dict[str, Any], inherited: list[tuple[dict, str]]) -> list[tuple[dict, str | None]]:
    """Return the task's own refs, each with None, then each inherited ref not already held, with its holder's ID."""
    result: list[tuple[dict, str | None]] = [(ref, None) for ref in task.get("refs") or []]
    seen = {key(ref) for ref, _ in result}
    for ref, holder in inherited:
        if key(ref) not in seen:
            seen.add(key(ref))
            result.append((ref, holder))
    return result


def passed_down(task: dict[str, Any], inherited: list[tuple[dict, str]]) -> list[tuple[dict, str]]:
    """Return what the task's subtasks inherit: its effective refs, each with the ID of the task that holds it."""
    return [(ref, holder or task.get("id", "?")) for ref, holder in effective(task, inherited)]


def inherited_from(chain: list[dict[str, Any]]) -> list[tuple[dict, str]]:
    """Return what a task below chain, the root first, inherits."""
    inherited: list[tuple[dict, str]] = []
    for task in chain:
        inherited = passed_down(task, inherited)
    return inherited


def apply_updates(task: dict[str, Any], inherited: list[tuple[dict, str]], args: argparse.Namespace,
                  settings: Settings, err: TextIO) -> list[str]:
    """Clear, remove, then add the task's refs as args ask; return a description of each change."""
    updates = []
    refs = [] if getattr(args, "clear_refs", False) else list(task.get("refs") or [])
    if len(refs) < len(task.get("refs") or []):
        updates.append("refs cleared")
    removals = getattr(args, "remove_refs", None) or []
    for given in removals:
        refs = _remove(refs, resolve_ref(given, settings, err, infer=False), task, inherited)
    if removals:
        updates.append(f"refs removed {len(removals)} item(s)")
    additions = getattr(args, "add_refs", None) or []
    for given in additions:
        ref = resolve_ref(given, settings, err)
        if key(ref) not in {key(held) for held in refs}:
            refs.append(ref)
    if additions:
        updates.append(f"refs added {len(additions)} item(s)")
    if refs:
        task["refs"] = refs
    else:
        task.pop("refs", None)
    return updates


def _remove(refs: list[dict], given: dict[str, str], task: dict[str, Any],
            inherited: list[tuple[dict, str]]) -> list[dict]:
    """Return refs without those given names; raise ValueError when it names none of them."""
    spec = Spec(given["kind"], given.get("tracker"), given["id"])
    kept = [ref for ref in refs if not matches(spec, ref)]
    if len(kept) < len(refs):
        return kept
    holder = next((holder for ref, holder in inherited if matches(spec, ref)), None)
    task_id = task.get("id", "?")
    if holder is not None:
        raise ValueError(f"Ref '{label(given)}' of task '{task_id}' is inherited from '{holder}'; remove it there")
    raise ValueError(f"No ref '{label(given)}' on task '{task_id}'")


def matches(spec: Spec, ref: dict[str, Any]) -> bool:
    """Return whether ref matches the query spec."""
    if ref["kind"] != spec.kind or (spec.tracker and ref.get("tracker") != spec.tracker):
        return False
    if spec.id is None:
        return True
    return str(ref["id"]).startswith(spec.id) if spec.prefix else ref["id"] == spec.id


def link(ref: dict[str, Any], settings: Settings) -> str | None:
    """Return the ref's own url, else its tracker's template filled in, else None."""
    if ref.get("url"):
        return ref["url"]
    definition = settings.trackers.get(ref.get("tracker", ""), ({}, ""))[0]
    template = definition.get("url")
    if not template:
        return None
    text = template.replace("{id}", ref["id"])
    forge = _FORGE_ID.match(ref["id"])
    if forge:
        text = text.replace("{repo}", forge.group("repo")).replace("{number}", forge.group("number"))
    return None if "{repo}" in text or "{number}" in text else text
