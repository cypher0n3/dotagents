"""Single-agent polls verify only their real target's foreground process."""

from __future__ import annotations

import json
import time
from io import StringIO

from agent_fleet_test_support import lib
from fleet_agent_real_support import MAP, NOW, RealRunCase, fleet_agents

agent_live = lib('agent_live')
Target = lib('agent_target').Target
kinds = lib('kinds')


class NamedPollingTests(RealRunCase):
    """Count genuine herdr calls while unrelated agents stay present."""

    def prepare(self):
        """Arrange three inert agents before measuring a single-agent poll."""
        self.write_config(MAP + "  Observer:\n    purpose: Observes.\n    kind: pi\n")
        panes = [self.start(name=name) for name in ('Implementer', 'FleetLead', 'Observer')]
        self.refresh_stub('pi')
        deadline = time.monotonic() + 5
        for pane in panes:
            while True:
                process = json.loads(self.session.command(
                    ['pane', 'process-info', '--pane', pane]))['result']['process_info']
                if process['shell_pid'] != process['foreground_process_group_id']:
                    break
                self.assertLess(time.monotonic(), deadline)
                time.sleep(0.05)
        self.session.command(['pane', 'send-text', panes[0], '/name Implementer'])
        self.session.command(['pane', 'send-keys', panes[0], 'Enter'])
        while True:
            rows = self.rows('agent')
            target_row = next(row for row in rows if row['pane_id'] == panes[0])
            if target_row.get('terminal_title_stripped') == 'Implementer':
                break
            self.assertLess(time.monotonic(), deadline)
            time.sleep(0.05)
        merged = kinds.load_kinds({})
        target = Target(None, merged, 'Implementer', {'kind': 'pi'}, merged['pi'],
                        self.work / 'agents' / 'Implementer')
        io = fleet_agents.Io(env=self.env, cwd=self.work, home=self.home, now=lambda: NOW,
                             out=StringIO(), err=StringIO(), herdr_run=self.real_herdr,
                             mono=time.monotonic, sleep=time.sleep)
        return io, target, panes

    def test_each_single_agent_poll_checks_only_its_named_process(self) -> None:
        io, target, panes = self.prepare()
        checks = {
            'idle': lambda: agent_live.until_idle(io, target, 0),
            'ready': lambda: agent_live.wait_ready(io, target, watch_dialog=False),
            'box': lambda: agent_live.wait_box(io, target, panes[0]),
            'name': lambda: agent_live.confirm_named(io, target, before=[]),
        }
        for name, poll in checks.items():
            with self.subTest(poll=name):
                began = len(self.calls())
                result = poll()
                if name == 'idle':
                    self.assertEqual(result.pane, panes[0])
                elif name == 'ready':
                    self.assertEqual(result, 'ready')
                elif name == 'box':
                    self.assertTrue(result)
                calls = self.calls()[began:]
                self.assertEqual(sum(call == ['agent', 'list'] for call in calls), 1)
                self.assertEqual(sum(call == ['pane', 'list'] for call in calls), 1)
                physical = [call[-1] for call in calls if call[:2] == ['pane', 'process-info']]
                self.assertEqual(physical, [panes[0]])

    def test_agent_check_still_verifies_every_reported_process(self) -> None:
        _io, _target, panes = self.prepare()
        began = len(self.calls())
        code, _out, err = self.command('agent', 'check')
        self.assertEqual(code, 0, err)
        inbox = self.work / 'agents' / 'observer' / '_inbox'
        created_paths = (inbox, inbox / 'read', inbox / '.gitignore')
        self.assertEqual(err.splitlines(), [f'Note: created {path}' for path in created_paths])
        self.assertTrue((inbox / 'read').is_dir())
        self.assertEqual((inbox / '.gitignore').read_text(encoding='utf-8'), '*')
        calls = self.calls()[began:]
        physical = [call[-1] for call in calls if call[:2] == ['pane', 'process-info']]
        self.assertCountEqual(physical, panes)

    def test_an_absent_named_row_needs_no_pane_or_process_reads(self) -> None:
        io, target, _panes = self.prepare()
        target.name = 'Absent'
        began = len(self.calls())
        self.assertIsNone(agent_live.until_idle(io, target, 0))
        self.assertEqual(self.calls()[began:], [['agent', 'list']])
