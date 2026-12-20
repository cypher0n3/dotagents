"""Command input: turn a document of subcommands and options into one argument vector per operation.

docs/specs/cli-tolerance.md, Command Input, describes the document shape.
"""

from __future__ import annotations

import argparse
import json
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from .parser import INPUT_SWITCH

if TYPE_CHECKING:
    from .parser import TolerantParser

_MANY = ("+", "*", argparse.REMAINDER)


@dataclass
class Operation:
    """One operation: its position, its command path, and the argument vector that runs it."""

    position: int
    commands: list[str]
    argv: list[str] = field(default_factory=list)

    @property
    def label(self) -> str:
        """Return the operation's name in results and problems: its position and its command path."""
        return " ".join([str(self.position), *self.commands])


@dataclass
class Plan:
    """The operations a document asks for, and every problem found while reading it."""

    operations: list[Operation] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)
    refused: set[int] = field(default_factory=set)

    def problem(self, operation: Operation, text: str) -> None:
        """Record a problem with one operation, which is then not handed to the tool's parser."""
        self.problems.append(f"operation {operation.label}: {text}")
        self.refused.add(operation.position)


@dataclass
class _Context:
    """What every operation shares: the command line's other words and the switches among them."""

    others: list[str]
    given: set[str]


def plan(path: list[TolerantParser], commands: list[str], others: list[str], data: object) -> Plan:
    """Return the operations of data, read at the command level that path ends in.

    commands are the command names given on the command line and others its remaining words, which every
    operation keeps; a key whose switch is among them is left out of the operation.
    """
    result = Plan()
    items = data if isinstance(data, list) else [data]
    if not items or not all(isinstance(item, dict) for item in items):
        result.problems.append("the document must be a mapping, or a list of mappings")
        return result
    context = _Context(others, {word.partition("=")[0] for word in others if word.startswith("--")})
    for item in items:
        _read(context, path, commands, item, result)
    return result


def _read(context: _Context, path: list[TolerantParser], commands: list[str], mapping: dict, result: Plan) -> None:
    """Add the operations of one mapping read at the level path ends in."""
    subcommands = path[-1].subcommands()
    if not subcommands:
        _add(context, path, commands, mapping, result)
        return
    for key, value in mapping.items():
        name = _subcommand(subcommands, str(key))
        if name is None:
            operation = _next(result, [*commands, str(key)])
            result.problem(operation, f"unknown subcommand {key}; expected one of {', '.join(subcommands)}")
            continue
        child = [*path, subcommands[name]]
        if value is None:
            value = {}
        if not isinstance(value, dict):
            result.problem(_next(result, [*commands, name]), f"{name} takes a mapping of its options")
            continue
        _read(context, child, [*commands, name], value, result)


def _subcommand(subcommands: dict, key: str) -> str | None:
    matches = [name for name in subcommands if name == key or name.casefold() == key.casefold()]
    return matches[0] if len(matches) == 1 else None


def _next(result: Plan, commands: list[str]) -> Operation:
    operation = Operation(len(result.operations) + 1, commands)
    result.operations.append(operation)
    return operation


def _add(context: _Context, path: list[TolerantParser], commands: list[str], options: dict, result: Plan) -> None:
    """Add one operation of the command path ends in, with its options."""
    operation = _next(result, commands)
    positionals: dict[str, list[str]] = {}
    switches: list[str] = []
    seen: dict[int, str] = {}
    for key, value in options.items():
        name = str(key).replace("_", "-")
        switch = canonical_switch(path, f"--{name}")
        level = None if switch == INPUT_SWITCH else next(
            (level for level in reversed(path) if level.declares(switch)), None)
        if level is not None:
            action = level.action_for(switch)
            if id(action) in seen:
                given = seen[id(action)]
                result.problem(operation, f"key {key}: {action.option_strings[0]} is already given as {given}")
                continue
            seen[id(action)] = str(key)
            if not _overridden(context, path, switch):
                switches.extend(_switch_words(operation, result, switch, action, value))
            continue
        action = _positional(path[-1], name)
        if action is None:
            result.problem(operation, f"key {key}: unknown option")
            continue
        if action.dest in positionals:
            result.problem(operation, f"key {key}: {action.metavar or action.dest} is already given")
            continue
        positionals[action.dest] = _texts(operation, result, str(key), value) or []
    order = [action.dest for action in path[-1].positionals()]
    words = [word for dest in order for word in positionals.get(dest, [])]
    operation.argv = [*commands, *words, *context.others, *switches]


def canonical_switch(path: list[TolerantParser], switch: str) -> str:
    """Return the switch a key names: itself when declared, else its synonym in the command's or the tool's table."""
    if any(level.declares(switch) for level in path):
        return switch
    return path[-1].synonyms.get(switch) or path[0].synonyms.get(switch) or switch


def _overridden(context: _Context, path: list[TolerantParser], switch: str) -> bool:
    """Return whether the command line gives switch, under its own name or a synonym of it."""
    tables = [level.synonyms for level in path]
    return any(given == switch or any(table.get(given) == switch for table in tables) for given in context.given)


def _positional(level: TolerantParser, name: str) -> argparse.Action | None:
    folded = name.casefold()
    for action in level.positionals():
        names = {str(action.dest).replace("_", "-")}
        if isinstance(action.metavar, str):
            names.add(action.metavar)
        if folded in {item.casefold() for item in names}:
            return action
    return None


def _text(value: object) -> str | None:
    """Return a scalar as command-line text, or None for a value that is not one."""
    if isinstance(value, bool):
        return "true" if value else "false"
    if value is None or isinstance(value, (dict, list)):
        return None
    return str(value)


def _texts(operation: Operation, result: Plan, key: str, value: object) -> list[str] | None:
    """Return a scalar or a list of scalars as texts, or None after recording why not."""
    items = value if isinstance(value, list) else [value]
    texts = [_text(item) for item in items]
    if any(text is None for text in texts):
        result.problem(operation, f"key {key}: takes a value or a list of values, not {_kind(value)}")
        return None
    return [text for text in texts if text is not None]


def _kind(value: object) -> str:
    if value is None:
        return "null"
    if isinstance(value, dict) or (isinstance(value, list) and any(isinstance(item, dict) for item in value)):
        return "a mapping"
    return "a list of lists"


def _switch_words(operation: Operation, result: Plan, switch: str, action: argparse.Action,
                  value: object) -> list[str]:
    key = switch[2:]
    if isinstance(action.nargs, int) and not action.nargs:
        if isinstance(value, bool):
            return [switch] if value else _negated(switch, action)
        result.problem(operation, f"key {key}: is a switch that takes no value; give true or false")
        return []
    if getattr(action.type, "takes_mapping", False):
        value = _mapping_texts(value)
    texts = _texts(operation, result, key, value)
    if texts is None:
        return []
    if action.nargs in _MANY or (isinstance(action.nargs, int) and action.nargs > 1):
        return [switch, *texts]
    return [f"{switch}={text}" for text in texts]


def _mapping_texts(value: object) -> object:
    """Return value with each mapping, alone or in a list, as its JSON text, for a switch that takes a mapping."""
    if isinstance(value, dict):
        return json.dumps(value, default=str)
    if isinstance(value, list):
        return [json.dumps(item, default=str) if isinstance(item, dict) else item for item in value]
    return value


def _negated(switch: str, action: argparse.Action) -> list[str]:
    """Return the --no- form that false gives a two-way switch, or nothing for a switch that only sets."""
    negated = f"--no-{switch[2:]}"
    return [negated] if isinstance(action, argparse.BooleanOptionalAction) and negated in action.option_strings else []
