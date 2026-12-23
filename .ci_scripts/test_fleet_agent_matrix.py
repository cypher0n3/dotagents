"""Production lifecycle commands for every kind, with real isolated herdr and inert programs."""

from __future__ import annotations

import copy
import json

from agent_fleet_test_support import lib

from fleet_agent_real_support import RealRunCase, config_text
from fleet_query_test_support import UNVERIFIED_GROK
import test_fleet_agent_trust as trust_cases


class KindLifecycleTests(RealRunCase):
    """Each verified kind launches, resumes, and stops through fleet_agents."""

    def lifecycle(self, kind: str) -> None:
        name = 'Implementer'
        home = self.work / 'agents' / name
        self.write_config(config_text(name, kind))
        if kind == 'claude':
            self.home.mkdir(parents=True, exist_ok=True)
            (self.home / '.claude.json').write_text(
                json.dumps({'projects': {str(home): {'hasTrustDialogAccepted': True}}}), encoding='utf-8')
        elif kind == 'codex':
            trust_cases.TrustTests.write_codex_trust(self, home)
        elif kind == 'cursor':
            trust_cases.TrustTests.write_cursor_trust(self, home)
        elif kind == 'agy':
            trust_cases.TrustTests.write_settings(self, home, listed=True)
        code, out, err = self.command('agent', 'launch', name)
        self.assertEqual((code, err), (0, ''), kind)
        pane = self.shown(out)['pane']
        self.assertTrue(any(row.get('agent') == kind and row['pane_id'] == pane for row in self.rows('agent')))
        session = 'matrix-session'
        if kind == 'claude':
            # A kind filed by start folder needs its transcript in place before the exit (R-FLEET-214).
            session = '6f1d2c3b-4a5e-4f60-8a7b-9c0d1e2f3a4b'
            store = self.home / '.claude' / 'projects' / lib('session_move').folder_slug(home)
            store.mkdir(parents=True, exist_ok=True)
            (store / f'{session}.jsonl').write_text('transcript\n', encoding='utf-8')
        code, out, err = self.command('agent', 'relaunch', name, '--session', session)
        self.assertEqual((code, err), (0, ''), kind)
        self.assertEqual(self.shown(out)['session'], session)
        self.assertEqual(self.shown(out)['pane'], pane)
        code, out, err = self.command('agent', 'stop', name)
        self.assertEqual((code, err), (0, ''), kind)
        self.assertFalse(self.shown(out)['running'])
        process = json.loads(self.session.command(['pane', 'process-info', '--pane', pane]))['result']['process_info']
        self.assertEqual(process['shell_pid'], process['foreground_process_group_id'])
        self.assertFalse(any(call[:2] == ['tab', 'close'] for call in self.calls()))

    def test_verified_actions_adopt_only_the_selected_fleet(self) -> None:
        """Actual launch, ordinary resume and stop adopt; shared peer lookups stay read-only (R-FLEET-158)."""
        self.write_config(config_text('Implementer', 'pi'))
        old = self.config_home / 'fleet-monitor' / 'alpha'
        new = self.config_home / 'agent-fleet' / 'fleets' / 'alpha'
        old.mkdir(parents=True)
        policy = copy.deepcopy(lib('policy').DEFAULT_POLICY)
        policy['captains'] = [lib('policy').new_captain('work_area', str(self.work), self.env)]
        contents = ('# preserve operator formatting\n' + lib('yamlio').dump_yaml(policy)).encode()
        (old / 'policy.yaml').write_bytes(contents)
        peer = old.parent / 'beta'
        peer.mkdir()
        (peer / 'policy.yaml').write_bytes(contents)
        actions = (('launch', ()), ('relaunch', ('--session', 'adoption-session')), ('stop', ()))
        for action, flags in actions:
            with self.subTest(action=action):
                code, _out, err = self.command('agent', action, 'Implementer', *flags)
                self.assertEqual((code, err), (0, f'Note: moved {old} to {new}\n'))
                self.assertFalse(old.exists())
                self.assertEqual((new / 'policy.yaml').read_bytes(), contents)
                self.assertEqual((peer / 'policy.yaml').read_bytes(), contents)
                self.assertFalse((new.parent / 'beta').exists())
                if action != 'stop':
                    new.rename(old)

    def test_pi_lifecycle(self) -> None:
        self.lifecycle('pi')

    def test_claude_lifecycle(self) -> None:
        self.lifecycle('claude')

    def test_codex_lifecycle(self) -> None:
        self.lifecycle('codex')

    def test_cursor_lifecycle(self) -> None:
        self.lifecycle('cursor')

    def test_agy_lifecycle(self) -> None:
        self.lifecycle('agy')

    def test_unverified_grok_is_only_previewed(self) -> None:
        self.write_config(config_text('Implementer', 'grok') + UNVERIFIED_GROK)
        for action, flags in (('launch', []), ('relaunch', ['--fresh'])):
            if action == 'relaunch':
                self.session.command(['tab', 'create', '--workspace', self.session.workspace,
                                      '--cwd', self.home_path, '--label', 'Implementer'])
            code, out, err = self.command('agent', action, 'Implementer', *flags)
            self.assertEqual((code, err), (0, ''))
            self.assertTrue(self.shown(out)['dry_run'])
            self.assertFalse(self.shown(out)['verified'])
        code, out, err = self.command('agent', 'stop', 'Implementer')
        self.assertEqual((code, err), (0, ''))
        self.assertTrue(self.shown(out)['dry_run'])
        self.assertFalse(self.shown(out)['checks']['running'])
        self.assertEqual(self.starts(), [])
        self.assertEqual(self.sends, [])

    def test_xorc_without_a_launch_template_is_refused(self) -> None:
        self.write_config(config_text('Implementer', 'xorc'))
        for action, flags in (('launch', []), ('relaunch', ['--fresh'])):
            code, _out, err = self.command('agent', action, 'Implementer', *flags)
            self.assertEqual(code, 1)
            self.assertIn('refused', err)
        code, out, err = self.command('agent', 'stop', 'Implementer')
        self.assertEqual((code, err), (0, ''))
        self.assertFalse(self.shown(out)['running'])
        self.assertEqual(self.starts(), [])
        self.assertEqual(self.sends, [])
