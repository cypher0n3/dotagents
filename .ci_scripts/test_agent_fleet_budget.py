#!/usr/bin/env python3
"""Tests for budget pools, the meter reader, operator grants, and the notional-work gate."""

from __future__ import annotations

import copy
import io
import os
import subprocess
import sys
import tempfile
import time as clock
import unittest
import unittest.mock
from datetime import datetime, time, timedelta, timezone
from pathlib import Path

from agent_fleet_test_support import NO_XDG_ENV, lib, run_script

budget = lib("budget")
meter = lib("meter")
grants = lib("grants")
gate = lib("notional_gate")
meter_cli = lib("meter_cli")
policy = lib("policy")
policy_cli = lib("policy_cli")
yamlio = lib("yamlio")
errors = lib("errors")
paths = lib("paths")

NOW = datetime(2026, 12, 12, 12, 0, 0, tzinfo=timezone.utc)
START = NOW - timedelta(hours=60)  # the mark is 50 with a 120-hour window
RESETS = NOW + timedelta(hours=60)
CHEAP = [{"model": "small", "effort": "low"}]
GRANT_KEY = "notional-grant:pro:10:20261213T0000Z"
GOOD = "used_percent: 40\nwindow_start: '2026-12-10T00:00:00Z'\nresets_at: '2026-12-15T00:00:00Z'\n"


def pool_entry(**extra: object) -> dict:
    entry = {"name": "pro", "meter": {"command": ["meter"]}, "allowance": {"cheap_models": list(CHEAP)}}
    entry.update(extra)
    return entry


def base_policy(*pools: dict, **budget_keys: object) -> dict:
    data = copy.deepcopy(policy.DEFAULT_POLICY)
    data["leads"] = [{"name": "lead", "work_area": "/w", "inbox": "/w/i", "workspace_id": "w1",
                      "worker_workspace_id": "w1"}]
    data["work"]["todos"] = "t.yaml"
    data["budget"] = {"pools": list(pools or [pool_entry()]), **budget_keys}
    return data


def reading(used: float, at: datetime = NOW, resets: datetime = RESETS) -> object:
    return meter.Reading(read_at=at, used=used, start=START, resets=resets)


def grant_card(key: str, *, status: str = "answered", ruling: object = 3, at: str = "2026-12-12T09:00:00Z") -> dict:
    return {"type": "decision", "key": key, "status": status,
            "options": [{"id": "A", "text": "approve"}, {"id": "B", "text": "deny"}],
            "answer": {"option": "A", "ruling": ruling, "at": at,
                       "evidence": {"quote": "go", "where": "s", "when": at}}}


class BudgetPolicyTests(unittest.TestCase):
    def errors_for(self, *pools: dict, **keys: object) -> list[str]:
        return policy.policy_errors(base_policy(*pools, **keys))

    def test_valid_pool(self) -> None:
        self.assertEqual(self.errors_for(), [])

    def test_bad_name_duplicate_empty_command(self) -> None:
        self.assertTrue(any("must match" in e for e in self.errors_for(pool_entry(name="Bad"))))
        self.assertTrue(any("unique" in e for e in self.errors_for(pool_entry(), pool_entry())))
        self.assertTrue(any("command" in e for e in self.errors_for(pool_entry(meter={"command": []}))))

    def test_allowance_needs_cheap_models_and_reserve_range(self) -> None:
        self.assertTrue(any("cheap_models" in e for e in self.errors_for(pool_entry(allowance={}))))
        bad = pool_entry(allowance={"cheap_models": CHEAP, "reserve_percent": 101})
        self.assertTrue(any("0 to 100" in e for e in self.errors_for(bad)))
        empty = pool_entry(allowance={"cheap_models": CHEAP}, fleet_override={"cheap_models": []})
        self.assertTrue(any("must not be empty" in e for e in self.errors_for(empty)))

    def test_override_cannot_raise(self) -> None:
        allowance = {"cheap_models": CHEAP, "reserve_percent": 15, "reset_eve_hours": 4, "burn_check_minutes": 15}
        for override in ({"reserve_percent": 10}, {"burn_check_minutes": 5}, {"reset_eve_hours": 5},
                         {"cheap_models": [{"model": "big"}]}, {"cheap_models": [{"model": "small"}]}):
            with self.subTest(override=override):
                found = self.errors_for(pool_entry(allowance=allowance, fleet_override=override))
                self.assertTrue(any("may only lower" in e for e in found), found)

    def test_set_refuses_a_raising_override(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = policy.PolicyStore(Path(tmp))
            data = base_policy()
            data["leads"][0].update(work_area=tmp, inbox=tmp)
            (Path(tmp) / "policy.yaml").write_text(yamlio.dump_yaml(data), encoding="utf-8")
            with self.assertRaises(errors.FleetError):
                store.update("budget.pools.0.fleet_override.reserve_percent", 5, NO_XDG_ENV)
            store.update("budget.pools.0.fleet_override.reserve_percent", 40, NO_XDG_ENV)
            self.assertEqual(store.load_valid()["budget"]["pools"][0]["fleet_override"]["reserve_percent"], 40)

    def test_override_lowers_and_effective_is_restrictive(self) -> None:
        override = {"reserve_percent": 30, "reset_eve_hours": 0, "burn_check_minutes": 30, "cheap_models": CHEAP}
        entry = pool_entry(allowance={"cheap_models": CHEAP + [{"model": "mid"}], "reset_eve_hours": 2},
                           fleet_override=override)
        self.assertEqual(self.errors_for(entry), [])
        self.assertEqual(budget.effective_allowance(entry),
                         {"reserve_percent": 30, "reset_eve_hours": 0, "burn_check_minutes": 30, "cheap_models": CHEAP})

    def test_override_without_allowance_is_invalid(self) -> None:
        entry = {"name": "pro", "meter": {"command": ["m"]}, "fleet_override": {"reserve_percent": 50}}
        self.assertTrue(any("no allowance" in e for e in self.errors_for(entry)))
        self.assertIsNone(budget.effective_allowance(entry))

    def test_quiet_hours(self) -> None:
        self.assertTrue(any("HH:MM" in e for e in self.errors_for(quiet_hours={"start": "25:00", "end": "06:00"})))
        overnight = base_policy(quiet_hours={"start": "22:00", "end": "06:00"})
        self.assertTrue(budget.in_quiet_hours(overnight, time(23, 0)))
        self.assertTrue(budget.in_quiet_hours(overnight, time(5, 59)))
        self.assertFalse(budget.in_quiet_hours(overnight, time(6, 0)))
        day = base_policy(quiet_hours={"start": "12:00", "end": "13:00"})
        self.assertTrue(budget.in_quiet_hours(day, time(12, 30)))
        self.assertFalse(budget.in_quiet_hours(day, time(13, 30)))
        self.assertFalse(budget.in_quiet_hours(base_policy(), time(3, 0)))

    def test_find_pool_unknown(self) -> None:
        with self.assertRaises(errors.FleetError):
            budget.find_pool(base_policy(), "nope")


class MeterTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def script(self, body: str) -> list[str]:
        path = self.dir / "meter.py"
        path.write_text(body, encoding="utf-8")
        return [sys.executable, str(path)]

    def test_good_output(self) -> None:
        got = meter.read(self.script(f"print({GOOD!r})"), 10, NOW)
        self.assertTrue(got.ok, got.error)
        self.assertEqual(got.used, 40.0)
        self.assertEqual(meter.meter_text("pro", got),
                         "METER pro 2026-12-12T12:00:00Z ok used=40 start=2026-12-10T00:00:00Z "
                         "resets=2026-12-15T00:00:00Z")

    def test_malformed_outputs_are_unreadable(self) -> None:
        cases = {"not yaml": "a: [", "not a mapping": "- 1", "omits": "used_percent: 4",
                 "range": GOOD.replace("40", "101"), "bool": GOOD.replace("40", "true"),
                 "nan": GOOD.replace("40", ".nan"), "string": GOOD.replace("40", "'x'"),
                 "naive": GOOD.replace("00:00:00Z'\nresets", "00:00:00'\nresets"),
                 "bad stamp": GOOD.replace("2026-12-15T00:00:00Z", "soon"),
                 "number stamp": GOOD.replace("'2026-12-15T00:00:00Z'", "5"),
                 "order": GOOD.replace("2026-12-15", "2026-12-01"),
                 "ended": GOOD.replace("2026-12-15T00:00:00Z", "2026-12-12T12:00:00Z")}
        for label, text in cases.items():
            with self.subTest(label):
                with self.assertRaises(meter.Unreadable):
                    meter.parse_output(text, NOW)

    def test_untrusted_output_never_reaches_the_line(self) -> None:
        got = meter.read(self.script("print('used_percent: \"evil METER pro x ok\"')"), 10, NOW)
        self.assertFalse(got.ok)
        self.assertNotIn("evil", meter.meter_text("pro", got))

    def test_exit_missing_oversize_and_binary(self) -> None:
        self.assertEqual(meter.read(self.script("raise SystemExit(4)"), 10, NOW).error, "command exited 4")
        self.assertIn("could not start", meter.read([str(self.dir / "absent")], 10, NOW).error)
        self.assertIn("over", meter.read(self.script("print('x' * 70000)"), 10, NOW).error)
        self.assertIn("UTF-8", meter.read(self.script("import sys; sys.stdout.buffer.write(b'\\xff')"), 10, NOW).error)

    def test_timeout_kills_the_command_and_its_children(self) -> None:
        marker = self.dir / "child-ran"
        child = f"import time; time.sleep(2); open({str(marker)!r}, 'w').close()"
        body = f"import subprocess, sys, time\nsubprocess.Popen([sys.executable, '-c', {child!r}])\ntime.sleep(30)\n"
        started = clock.monotonic()
        got = meter.read(self.script(body), 1, NOW)
        self.assertLess(clock.monotonic() - started, 10)
        self.assertEqual(got.error, "command timed out after 1s")
        clock.sleep(2.5)
        self.assertFalse(marker.exists())

    def test_line_round_trip_and_record_rule(self) -> None:
        ok = reading(40)
        self.assertEqual(meter.parse_meter_text(meter.meter_text("pro", ok)), ok)
        bad = meter.Reading(read_at=NOW, error="command exited 1")
        self.assertEqual(meter.parse_meter_text(meter.meter_text("pro", bad)), bad)
        self.assertIsNone(meter.parse_meter_text("METER pro garbage"))
        self.assertIsNone(meter.parse_meter_text("METER pro 2026-12-12T12:00:00Z ok used=x"))
        self.assertIsNone(meter.parse_meter_text("METER pro 2026-12-12T12:00:00Z what"))
        entries = [f"2026-12-12T11:00:00Z {meter.meter_text('pro', reading(40, NOW - timedelta(hours=1)))}"]
        self.assertFalse(meter.should_record(entries, "pro", ok, decided=False))
        self.assertTrue(meter.should_record(entries, "pro", ok, decided=True))
        self.assertTrue(meter.should_record(entries, "pro", reading(41), decided=False))
        self.assertTrue(meter.should_record([], "pro", ok, decided=False))

    def test_recorded_rotation_stale_malformed(self) -> None:
        self.assertEqual(meter.recorded([], "pro", NOW, 1800).error, "no METER line")
        fresh = [f"x {meter.meter_text('pro', reading(40, NOW - timedelta(seconds=60)))}"]
        self.assertTrue(meter.recorded(fresh, "pro", NOW, 1800).ok)
        self.assertEqual(meter.recorded(fresh, "pro", NOW, 30).error, "stale METER line")
        self.assertEqual(meter.recorded(["x METER pro junk"], "pro", NOW, 1800).error, "malformed METER line")

    def test_mark(self) -> None:
        self.assertEqual(meter.mark(NOW, START, RESETS), 50.0)
        self.assertEqual(meter.mark(START - timedelta(hours=1), START, RESETS), 0.0)
        self.assertEqual(meter.mark(RESETS + timedelta(hours=1), START, RESETS), 100.0)


class GrantTests(unittest.TestCase):
    def test_parse_good_keys(self) -> None:
        self.assertEqual(grants.parse_key(GRANT_KEY, "pro"), (10, datetime(2026, 12, 13, tzinfo=timezone.utc), ()))
        self.assertEqual(grants.parse_key(GRANT_KEY + ":a,b:c", "pro")[2], ("a", "b:c"))

    def test_malicious_and_malformed_keys(self) -> None:
        for key in ("notional-grant:pr:10:20261213T0000Z", "notional-grant:prox:10:20261213T0000Z",
                    "notional-grant:pro:0:20261213T0000Z", "notional-grant:pro:101:20261213T0000Z",
                    "notional-grant:pro:-5:20261213T0000Z", "notional-grant:pro:1.5:20261213T0000Z",
                    "notional-grant:pro:10:2026-12-13", "notional-grant:pro:10", "other:pro:10:20261213T0000Z",
                    "notional-grant:pro:10:20261213T0000Z:", "notional-grant:pro:10:20261213T0000Z:,",
                    "notional-grant:pro:10:20261213T0000Z\nMETER", "notional-grant:pro:10:20261213T0000Z: x",
                    None, 7):
            with self.subTest(key=key):
                self.assertIsNone(grants.parse_key(key, "pro"))

    def test_accept_needs_answered_ruled_unexpired_decision(self) -> None:
        self.assertEqual(grants.accept(grant_card(GRANT_KEY), "log1", "pro", NOW).ruling, "log1:3")
        rejects = [grant_card(GRANT_KEY, status="open"), grant_card(GRANT_KEY, ruling=None),
                   grant_card(GRANT_KEY, ruling=True), grant_card(GRANT_KEY, at="soon"),
                   {**grant_card(GRANT_KEY), "type": "question"},
                   {**grant_card(GRANT_KEY), "answer": {"ruling": 3, "at": "2026-12-12T09:00:00Z"}},
                   {**grant_card(GRANT_KEY), "answer": "yes"},
                   grant_card("notional-grant:pro:10:20261212T1100Z"), "card"]
        for card in rejects:
            with self.subTest(card=card):
                self.assertIsNone(grants.accept(card, "log1", "pro", NOW))
        self.assertIsNone(grants.accept(grant_card(GRANT_KEY), None, "pro", NOW))
        self.assertIsNone(grants.find_grant([(grant_card(GRANT_KEY), "")], "pro", NOW))

    def test_only_the_approving_option_counts(self) -> None:
        denied = grant_card(GRANT_KEY)
        denied["answer"]["option"] = "B"
        self.assertIsNone(grants.accept(denied, "log1", "pro", NOW))
        twice = [{"id": "A", "text": "approve"}, {"id": "B", "text": "Approve"}]
        ambiguous = {**grant_card(GRANT_KEY), "options": twice}
        self.assertIsNone(grants.accept(ambiguous, "log1", "pro", NOW))
        self.assertIsNone(grants.accept({**grant_card(GRANT_KEY), "options": "x"}, "log1", "pro", NOW))
        no_option = grant_card(GRANT_KEY)
        del no_option["answer"]["option"]
        self.assertIsNone(grants.accept(no_option, "log1", "pro", NOW))
        self.assertIsNotNone(grants.accept(grant_card(GRANT_KEY), "log1", "pro", NOW))
        missing_ids = {**grant_card(GRANT_KEY), "options": [{"text": "approve"}, {"text": "deny"}]}
        del missing_ids["answer"]["option"]
        self.assertIsNone(grants.accept(missing_ids, "log1", "pro", NOW))
        empty_id = {**grant_card(GRANT_KEY), "options": [{"id": "", "text": "approve"}]}
        empty_id["answer"]["option"] = ""
        self.assertIsNone(grants.accept(empty_id, "log1", "pro", NOW))

    def test_baseline_and_rotation(self) -> None:
        grant = grants.accept(grant_card(GRANT_KEY), "log1", "pro", NOW)
        line = grants.grant_start_text(grant, NOW, 42)
        self.assertEqual(grants.baseline([f"s {line}"], grant), 42.0)
        self.assertIsNone(grants.baseline([], grant))
        self.assertIsNone(grants.baseline([f"s GRANT-START pro {GRANT_KEY} t used=x"], grant))
        self.assertTrue(grants.rotated_out(NOW, grant))
        self.assertFalse(grants.rotated_out(None, grant))
        self.assertFalse(grants.rotated_out(datetime(2026, 12, 12, 8, tzinfo=timezone.utc), grant))

    def test_notional_start_text_refuses_spaces(self) -> None:
        with self.assertRaises(ValueError):
            grants.notional_start_text("pro", ("a b", "k", "m", "e"), NOW, 1)


class FakeGate:
    """An in-memory gate edge: event log, board, decision-log cards, and one meter reading."""

    def __init__(self, policy_data: dict, used: float = 20, **kw: object) -> None:
        self.log: list[str] = list(kw.get("log", []))
        self.cards = list(kw.get("cards", []))
        self.tasks = list(kw.get("tasks", []))
        self.reading = kw.get("reading") or reading(used)
        self.io = gate.GateIo(policy=policy_data, now=NOW, local_time=kw.get("local", time(14, 0)),
                              entries=lambda: list(self.log), log_started=lambda: kw.get("log_started"),
                              cards=lambda pool: self.cards, read_meter=lambda pool: self.reading,
                              append=lambda text: self.log.append(f"2026-12-12T12:00:00Z {text}"),
                              tasks=self.board)

    def board(self) -> list[dict]:
        if self.tasks == ["unreadable"]:
            raise errors.FleetError("todo board unreadable")
        return self.tasks

    def decide(self, seat: str = "w1", model: str = "small", effort: str = "low", pool: str | None = "pro"):
        return gate.decide(self.io, gate.Facts(seat=seat, kind="pi", model=model, effort=effort, pool=pool))


def task(seat: str = "w2", tags: tuple[str, ...] = ("notional", "budget:pro"), status: str = "in_progress") -> dict:
    return {"id": "t1", "status": status, "tags": list(tags), "assignee": {"kind": "agent", "name": seat}}


def start_lines(seat: str, at: datetime, used: float, resets: datetime = RESETS) -> list[str]:
    return [f"s {meter.meter_text('pro', reading(used, at, resets))}",
            f"s {grants.notional_start_text('pro', (seat, 'pi', 'small', 'low'), at, used)}"]


class GateRuleTests(unittest.TestCase):
    def test_allowed_within_allowance_writes_meter_and_start(self) -> None:
        fake = FakeGate(base_policy())
        self.assertEqual(fake.decide(), gate.Decision(True, "within the allowance"))
        self.assertIn("METER pro", fake.log[0])
        self.assertTrue(fake.log[1].endswith("NOTIONAL-START pro w1 pi small low 2026-12-12T12:00:00Z used=20"))

    def test_local_seat_by_pattern_or_kind_model(self) -> None:
        data = base_policy()
        data["seats"] = {"local": [{"backend": "b", "name_pattern": "loc-*"},
                                   {"backend": "b", "kind": "pi", "model": "qwen"}]}
        self.assertEqual(FakeGate(data).decide(seat="loc-1", pool=None).reason, "local seat")
        fake = FakeGate(data)
        self.assertEqual(fake.decide(model="qwen", pool=None).reason, "local seat")
        self.assertEqual(fake.log, [])

    def test_cloud_seat_needs_known_pool(self) -> None:
        self.assertEqual(FakeGate(base_policy()).decide(pool=None), gate.Decision(False, "cloud seat names no pool"))
        self.assertEqual(FakeGate(base_policy()).decide(pool="zz"), gate.Decision(False, "unknown pool zz"))

    def test_money_no_allowance_quiet_hours_without_grant(self) -> None:
        self.assertIn("money pool", FakeGate(base_policy(pool_entry(money=True))).decide().reason)
        bare = {"name": "pro", "meter": {"command": ["m"]}}
        self.assertIn("no allowance", FakeGate(base_policy(bare)).decide().reason)
        quiet = base_policy(quiet_hours={"start": "22:00", "end": "06:00"})
        self.assertIn("quiet hours", FakeGate(quiet, local=time(23, 0)).decide().reason)

    def test_unreadable_meter_denies_and_is_recorded(self) -> None:
        fake = FakeGate(base_policy(), reading=meter.Reading(read_at=NOW, error="command timed out after 10s"))
        decision = fake.decide()
        self.assertFalse(decision.allowed)
        self.assertIn("unreadable", decision.reason)
        self.assertIn("unreadable: command timed out", fake.log[0])

    def test_cheap_models(self) -> None:
        self.assertIn("cheap_models", FakeGate(base_policy()).decide(model="big").reason)
        self.assertIn("cheap_models", FakeGate(base_policy()).decide(effort="high").reason)
        any_effort = base_policy(pool_entry(allowance={"cheap_models": [{"model": "small"}]}))
        self.assertTrue(FakeGate(any_effort).decide(effort="high").allowed)

    def test_pace_reset_eve_and_line(self) -> None:
        self.assertIn("over pace", FakeGate(base_policy(), used=56).decide().reason)
        # mark 50, used 45: reserve 15% of 55 = 8.25, line 41.75
        self.assertIn("past the line", FakeGate(base_policy(), used=45).decide().reason)
        self.assertTrue(FakeGate(base_policy(), used=41).decide().allowed)
        eve = base_policy(pool_entry(allowance={"cheap_models": CHEAP, "reset_eve_hours": 2}))
        window = {"start": NOW - timedelta(hours=10), "resets": NOW + timedelta(hours=1)}
        self.assertTrue(FakeGate(eve, reading=meter.Reading(read_at=NOW, used=80, **window)).decide().allowed)
        self.assertIn("past the line",
                      FakeGate(eve, reading=meter.Reading(read_at=NOW, used=86, **window)).decide().reason)

    def test_board_unreadable_denies(self) -> None:
        self.assertIn("cannot decide", FakeGate(base_policy(), tasks=["unreadable"]).decide().reason)


class GateGrantTests(unittest.TestCase):
    def test_grant_opens_money_pool_and_writes_grant_start(self) -> None:
        fake = FakeGate(base_policy(pool_entry(money=True)), used=60, cards=[(grant_card(GRANT_KEY), "log1")])
        self.assertEqual(fake.decide(), gate.Decision(True, "under grant log1:3"))
        self.assertTrue(any(f"GRANT-START pro {GRANT_KEY}" in line and "used=60" in line for line in fake.log))

    def test_grant_lifts_quiet_hours_and_pace_but_not_its_line(self) -> None:
        quiet = base_policy(quiet_hours={"start": "00:00", "end": "23:59"})
        cards = [(grant_card(GRANT_KEY), "log1")]
        self.assertTrue(FakeGate(quiet, used=80, cards=cards).decide().allowed)
        log = [f"s GRANT-START pro {GRANT_KEY} 2026-12-12T10:00:00Z used=70"]
        self.assertIn("past the line", FakeGate(quiet, used=80, cards=cards, log=log).decide().reason)
        self.assertTrue(FakeGate(quiet, used=79, cards=cards, log=log).decide().allowed)

    def test_grant_cannot_start_on_unreadable_meter(self) -> None:
        fake = FakeGate(base_policy(), cards=[(grant_card(GRANT_KEY), "log1")],
                        reading=meter.Reading(read_at=NOW, error="command exited 1"))
        self.assertIn("grant cannot start", fake.decide().reason)
        self.assertFalse(any("GRANT-START" in line for line in fake.log))

    def test_rotated_out_grant_is_spent(self) -> None:
        fake = FakeGate(base_policy(), cards=[(grant_card(GRANT_KEY), "log1")], log_started=NOW - timedelta(hours=1))
        self.assertIn("spent", fake.decide().reason)
        self.assertFalse(any("GRANT-START" in line for line in fake.log))

    def test_grant_keeps_cheap_models_unless_it_names_models(self) -> None:
        cards = [(grant_card(GRANT_KEY), "log1")]
        self.assertIn("cheap_models", FakeGate(base_policy(), cards=cards).decide(model="big").reason)
        named = [(grant_card(GRANT_KEY + ":big"), "log1")]
        self.assertTrue(FakeGate(base_policy(), cards=named).decide(model="big").allowed)
        self.assertIn("grant's models", FakeGate(base_policy(), cards=named).decide(model="small").reason)

    def test_grant_for_another_pool_is_ignored(self) -> None:
        cards = [(grant_card("notional-grant:pr:10:20261213T0000Z"), "log1")]
        self.assertIn("money pool", FakeGate(base_policy(pool_entry(money=True)), cards=cards).decide().reason)


class BurnCheckTests(unittest.TestCase):
    def test_burn_passes_and_projects(self) -> None:
        log = start_lines("w2", NOW - timedelta(minutes=20), 10)
        self.assertTrue(FakeGate(base_policy(), used=12, tasks=[task()], log=log).decide().allowed)
        # line 50 - 0.15 * 70 = 39.5; burn 20 for one seat: 30 + 20 * 2 = 70 reaches it
        self.assertIn("burn check", FakeGate(base_policy(), used=30, tasks=[task()], log=log).decide().reason)

    def test_zero_rise_counts_as_one_step(self) -> None:
        log = start_lines("w2", NOW - timedelta(minutes=20), 36) + start_lines("w3", NOW - timedelta(minutes=20), 36)
        tasks = [task(), task(seat="w3")]
        # line 50 - 0.15 * 64 = 40.4; zero rise is one step: burn 0.5, 36 + 0.5 * 3 = 37.5 stays below
        self.assertTrue(FakeGate(base_policy(), used=36, tasks=tasks, log=log).decide().allowed)
        # line 50 - 0.15 * 60.5 = 40.925; 39.5 + 0.5 * 3 = 41 reaches it, where a zero burn would not
        self.assertIn("burn check", FakeGate(base_policy(), used=39.5, tasks=tasks,
                                             log=start_lines("w2", NOW - timedelta(minutes=20), 39.5)
                                             + start_lines("w3", NOW - timedelta(minutes=20), 39.5)).decide().reason)

    def test_burn_not_passed_before_the_period(self) -> None:
        log = start_lines("w2", NOW - timedelta(minutes=5), 10)
        self.assertIn("under 15 minutes", FakeGate(base_policy(), used=10, tasks=[task()], log=log).decide().reason)

    def test_missing_start_line_blocks(self) -> None:
        self.assertIn("no NOTIONAL-START", FakeGate(base_policy(), tasks=[task()]).decide().reason)

    def test_reset_change_restarts_the_check(self) -> None:
        log = start_lines("w2", NOW - timedelta(minutes=20), 10, resets=RESETS - timedelta(days=1))
        self.assertIn("reset", FakeGate(base_policy(), tasks=[task()], log=log).decide().reason)

    def test_untagged_notional_counts_on_every_pool_unless_local(self) -> None:
        untagged = task(tags=("notional",))
        self.assertIn("no NOTIONAL-START", FakeGate(base_policy(), tasks=[untagged]).decide().reason)
        unassigned = {**untagged, "assignee": {}}
        self.assertIn("no NOTIONAL-START", FakeGate(base_policy(), tasks=[unassigned]).decide().reason)
        data = base_policy()
        data["seats"] = {"local": [{"backend": "b", "name_pattern": "w2"}]}
        self.assertTrue(FakeGate(data, tasks=[untagged]).decide().allowed)

    def test_other_pools_and_idle_tasks_do_not_count(self) -> None:
        tasks = [task(tags=("notional", "budget:other")), task(status="pending"), task(tags=("budget:pro",))]
        self.assertTrue(FakeGate(base_policy(), tasks=tasks).decide().allowed)


class CliTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name)
        self.work = self.home / "work"
        (self.work / "agent_files").mkdir(parents=True)
        (self.work / "t.yaml").write_text("todos: []\n", encoding="utf-8")
        self.meter = self.home / "meter.py"
        self.meter.write_text(f"print({GOOD!r})\n", encoding="utf-8")
        data = base_policy(pool_entry(meter={"command": [sys.executable, str(self.meter)]},
                                      allowance={"cheap_models": CHEAP, "reserve_percent": 0}))
        data["leads"][0].update(work_area=str(self.work), inbox=str(self.work / "i"))
        directory = self.home / "cfg" / "leader-wake" / "alpha"
        directory.mkdir(parents=True)
        (directory / "policy.yaml").write_text(yamlio.dump_yaml(data), encoding="utf-8")
        self.env = {"XDG_CONFIG_HOME": str(self.home / "cfg"), "XDG_STATE_HOME": str(self.home / "state"),
                    "LEADER_WAKE_FLEET": "alpha", "AGENT_WORK_ROOT": str(self.work), "PATH": os.defpath}
        self.log = self.home / "state" / "leader-wake" / "alpha" / "event_log.yaml"

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def handle(self, now: datetime = NOW) -> object:
        return meter_cli.Io(env=self.env, home=self.home, cwd=self.work, now=lambda: now, out=io.StringIO(),
                            err=io.StringIO())

    def test_meter_read_records_only_changes(self) -> None:
        handle = self.handle()
        self.assertEqual(meter_cli.meter_main(["pro"], handle), 0)
        self.assertIn("ok used=40", handle.out.getvalue())
        self.assertEqual(meter_cli.meter_main(["pro"], self.handle(NOW + timedelta(minutes=1))), 0)
        self.assertEqual(self.log.read_text(encoding="utf-8").count("METER pro"), 1)

    def test_meter_read_unreadable_and_bad_pool(self) -> None:
        self.meter.write_text("raise SystemExit(2)\n", encoding="utf-8")
        self.assertEqual(meter_cli.meter_main(["pro"], self.handle()), 3)
        handle = self.handle()
        self.assertEqual(meter_cli.meter_main(["zz"], handle), 1)
        self.assertIn("no budget pool", handle.err.getvalue())

    def test_script_entry_point(self) -> None:
        code, out, _ = run_script("meter_reader.py", ["--fleet", "alpha", "pro"], self.env, self.work)
        self.assertEqual((code, "ok used=40" in out), (0, True))

    def gate(self, *argv: str) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        code = policy_cli.main(["notional-gate", *argv], policy_cli.Io(
            env=self.env, home=self.home, now=lambda: NOW, out=out, err=err, cwd=self.work))
        return code, out.getvalue(), err.getvalue()

    def test_notional_gate_cli(self) -> None:
        code, out, _ = self.gate("w1", "--kind", "pi", "--model", "small", "--effort", "low", "--pool", "pro")
        self.assertEqual(code, 0, out)
        self.assertIn("allowed: true", out)
        self.assertIn("NOTIONAL-START pro w1 pi small low", self.log.read_text(encoding="utf-8"))
        code, out, _ = self.gate("w1", "--kind", "pi", "--model", "small", "--effort", "low")
        self.assertEqual(code, 3)
        self.assertIn("cloud seat names no pool", out)
        code, _, err = self.gate("w 1", "--kind", "pi", "--model", "small", "--effort", "low")
        self.assertEqual(code, 1)
        self.assertIn("seat name", err)

    def test_gate_finds_grant_in_fleet_decision_log(self) -> None:
        tool = paths.OWN_ROOT / "skills" / "decision-log" / "scripts" / "decision_log.py"
        for argv in (["init", "--fleet"],
                     ["add", "--fleet", "Grant?", "--option", "approve", "--option", "deny", "--recommend", "A",
                      "--reason", "r", "--default", "d", "--requester", "x", "--key", GRANT_KEY],
                     ["answer", "--fleet", "A", "--option", "A", "--evidence", "go", "--evidence-where", "s",
                      "--evidence-when", "2026-12-12T00:00:00Z", "--operator"]):
            subprocess.run([sys.executable, str(tool), *argv], env=self.env, check=True, capture_output=True,
                           cwd=self.work)
        code, out, _ = self.gate("w1", "--kind", "pi", "--model", "small", "--effort", "low", "--pool", "pro")
        self.assertEqual(code, 0, out)
        self.assertIn("under grant", out)

    def test_decision_log_timeout_denies(self) -> None:
        with unittest.mock.patch.object(subprocess, "run", side_effect=subprocess.TimeoutExpired("x", 30)):
            code, out, _ = self.gate("w1", "--kind", "pi", "--model", "small", "--effort", "low", "--pool", "pro")
        self.assertEqual(code, 3)
        self.assertIn("decision log unreadable", out)

    def test_gate_ignores_a_denied_grant(self) -> None:
        tool = paths.OWN_ROOT / "skills" / "decision-log" / "scripts" / "decision_log.py"
        for argv in (["init", "--fleet"],
                     ["add", "--fleet", "Grant?", "--option", "approve", "--option", "deny", "--recommend", "A",
                      "--reason", "r", "--default", "d", "--requester", "x", "--key", GRANT_KEY],
                     ["answer", "--fleet", "A", "--option", "B", "--evidence", "no", "--evidence-where", "s",
                      "--evidence-when", "2026-12-12T00:00:00Z", "--operator"]):
            subprocess.run([sys.executable, str(tool), *argv], env=self.env, check=True, capture_output=True,
                           cwd=self.work)
        code, out, _ = self.gate("w1", "--kind", "pi", "--model", "small", "--effort", "low", "--pool", "pro")
        self.assertEqual(code, 0, out)
        self.assertIn("within the allowance", out)


if __name__ == "__main__":
    unittest.main()
