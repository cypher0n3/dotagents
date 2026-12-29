"""Fleet lifecycle commands using a private real herdr and inert agent programs."""

from __future__ import annotations

import contextlib
import json
import os
import shutil
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from agent_fleet_test_support import call_main, lib, make_work_root
from fleet_herdr_test_support import Session

fleet_agents = lib('fleet_agents')
eventlog = lib('eventlog')
yaml_lite = __import__('yaml_lite')
ROOT = Path(__file__).resolve().parent


NOW = 1_800_000_000.0
SCREENS = ROOT / "fixtures" / "herdr_screens"
CODEX_UUID = "4aa87815-c896-4f7b-bcb3-7edc7cda77dc"
OLD_UUID = "11111111-2222-4333-8444-555555555555"
AGY_ID = "conv-live-fixture"
EXIT_LINE = "from the exit line"
FLEET = "alpha"
KINDS = """\
kinds:
  pi:
    session_args: ["--resume", "{session_uuid}"]
    setting_args:
      model: ["--model", "{model}"]
      effort: ["--thinking", "{effort}"]
"""
MAP = f"""\
# fleet agents
root: agents
{KINDS}
agents:
  FleetCaptain:
    purpose: Dispatches the fleet.
    kind: pi
  Implementer:
    purpose: Writes code.
    kind: pi
    model: example model
    effort: high
    captain: FleetCaptain
    args: ["--flag", "two words"]
"""


XORC = """\
root: agents
kinds:
  xorc:
    session_args: ["-r", "{session_uuid}"]
    setting_args:
      backend: ["--backend", "{backend}"]
    launch:
      env:
        XDG_DATA_HOME: "{seat_dir}/data"
        XDG_STATE_HOME: "{seat_dir}/state"
      command: ["xorc", "--approval-mode", "approve-for-me"]
      final_args: ["{home}"]
agents:
  FleetCaptain:
    purpose: Dispatches the fleet.
    kind: pi
  Worker:
    purpose: Runs xorc.
    kind: xorc
    backend: example-backend
    seat_dir: /work/seat
    captain: FleetCaptain
"""


def config_text(name: str, kind: str) -> str:
    """Return a minimal fleet map with one captain and the named worker."""
    return (f"root: agents\nagents:\n  FleetCaptain:\n    purpose: Dispatches the fleet.\n    kind: pi\n"
            f"  {name}:\n    purpose: Does the work.\n    kind: {kind}\n")


class RealRunCase(unittest.TestCase):
    """Run production lifecycle I/O against real isolated processes."""

    def setUp(self) -> None:
        resources = contextlib.ExitStack()
        self.addCleanup(resources.close)
        temporary = resources.enter_context(tempfile.TemporaryDirectory(prefix='q9-'))
        self.base = Path(temporary).resolve()
        self.work = make_work_root(self.base, ('Implementer', 'FleetCaptain'))
        self.path = self.work / 'agents' / 'fleet-config.yaml'
        self.home = self.base / 'home'
        self.config_home = self.base / 'cfg'
        self.state = self.base / 'state'
        self.home_path = str(self.work / 'agents' / 'Implementer')
        self.herdr_root = self.base / 'herdr'
        binary = self.herdr_root / 'bin'
        binary.mkdir(parents=True)
        for name in ('pi', 'claude', 'codex', 'agy', 'cursor', 'cursor-agent', 'grok', 'xorc'):
            target = binary / name
            shutil.copyfile(ROOT / 'fleet_agent_stub.py', target)
            target.chmod(0o755)
        for kind in ('pi', 'claude', 'codex', 'agy', 'cursor', 'grok', 'xorc'):
            self.configure_stub(kind)
        self.session = Session(self, self.herdr_root, tree=self.base)
        self.env = {**self.session.env, 'HOME': str(self.home), 'XDG_CONFIG_HOME': str(self.config_home),
                    'XDG_STATE_HOME': str(self.state), 'FLEET_MONITOR_FLEET': FLEET,
                    'HERDR_WORKSPACE_ID': self.session.workspace,
                    'DOTAGENTS_STUB_ROOT': str(self.herdr_root)}
        self.pane = ''

    def write_config(self, text: str = MAP) -> None:
        """Write the fleet map exercised by the command, and give each agent a home as `agent add` would."""
        self.path.write_text(text, encoding='utf-8')
        agents = self.work / 'agents'
        for name in yaml_lite.loads(text).get('agents', {}):
            if not any(path.name.casefold() == name.casefold() for path in agents.iterdir()):
                (agents / name.lower()).mkdir()

    def write_registry(self) -> None:
        """Write the backend registry used by the custom-launch tests."""
        directory = self.config_home / "agent-fleet"
        directory.mkdir(parents=True)
        directory.joinpath("backends.yaml").write_text(
            "backends:\n- name: example-backend\n  type: local\n  endpoint: http://gpu.example:8080\n"
            "  models: [example-model]\n  lanes: 1\n  status: available\n", encoding="utf-8")

    def configure_stub(self, kind: str, **values) -> None:
        """Set terminal behavior in an inert test executable."""
        path = self.herdr_root / (kind + '.json')
        current = json.loads(path.read_text(encoding='utf-8')) if path.exists() else {}
        fixtures = {'codex': 'c_codex_57cols_idle.txt', 'agy': 'agy_idle.txt',
                    'grok': 'grok_idle.txt'}
        if 'screen' not in current and kind in fixtures:
            current['screen'] = (ROOT / 'fixtures' / 'herdr_screens' / fixtures[kind]).read_text(encoding='utf-8')
        if 'screen' not in current and kind == 'cursor':
            current['screen'] = ('  REVIEW DONE\n\n  → Add a follow-up\n\n\n'
                                 '  [repo] (main) {Auto} | ctx ━━━━╌╌╌╌╌╌ 40% | models 85% used | api 95% used')
        if 'screen' not in current and kind == 'claude':
            current['screen'] = '─' * 30 + '\n❯\n' + '─' * 30
        if kind == 'claude' and 'screen' not in values:
            if values.get('state') == 'working':
                current.setdefault('idle_screen', current['screen'])
                values['screen'] = '✶ Working… (1s · 1 tokens)\n' + current['idle_screen']
            elif values.get('state') == 'idle' and 'idle_screen' in current:
                values['screen'] = current.pop('idle_screen')
        if 'screen' in values and 'startup_screen' not in values:
            current.pop('startup_screen', None)
        pending = path.with_suffix('.new')
        pending.write_text(json.dumps({**current, **values}), encoding='utf-8')
        pending.replace(path)

    def start(self, kind: str = 'pi', name: str = 'Implementer', session: str = 'sess-1',
              screen: str | None = None, cwd: Path | None = None) -> str:
        """Start an inert agent in a real pane before exercising a relaunch or stop."""
        values = {'session': session}
        if screen is not None:
            values['screen'] = screen
        self.configure_stub(kind, **values)
        config = lib('workroot').config_for(self.env, self.work, work_root=self.work)
        directory = cwd or config.planned_home(name)
        directory.mkdir(parents=True, exist_ok=True)
        before = {row['pane_id'] for row in self.rows('pane')}
        self.session.command(['tab', 'create', '--workspace', self.session.workspace,
                              '--cwd', str(directory), '--env', 'DOTAGENTS_STUB_ROOT=' + str(self.herdr_root)])
        self.pane = next(row['pane_id'] for row in self.rows('pane') if row['pane_id'] not in before)
        self.session.command(['agent', 'start', name.casefold(), '--kind', kind, '--pane', self.pane])
        return self.pane

    def refresh_stub(self, kind: str) -> None:
        """Wait for a running inert process to read updated controls."""
        path = self.herdr_root / (kind + '.json')
        wanted = json.loads(path.read_text(encoding='utf-8'))
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            agents = [row for row in self.rows('agent') if row.get('agent') == kind]
            if agents:
                pane = agents[0]['pane_id']
                text = self.session.command(['pane', 'read', pane, '--source', 'visible'])
                state = wanted.get('state', 'idle')
                expected = '\n'.join(line.rstrip() for line in wanted.get('screen', '').splitlines()).strip()
                visible = '\n'.join(line.rstrip() for line in text.splitlines())
                actual = agents[0].get('agent_status')
                settled = actual == state or (state == 'idle' and actual in lib('reasons').READY)
                if expected in visible and settled:
                    return
            time.sleep(0.1)
        self.fail('stub did not apply controls: ' + kind)

    def rows(self, noun: str) -> list[dict]:
        """Return the actual server's rows."""
        return json.loads(self.session.command([noun, 'list']))['result'][noun + 's']

    def real_herdr(self, argv: list[str]) -> str:
        """Forward actual CLI replies with the transport error type expected by production."""
        response = self.session.raw(argv)
        if response.returncode:
            raise lib('herdr').HerdrUnavailable(response.stderr or response.stdout)
        return response.stdout

    def command(self, *argv: str, env: dict | None = None) -> tuple[int, str, str]:
        """Invoke the real lifecycle tool without injected herdr or send callbacks."""
        chosen = env or self.env

        def make_io(out, err):
            return fleet_agents.Io(env=chosen, cwd=self.work, home=self.home, now=lambda: NOW,
                                   out=out, err=err, herdr_run=getattr(self, "herdr_run", None),
                                   mono=time.monotonic, sleep=getattr(self, "sleep", time.sleep))
        with mock.patch.dict(os.environ, chosen, clear=True):
            return call_main(fleet_agents.main, list(argv), make_io)

    def shown(self, out: str) -> dict:
        """Read the command's public YAML output."""
        loaded = yaml_lite.loads(out)
        self.assertIsInstance(loaded, dict)
        return loaded

    def log_lines(self) -> list[str]:
        """Read lifecycle events written by the command."""
        matches = list(self.state.rglob(eventlog.EVENT_LOG)) if self.state.exists() else []
        return eventlog.entries(matches[0].read_text(encoding='utf-8')) if matches else []

    def calls(self) -> list[list[str]]:
        """Read calls forwarded to the real server by the isolation launcher."""
        path = self.herdr_root / 'herdr-calls.jsonl'
        return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []

    def starts(self) -> list[list[str]]:
        """Return actual agent-start invocations."""
        return [args for args in self.calls() if args[:2] == ['agent', 'start'] and '--help' not in args]

    @property
    def sends(self) -> list[dict]:
        """Return inputs received by the stub agent, after real terminal delivery."""
        path = self.herdr_root / 'stub-input.jsonl'
        return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []
