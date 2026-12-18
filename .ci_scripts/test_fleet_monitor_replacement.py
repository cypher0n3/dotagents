"""Run the manual replacement commands exclusively in a scratch home with fake schedulers."""

import copy
import os
import shlex
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

from agent_fleet_test_support import NO_XDG_ENV, lib, make_work_root
from git_test_support import scrubbed_os_environ

ROOT = Path(__file__).resolve().parents[1]
REFERENCE = ROOT / 'skills/agent-fleet/references/migrate-leader-wake.md'


class ManualReplacementTests(unittest.TestCase):
    """The documented commands move history and stop on an existing destination without running a live unit."""

    def run_commands(self, collision: bool = False) -> tuple[subprocess.CompletedProcess, Path]:
        """Seed one old installation and execute the actual fenced commands in its temporary environment."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        home, config, state = root / 'home', root / 'config', root / 'state'
        work = make_work_root(root)
        old_config, old_state = config / 'leader-wake/example', state / 'leader-wake/example'
        old_config.mkdir(parents=True)
        old_state.mkdir(parents=True)
        policy = copy.deepcopy(lib('policy').DEFAULT_POLICY)
        policy['captains'] = [lib('policy').new_captain('work_area', str(work), NO_XDG_ENV)]
        (old_config / 'policy.yaml').write_text(lib('yamlio').dump_yaml(policy))
        (old_state / 'state.yaml').write_text(lib('yamlio').dump_yaml(
            {'heartbeat': lib('wakefile').utc_iso(time.time())}))
        (old_state / 'event_log.yaml').write_text('- "history survives"\n')
        units = config / 'systemd/user'
        units.mkdir(parents=True)
        for unit in ('leader-wake@.service', 'leader-wake-watchdog@.service', 'leader-wake-watchdog@.timer'):
            (units / unit).write_text('old unit')
        (home / '.agents').mkdir(parents=True)
        (home / '.agents/skills').symlink_to(ROOT / 'skills', target_is_directory=True)
        binaries = root / 'bin'
        binaries.mkdir()
        (binaries / 'systemctl').write_text('#!/bin/sh\nprintf "%s\\n" "$*" >> "$HOME/scheduler.log"\n')
        (binaries / 'pgrep').write_text('#!/bin/sh\nexit 1\n')
        for binary in binaries.iterdir():
            binary.chmod(0o755)
        if collision:
            (config / 'agent-fleet/fleets/example').mkdir(parents=True)
        commands = REFERENCE.read_text().split('```bash\n', 1)[1].split('```', 1)[0]
        commands = commands.replace("'<path-key>' '<new-path>'",
                                    "'captains.0.inbox' " + shlex.quote(str(work / 'agents/captain/_inbox')))
        with scrubbed_os_environ():
            env = {**os.environ, 'HOME': str(home), 'XDG_CONFIG_HOME': str(config), 'XDG_STATE_HOME': str(state),
                   'PATH': str(binaries) + os.pathsep + os.environ['PATH']}
            result = subprocess.run(['bash', '-c', commands], env=env, capture_output=True, text=True, check=False)
        return result, root

    def test_documented_replacement_preserves_history_and_installs_new_units(self):
        result, root = self.run_commands()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        for base, moved in (('config', 'agent-fleet/fleets/example'), ('state', 'fleet-monitor/example')):
            self.assertFalse((root / base / 'leader-wake/example').exists())
            self.assertTrue((root / base / moved).is_dir())
        self.assertEqual((root / 'state/fleet-monitor/example/event_log.yaml').read_text(), '- "history survives"\n')
        units = root / 'config/systemd/user'
        self.assertEqual(sorted(path.name for path in units.iterdir()),
                         ['fleet-monitor-watchdog@.service', 'fleet-monitor-watchdog@.timer', 'fleet-monitor@.service'])
        calls = (root / 'home/scheduler.log').read_text()
        self.assertIn('--user daemon-reload', calls)
        self.assertIn('--user start fleet-monitor@example.service', calls)

    def test_existing_destination_stops_before_any_move(self):
        result, root = self.run_commands(collision=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('a new one already exists', result.stderr)
        self.assertTrue((root / 'config/leader-wake/example/policy.yaml').is_file())
        self.assertTrue((root / 'state/leader-wake/example/event_log.yaml').is_file())
        self.assertFalse((root / 'config/fleet-monitor/example/example').exists())
        self.assertTrue((root / 'config/systemd/user/leader-wake@.service').is_file())
        self.assertNotIn('daemon-reload', (root / 'home/scheduler.log').read_text())
