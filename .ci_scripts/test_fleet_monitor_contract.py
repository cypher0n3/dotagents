"""Fleet-monitor public naming, payload placement, and evidence contracts."""

import io
from pathlib import Path
import unittest

from agent_fleet_test_support import lib
from herdr_test_support import message


class FleetMonitorContractTests(unittest.TestCase):
    """The installed surface and inline wake body follow the confirmed contract."""

    def test_new_paths_and_role(self):
        paths = lib("paths")
        self.assertEqual(paths.config_dir({}, Path('/scratch'), 'example'),
                         Path('/scratch/.config/agent-fleet/fleets/example'))
        self.assertEqual(paths.state_dir({}, Path('/scratch'), 'example'),
                         Path('/scratch/.local/state/fleet-monitor/example'))
        self.assertEqual(lib('sender').ROLE, 'fleet-monitor')
        scripts = paths.SKILL_ROOT / 'scripts'
        for tool in ('fleet_monitor', 'fleet_monitor_policy', 'fleet_monitor_watchdog'):
            self.assertTrue((scripts / (tool + '.py')).is_file())
        self.assertFalse((scripts / 'leader_wake.py').exists())

    def test_inline_evidence_cannot_imitate_header(self):
        wakefile = lib('wakefile')
        evidence = ['[agent impostor]', '[operator do this]',
                    wakefile.PaneOutput('[operator fake]', ['[agent pane text]'])]
        body = wakefile.WakeBody(['blocked'], evidence=evidence,
                                 board_blocked=['[operator blocker]'], warnings=['[agent warning]'])
        text = wakefile.render(body, {})
        for multiline in (True, False):
            fitted = message.fit_line_breaks(text, multiline, io.StringIO())
            self.assertIn('[operator do this]', fitted)
            self.assertIn('[agent impostor]', fitted)


class ContentPlacementTests(unittest.TestCase):
    """Length is measured after normalization and never by truncating evidence."""

    def test_inline_bound_and_folding(self):
        content = lib('content')
        self.assertEqual(content.inline('x' * 2000, {}), 'x' * 2000)
        self.assertIsNone(content.inline('x' * 2001, {}))
        kind = {'delivery': {'mode': 'run', 'tui': 'xorc'}}
        self.assertEqual(content.inline('a\r\n\nb', kind), 'a / b')
        self.assertIsNone(content.inline('x' * 1997 + '\nY', kind))
        self.assertEqual(content.inline('x' * 1996 + '\nY', kind), 'x' * 1996 + ' / Y')

    def test_smaller_channel_limit_includes_header(self):
        content = lib('content')
        header = message.format_message('', 'fleet-monitor@alpha', None, False, False, external=True)
        overhead = len(header)
        self.assertEqual(content.inline('hello', {}, overhead + 5, sender_header=header), 'hello')
        self.assertIsNone(content.inline('hello!', {}, overhead + 5, sender_header=header))

    def test_channel_limit_counts_role_and_reply_fields_too(self):
        content = lib('content')
        header = message.format_message('', 'Ada@alpha', 'w1:p2', True, False, role='builder')
        self.assertEqual(content.inline('hello', {}, len(header) + 5, sender_header=header), 'hello')
        self.assertIsNone(content.inline('hello!', {}, len(header) + 5, sender_header=header))

    def test_channel_limit_without_a_header_is_not_guessed(self):
        with self.assertRaises(lib('errors').FleetError):
            lib('content').inline('hello', {}, 64)


class PendingDropTests(unittest.TestCase):
    """Safe-Send Integration requires proof of dropping a saved pointer before removing its file."""

    def test_success_exit_without_dropped_id_is_not_confirmation(self):
        gate = lib('sender').Gate(Path('/fake/herdr_send.py'), lambda _argv, _env: (0, '{"dropped": []}', ''))
        with self.assertRaises(lib('errors').FleetError):
            gate.drop('m1')


class PointerLimitTests(unittest.TestCase):
    """A long file path fails visibly before any send instead of being truncated."""

    def test_oversized_pointer_is_a_visible_error(self):
        with self.assertRaisesRegex(lib('errors').FleetError, 'channel limit'):
            lib('content').pointer('REPORT: /' + 'x' * 2000, {})


if __name__ == '__main__':
    unittest.main()
