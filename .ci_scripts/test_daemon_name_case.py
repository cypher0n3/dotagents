"""Agent-name matching in daemon scheduling, watch lists, and outcome history (R-PEER-012)."""

import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from agent_fleet_test_support import lib


class DaemonNameCaseTests(unittest.TestCase):
    def test_watched_agent_names_ignore_case_but_pane_ids_do_not(self):
        rows = (("Juniper", "w1:p1", "other"), ("Captain", "w1:p2", "workers"),
                ("", "w1:P9", "other"), ("", "w1:p9", "other"))
        seats = [SimpleNamespace(name=name, pane=pane, workspace=workspace) for name, pane, workspace in rows]
        ctx = SimpleNamespace(seats=seats, policy={"captains": []}, reserved={"CAPTAIN"},
                              watch={"cApTaIn": ["JUNIPER", "pane:w1:P9"]},
                              worker_owners=lib("captain_spaces").Owners({"workers": ("Captain", "workers")}, {}, {}))
        found = lib("captain_tick").scope(ctx, {"name": "Captain"})
        self.assertEqual([seat.pane for seat in found], ["w1:p1", "w1:P9"])

    def test_a_watched_live_name_clears_misses_without_case(self):
        ctx = SimpleNamespace(seats=[SimpleNamespace(name="JUNIPER", pane="w1:p1")],
                              policy={"hang_watch": {"miss_ticks": 3}}, watch={"Captain": ["Juniper"]},
                              agent_entries={})
        record = {"misses": {"JUNIPER": 1}}
        self.assertEqual(lib("captain_tick").watch_misses(ctx, {"name": "CAPTAIN"}, record), [])
        self.assertEqual(record["misses"], {})

    def test_quartermaster_wake_finds_its_named_seat_without_case(self):
        module = lib("quartermaster_tick")
        seat = SimpleNamespace(name="COORD")
        ctx = SimpleNamespace(seats=[seat], policy={"quartermaster": {"name": "Coord", "inbox": "/unused"}},
                              time="2027-01-15T08:00:00Z")
        delivered = lib("wakelog").Entry(time=ctx.time, decision="wake", captain="Coord")
        with (mock.patch.object(module.captain_tick, "input_box", return_value=None),
              mock.patch.object(module.captain_tick, "precondition_skip", return_value=None),
              mock.patch.object(module.captain_tick, "deliver", return_value=delivered)):
            entry, _ = module._wake(ctx, {}, [{"name": "review"}], [], [])
        self.assertEqual(entry.decision, "wake")

    def test_quartermaster_presence_clears_hung_state_without_case(self):
        ctx = SimpleNamespace(seats=[SimpleNamespace(name="COORD", state="idle")],
                              policy={"quartermaster": {"name": "Coord"}},
                              pane_bad={"Coord": -1}, now=0, outcome_checks={})
        self.assertEqual(lib("noidle_quartermaster").decide(ctx), [])
        self.assertEqual(ctx.pane_bad, {})

    def test_quartermaster_violation_retry_finds_its_seat_without_case(self):
        module = lib("noidle_quartermaster")
        ctx = SimpleNamespace(seats=[SimpleNamespace(name="COORD")],
                              policy={"quartermaster": {"name": "Coord", "inbox": "/unused"}},
                              outcome_checks={"Coord": {"violation": True, "ids": ["old"]}},
                              time="2027-01-15T08:00:00Z", event=lambda _text: None)
        delivered = lib("wakelog").Entry(time=ctx.time, decision="wake", captain="Coord", wake_id="new")
        with (mock.patch.object(module.captain_tick, "input_box", return_value=None),
              mock.patch.object(module.captain_tick, "precondition_skip", return_value=None),
              mock.patch.object(module.captain_tick, "deliver", return_value=delivered)):
            entries = module.retry_violation(ctx, {})
        self.assertEqual(len(entries), 1)
        self.assertFalse(ctx.outcome_checks["Coord"]["violation"])

    def test_ladder_history_matches_agent_names_without_case(self):
        module = lib("noidle_log")
        lines = ["2027-01-15T08:00:00Z MISS 2 Captain backlog-review: quartermaster"]
        self.assertEqual(module.miss_count(lines, "CAPTAIN"), 2)
        self.assertTrue(module.decided_since(lines, "CAPTAIN", 0))
        self.assertEqual(module.miss_count([*lines, "2027-01-15T08:01:00Z CHECKED cApTaIn duty: board"], "CAPTAIN"), 0)
        outcome = ["2027-01-15T08:00:00Z OUTCOME Coord duty=WakeID kind=acted"]
        self.assertTrue(module.quartermaster_outcome(outcome, "COORD", ["WakeID"], 0, False))
        self.assertFalse(module.quartermaster_outcome(outcome, "COORD", ["wakeid"], 0, False))

    def test_blocked_card_requester_matches_captain_without_case(self):
        cards = [{"question": "blocked: need direction", "requester": "CAPTAIN",
                  "created": "2027-01-15T08:00:00Z"}]
        self.assertTrue(lib("noidle_outcome").blocked_card_since(cards, "Captain", 0))

    def test_watch_edits_match_names_without_case_and_preserve_pane_ids(self):
        module = lib("watchlist")
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "watch.yaml"
            path.write_text("Captain:\n  - Juniper\n  - pane:w1:P9\n")
            now = datetime(2027, 1, 15, tzinfo=timezone.utc)
            kwargs = {"known_captains": frozenset({"captain"})}
            before = path.read_bytes()
            unchanged = module.edit_watch(path, module.WatchEdit("add", "CAPTAIN", "JUNIPER", now, **kwargs))
            self.assertEqual(unchanged, {"Captain": ["Juniper", "pane:w1:P9"]})
            self.assertEqual(path.read_bytes(), before)
            changed = module.edit_watch(path, module.WatchEdit("remove", "CAPTAIN", "jUnIpEr", now, **kwargs))
            self.assertEqual(changed, {"Captain": ["pane:w1:P9"]})
            unchanged = module.edit_watch(path, module.WatchEdit("remove", "captain", "pane:w1:p9", now, **kwargs))
            self.assertEqual(unchanged, changed)

    def test_watch_case_collisions_name_both_and_pane_ids_remain_distinct(self):
        module = lib("watchlist")
        for document, names in (({"Captain": [], "CAPTAIN": []}, ("Captain", "CAPTAIN")),
                                ({"captain": ["Juniper", "JUNIPER"]}, ("Juniper", "JUNIPER"))):
            with self.subTest(document=document):
                errors = "; ".join(module.watch_errors(document))
                self.assertIn(names[0], errors)
                self.assertIn(names[1], errors)
        self.assertEqual(module.watch_errors({"captain": ["pane:w1:P9", "pane:w1:p9"]}), [])
