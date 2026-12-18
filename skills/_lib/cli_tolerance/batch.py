"""Command input: read a document of operations from --input or piped stdin, validate them all, and run them.

docs/specs/cli-tolerance.md, Command Input, is the contract. The most specific source wins, in the fixed order runtime
flag, then the document for this call, then environment variable, then configuration file, then built-in default: a
document key reaches the tool as its flag, below any flag given on the command line.
"""

from __future__ import annotations

import contextlib
import importlib
import io
import json
import math
import os
import re
import select
import stat
import sys
import threading
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import TextIO

from .document import Operation, canonical_switch, plan
from .errors import ToolError
from .messages import MessageSwitches, holding
from .mode import parse_mode
from .parser import ParseChecked, ParserCaptured, TolerantParser, tree
from .example import is_switch
from .rewrite import scan
from .values import note_fix

config_paths = importlib.import_module("config_paths")
yaml_lite = importlib.import_module("yaml_lite")

WAIT_VARIABLE = "DOTAGENTS_CLI_STDIN_WAIT_SECONDS"
DEFAULT_WAIT = 2.0
USAGE_EXIT = 2
_PARSER_ERROR = re.compile(r"^.+?: error: (?P<message>.*)$")

Run = Callable[[list[str]], int]
# The errors an operation's failure is recorded for, so the batch result is still printed: every tool's own
# errors, which derive from ToolError, and the built-in families.
_TOOL_FAILURES = (ToolError, ArithmeticError, AssertionError, AttributeError, BufferError, EOFError, ImportError,
                  LookupError, NameError, OSError, ReferenceError, RuntimeError, TypeError, ValueError)


class InputError(Exception):
    """A problem with --input or the document as a whole, reported before any operation runs."""


def run_with_input(run: Run, argv: Sequence[str], *, stdin: TextIO | None = None,
                   env: Mapping[str, str] | None = None, message: MessageSwitches | None = None) -> int:
    """Run the tool once on argv, or once per operation of the document that --input or piped stdin gives.

    run runs the tool's own main on one argument vector and returns its exit code. message names the switches of a
    tool that takes a message on standard input, as herdr_send.py does.
    """
    env = os.environ if env is None else env
    stdin = sys.stdin if stdin is None else stdin
    try:
        source, rest = split_input(argv)
        given = _input(run, source, rest, _Streams(stdin, env, message))
    except InputError as error:
        sys.stderr.write(f"Error: {error}\n")
        return USAGE_EXIT
    if given.message is not None:
        with holding(given.message):
            return run(given.rest)
    if given.text is None:
        return run(given.rest)
    return _run_document(run, given.rest, given.text)


@dataclass(frozen=True)
class _Streams:
    """Where input can come from besides the command line, and the tool's message switches."""

    stdin: TextIO
    env: Mapping[str, str]
    message: MessageSwitches | None


@dataclass(frozen=True)
class _Input:
    """What to run: the command line left, and a document's text or a message read from standard input."""

    rest: list[str]
    text: str | None = None
    message: str | None = None


def split_input(argv: Sequence[str]) -> tuple[str | None, list[str]]:
    """Return the --input value, or None, and argv without it; only words before a bare -- are read."""
    words = list(argv)
    end = words.index("--") if "--" in words else len(words)
    source: list[str] = []
    rest: list[str] = []
    index = 0
    while index < end:
        word = words[index]
        index += 1
        if word == "--input":
            if index >= end:
                raise InputError("--input needs a file name, or - for standard input")
            source.append(words[index])
            index += 1
        elif word.startswith("--input="):
            source.append(word.partition("=")[2])
        else:
            rest.append(word)
    if len(source) > 1:
        raise InputError("give --input once")
    return (source[0] if source else None), rest + words[end:]


def _input(run: Run, source: str | None, rest: list[str], streams: _Streams) -> _Input:
    """Return what to run, deciding from the command line alone whether standard input is read."""
    if source == "-":
        return _Input(rest, stdin_document(streams.stdin.read()))
    if source is not None:
        return _Input(rest, _read_file(source, "--input"))
    piped = is_piped(streams.stdin)
    line = _command_line(run, rest, piped)
    if line.document is not None:
        return _Input(line.rest, _read_file(line.document, "the document"))
    if streams.message is not None and line.path and line.path[-1].declares(streams.message.stdin):
        return _message_input(line, streams, streams.message, piped)
    if line.names_operation or not piped:
        return _Input(rest)
    text = read_waiting(streams.stdin, stdin_wait(streams.env, sys.stderr))
    return _Input(rest, stdin_document(text) if text and text.strip() else None)


def _message_input(line: _CommandLine, streams: _Streams, switches: MessageSwitches, piped: bool) -> _Input:
    """Return the input of a command that takes a message: piped input with no message switch given is a document
    when it is a mapping of known keys that names the message, and otherwise it is the message."""
    given = {canonical_switch(line.path, token.text) for token in line.tokens} & set(switches.all())
    if switches.stdin in given:
        return _Input(line.rest, message=streams.stdin.read())
    if given or not piped:
        return _Input(line.rest)
    text = read_waiting(streams.stdin, stdin_wait(streams.env, sys.stderr))
    if not text or not text.strip():
        return _Input(line.rest)
    document = _message_document(line, text, switches.text)
    if document is not None:
        return _Input(line.rest, document)
    note_fix(sys.stderr, "read stdin as the message")
    return _Input([*line.rest, switches.stdin], message=text)


def _message_document(line: _CommandLine, text: str, text_switch: str) -> str | None:
    """Return the document text when text is a mapping whose keys are all known and one names the message."""
    try:
        document = stdin_document(text)
        data = load_document(document)
    except InputError:
        return None
    if not isinstance(data, dict) or not any(
            canonical_switch(line.path, f"--{str(key).replace('_', '-')}") == text_switch for key in data):
        return None
    commands = [token.text for token in line.tokens if token.command]
    others = [word for token in line.tokens if not token.command for word in token.words()]
    return None if plan(line.path, commands, others, data).problems else document


@dataclass
class _CommandLine:
    """What the command line says about input: a document path given as a positional, and whether it names an
    operation, a subcommand or a positional argument, which keeps standard input unread."""

    rest: list[str]
    document: str | None = None
    names_operation: bool = False
    path: list[TolerantParser] = field(default_factory=list)
    tokens: list = field(default_factory=list)


def _command_line(run: Run, rest: list[str], piped: bool) -> _CommandLine:
    """Read the command line alone, before standard input is touched."""
    end = rest.index("--") if "--" in rest else len(rest)
    head, tail = rest[:end], rest[end:]
    if not piped and all(is_switch(word) for word in head):
        return _CommandLine(rest)
    try:
        parser = capture_parser(run)
    except InputError:
        return _CommandLine(rest)
    path, tokens = scan(parser, tree(parser), head)
    document = _document_token(parser, tokens)
    if document is not None:
        words = [word for token in tokens if token is not document for word in token.words()]
        return _CommandLine(words + tail, document=document.text)
    return _CommandLine(rest, names_operation=any(not token.switch for token in tokens) or len(tail) > 1,
                        path=path, tokens=tokens)


def _document_token(parser: TolerantParser, tokens: list) -> object | None:
    """Return the first positional when it names an existing file and the tool reads it as a document path."""
    if any(token.command for token in tokens):
        return None
    plain = [token for token in tokens if not token.switch]
    if not plain or not Path(plain[0].text).expanduser().is_file():
        return None
    if not parser.subcommands() and parser.positionals():
        return None
    return plain[0]


def stdin_document(text: str) -> str:
    """Return the document standard input holds: the file its one line names, when it is one line naming an
    existing file, else the text itself."""
    line = text.strip()
    if line and "\n" not in line and Path(line).expanduser().is_file():
        return _read_file(line, "the file named on standard input")
    return text


def _read_file(name: str, what: str) -> str:
    try:
        return Path(name).expanduser().read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as error:
        raise InputError(f"cannot read {what} {name}: {error}") from error


def is_piped(stream: TextIO) -> bool:
    """Return whether stream is a pipe or a redirected regular file, never a terminal."""
    try:
        mode = os.fstat(stream.fileno()).st_mode
    except (AttributeError, OSError, ValueError):
        return False
    return stat.S_ISFIFO(mode) or stat.S_ISREG(mode)


def read_waiting(stream: TextIO, seconds: float) -> str | None:
    """Return the whole stream once its first data arrives within seconds, or None when none does.

    A stream that ends at once returns "" without waiting.
    """
    descriptor = stream.fileno()
    first = _first_chunk(descriptor, seconds)
    if first is None:
        return None
    chunks = [first]
    while chunks[-1]:
        chunks.append(os.read(descriptor, 65536))
    return b"".join(chunks).decode("utf-8", errors="replace")


def _first_chunk(descriptor: int, seconds: float) -> bytes | None:
    """Return the first data, or b"" at once for an ended stream, or None when nothing arrives within seconds.

    select cannot watch a pipe on Windows, so there a reader thread waits instead.
    """
    try:
        ready = select.select([descriptor], [], [], seconds)[0]
    except (OSError, ValueError):
        first: list[bytes] = []
        reader = threading.Thread(target=lambda: first.append(os.read(descriptor, 65536)), daemon=True)
        reader.start()
        reader.join(seconds)
        return first[0] if first else None
    return os.read(descriptor, 65536) if ready else None


def stdin_wait(env: Mapping[str, str], err: TextIO) -> float:
    """Return the stdin wait: the environment variable, then cli.yaml's stdin_wait_seconds, then 2 seconds."""
    given = env.get(WAIT_VARIABLE, "")
    if given.strip():
        seconds = _seconds(given)
        if seconds is not None:
            return seconds
        note_fix(err, f"ignored {WAIT_VARIABLE}={given}: not a number of zero or more seconds")
    path = cli_settings_path(env)
    if not path.is_file():
        return DEFAULT_WAIT
    try:
        settings = yaml_lite.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, ValueError) as error:
        note_fix(err, f"ignored {path}: {error}")
        return DEFAULT_WAIT
    value = settings.get("stdin_wait_seconds") if isinstance(settings, dict) else None
    if value is None:
        return DEFAULT_WAIT
    seconds = None if isinstance(value, bool) else _seconds(str(value))
    if seconds is None:
        note_fix(err, f"ignored stdin_wait_seconds in {path}: not a number of zero or more seconds")
        return DEFAULT_WAIT
    return seconds


def cli_settings_path(env: Mapping[str, str]) -> Path:
    """Return ${XDG_CONFIG_HOME:-~/.config}/dotagents/cli.yaml (docs/specs/config-paths.md, Layout)."""
    return config_paths.config_home(env) / "dotagents" / "cli.yaml"


def _seconds(text: str) -> float | None:
    try:
        value = float(text)
    except ValueError:
        return None
    return value if math.isfinite(value) and value >= 0 else None


def load_document(text: str) -> object:
    """Return the parsed document; JSON is read as YAML."""
    try:
        return json.loads(text)
    except ValueError:
        pass
    try:
        return yaml_lite.loads(text)
    except ValueError as error:
        raise InputError(f"the document does not parse: {error}") from error


def capture_parser(run: Run) -> TolerantParser:
    """Return the tool's root parser, taken from its first call to parse without running anything."""
    with parse_mode("capture"), contextlib.redirect_stdout(io.StringIO()), \
            contextlib.redirect_stderr(io.StringIO()):
        try:
            run([])
        except ParserCaptured as captured:
            return captured.parser
    raise InputError("the tool did not parse its command line, so it cannot take --input")


def _run_document(run: Run, rest: list[str], text: str) -> int:
    try:
        data = load_document(text)
        parser = capture_parser(run)
    except InputError as error:
        sys.stderr.write(f"Error: {error}\n")
        return USAGE_EXIT
    levels = tree(parser)
    path, tokens = scan(parser, levels, rest)
    commands = [token.text for token in tokens if token.command]
    others = [word for token in tokens if not token.command for word in token.words()]
    result = plan(path, commands, others, data)
    problems = result.problems + [problem for operation in result.operations if operation.position not in result.refused
                                  and (problem := _check(run, operation)) is not None]
    if problems:
        for problem in problems:
            sys.stderr.write(f"Error: {problem}\n")
        return USAGE_EXIT
    entries, code = _run_all(run, result.operations)
    sys.stdout.write(yaml_lite.dumps({"operations": entries}))
    return code


def _check(run: Run, operation: Operation) -> str | None:
    """Return the problem the tool's parser finds in one operation, or None."""
    err = io.StringIO()
    with parse_mode("check"), contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
        try:
            run(operation.argv)
        except ParseChecked:
            return None
        except SystemExit:
            pass
    return f"operation {operation.label}: {_reason(err.getvalue()) or 'refused by the parser'}"


def _run_all(run: Run, operations: list[Operation]) -> tuple[list[dict], int]:
    entries: list[dict] = []
    for index, operation in enumerate(operations):
        code, output, errors = _run_one(run, operation)
        sys.stderr.write(errors)
        entry: dict = {"op": operation.label, "status": "failed" if code else "done"}
        if code:
            entry.update(reason=_reason(errors) or "unknown", exit_code=code)
        if output:
            entry["output"] = output
        entries.append(entry)
        if code:
            entries.extend({"op": rest.label, "status": "skipped"} for rest in operations[index + 1:])
            return entries, code
    return entries, 0


def _run_one(run: Run, operation: Operation) -> tuple[int, str, str]:
    """Run one operation with its standard output and error captured; return its exit code and both."""
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            code = run(operation.argv)
        except SystemExit as stop:
            code = _exit_code(stop.code)
        except _TOOL_FAILURES as error:
            print(f"Error: {type(error).__name__}: {error}", file=sys.stderr)
            code = 1
    return code, out.getvalue(), err.getvalue()


def _exit_code(code: object) -> int:
    if code is None:
        return 0
    if isinstance(code, int):
        return code
    sys.stderr.write(f"{code}\n")
    return 1


def _reason(errors: str) -> str | None:
    """Return the tool's own error: the last `Error:` line, else the last `<prog>: error:` message, else the last
    `usage:` line, which a tool such as fleet_agents.py writes for its own usage errors."""
    lines = errors.splitlines()
    for line in reversed(lines):
        if line.startswith("Error:"):
            return line.removeprefix("Error:").strip()
    for line in reversed(lines):
        match = _PARSER_ERROR.match(line)
        if match:
            return match.group("message")
    usages = [line.removeprefix("usage: ") for line in lines if line.startswith("usage: ")]
    return usages[-1] if usages else None
