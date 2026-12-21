#!/usr/bin/env python3
"""Tests for the herdr skill's event subscription client against a local Unix socket server."""

from __future__ import annotations

import importlib
import json
import socket
import threading
import unittest
from pathlib import Path

from agent_fleet_test_support import lib
from herdr_test_support import SCRIPTS
from scratch_env import make_temp_dir

herdr_events = importlib.import_module("herdr_lib.events")

ACK = b'{"id":"seat-watch","result":{"type":"subscription_started"}}\n'
CREATED = b'{"data":{"pane":{"pane_id":"w8:p1","workspace_id":"w8"},"type":"pane_created"},"event":"pane_created"}\n'


class Server:
    """Accept one client, record its request line, send replies, then hold or close the connection."""

    def __init__(self, path: Path, replies: list[bytes], hold: bool = False) -> None:
        self.listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.listener.bind(str(path))
        self.listener.listen(1)
        self.replies = replies
        self.hold = threading.Event() if hold else None
        self.request = b""
        self.thread = threading.Thread(target=self.serve, daemon=True)
        self.thread.start()

    def serve(self) -> None:
        conn, _ = self.listener.accept()
        with conn:
            while not self.request.endswith(b"\n"):
                self.request += conn.recv(4096)
            for reply in self.replies:
                conn.sendall(reply)
            if self.hold is not None:
                self.hold.wait(5)

    def stop(self) -> None:
        if self.hold is not None:
            self.hold.set()
        self.thread.join(5)
        self.listener.close()


class HerdrEventsTests(unittest.TestCase):
    def setUp(self) -> None:
        temp = make_temp_dir(self)
        self.path = temp / "herdr.sock"

    def serve(self, replies: list[bytes], hold: bool = False) -> Server:
        server = Server(self.path, replies, hold)
        self.addCleanup(server.stop)
        return server

    def test_subscribes_and_reads_events_then_the_drop(self) -> None:
        server = self.serve([ACK, CREATED[:20], CREATED[20:] + CREATED])
        stream = herdr_events.subscribe(self.path)
        self.addCleanup(stream.close)
        self.assertEqual(stream.next(2)["event"], "pane_created")
        self.assertEqual(stream.next(2)["data"]["pane"]["pane_id"], "w8:p1")
        with self.assertRaisesRegex(herdr_events.EventStreamError, "closed the event stream"):
            stream.next(2)
        request = json.loads(server.request)
        self.assertEqual(request["method"], "events.subscribe")
        self.assertEqual([item["type"] for item in request["params"]["subscriptions"]], list(herdr_events.SEAT_EVENTS))

    def test_quiet_stream_times_out_with_none(self) -> None:
        self.serve([ACK], hold=True)
        stream = herdr_events.subscribe(self.path)
        self.addCleanup(stream.close)
        self.assertIsNone(stream.next(0.05))

    def test_bad_lines_raise(self) -> None:
        for bad, message in ((b"{nope\n", "invalid event"), (b"[1]\n", "not an object")):
            with self.subTest(bad=bad):
                self.path.unlink(missing_ok=True)
                self.serve([ACK, bad])
                stream = herdr_events.subscribe(self.path)
                self.addCleanup(stream.close)
                with self.assertRaisesRegex(herdr_events.EventStreamError, message):
                    stream.next(2)

    def test_an_endless_line_raises_instead_of_buffering_without_bound(self) -> None:
        self.serve([ACK, b"x" * (herdr_events.MAX_EVENT_BYTES + 1)], hold=True)
        stream = herdr_events.subscribe(self.path)
        self.addCleanup(stream.close)
        with self.assertRaisesRegex(herdr_events.EventStreamError, "longer than"):
            stream.next(2)

    def test_refused_subscription_raises(self) -> None:
        self.serve([b'{"id":"seat-watch","error":{"code":"bad"}}\n'])
        with self.assertRaisesRegex(herdr_events.EventStreamError, "refused"):
            herdr_events.subscribe(self.path)

    def test_missing_socket_raises(self) -> None:
        with self.assertRaisesRegex(herdr_events.EventStreamError, "cannot subscribe"):
            herdr_events.subscribe(self.path)

    def test_socket_error_while_reading_raises(self) -> None:
        left, right = socket.socketpair()
        self.addCleanup(right.close)
        stream = herdr_events.EventStream(left)
        left.close()
        with self.assertRaisesRegex(herdr_events.EventStreamError, "stream failed"):
            stream.next(1)

    def test_socket_path(self) -> None:
        home = Path("/home/u")
        self.assertEqual(herdr_events.socket_path({"HERDR_SOCKET_PATH": "/s"}, home), Path("/s"))
        self.assertEqual(herdr_events.socket_path({"XDG_CONFIG_HOME": "/c"}, home), Path("/c/herdr/herdr.sock"))
        self.assertEqual(herdr_events.socket_path({}, home), home / ".config" / "herdr" / "herdr.sock")
        self.assertEqual(herdr_events.socket_path({"XDG_CONFIG_HOME": "  "}, home),
                         home / ".config" / "herdr" / "herdr.sock")

    def test_client_ships_in_the_herdr_skill_and_agent_fleet_uses_that_copy(self) -> None:
        self.assertEqual(Path(herdr_events.__file__).resolve(), (SCRIPTS / "herdr_lib" / "events.py").resolve())
        self.assertIs(lib("seat_watch").herdr_events, herdr_events)


if __name__ == "__main__":
    unittest.main()
