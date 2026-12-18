"""Offline checks for controls consumed by the inert lifecycle test program."""

import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from fleet_agent_stub import control, release, report, report_turn, source_for


class StubControlTests(unittest.TestCase):
    """Only explicit test controls configure the stub."""

    def test_absent_control_is_empty(self):
        with tempfile.TemporaryDirectory() as name:
            self.assertEqual(control(Path(name), 'pi'), {})

    def test_control_reads_the_requested_kind(self):
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            (root / 'pi.json').write_text('{"session": "test-id"}', encoding='utf-8')
            self.assertEqual(control(root, 'pi'), {'session': 'test-id'})
            self.assertEqual(control(root, 'codex'), {})

    def test_antigravity_uses_its_native_integration_source(self):
        self.assertEqual(source_for('agy'), 'herdr:antigravity_cli')
        self.assertEqual(source_for('pi'), 'herdr:pi')


class StubReportTests(unittest.TestCase):
    """Check report serialization and transport errors without launching an agent."""

    def test_report_carries_real_session_and_state(self):
        with mock.patch('fleet_agent_stub.socket.socket') as factory:
            connection = factory.return_value.__enter__.return_value
            connection.makefile.return_value.__enter__.side_effect = lambda: io.BytesIO(b'{"result":{"type":"ok"}}\n')
            with mock.patch.dict('os.environ', {'HERDR_PANE_ID': 'w1:p9', 'HERDR_SOCKET_PATH': '/work/herdr.sock'}):
                report('pi', 'session-1', 'working', announce=True)
            payload = json.loads(connection.sendall.call_args_list[0].args[0])
            self.assertEqual(payload['method'], 'pane.report_agent')
            params = payload['params']
            self.assertEqual(params['pane_id'], 'w1:p9')
            self.assertEqual(params['source'], 'herdr:pi')
            self.assertEqual(params['state'], 'working')
            self.assertEqual(params['agent_session_id'], 'session-1')
            self.assertNotIn('resume_argv', params)
            self.assertGreater(params['seq'], 0)
            connection.settimeout.assert_called_with(5)
            connection.connect.assert_called_with('/work/herdr.sock')
            announcement = json.loads(connection.sendall.call_args_list[1].args[0])
            self.assertEqual(announcement['method'], 'pane.report_agent_session')
            self.assertEqual(announcement['params']['session_start_source'], 'startup')
            self.assertEqual(announcement['params']['agent_session_id'], 'session-1')
            self.assertNotIn('state', announcement['params'])

    def test_rejected_report_is_not_silently_accepted(self):
        with mock.patch('fleet_agent_stub.socket.socket') as factory:
            connection = factory.return_value.__enter__.return_value
            connection.makefile.return_value.__enter__.return_value = io.BytesIO(b'{"error":{"code":"refused"}}\n')
            with mock.patch.dict('os.environ', {'HERDR_PANE_ID': 'w1:p9', 'HERDR_SOCKET_PATH': '/work/herdr.sock'}):
                with self.assertRaisesRegex(RuntimeError, 'refused'):
                    report('pi', '')
            params = json.loads(connection.sendall.call_args.args[0])['params']
            self.assertNotIn('agent_session_id', params)
            self.assertNotIn('resume_argv', params)


class StubReleaseTests(unittest.TestCase):
    """Release uses the same native source that claimed the real pane."""

    def test_release_clears_only_its_own_source(self):
        with mock.patch('fleet_agent_stub.transmit') as transmit:
            with mock.patch.dict('os.environ', {'HERDR_PANE_ID': 'w1:p9'}):
                release('xorc')
        method, params = transmit.call_args.args
        self.assertEqual(method, 'pane.release_agent')
        self.assertEqual(params['pane_id'], 'w1:p9')
        self.assertEqual(params['source'], 'q9:xorc')
        self.assertEqual(params['agent'], 'xorc')
        self.assertGreater(params['seq'], 0)


class NativeProducerTests(unittest.TestCase):
    """Native session-only hooks never claim lifecycle state or release it."""

    def test_native_session_only_report_does_not_override_screen_detection(self):
        with mock.patch('fleet_agent_stub.transmit') as transmit:
            with mock.patch.dict('os.environ', {'HERDR_PANE_ID': 'w1:p9'}):
                report('codex', 'session-1', 'working', announce=True)
        self.assertEqual(transmit.call_count, 1)
        method, params = transmit.call_args.args
        self.assertEqual(method, 'pane.report_agent_session')
        self.assertNotIn('state', params)
        self.assertEqual(params['agent_session_id'], 'session-1')

    def test_native_state_without_a_session_event_does_not_send_reports(self):
        with mock.patch('fleet_agent_stub.transmit') as transmit:
            with mock.patch.dict('os.environ', {'HERDR_PANE_ID': 'w1:p9'}):
                report('claude', '', 'blocked')
        transmit.assert_not_called()

    def test_local_pi_commands_do_not_emit_model_turn_state(self):
        with mock.patch('fleet_agent_stub.transmit') as transmit:
            with mock.patch.dict('os.environ', {'HERDR_PANE_ID': 'w1:p9'}):
                for command in ('/quit', '/exit', '/name Implementer', '/rename Reviewer'):
                    for state in ('working', 'idle'):
                        report_turn('pi', '', command, state)
        transmit.assert_not_called()

    def test_pi_model_input_emits_start_and_settled_state(self):
        with mock.patch('fleet_agent_stub.transmit') as transmit:
            with mock.patch.dict('os.environ', {'HERDR_PANE_ID': 'w1:p9'}):
                report_turn('pi', 'session-1', 'Review the change', 'working')
                report_turn('pi', 'session-1', 'Review the change', 'idle')
        self.assertEqual([call.args[0] for call in transmit.call_args_list],
                         ['pane.report_agent', 'pane.report_agent'])
        self.assertEqual([call.args[1]['state'] for call in transmit.call_args_list], ['working', 'idle'])
        self.assertTrue(all(call.args[1]['agent_session_id'] == 'session-1' for call in transmit.call_args_list))
