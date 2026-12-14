"""R-FLEET-122: render the documented launchd loop using shell defaults or XDG overrides."""

import os
import plistlib
import re
import subprocess
import tempfile
import unittest
from pathlib import Path

from agent_fleet_test_support import SKILL
from git_test_support import scrubbed_os_environ

JOBS = ('fleet-monitor', 'fleet-monitor-watchdog', 'coordinator-hygiene', 'coordinator-seat-watch')
XDG_DEFAULTS = {'XDG_CONFIG_HOME': '.config', 'XDG_STATE_HOME': '.local/state',
                'XDG_DATA_HOME': '.local/share', 'XDG_CACHE_HOME': '.cache'}


class PlistSetupTests(unittest.TestCase):
    def render(self, overrides=False, lint_fails=False):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        home = root / 'home & <operator>|\\ space'
        (home / '.agents').mkdir(parents=True)
        (home / '.agents/skills').symlink_to(SKILL.parent, target_is_directory=True)
        binaries = root / 'bin'
        binaries.mkdir()
        binary = binaries / 'plutil'
        binary.write_text('#!/bin/sh\n[ "$#" -eq 2 ] && [ "$1" = -lint ] && [ -f "$2" ] || exit 99\n'
                          'printf "%s\\n" "$2" >> "$HOME/plutil.calls"\n'
                          '[ "$FAIL_PLUTIL" = 0 ] || exit 9\n')
        binary.chmod(0o755)
        source = (SKILL / 'references/fleet-monitor-setup.md').read_text()
        section = re.split(r'## `macOS` User Agents\n', source, maxsplit=1, flags=re.IGNORECASE)[1]
        commands = section.split('```bash\n', 1)[1].split('```', 1)[0]
        with scrubbed_os_environ():
            env = {key: value for key, value in os.environ.items() if key not in XDG_DEFAULTS}
            env.update(HOME=str(home), PATH=str(binaries) + os.pathsep + env['PATH'],
                       FAIL_PLUTIL='1' if lint_fails else '0')
            if overrides:
                env.update({key: str(root / ('custom & <' + key + '>|\\ root')) for key in XDG_DEFAULTS})
            result = subprocess.run(['bash', '-c', commands], env=env, capture_output=True, text=True, check=False)
        expected = {key: env.get(key, str(home / suffix)) for key, suffix in XDG_DEFAULTS.items()}
        directory = Path(expected['XDG_CONFIG_HOME']) / 'fleet-monitor/example/launchd'
        return result, home, expected, directory

    def test_documented_loop_renders_all_jobs_with_defaults_and_overrides(self):
        for overrides in (False, True):
            with self.subTest(overrides=overrides):
                result, home, expected, directory = self.render(overrides=overrides)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertEqual(sorted(path.name for path in directory.glob('*.plist')),
                                 sorted(f'{name}.example.plist' for name in JOBS))
                checked = (home / 'plutil.calls').read_text().splitlines()
                self.assertEqual(checked, [str(directory / f'{name}.example.plist') for name in JOBS])
                for name in JOBS:
                    path = directory / f'{name}.example.plist'
                    text = path.read_text()
                    self.assertNotRegex(text, r'@[A-Z_]+@')
                    job = plistlib.loads(text.encode())
                    self.assertEqual(job['Label'], name + '.example')
                    env = job['EnvironmentVariables']
                    self.assertEqual(env['HOME'], str(home))
                    self.assertEqual({key: env[key] for key in expected}, expected)
                    self.assertEqual(env['PATH'].split(':')[0], str(home / '.local/bin'))
                    self.assertTrue(job['ProgramArguments'][2].startswith(str(home / '.agents') + '/'))
                    self.assertEqual(job['ProgramArguments'][3:5], ['--fleet', 'example'])
                    for key in ('StandardOutPath', 'StandardErrorPath'):
                        self.assertTrue(job[key].startswith(expected['XDG_STATE_HOME'] + '/fleet-monitor/example/'))

    def test_plutil_failure_stops_the_copy_loop(self):
        result, home, _expected, directory = self.render(lint_fails=True)
        self.assertEqual(result.returncode, 9)
        self.assertEqual(len((home / 'plutil.calls').read_text().splitlines()), 1)
        self.assertEqual(len(list(directory.glob('*.plist'))), 1)
