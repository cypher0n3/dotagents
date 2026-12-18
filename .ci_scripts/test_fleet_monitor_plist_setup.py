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

JOBS = ('fleet-monitor', 'fleet-monitor-watchdog', 'quartermaster-hygiene', 'quartermaster-seat-watch')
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
        section = re.split(r'## macOS User Agents\n', source, maxsplit=1, flags=re.IGNORECASE)[1]
        commands = section.split('```bash\n', 1)[1].split('```', 1)[0]
        with scrubbed_os_environ():
            env = {key: value for key, value in os.environ.items() if key not in XDG_DEFAULTS}
            env.update(HOME=str(home), PATH=str(binaries) + os.pathsep + env['PATH'],
                       FAIL_PLUTIL='1' if lint_fails else '0')
            if overrides:
                env.update({key: str(root / ('custom & <' + key + '>|\\ root')) for key in XDG_DEFAULTS})
            result = subprocess.run(['bash', '-c', commands], env=env, capture_output=True, text=True, check=False)
        expected = {key: env.get(key, str(home / suffix)) for key, suffix in XDG_DEFAULTS.items()}
        directory = Path(expected['XDG_CONFIG_HOME']) / 'agent-fleet/fleets/example/launchd'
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


class ManualMoveTests(unittest.TestCase):
    """The documented fallback when a move's helper fails, run with a fake launchctl only: it keeps each job's
    state for running enabled jobs and refuses unsupported manual preconditions before mutation."""

    def run_fallback(self, states, sticky=(), failing=(), partial=(), transient=(), unreadable=()):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        config, home, binaries = root / 'config', root / 'home', root / 'bin'
        old = config / 'fleet-monitor/example/launchd'
        old.mkdir(parents=True)
        (home / 'loaded').mkdir(parents=True)
        (home / 'sticky').mkdir()
        (home / 'failing').mkdir()
        (home / 'partial').mkdir()
        (home / 'unloaded').mkdir()
        (home / 'transient').mkdir()
        (home / 'finishing').mkdir()
        (home / 'unreadable').mkdir()
        binaries.mkdir()
        for job in ('fleet-monitor', 'fleet-monitor-watchdog', 'quartermaster-hygiene', 'quartermaster-seat-watch'):
            (old / f'{job}.example.plist').write_text('<plist/>\n')
            if job in states:
                (home / 'loaded' / f'{job}.example').write_text(states[job])
        for job in sticky:
            (home / 'sticky' / f'{job}.example').write_text('')
        for job in failing:
            (home / 'failing' / f'{job}.example').write_text('')
        for job in partial:
            (home / 'partial' / f'{job}.example').write_text('')
        for job in transient:
            (home / 'transient' / f'{job}.example').write_text('')
        for job in unreadable:
            (home / 'unreadable' / f'{job}.example').write_text('')
        (binaries / 'launchctl').write_text(
            '#!/bin/sh\n'
            'echo "$*" >> "$HOME/launchctl.log"\n'
            'case "$1" in\n'
            'print-disabled) printf \'disabled services = {\\n\\t"%s" => disabled\\n}\\n\' '
            '"fleet-monitor-watchdog.example" ;;\n'
            'print) label=${2##*/}\n'
            '  [ ! -f "$HOME/unreadable/$label" ] || exit 5\n'
            '  if [ -f "$HOME/finishing/$label" ]; then\n'
            '    count=$(cat "$HOME/finishing/$label")\n'
            '    if [ "$count" -gt 0 ]; then echo $((count - 1)) > "$HOME/finishing/$label"; '
            'printf \'%s = {\\n\\tstate = SIGTERMed\\n}\\n\' "$2"; exit 0; fi\n'
            '    rm "$HOME/finishing/$label"\n'
            '  fi\n'
            '  if [ -f "$HOME/loaded/$label" ]; then printf \'%s = {\\n\\tstate = %s\\n}\\n\' "$2" '
            '"$(cat "$HOME/loaded/$label")"; else echo "Could not find service" >&2; exit 113; fi ;;\n'
            'bootout) [ ! -f "$HOME/failing/${2##*/}" ] || exit 5\n'
            '  label=${2##*/}\n'
            '  [ -f "$HOME/sticky/$label" ] || mv "$HOME/loaded/$label" "$HOME/unloaded/$label"\n'
            '  if [ -f "$HOME/transient/$label" ]; then echo 2 > "$HOME/finishing/$label"; exit 5; fi\n'
            '  [ ! -f "$HOME/partial/$label" ] || exit 5 ;;\n'
            'bootstrap) label=${3##*/}; label=${label%.plist}\n'
            '  printf running > "$HOME/loaded/$label" ;;\n'
            'esac\n')
        (binaries / 'launchctl').chmod(0o755)
        (binaries / 'sleep').write_text('#!/bin/sh\nexit 0\n')
        (binaries / 'sleep').chmod(0o755)
        source = (SKILL / 'references/fleet-monitor-setup.md').read_text()
        section = re.split(r'## macOS User Agents\n', source, maxsplit=1, flags=re.IGNORECASE)[1]
        block = next(block.split('```', 1)[0] for block in section.split('```sh\n')[1:] if 'mv -n "$old"' in block)
        with scrubbed_os_environ():
            env = {**os.environ, 'HOME': str(home), 'XDG_CONFIG_HOME': str(config),
                   'PATH': str(binaries) + os.pathsep + os.environ['PATH']}
            result = subprocess.run(['sh', '-c', block + '\necho after the block\n'], env=env, capture_output=True,
                                    text=True, check=False)
        calls = [call for call in (home / 'launchctl.log').read_text().splitlines()
                 if call.startswith(('bootout', 'bootstrap'))]
        actual = {path.name.removesuffix('.example'): path.read_text() for path in (home / 'loaded').iterdir()}
        self.assertEqual(actual, states)
        return result, config, home, calls

    def test_the_manual_fallback_reloads_exactly_the_running_jobs(self):
        result, config, home, calls = self.run_fallback(
            {'fleet-monitor': 'running'})
        self.assertEqual(result.returncode, 0, result.stderr)
        new = config / 'agent-fleet/fleets/example/launchd'
        self.assertFalse((config / 'fleet-monitor/example').exists())
        self.assertTrue((new / 'fleet-monitor.example.plist').is_file())
        self.assertEqual(calls, [f'bootout gui/{os.getuid()}/fleet-monitor.example',
                                 f'bootstrap gui/{os.getuid()} {new}/fleet-monitor.example.plist'])
        self.assertFalse((home / 'loaded/quartermaster-hygiene.example').exists())

    def test_loaded_idle_or_disabled_jobs_refuse_manual_move_before_mutation(self):
        for label, state in (("quartermaster-hygiene", "not running"),
                             ("quartermaster-hygiene", "SIGTERMed"),
                             ("fleet-monitor-watchdog", "running")):
            with self.subTest(label=label, state=state):
                result, config, _home, calls = self.run_fallback({'fleet-monitor': 'running', label: state})
                self.assertTrue((config / 'fleet-monitor/example/launchd').is_dir())
                self.assertFalse((config / 'agent-fleet').exists())
                self.assertEqual(calls, [])
                self.assertIn('use the fleet tool', result.stderr)

    def test_unreadable_manual_state_is_not_mistaken_for_unloaded(self):
        result, config, _home, calls = self.run_fallback(
            {'fleet-monitor': 'running'}, unreadable=('fleet-monitor',))
        self.assertTrue((config / 'fleet-monitor/example/launchd').is_dir())
        self.assertFalse((config / 'agent-fleet').exists())
        self.assertEqual(calls, [])
        self.assertIn('cannot read fleet-monitor.example', result.stderr)

    def test_manual_undo_waits_out_sigtermed_before_reloading_the_original_job(self):
        result, config, _home, calls = self.run_fallback(
            {'fleet-monitor': 'running', 'quartermaster-hygiene': 'running'}, transient=('fleet-monitor',))
        old = config / 'fleet-monitor/example/launchd'
        self.assertTrue(old.is_dir())
        self.assertFalse((config / 'agent-fleet').exists())
        self.assertIn(f'bootstrap gui/{os.getuid()} {old}/fleet-monitor.example.plist', calls)
        self.assertIn('after the block', result.stdout)

    def test_a_job_that_stays_loaded_stops_the_fallback_after_loading_the_others_again(self):
        result, config, _home, calls = self.run_fallback(
            {'fleet-monitor': 'running', 'quartermaster-hygiene': 'running'}, sticky=('quartermaster-hygiene',))
        old = config / 'fleet-monitor/example/launchd'
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('after the block', result.stdout)
        self.assertIn('launchctl bootout left quartermaster-hygiene.example loaded', result.stderr)
        self.assertTrue(old.is_dir())
        self.assertFalse((config / 'agent-fleet').exists())
        self.assertEqual(calls, [f'bootout gui/{os.getuid()}/fleet-monitor.example',
                                 f'bootout gui/{os.getuid()}/quartermaster-hygiene.example',
                                 f'bootstrap gui/{os.getuid()} {old}/fleet-monitor.example.plist'])

    def test_a_failing_bootout_of_the_second_job_loads_the_first_again_from_the_old_folder(self):
        result, config, _home, calls = self.run_fallback(
            {'fleet-monitor': 'running', 'quartermaster-hygiene': 'running'}, failing=('quartermaster-hygiene',))
        old = config / 'fleet-monitor/example/launchd'
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('after the block', result.stdout)
        self.assertTrue(old.is_dir())
        self.assertFalse((config / 'agent-fleet').exists())
        self.assertEqual(calls, [f'bootout gui/{os.getuid()}/fleet-monitor.example',
                                 f'bootout gui/{os.getuid()}/quartermaster-hygiene.example',
                                 f'bootstrap gui/{os.getuid()} {old}/fleet-monitor.example.plist'])

    def test_a_bootout_that_unloads_then_fails_restores_both_attempted_jobs(self):
        result, config, _home, calls = self.run_fallback(
            {'fleet-monitor': 'running', 'quartermaster-hygiene': 'running'}, partial=('quartermaster-hygiene',))
        old = config / 'fleet-monitor/example/launchd'
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('after the block', result.stdout)
        self.assertTrue(old.is_dir())
        self.assertFalse((config / 'agent-fleet').exists())
        self.assertEqual(calls, [f'bootout gui/{os.getuid()}/fleet-monitor.example',
                                 f'bootout gui/{os.getuid()}/quartermaster-hygiene.example',
                                 f'bootstrap gui/{os.getuid()} {old}/fleet-monitor.example.plist',
                                 f'bootstrap gui/{os.getuid()} {old}/quartermaster-hygiene.example.plist'])
