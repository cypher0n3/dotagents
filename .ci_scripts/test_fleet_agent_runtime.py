"""Native regression tests for runtime defects found by Q9 lifecycle verification."""

from __future__ import annotations

import json
import time
import unittest
from unittest import mock

from agent_fleet_test_support import lib
from fleet_agent_real_support import FLEET, NOW, XORC, RealRunCase, eventlog


class ExitedAgentTests(RealRunCase):
    """A retained name at a real shell is not a running agent."""

    def test_a_retained_kindless_name_does_not_prevent_relaunch(self) -> None:
        self.write_config()
        pane = self.start()
        self.refresh_stub('pi')
        eventlog.append(self.state / 'fleet-monitor' / FLEET / eventlog.EVENT_LOG,
                        f'agents launch Implementer pane={pane} session=sess-1', NOW, eventlog.limits(None))
        # Exit by hand: agent stop waits until herdr has released the name, so it leaves no retained one.
        self.session.command(['pane', 'send-text', pane, '/quit'])
        self.session.command(['pane', 'send-keys', pane, 'Enter'])
        deadline = time.monotonic() + 5
        retained = []
        while time.monotonic() < deadline:
            retained = [row for row in self.rows('agent') if row['pane_id'] == pane and not row.get('agent')]
            if retained:
                break
            time.sleep(0.05)
        self.assertTrue(retained, 'native herdr did not retain the exited agent name')
        process = json.loads(self.session.command(['pane', 'process-info', '--pane', pane]))['result']['process_info']
        self.assertEqual(process['shell_pid'], process['foreground_process_group_id'])
        code, out, err = self.command('agent', 'relaunch', 'Implementer', '--session', 'runtime-session')
        self.assertEqual((code, err), (0, ''))
        self.assertEqual(self.shown(out)['session'], 'runtime-session')
        self.assertEqual(self.shown(out)['pane'], pane)


class CustomRegistrationTests(RealRunCase):
    """Generated rename follows actual registration, within the existing bound."""

    def test_a_launch_template_runs_in_the_pane_and_renames(self) -> None:
        self.write_config(XORC)
        self.write_registry()

        self.configure_stub("xorc", startup_delay=0.6)
        began = time.monotonic()
        code, _out, err = self.command("agent", "launch", "Worker")
        self.assertEqual(code, 1)
        self.assertIn("ready wait is unverified", err)
        self.assertLess(time.monotonic() - began, 30)
        self.assertGreaterEqual(time.monotonic() - began, 0.6)
        runs = [call for call in self.calls() if call[:2] == ["pane", "run"] and "xorc" in call[-1]]
        self.assertEqual(len(runs), 1)
        self.assertIn("XDG_DATA_HOME=", runs[0][-1])
        self.assertIn("xorc", runs[0][-1])
        self.assertIn("--approval-mode", runs[0][-1])
        self.assertIn(str(self.work / "agents" / "worker"), runs[0][-1])
        self.assertTrue(any(call[:2] == ["agent", "rename"] for call in self.calls()))
        self.assertEqual(self.starts(), [])

    def test_custom_registration_timeout_keeps_the_rename_as_a_remaining_step(self) -> None:
        self.write_config(XORC)
        self.write_registry()
        self.configure_stub("xorc", startup_delay=5)
        live = lib("agent_live")
        actual_wait = live.wait_registered

        def short_registration(io, pane):
            with mock.patch.object(live, "BOUND_SECONDS", 0.5):
                return actual_wait(io, pane)

        with mock.patch.object(live, "wait_registered", short_registration):
            code, out, err = self.command("agent", "launch", "Worker")
        self.assertEqual(code, 1)
        self.assertIn("registration timed out", err)
        shown = self.shown(out)
        self.assertIn("pane run", shown["last_step"])
        self.assertTrue(any("agent rename" in command for command in shown["remaining"]))
        self.assertFalse(any(call[:2] == ["agent", "rename"] and "--help" not in call for call in self.calls()))


if __name__ == '__main__':
    unittest.main()
