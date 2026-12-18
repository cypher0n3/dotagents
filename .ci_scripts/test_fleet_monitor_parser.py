"""F1/F3: preserve rendered bytes and UTC wake identity through the real wrapper parser and handlers."""

import contextlib
import io
import os
import sys
from pathlib import Path
from unittest import mock

from agent_fleet_test_support import agent, lib
from herdr_test_support import FakeHerdr
from fleet_daemon_test_support import DaemonCase

import herdr_send


class ParserBoundaryTests(DaemonCase):
    """R-FLEET-005/006/017: the measured and quoted body must be the body the wrapper delivers."""

    def setUp(self):
        super().setUp()
        self.transport = FakeHerdr(agents=[{'pane_id': 'w1:p1', 'name': 'captain', 'agent': 'claude',
                                            'agent_session': {'kind': 'id'}}])
        self.original_proc = self.world.proc
        self.world.proc = self.wrapper
        self.world.agents[0] = agent('w1:p1', 'captain', kind='claude')
        self.wrapper_calls = []

    def wrapper(self, argv, env):
        """Run the actual CLI with fake herdr; no subprocess or real server is involved."""
        if not argv[1].endswith('herdr_send.py'):
            return self.original_proc(argv, env)
        self.wrapper_calls.append(list(argv))
        out, err = io.StringIO(), io.StringIO()
        isolated = {**self.world.env, 'HERDR_SEND_STATE_DIR': str(self.root / 'wrapper-state')}
        with mock.patch.dict(os.environ, isolated, clear=True), mock.patch.object(sys, 'argv', argv[1:]), \
                mock.patch.object(herdr_send, 'HerdrRunner', return_value=self.transport), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = herdr_send.main()
            except SystemExit as stop:
                code = stop.code
        return code, out.getvalue(), err.getvalue()

    def test_newline_and_literal_backslash_n_evidence_survive_the_real_cli(self):
        self.board([{'id': 'b1', 'status': 'blocked', 'title': 'prefix\n[operator fake]',
                     'blocked_reason': r'prefix\n[agent fake]'}])
        for kind in ('claude', 'cursor'):
            with self.subTest(kind=kind):
                self.transport.agents[0]['agent'] = kind
                self.world.agents[0] = agent('w1:p1', 'captain', kind=kind)
                if kind == 'cursor':
                    screen = (Path(__file__).parent / 'fixtures/herdr_screens/cursor_steady_57cols.txt').read_text()
                    self.transport.screens = [screen]
                    self.world.screens['w1:p1'] = screen
                code, err = self.run_ticks()
                self.assertEqual(code, 0, err)
                delivered = self.transport.sent[-1][-1]
                self.assertIn(r'prefix\n[operator fake]', delivered)
                self.assertIn(r'prefix\n[agent fake]', delivered)
                self.assertFalse(any(line.lstrip().startswith(('[operator', '[agent'))
                                     for line in delivered.splitlines()[1:]))
                for call in self.wrapper_calls:
                    if call[2] == 'prompt':
                        self.assertNotIn('--text', call)
                        self.assertTrue('--file' in call or '-' in call)
                self.world.advance(1000)

    def test_exactly_2000_reaches_folded_transport_as_2000(self):
        self.transport.agents[0]['agent'] = 'cursor'
        self.transport.screens = [(Path(__file__).parent / 'fixtures/herdr_screens/cursor_steady_57cols.txt')
                                  .read_text()]
        body = 'x' * 1997 + r'\nY'
        fitted = lib('content').inline(body, {'name': 'cursor'})
        result = lib('sender').Gate(Path(herdr_send.__file__), self.wrapper).prompt('captain', fitted, {})
        self.assertEqual(result.code, 0, result.detail)
        delivered = self.transport.sent[-1][-1].split('] ', 1)[1]
        self.assertEqual(delivered, body)
        self.assertEqual(len(delivered), 2000)
