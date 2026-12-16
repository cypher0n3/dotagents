"""The argument rewrite: locate the command path, resolve synonyms, relocate switches, and detect conflicts."""

from __future__ import annotations

import sys
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from .example import is_switch, metavar_placeholder
from .values import note_fix

if TYPE_CHECKING:
    from .parser import TolerantParser


@dataclass
class _Token:
    """One command token, plain token, or switch with its values, and the command level it was given at."""

    text: str
    segment: int
    switch: bool = False
    command: bool = False
    inline: str | None = None
    values: list[str] = field(default_factory=list)
    moved_to: int | None = None
    dropped: bool = False
    given: str = ""

    def words(self) -> list[str]:
        """Return the words this token puts in the vector."""
        if self.inline is not None:
            return [f"{self.text}={self.inline}"]
        return [self.text, *self.values]

    def value(self) -> str:
        """Return the switch's value as one string, for comparing repeated occurrences."""
        return self.inline if self.inline is not None else " ".join(self.values)


def rewrite(root: TolerantParser, levels: list[TolerantParser], head: list[str]) -> list[str]:
    """Return head rewritten, reporting each replacement; a relocated switch given twice with different values is a
    usage error."""
    path, tokens = scan(root, levels, head)
    for token in tokens:
        if token.command and token.given != token.text:
            note_fix(sys.stderr, f"read {token.given} as command {token.text}")
        if token.switch and not path[-1].declares(token.text):
            given = token.text
            token.text = path[-1].synonyms.get(given) or root.synonyms.get(given) or given
            if token.text != given:
                note_fix(sys.stderr, f"read {given} as {token.text}")
    root.vector = _join(tokens)
    _relocate(path, levels, tokens)
    commands = [token.text for token in tokens if token.command]
    for name in dict.fromkeys(token.text for token in tokens if token.dropped):
        note_fix(sys.stderr, f"collapsed repeated {name} into one")
    for token in tokens:
        if token.moved_to is not None and not token.dropped:
            position = f"after {commands[token.moved_to - 1]}" if token.moved_to else "the start"
            note_fix(sys.stderr, f"moved {token.text} to {position}")
    return _join(tokens)


def scan(root: TolerantParser, levels: list[TolerantParser],
         head: list[str]) -> tuple[list[TolerantParser], list[_Token]]:
    """Return the located command path and head split into command words, plain words, and switches."""
    path, tokens, descending, index = [root], [], True, 0
    while index < len(head):
        word = head[index]
        index += 1
        if is_switch(word):
            name, equals, inline = word.partition("=") if word.startswith("--") else (word, "", "")
            token = _Token(name, len(path) - 1, switch=True, inline=inline if equals else None)
            most = 0 if equals else _scan_arity(root, levels, path[-1], name)[1]
            while len(token.values) < most and index < len(head) and not is_switch(head[index]):
                token.values.append(head[index])
                index += 1
            tokens.append(token)
            continue
        command = _command(path[-1], word) if descending else None
        if command is None:
            descending = False
            tokens.append(_Token(word, len(path) - 1))
            continue
        tokens.append(_Token(command, len(path), command=True, given=word))
        path.append(path[-1].subcommands()[command])
    return path, tokens


def _command(level: TolerantParser, word: str) -> str | None:
    """Return the command of level that word names, ignoring case, or None when it names none or two."""
    names = level.subcommands()
    if word in names:
        return word
    matches = [name for name in names if name.casefold() == word.casefold()]
    return matches[0] if len(matches) == 1 else None


def _arities(levels: list[TolerantParser], names: set[str]) -> set[tuple[int, int]]:
    """Return every distinct arity that the levels declare for the switches in names."""
    return {level.arity(name) for level in levels for name in names if level.declares(name)}


def _scan_arity(root: TolerantParser, levels: list[TolerantParser], current: TolerantParser,
                name: str) -> tuple[int, int]:
    """Return the arity used while scanning name, a switch or a synonym; (0, 0) when the declarations disagree."""
    names = {name} if any(level.declares(name) for level in levels) else {
        level.synonyms[name] for level in [root, *levels] if name in level.synonyms}
    arities = _arities(levels, names)
    if len(arities) == 1:
        return arities.pop()
    own = _arities([current], names)
    return own.pop() if len(own) == 1 else (0, 0)


def _target(path: list[TolerantParser], levels: list[TolerantParser], name: str) -> int | None:
    """Return the one path level a switch moves to, or None when it stays where it was given."""
    declared = [index for index, level in enumerate(path) if level.declares(name)]
    arities = _arities(levels, {name})
    if len(declared) != 1 or len(arities) != 1:
        return None
    least, most = arities.pop()
    return declared[0] if least == most <= 1 else None


def _relocate(path: list[TolerantParser], levels: list[TolerantParser], tokens: list[_Token]) -> None:
    """Mark each switch to move to its level, collapsing equal repeats; different values are a usage error."""
    groups: dict[str, list[_Token]] = {}
    for token in tokens:
        if token.switch:
            groups.setdefault(token.text, []).append(token)
    for name, group in groups.items():
        target = _target(path, levels, name)
        if target is None or all(token.segment == target for token in group):
            continue
        values = list(dict.fromkeys(token.value() for token in group))
        if len(values) > 1:
            _show_conflict(path[0], path[target], tokens, group, target)
            path[target].error(f"{name} is given twice with different values: {values[0]!r} and {values[1]!r}")
        placed = [token for token in group if token.segment == target]
        kept = placed[0] if placed else group[0]
        for token in group:
            token.dropped = token is not kept
        if not placed:
            kept.moved_to = target


def _show_conflict(root: TolerantParser, level: TolerantParser, tokens: list[_Token], group: list[_Token],
                   target: int) -> None:
    """Keep the conflicting switch once, at its own level, with a placeholder value, as the example shows it."""
    for token in group[1:]:
        token.dropped = True
    kept = group[0]
    kept.inline, kept.values = None, [metavar_placeholder(level.action_for(kept.text))]
    kept.moved_to = None if kept.segment == target else target
    root.vector = _join(tokens)


def _join(tokens: list[_Token]) -> list[str]:
    """Return the vector: each moved switch right after its level's command token, the rest in given order."""
    def moved(segment: int) -> list[str]:
        return [word for token in tokens if token.moved_to == segment and not token.dropped for word in token.words()]

    words = moved(0)
    for token in tokens:
        if token.dropped or token.moved_to is not None:
            continue
        words.extend(token.words())
        if token.command:
            words.extend(moved(token.segment))
    return words
