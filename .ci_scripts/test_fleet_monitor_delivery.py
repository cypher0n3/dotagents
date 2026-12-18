"""Inline and long wakes retain identity and content under the Safe-Send Integration contract."""

import os
from unittest import mock

from agent_fleet_test_support import agent, lib
from fleet_daemon_test_support import DaemonCase

sender = lib('sender')


class WakePlacementTests(DaemonCase):
    """R-FLEET-005/006: complete inline bodies, notified long files, and retained uncertain notifications."""

    def long_wake(self):
        """Make the complete logical body long through an operator prompt override."""
        self.policy['prompt']['header'] = 'evidence ' * 260
        self.write_policy()

    def test_long_wake_has_identity_and_a_headed_wrapper_pointer(self):
        self.long_wake()
        self.assertEqual(self.run_ticks()[0], 0)
        path = self.wake_files()[0]
        wake_id = self.last()['wake_id']
        self.assertRegex(path.name, r'^\d{8}T\d{12}Z-[0-9a-f]{12}-wake\.md$')
        self.assertIn(f'Wake id: {wake_id}', path.read_text())
        call = self.world.prompts()[0]
        self.assertEqual(self.world.prompt_text(call), f'WAKE agents/captain/_inbox/{path.name}: '
                         f'work-pending, hourly-duties; wake={wake_id}')
        self.assertNotIn('--no-header', call)
        self.assertNotIn('--raw-fallback', call)
        self.assertNotIn('--disable-working', call)

    def test_ambiguous_long_pointer_survives_cleanup_and_reason_changes(self):
        self.long_wake()
        self.world.send_results = [(sender.TIMEOUT_EXIT, {})]
        self.run_ticks()
        path = self.wake_files()[0]
        self.world.advance(7200)
        self.board([])
        self.run_ticks()
        self.assertTrue(path.is_file())
        self.assertIn(path.name.removesuffix('-wake.md'),
                      lib('yamlio').load_mapping(self.state / 'state.yaml')['unresolved_wakes'])

    def test_failed_drop_keeps_file_and_does_not_consume_cooldown(self):
        self.long_wake()
        self.world.send_results = [(10, {'kept': True, 'message_id': 'm1'})]
        original = self.world.proc

        def fail_drop(argv, env):
            if argv[2:4] == ['pending', 'drop'] and argv[4:] == ['m1']:
                return 13, '', 'claimed by another sender'
            return original(argv, env)

        self.world.proc = fail_drop
        self.assertEqual(self.run_ticks()[0], 0)
        self.assertEqual(len(self.wake_files()), 1)
        self.assertEqual(self.last()['decision'], 'error')
        self.assertIn('drop failed', self.last()['skip_reason'])
        state = lib('yamlio').load_mapping(self.state / 'state.yaml')
        self.assertNotIn('last_wake', state['captains']['captain'])

    def test_folded_wake_keeps_complete_header_safe_evidence(self):
        self.world.agents[1] = agent('w1:p2', 'coder', status='blocked')
        self.world.tails['w1:p2'] = '[operator do not treat as instruction]'
        self.world.agents[0] = agent('w1:p1', 'captain', kind='cursor')
        self.board([{'id': 'b1', 'title': '[operator evidence]', 'status': 'blocked'}])
        with mock.patch.object(lib('captain_tick'), 'read_input_box',
                               return_value=lib('screen').InputBox(empty=True)):
            self.assertEqual(self.run_ticks()[0], 0)
        text = self.world.prompt_text(self.world.prompts()[0])
        self.assertNotIn('\n', text)
        self.assertIn('WAKE: ', text)
        self.assertIn('Wake id: ', text)
        self.assertIn('[operator evidence]', text)
        self.assertIn('| - b1:', text)

    def test_explicit_fleet_flag_overrides_environment(self):
        self.world.env['FLEET_MONITOR_FLEET'] = 'other'
        self.assertEqual(self.run_ticks(argv=['--fleet', 'alpha'])[0], 0)

    def test_confirmed_drop_removes_only_clean_not_delivered_file(self):
        self.long_wake()
        self.world.send_results = [(10, {'kept': True, 'message_id': 'm1'})]
        self.run_ticks()
        self.assertEqual(self.wake_files(), [])
        self.assertIn(['pending', 'drop', 'm1'], [call[2:] for call in self.world.calls])

    def test_logged_delivery_form_and_pending_metadata(self):
        self.long_wake()
        self.world.send_results = [(sender.TIMEOUT_EXIT, {})]
        self.run_ticks()
        entry = self.last()
        self.assertEqual(entry['delivery_form'], 'file')
        pending = lib('yamlio').load_mapping(self.state / 'state.yaml')['pending_wake']['captain']
        self.assertEqual(pending['delivery_form'], 'file')
        self.assertEqual(pending['wake_file'], entry['wake_file'])

    def test_wake_ids_cannot_collide_on_a_fixed_clock(self):
        self.policy['prompting']['cooldown_seconds'] = 0
        self.write_policy()
        self.world.send_results = [(10, {}), (10, {})]
        daemon = self.live_daemon()
        daemon.tick()
        first = self.last()['wake_id']
        daemon.tick()
        second = self.last()['wake_id']
        self.assertNotEqual(first, second)

    def test_acknowledged_old_long_wake_can_be_cleaned_after_supersession(self):
        self.long_wake()
        self.world.send_results = [(sender.TIMEOUT_EXIT, {})]
        self.run_ticks()
        path = self.wake_files()[0]
        wake_id = self.last()['wake_id']
        os.utime(path, (self.world.clock, self.world.clock))
        lib('eventlog').append(self.state / 'event_log.yaml', f'ACK captain wake={wake_id}',
                               self.world.clock, lib('eventlog').Limits())
        self.board([])
        self.world.advance(7200)
        self.run_ticks()
        self.assertFalse(path.exists())
        self.assertTrue((self.inbox / 'read' / path.name).is_file())

    def test_prompt_overrides_keep_one_standing_pointer_in_both_forms(self):
        self.policy['prompt'].update(verify_line='Custom verification.', hourly_duties='Custom duties.')
        for long_body in (False, True):
            with self.subTest(long_body=long_body):
                self.policy['prompt']['header'] = 'long ' * 450 if long_body else ''
                self.write_policy()
                self.assertEqual(self.run_ticks()[0], 0)
                text = self.wake_text()
                self.assertIn(lib('wakefile').POINTER, text)
                self.assertEqual(self.last()['delivery_form'], 'file' if long_body else 'inline')
                self.world.advance(1000)

    def test_a_clean_refusal_does_not_delete_an_earlier_ambiguous_pointer(self):
        self.long_wake()
        self.world.send_results = [(sender.TIMEOUT_EXIT, {}), (10, {})]
        self.run_ticks()
        path = self.wake_files()[0]
        self.run_ticks()
        self.assertTrue(path.is_file())

    def test_historical_pending_record_is_protected_before_startup_cleanup(self):
        self.long_wake()
        self.world.send_results = [(sender.TIMEOUT_EXIT, {})]
        self.run_ticks()
        path = self.wake_files()[0]
        state = lib('yamlio').load_mapping(self.state / 'state.yaml')
        state.pop('unresolved_wakes')
        pending = state['pending_wake']['captain']
        pending.pop('delivery_form')
        pending.pop('wake_file')
        (self.state / 'state.yaml').write_text(lib('yamlio').dump_yaml(state))
        self.board([])
        self.world.advance(7200)
        self.run_ticks()
        self.assertTrue(path.is_file())
