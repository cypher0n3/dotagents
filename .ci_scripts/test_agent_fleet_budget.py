#!/usr/bin/env python3
"""Tests for budget pools, the meter reader, grants, and the notional-work gate."""

from __future__ import annotations

import copy
import io
import os
import sys
import tempfile
import time as clock
import unittest
from datetime import datetime, time, timedelta, timezone
from pathlib import Path

from agent_fleet_test_support import NO_XDG_ENV, call_main, lib, run_script
from fleet_budget_test_support import CHEAP, NOW, base_policy, pool_entry
from scratch_env import make_temp_dir

budget = lib("budget")
meter = lib("meter")
grants = lib("grants")
gate = lib("notional_gate")
meter_cli = lib("meter_cli")
policy = lib("policy")
policy_cli = lib("policy_cli")
yamlio = lib("yamlio")
errors = lib("errors")

START = NOW - timedelta(hours=60)  # the mark is 50 with a 120-hour window
RESETS = NOW + timedelta(hours=60)
GRANT_ID = "pro-20261212T090000Z"
GOOD = "used_percent: 40\nwindow_start: '2026-12-10T00:00:00Z'\nresets_at: '2026-12-15T00:00:00Z'\n"


def reading(used: float, at: datetime = NOW, resets: datetime = RESETS) -> object:
    return meter.Reading(read_at=at, used=used, start=START, resets=resets)


def grant_entry(pool: str = "pro", until: str = "2026-12-13T00:00:00Z", **extra: object) -> dict:
    models = extra.pop("models", [])
    return {"id": f"{pool}-20261212T090000Z", "pool": pool, "kind": "grant", "value": 10, "until": until,
            "scope": {"model": models} if models else {}, "set_at": "2026-12-12T09:00:00Z", **extra}


def granted(*pools: dict, grants_list: list | None = None, **budget_keys: object) -> dict:
    return {**base_policy(*pools, **budget_keys),
            "test_records": grants_list if grants_list is not None else [grant_entry()]}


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
            data["captains"][0].update(work_area=tmp, inbox=tmp)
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
        in_quiet_hours = lib("wallclock").in_quiet_hours
        overnight = {"start": "22:00", "end": "06:00"}
        self.assertTrue(in_quiet_hours(overnight, time(23, 0)))
        self.assertTrue(in_quiet_hours(overnight, time(5, 59)))
        self.assertFalse(in_quiet_hours(overnight, time(6, 0)))
        day = {"start": "12:00", "end": "13:00"}
        self.assertTrue(in_quiet_hours(day, time(12, 30)))
        self.assertFalse(in_quiet_hours(day, time(13, 30)))
        self.assertFalse(in_quiet_hours(base_policy()["budget"].get("quiet_hours"), time(3, 0)))

    def test_find_pool_unknown(self) -> None:
        with self.assertRaises(errors.FleetError):
            budget.find_pool(base_policy(), "nope")


class MeterTests(unittest.TestCase):
    def setUp(self) -> None:
        self.dir = make_temp_dir(self)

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
                 "range": GOOD.replace("40", "1001"), "bool": GOOD.replace("40", "true"),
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

    def test_a_finished_command_leaves_nothing_running(self) -> None:
        marker = self.dir / "child-ran"
        child = f"import time; time.sleep(2); open({str(marker)!r}, 'w').close()"
        body = f"import subprocess, sys\nsubprocess.Popen([sys.executable, '-c', {child!r}])\nprint({GOOD!r})\n"
        self.assertTrue(meter.read(self.script(body), 10, NOW).ok)
        clock.sleep(2.5)
        self.assertFalse(marker.exists())

    def test_meter_runs_where_the_os_has_no_process_groups(self) -> None:
        saved = getattr(os, "killpg", None)
        if saved is not None:
            del os.killpg
        try:
            got = meter.read(self.script(f"print({GOOD!r})"), 10, NOW)
        finally:
            if saved is not None:
                os.killpg = saved
        self.assertTrue(got.ok, got.error)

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
    def test_find_grant_takes_the_first_unexpired_grant_on_the_pool(self) -> None:
        entries = [grant_entry("pr"), grant_entry(until="2026-12-12T11:00:00Z"),
                   {**grant_entry(models=["big"]), "id": "pro-b"}, {**grant_entry(), "id": "pro-c"}]
        fake = FakeGate(granted(grants_list=entries))
        selected = gate.matching(fake.io, gate.Facts("w", "pi", "big", "low", "pro"), "grant")
        found = grants.find_grant(selected)
        self.assertEqual((found.id, found.amount, found.models), ("pro-b", 10, ("big",)))
        expired = FakeGate(granted(grants_list=entries[:2]))
        self.assertIsNone(grants.find_grant(gate.matching(
            expired.io, gate.Facts("w", "pi", "big", "low", "pro"), "grant")))
        self.assertIsNone(grants.find_grant([]))

    def test_policy_rejects_retired_grants_even_empty(self) -> None:
        for value in ([], [grant_entry()], "old"):
            self.assertTrue(any("fleet-budget add grant" in error
                                for error in policy.policy_errors(base_policy(grants=value))))

    def test_baseline_and_rotation(self) -> None:
        grant = grants.find_grant([grant_entry()])
        line = grants.grant_start_text(grant, NOW, 42)
        self.assertEqual(line, f"GRANT-START pro {GRANT_ID} 2026-12-12T12:00:00Z used=42")
        self.assertEqual(grants.baseline([f"s {line}"], grant), 42.0)
        self.assertIsNone(grants.baseline([], grant))
        self.assertIsNone(grants.baseline([f"s GRANT-START pro {GRANT_ID} t used=x"], grant))
        self.assertTrue(grants.rotated_out(NOW, grant))
        self.assertFalse(grants.rotated_out(None, grant))
        self.assertFalse(grants.rotated_out(datetime(2026, 12, 12, 8, tzinfo=timezone.utc), grant))

    def test_notional_start_text_refuses_spaces(self) -> None:
        with self.assertRaises(ValueError):
            grants.notional_start_text("pro", ("a b", "k", "m", "e"), NOW, 1)


def local_policy(data: dict, names: object, directory: Path) -> dict:
    """Use real entry files to classify local agents rather than replace the classifier."""
    if names is None:
        return data
    result = copy.deepcopy(data)
    result["captains"][0]["work_area"] = str(directory)
    entries = {str(name): {"purpose": "Tests local classification.", "kind": "pi", "backend": "test-local"}
               for name in names}
    (directory / "agents").mkdir(exist_ok=True)
    (directory / "agents" / "fleet-config.yaml").write_text(yamlio.dump_yaml({"agents": entries}), encoding="utf-8")
    return result


def local_registry(directory: Path) -> Path:
    """Write a real local registry fixture for gate classification."""
    path = directory / "backends.yaml"
    entry = {"name": "test-local", "type": "local", "endpoint": "http://local.example:8080",
             "models": ["test-model"], "lanes": 1, "status": "available"}
    path.write_text(yamlio.dump_yaml({"backends": [entry]}), encoding="utf-8")
    return path


class FakeGate:
    """An in-memory gate edge: event log, board, and one meter reading."""

    def __init__(self, policy_data: dict, used: float = 20, **kw: object) -> None:
        self.log: list[str] = list(kw.get("log", []))
        self.tasks = list(kw.get("tasks", []))
        self.reading = kw.get("reading") or reading(used)
        directory = Path(tempfile.mkdtemp())  # scratch_env removes the test-run directory at exit.
        policy_data = local_policy(policy_data, kw.get("local_names"), directory)

        registry_path = kw.get("registry_path")
        if kw.get("local_names") is not None:
            registry_path = local_registry(directory)
        self.io = gate.GateIo(records=policy_data.get("test_records", []), policy=policy_data, now=NOW,
                              local_time=kw.get("local", time(14, 0)),
                              entries=lambda: list(self.log), log_started=lambda: kw.get("log_started"),
                              read_meter=lambda pool: self.reading,
                              append=lambda text: self.log.append(f"2026-12-12T12:00:00Z {text}"),
                              tasks=self.board, env=kw.get("env") or {},
                              registry_path=registry_path)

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

    def test_local_seat_is_the_entry_name(self) -> None:
        self.assertEqual(FakeGate(base_policy(), local_names={"loc-1"}).decide(seat="loc-1", pool=None).reason,
                         "local seat")
        fake = FakeGate(base_policy(), local_names={"w1"})
        self.assertEqual(fake.decide(model="qwen", pool=None).reason, "local seat")
        self.assertEqual(fake.log, [])
        self.assertEqual(FakeGate(base_policy()).decide(seat="loc-1", pool=None),
                         gate.Decision(False, "cloud seat names no pool"))

    def test_gate_reads_the_named_entry(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "agents").mkdir(exist_ok=True)
            (root / "agents" / "fleet-config.yaml").write_text(yamlio.dump_yaml({
                "agents": {"Coder": {"purpose": "writes code", "kind": "pi", "backend": "gpu-a"},
                           "scribe": {"purpose": "writes notes", "kind": "pi"}}}), encoding="utf-8")
            reg = root / "backends.yaml"
            reg.write_text(yamlio.dump_yaml({
                "backends": [{"name": "gpu-a", "type": "local", "endpoint": "http://gpu-a.example:8080",
                              "models": ["m1"], "lanes": 2, "status": "available"}]}), encoding="utf-8")
            data = base_policy()
            data["captains"][0]["work_area"] = str(root)
            fake = FakeGate(data, env=NO_XDG_ENV, registry_path=reg)
            self.assertEqual(fake.decide(seat="coder", pool=None).reason, "local seat")
            self.assertEqual(fake.log, [])
            self.assertEqual(FakeGate(data, env=NO_XDG_ENV, registry_path=reg).decide(seat="scribe", pool=None),
                             gate.Decision(False, "cloud seat names no pool"))

    def test_cloud_seat_needs_known_pool(self) -> None:
        self.assertEqual(FakeGate(base_policy()).decide(pool=None), gate.Decision(False, "cloud seat names no pool"))
        self.assertEqual(FakeGate(base_policy()).decide(pool="zz"), gate.Decision(False, "unknown pool zz"))

    def test_money_no_allowance_quiet_hours_without_grant(self) -> None:
        denial = FakeGate(base_policy(pool_entry(money=True))).decide()
        self.assertEqual(denial, gate.Decision(False, "money pool pro needs a grant",
                                               gate.grant_request("pro")))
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
        fake = FakeGate(granted(pool_entry(money=True)), used=60)
        self.assertEqual(fake.decide(), gate.Decision(True, f"under grant {GRANT_ID}"))
        self.assertTrue(any(f"GRANT-START pro {GRANT_ID}" in line and "used=60" in line for line in fake.log))

    def test_grant_lifts_quiet_hours_and_pace_but_not_its_line(self) -> None:
        quiet = granted(quiet_hours={"start": "00:00", "end": "23:59"})
        self.assertTrue(FakeGate(quiet, used=80).decide().allowed)
        log = [f"s GRANT-START pro {GRANT_ID} 2026-12-12T10:00:00Z used=70"]
        self.assertIn("past the line", FakeGate(quiet, used=80, log=log).decide().reason)
        self.assertTrue(FakeGate(quiet, used=79, log=log).decide().allowed)

    def test_grant_cannot_start_on_unreadable_meter(self) -> None:
        fake = FakeGate(granted(), reading=meter.Reading(read_at=NOW, error="command exited 1"))
        self.assertIn("grant cannot start", fake.decide().reason)
        self.assertFalse(any("GRANT-START" in line for line in fake.log))

    def test_rotated_out_grant_is_spent(self) -> None:
        fake = FakeGate(granted(), log_started=NOW - timedelta(hours=1))
        self.assertIn("spent", fake.decide().reason)
        self.assertFalse(any("GRANT-START" in line for line in fake.log))

    def test_grant_keeps_cheap_models_unless_it_names_models(self) -> None:
        self.assertIn("cheap_models", FakeGate(granted()).decide(model="big").reason)
        named = granted(grants_list=[grant_entry(models=["big"])])
        self.assertTrue(FakeGate(named).decide(model="big").allowed)
        self.assertEqual(FakeGate(named).decide(model="small").reason, "within the allowance")

    def test_expired_grant_or_grant_for_another_pool_is_ignored(self) -> None:
        for entry in (grant_entry(until="2026-12-12T11:59:59Z"),):
            with self.subTest(entry=entry):
                denial = FakeGate(granted(pool_entry(money=True), grants_list=[entry])).decide()
                self.assertIn("money pool", denial.reason)
        two = granted(pool_entry(money=True), {**pool_entry(), "name": "pr"}, grants_list=[grant_entry("pr")])
        self.assertIn("money pool", FakeGate(two).decide().reason)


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
        self.assertTrue(FakeGate(base_policy(), local_names={"w2"}, tasks=[untagged]).decide().allowed)

    def test_other_pools_and_idle_tasks_do_not_count(self) -> None:
        tasks = [task(tags=("notional", "budget:other")), task(status="pending"), task(tags=("budget:pro",))]
        self.assertTrue(FakeGate(base_policy(), tasks=tasks).decide().allowed)


class CliTests(unittest.TestCase):
    def setUp(self) -> None:
        self.home = make_temp_dir(self)
        self.work = self.home / "work"
        (self.work / "agents").mkdir(parents=True)
        (self.work / "t.yaml").write_text("todos: []\n", encoding="utf-8")
        self.meter = self.home / "meter.py"
        self.meter.write_text(f"print({GOOD!r})\n", encoding="utf-8")
        data = base_policy(pool_entry(meter={"command": [sys.executable, str(self.meter)]},
                                      allowance={"cheap_models": CHEAP, "reserve_percent": 0}))
        data["quartermaster"] = {"name": "boss", "inbox": "/q", "operator_inbox": "/o",
                                 "hygiene": {"branch_cap": 3, "worktree_cap": 3}}
        data["captains"][0].update(work_area=str(self.work), inbox=str(self.work / "i"))
        directory = self.home / "cfg" / "agent-fleet" / "fleets" / "alpha"
        directory.mkdir(parents=True)
        (directory / "policy.yaml").write_text(yamlio.dump_yaml(data), encoding="utf-8")
        self.env = {"XDG_CONFIG_HOME": str(self.home / "cfg"), "XDG_STATE_HOME": str(self.home / "state"),
                    "FLEET_MONITOR_FLEET": "alpha", "AGENT_WORK_ROOT": str(self.work), "PATH": os.defpath}
        self.log = self.home / "state" / "fleet-monitor" / "alpha" / "event_log.yaml"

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
        # The script reads the real clock, so its meter window is built around the real time.
        now = datetime.now(timezone.utc).replace(microsecond=0)
        stamp = "%Y-%m-%dT%H:%M:%SZ"
        live = (f"used_percent: 40\nwindow_start: '{(now - timedelta(days=3)).strftime(stamp)}'\n"
                f"resets_at: '{(now + timedelta(days=3)).strftime(stamp)}'\n")
        self.meter.write_text(f"print({live!r})\n", encoding="utf-8")
        code, out, _ = run_script("meter_reader.py", ["--fleet", "alpha", "pro"], self.env, self.work)
        self.assertEqual((code, "ok used=40" in out), (0, True))

    def gate(self, *argv: str) -> tuple[int, str, str]:
        return call_main(policy_cli.main, ["notional-gate", *argv], lambda out, err: policy_cli.Io(
            env=self.env, home=self.home, now=lambda: NOW, out=out, err=err, cwd=self.work))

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

    def test_gate_denial_prints_the_grant_command(self) -> None:
        data = yamlio.load_yaml(self.home / "cfg" / "agent-fleet" / "fleets" / "alpha" / "policy.yaml")
        data["budget"]["pools"][0].update(money=True, unit="amount")
        (self.home / "cfg" / "agent-fleet" / "fleets" / "alpha" / "policy.yaml").write_text(
            yamlio.dump_yaml(data), encoding="utf-8")
        code, out, _ = self.gate("w1", "--kind", "pi", "--model", "small", "--effort", "low", "--pool", "pro")
        self.assertEqual(code, 3)
        self.assertIn("grant_command: fleet-budget add grant pro <AMOUNT> --until <TIME> --quartermaster-call", out)


if __name__ == "__main__":
    unittest.main()
