"""The corrected example command that every usage error ends with."""

from __future__ import annotations

import argparse
import re
import shlex
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .parser import TolerantParser

_REJECTED = re.compile(r"argument (?P<name>\S+): (?:invalid|ambiguous choice)")
_AMBIGUOUS = re.compile(r"ambiguous option: (?P<option>\S+) could match (?P<matches>.+)")
_QUOTED = re.compile(r"'([^']*)'")
_UNRECOGNISED = "unrecognized arguments: "
_REQUIRED = "the following arguments are required: "


class _Placeholder(str):
    """A template word, printed as is rather than quoted for the shell."""


def is_switch(word: str) -> bool:
    """Return whether word is a switch: it starts with `-` and is not exactly `-`."""
    return word.startswith("-") and word != "-"


def build_example(path: list[TolerantParser], message: str) -> str:
    """Return the corrected example for message, built from the rewritten vector; path is the located command path."""
    root = path[0]
    words = list(root.vector)
    if message.startswith(_UNRECOGNISED):
        words = _drop_unrecognised(words, set(message[len(_UNRECOGNISED):].split()))
    _replace_rejected(path, message, words)
    _replace_ambiguous(message, words)
    if message.startswith(_REQUIRED):
        words.extend(_missing(path, message[len(_REQUIRED):].split(", ")))
    commands = _Placeholder("<" + "|".join(root.subcommands()) + ">")
    if root.subcommands() and len(path) == 1 and commands not in words:
        words.insert(0, commands)
    return " ".join([root.prog, *(word if isinstance(word, _Placeholder) else shlex.quote(word) for word in words)])


def _drop_unrecognised(words: list[str], unrecognised: set[str]) -> list[str]:
    kept, index = [], 0
    while index < len(words):
        word = words[index]
        index += 1
        if is_switch(word) and word in unrecognised:
            if index < len(words) and not is_switch(words[index]):
                index += 1
            continue
        kept.append(word)
    return kept


def _placeholder(action: argparse.Action) -> _Placeholder:
    if action.choices:
        return _Placeholder("<" + "|".join(str(choice) for choice in action.choices) + ">")
    return metavar_placeholder(action)


def metavar_placeholder(action: argparse.Action) -> str:
    """Return `<NAME>`, the upper-cased metavar or destination of action, as a word the example does not quote."""
    return _Placeholder(f"<{_name(action)}>")


def _name(action: argparse.Action) -> str:
    return str(action.metavar if isinstance(action.metavar, str) else action.dest).upper()


def _action(path: list[TolerantParser], name: str) -> argparse.Action | None:
    """Return the action named name on the located command or, failing that, on the nearest level above it."""
    return next((action for level in reversed(path) if (action := level.action_named(name))), None)


def _replace_rejected(path: list[TolerantParser], message: str, words: list[str]) -> None:
    match = _REJECTED.match(message)
    action = _action(path, match["name"]) if match else None
    if match is None or action is None:
        return
    placeholder = _placeholder(action)
    if not action.option_strings:
        quoted = _QUOTED.search(message, match.end())
        for index in reversed(range(len(words))):
            if quoted and words[index] == quoted.group(1):
                words[index] = placeholder
                return
        return
    for index in reversed(range(len(words))):
        name, equals, _ = words[index].partition("=")
        if name not in action.option_strings:
            continue
        if equals:
            words[index] = _Placeholder(f"{shlex.quote(name)}={placeholder}")
        else:
            words[index + 1:index + 2] = [placeholder]
        return


def _replace_ambiguous(message: str, words: list[str]) -> None:
    match = _AMBIGUOUS.match(message)
    if match is None or match["option"] not in words:
        return
    _, equals, value = match["option"].partition("=")
    candidates = "<" + "|".join(match["matches"].split(", ")) + ">"
    words[words.index(match["option"])] = _Placeholder(candidates + (f"={shlex.quote(value)}" if equals else ""))


def _missing(path: list[TolerantParser], names: list[str]) -> list[str]:
    words: list[str] = []
    for name in names:
        action = _action(path, name)
        if action is None or action.nargs == argparse.PARSER:
            continue
        if action.option_strings:
            longs = [option for option in action.option_strings if option.startswith("--")]
            words.append((longs or action.option_strings)[0])
        words.append(metavar_placeholder(action))
    return words
