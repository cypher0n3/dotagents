#!/usr/bin/env python3
"""An inert terminal agent for real-herdr fleet lifecycle tests."""

from __future__ import annotations

import json
import os
import select
import shlex
import socket
import subprocess
import sys
import termios
import time
from pathlib import Path


def control(root: Path, kind: str) -> dict:
    """Read controls authored by the test, never an agent configuration."""
    path = root / (kind + '.json')
    return json.loads(path.read_text(encoding='utf-8')) if path.exists() else {}


def source_for(kind: str) -> str:
    """Return the source used by this stub's native or custom integration."""
    if kind == 'xorc':
        return 'q9:xorc'
    return 'herdr:' + {'agy': 'antigravity_cli'}.get(kind, kind)


def transmit(method: str, params: dict) -> None:
    """Send one bounded request to the real socket owned by this stub's pane."""
    request = {'id': 'q9-stub-report', 'method': method, 'params': params}
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
        connection.settimeout(5)
        connection.connect(os.environ['HERDR_SOCKET_PATH'])
        connection.sendall((json.dumps(request) + '\n').encode('utf-8'))
        with connection.makefile('rb') as incoming:
            response = json.loads(incoming.readline(65536))
    if 'error' in response:
        raise RuntimeError('Herdr rejected the test stub report: ' + str(response['error']))


def report(kind: str, session: str, state: str = 'idle', *, announce: bool = False) -> None:
    """Use the real socket API, as the native Herdr integration does."""
    params = {'pane_id': os.environ['HERDR_PANE_ID'], 'source': source_for(kind),
              'agent': kind, 'state': state, 'seq': time.time_ns()}
    if session:
        params['agent_session_id'] = session
    if kind in {'pi', 'xorc'}:
        transmit('pane.report_agent', params)
    if session and announce:
        announced = {key: value for key, value in params.items() if key != 'state'}
        announced.update(seq=time.time_ns(), session_start_source='startup')
        transmit('pane.report_agent_session', announced)


def report_turn(kind: str, session: str, text: str, state: str) -> None:
    """Only model input emits the native agent_start/agent_settled events."""
    if text in ('/quit', '/exit') or text.startswith(('/name ', '/rename ')):
        return
    report(kind, session, state)


def release(kind: str) -> None:
    """Release lifecycle authority when the inert agent actually exits."""
    transmit('pane.release_agent', {'pane_id': os.environ['HERDR_PANE_ID'], 'source': source_for(kind),
                                    'agent': kind, 'seq': time.time_ns()})


def audit_exit(root: Path, settings: dict) -> None:
    """Capture public records at the instant an exit reaches the inert agent."""
    if not settings.get('audit_event_log'):
        return
    event_log = Path(settings['audit_event_log'])
    calls = root / 'herdr-calls.jsonl'
    data = {'events': event_log.read_text(encoding='utf-8') if event_log.exists() else '',
            'calls': [json.loads(line) for line in calls.read_text(encoding='utf-8').splitlines()]}
    (root / 'exit-audit.json').write_text(json.dumps(data), encoding='utf-8')


def record_running(settings: dict) -> Path | None:
    """Write the running-process record Claude Code keeps while a session runs.

    A fake, because the real program cannot run in a test: the relaunch reads this record to confirm a resume.
    """
    folder = settings.get('running_dir')
    if not folder or '--resume' not in sys.argv:
        return None
    session = sys.argv[sys.argv.index('--resume') + 1]
    path = Path(folder) / f'{os.getpid()}.json'
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({'pid': os.getpid(), 'sessionId': session, 'cwd': os.getcwd()}), encoding='utf-8')
    return path


def main() -> None:
    """Display a ready prompt and respond only to lifecycle commands."""
    root = Path(os.environ['DOTAGENTS_STUB_ROOT'])
    kind = Path(sys.argv[0]).name
    kind = {'cursor-agent': 'cursor'}.get(kind, kind)
    settings = control(root, kind)
    attributes = termios.tcgetattr(sys.stdin)
    attributes[3] &= ~termios.ECHO
    termios.tcsetattr(sys.stdin, termios.TCSANOW, attributes)
    with (root / 'stub-calls.jsonl').open('a', encoding='utf-8') as stream:
        stream.write(json.dumps({'kind': kind, 'argv': sys.argv[1:]}) + '\n')
    if settings.get('reject'):
        print(settings['reject'], flush=True)
        return
    time.sleep(settings.get('startup_delay', 0))
    print('\033[2J\033[H', end='', flush=True)
    running = record_running(settings)
    report(kind, settings.get('session', 'sess-1'), settings.get('state', 'idle'), announce=True)
    print(shlex.join([kind, *sys.argv[1:]]), flush=True)
    print(settings.get('startup_output', ''), flush=True)
    screen = settings.get('startup_screen', settings.get('screen', '─' * 30 + '\n> \n' + '─' * 30))
    print(screen, flush=True)
    ignores = 0
    while True:
        refreshed = control(root, kind)
        if refreshed != settings:
            settings = refreshed
            screen = settings.get('screen', screen)
            print('\033[2J\033[H' + screen, flush=True)
            report(kind, settings.get('session', 'sess-1'), settings.get('state', 'idle'))
        if not select.select([sys.stdin], [], [], 0.1)[0]:
            continue
        line = sys.stdin.readline()
        if not line:
            if kind == 'xorc':
                release(kind)
            return
        text = line.strip()
        settings = control(root, kind)
        with (root / 'stub-input.jsonl').open('a', encoding='utf-8') as stream:
            stream.write(json.dumps({'kind': kind, 'text': text}) + '\n')
        report_turn(kind, settings.get('session', 'sess-1'), text, 'working')
        if text in ('/quit', '/exit'):
            audit_exit(root, settings)
            if ignores < settings.get('ignore_quits', 0):
                ignores += 1
                print(screen, flush=True)
                continue
            if settings.get('exit_prompt'):
                # A fake of the prompt Claude opens instead of exiting; the screen then holds no input box.
                print('/exit', flush=True)
                time.sleep(settings.get('prompt_delay', 0))
                print('\033[2J\033[H' + settings['exit_prompt'], flush=True)
                continue
            time.sleep(settings.get('quit_delay', 0))
            if running:
                running.unlink(missing_ok=True)
            print(settings.get('quit_output', ''), flush=True)
            time.sleep(settings.get('exit_delay', 0))
            if kind == 'xorc':
                release(kind)
            if settings.get('after_quit_sleep'):
                seconds = float(settings['after_quit_sleep'])
                subprocess.run([str(root / 'bin' / 'sleep'), str(seconds)], check=True, timeout=seconds + 5)
            return
        if text.startswith(('/name ', '/rename ')) and not settings.get('ignore_names'):
            name = text.split(maxsplit=1)[1]
            title = settings.get('title', name + (' | repo' if kind == 'codex' else ''))
            print('\033]0;' + title + '\007', end='', flush=True)
            output = settings.get('rename_output', True)
            if output:
                print(output.format(name=name) if isinstance(output, str) else 'Renamed to ' + name, flush=True)
        print(screen, flush=True)
        report_turn(kind, settings.get('session', 'sess-1'), text, 'idle')


if __name__ == '__main__':
    main()
