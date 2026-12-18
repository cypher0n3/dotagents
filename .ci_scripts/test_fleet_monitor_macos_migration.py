"""R-FLEET-122: execute the documented BSD-compatible moves with fake launchctl and policy commands."""

import os
import re
import subprocess
import tempfile
import unittest
from pathlib import Path

from git_test_support import scrubbed_os_environ
from test_fleet_monitor_replacement import REFERENCE


class MacReplacementTests(unittest.TestCase):
    def run_commands(self, collision=False, missing_state=False):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        home, config, state = root / 'home', root / 'config', root / 'state'
        for base in (config, state):
            (base / 'leader-wake/example').mkdir(parents=True)
        (config / 'leader-wake/example/policy.yaml').write_text('policy survives\n')
        (state / 'leader-wake/example/event_log.yaml').write_text('history survives\n')
        agents = home / 'Library/LaunchAgents'
        agents.mkdir(parents=True)
        (agents / 'leader-wake-watchdog.example.plist').write_text('old watchdog')
        binaries = root / 'bin'
        binaries.mkdir()
        (binaries / 'launchctl').write_text('#!/bin/sh\n[ "$1" = bootout ] || exit 99\n'
                                            'printf "%s\\n" "$*" >> "$HOME/scheduler.log"\n')
        (binaries / 'mv').write_text('#!/bin/sh\n[ "$1" = -n ] || exit 99\nexec /bin/mv "$@"\n')
        (binaries / 'python3').write_text('#!/bin/sh\n[ -z "${LEADER_WAKE_FLEET+x}" ] || exit 99\n'
                                          '[ "$FLEET_MONITOR_FLEET" = example ] || exit 99\n')
        for binary in binaries.iterdir():
            binary.chmod(0o755)
        if collision:
            (config / 'agent-fleet/fleets/example').mkdir(parents=True)
        if missing_state:
            (state / 'leader-wake/example/event_log.yaml').unlink()
            (state / 'leader-wake/example').rmdir()
        commands = re.split(r'## Manual macOS Replacement\n', REFERENCE.read_text(),
                            maxsplit=1, flags=re.IGNORECASE)[1]
        commands = commands.split('```bash\n', 1)[1].split('```', 1)[0]
        with scrubbed_os_environ():
            env = {**os.environ, 'HOME': str(home), 'XDG_CONFIG_HOME': str(config), 'XDG_STATE_HOME': str(state),
                   'LEADER_WAKE_FLEET': 'example', 'PATH': str(binaries) + os.pathsep + os.environ['PATH']}
            result = subprocess.run(['bash', '-c', commands], env=env, capture_output=True, text=True, check=False)
        return result, root

    def test_mac_moves_preserve_history_and_remove_old_login_job(self):
        result, root = self.run_commands()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        for base, moved in (('config', 'agent-fleet/fleets/example'), ('state', 'fleet-monitor/example')):
            self.assertFalse((root / base / 'leader-wake/example').exists())
            self.assertTrue((root / base / moved).is_dir())
        self.assertEqual((root / 'config/agent-fleet/fleets/example/policy.yaml').read_text(), 'policy survives\n')
        self.assertEqual((root / 'state/fleet-monitor/example/event_log.yaml').read_text(), 'history survives\n')
        self.assertFalse((root / 'home/Library/LaunchAgents/leader-wake-watchdog.example.plist').exists())
        self.assertRegex((root / 'home/scheduler.log').read_text(),
                         r'^bootout gui/\d+/leader-wake-watchdog\.example\n$')

    def test_existing_destination_refuses_nesting_or_history_loss(self):
        result, root = self.run_commands(collision=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertTrue((root / 'config/leader-wake/example/policy.yaml').is_file())
        self.assertFalse((root / 'config/agent-fleet/fleets/example/example').exists())
        self.assertTrue((root / 'home/Library/LaunchAgents/leader-wake-watchdog.example.plist').exists())

    def test_missing_old_state_stops_before_config_move(self):
        result, root = self.run_commands(missing_state=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertTrue((root / 'config/leader-wake/example/policy.yaml').is_file())
        self.assertTrue((root / 'home/Library/LaunchAgents/leader-wake-watchdog.example.plist').exists())
