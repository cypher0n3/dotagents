"""Backend Capacity: serialized allocation starts, operator guard, records and capacity consumers."""

from __future__ import annotations

import io
import json
from datetime import datetime, time, timezone
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from threading import Barrier
from types import SimpleNamespace
from unittest import mock

from agent_fleet_test_support import call_main, lib
from backends_test_support import BackendsCase
from test_backend_allocation import backend

allocation = lib("backend_allocation")
backend_seats = lib("backend_seats")
errors = lib("errors")
UNREADABLE = "herdr workspace list unreadable"
backend_start = lib("backend_start")
fleet_agents = lib("fleet_agents")
yamlio = lib("yamlio")
fleet_config = fleet_agents.fleet_config
notional_gate = lib("notional_gate")
herdr = lib("herdr")


class StartTests(BackendsCase):
    """Fake herdr and start process, with real configuration, file locks, and record persistence."""

    def setUp(self):
        super().setUp()
        self.work = self.home / "work"
        self.work.mkdir()
        self.write_fleet("alpha", self.work, "ws-a")
        self.document = {"agents": {name: {"purpose": "code", "kind": "pi", "backend": "gpu-a"}
                                    for name in ("One", "Two")}}
        for name in ("one", "two"):
            (self.work / "agents" / name).mkdir(parents=True)
        self.write_config()
        self.registry = [backend(lanes=1, lane_limits=[{"holder": "alpha", "lanes": 1, "ruling": "example:1"}])]
        self.write_registry()
        self.io = fleet_agents.Io(self.env, self.work, self.home, lambda: 1800000000, io.StringIO(), io.StringIO(),
                                  herdr_run=self.herdr_run)
        self.args = SimpleNamespace(name="One", dry_run=False, over_allocation=False)
        self.api = SimpleNamespace(loaded=lambda _io: (fleet_config.load(self.env, self.work), None, self.document),
                                   entries=lambda doc: doc["agents"], find=lambda entries, name: name,
                                   kind=lambda _kinds, _name: {"verified": True})
        self.choices = []

    def write_config(self):
        """Persist test entries."""
        folder = self.work / "agents"
        folder.mkdir(exist_ok=True)
        (folder / "fleet-config.yaml").write_text(yamlio.dump_yaml(self.document), encoding="utf-8")

    def write_registry(self):
        """Persist the placeholder registry."""
        self.default_reg.parent.mkdir(parents=True, exist_ok=True)
        self.default_reg.write_text(yamlio.dump_yaml({"backends": self.registry}), encoding="utf-8")

    def start(self, selected):
        """Fake the external process becoming a live idle seat after start."""
        name = self.args.name
        self.choices.append(selected.backend_choice)
        self.live_agents.append({"name": name, "pane_id": "ws-a:p" + name, "workspace_id": "ws-a",
                                 "agent": "pi", "agent_status": "idle"})
        return 0

    def run_start(self, name="One", **options):
        """Run a serialized start using the real allocation implementation."""
        args = SimpleNamespace(**{**vars(self.args), "name": name, **options})

        def start(selected):
            self.choices.append(selected.backend_choice)
            self.live_agents.append({"name": name, "pane_id": "ws-a:p" + name, "workspace_id": "ws-a",
                                     "agent": "pi", "agent_status": "idle"})
            return 0

        return backend_start.run(self.io, args, "alpha", self.api, start)

    def test_closed_seat_frees_place_and_record_is_pruned(self):
        self.run_start()
        with self.assertRaises(allocation.Refused):
            self.run_start("Two")
        self.live_agents.clear()
        self.run_start("Two")
        rows = yamlio.load_mapping(backend_seats.record_path(self.env, self.home))["seats"]
        self.assertEqual([row["agent"] for row in rows], ["Two"])
        self.assertEqual(rows[0]["started_at"], "2027-01-15T08:00:00Z")

    def test_unreadable_temporary_agent_record_warns_and_still_starts(self):
        path = lib("temp_agents").record_path(self.env, self.home)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("seats: [broken\n", encoding="utf-8")
        self.assertEqual(self.run_start(), 0)
        self.assertEqual(self.choices, ["gpu-a"])
        self.assertIn("seats with no entry were not placed", self.io.err.getvalue())

    def test_simultaneous_starts_admit_only_one(self):
        barrier = Barrier(2)

        def start(name):
            barrier.wait(timeout=5)
            try:
                self.run_start(name)
                return 0
            except allocation.Refused:
                return 3

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(start, ["One", "Two"]))
        self.assertEqual(sorted(results), [0, 3])
        self.assertEqual(len(self.choices), 1)

    def test_starts_balance_and_usage_counts_recorded_choice(self):
        self.registry = [backend(lanes=2, lane_limits=[]), backend("gpu-b", lanes=2, lane_limits=[])]
        for entry in self.document["agents"].values():
            entry["backend"] = ["gpu-a", "gpu-b"]
        self.write_config()
        self.write_registry()
        self.run_start()
        self.run_start("Two")
        self.assertEqual(self.choices, ["gpu-a", "gpu-b"])
        code, output, error = self.backends_cli("usage")
        self.assertEqual(code, 0, error)
        rows = self.parse(output)["backends"]
        self.assertEqual([row["fleets"][0]["live"] for row in rows], [1, 1])
        self.assertEqual([row["fleets"][0]["allocation"] for row in rows], [None, None])

    def test_another_fleets_idle_agent_uses_unallocated_capacity(self):
        other = self.home / "other"
        (other / "agents").mkdir(parents=True)
        (other / "agents" / "fleet-config.yaml").write_text(yamlio.dump_yaml(self.document), encoding="utf-8")
        self.write_fleet("beta", other, "ws-b")
        self.live_agents = [{"name": "One", "pane_id": "ws-b:p1", "workspace_id": "ws-b",
                             "agent": "pi", "agent_status": "idle"}]
        self.registry = [backend(lanes=1, lane_limits=[]), backend("gpu-b", lanes=1, lane_limits=[])]
        self.document["agents"]["Two"]["backend"] = ["gpu-a", "gpu-b"]
        self.write_config()
        self.write_registry()
        self.run_start("Two")
        self.assertEqual(self.choices, ["gpu-b"])

    def test_operator_override_logs_and_pane_caller_is_refused(self):
        self.registry[0]["status"] = "away"
        self.write_registry()
        self.run_start(over_allocation=True)
        log = self.state / "fleet-monitor" / "alpha" / "event_log.yaml"
        self.assertIn("OVER-ALLOCATION alpha One gpu-a", log.read_text(encoding="utf-8"))
        self.io = replace(self.io, env={**self.env, "HERDR_PANE_ID": "ws-a:p0"})
        with self.assertRaisesRegex(Exception, "operator outside herdr"):
            self.run_start("Two", over_allocation=True)

    def test_unreadable_registry_refuses_and_operator_can_start(self):
        self.default_reg.write_text("backends: [broken\n", encoding="utf-8")
        with self.assertRaisesRegex(Exception, "invalid YAML"):
            self.run_start()
        self.assertEqual(self.choices, [])
        self.run_start(over_allocation=True)
        self.assertEqual(self.choices, ["gpu-a"])

    def test_cloud_kind_allocation_without_entry_backend_and_ambiguity(self):
        self.registry = [{"name": "cloud", "type": "cloud", "lanes": 1, "status": "available", "kinds": ["pi"],
                          "lane_limits": [{"holder": "alpha", "lanes": 1, "ruling": "example:1"}]}]
        for entry in self.document["agents"].values():
            entry.pop("backend")
        self.write_config()
        self.write_registry()
        self.run_start()
        with self.assertRaises(allocation.Refused):
            self.run_start("Two")
        self.registry.append({**self.registry[0], "name": "second"})
        self.write_registry()
        with self.assertRaisesRegex(Exception, "set backend"):
            self.run_start("Two")

    def test_launch_cli_refuses_without_starting_and_entry_list_accepts_yaml_list(self):
        self.registry[0]["status"] = "away"
        self.write_registry()
        code, _out, error = call_main(fleet_agents.main, ["agent", "launch", "One", "--fleet", "alpha"],
                                      lambda out, err: replace(self.io, out=out, err=err))
        self.assertEqual(code, 3, error)
        self.assertIn("quartermaster", error)
        code, _out, error = call_main(fleet_agents.main,
                                      ["entry", "set", "One", "backend", "[gpu-a]", "--fleet", "alpha"],
                                      lambda out, err: replace(self.io, out=out, err=err))
        self.assertEqual(code, 1)  # The shipped local kind deliberately has no backend template.
        self.assertIn("no template", error)

    def test_reading_prunes_closed_records_without_mutating_read_only_usage(self):
        self.run_start()
        record = backend_seats.record_path(self.env, self.home)
        before = record.read_bytes()
        self.live_agents.clear()
        self.assertEqual(backend_seats.read(record, []), [])
        self.assertEqual(record.read_bytes(), before)

    def test_dry_run_reserves_nothing(self):
        self.run_start(dry_run=True)
        self.assertFalse(self.state.exists(), "a preview must not create state folders or lock sidecars")

    def test_failed_start_records_no_allocation(self):
        with mock.patch.object(self, "start", side_effect=RuntimeError("failed start")):
            with self.assertRaisesRegex(RuntimeError, "failed start"):
                backend_start.run(self.io, self.args, "alpha", self.api, self.start)
        self.assertFalse(backend_seats.record_path(self.env, self.home).exists())

    def test_unchecked_backend_can_exceed_its_total(self):
        self.registry[0]["lane_limits"] = []
        self.write_registry()
        self.run_start()
        self.run_start("Two")
        self.assertEqual(self.choices, ["gpu-a", "gpu-a"])

    def test_unreadable_listing_leaves_record_unchanged(self):
        self.run_start()
        path = backend_seats.record_path(self.env, self.home)
        before = path.read_bytes()
        self.herdr_run.answers[("agent", "list")] = herdr.HerdrUnavailable("listing down")
        with self.assertRaisesRegex(Exception, "live herdr listing.*over-allocation"):
            self.run_start("Two")
        self.assertEqual(path.read_bytes(), before)
        self.run_start("Two", over_allocation=True)
        self.assertEqual(len(yamlio.load_mapping(path)["seats"]), 2)

    def test_relaunch_same_backend_at_full_allocation(self):
        self.run_start()
        self.run_start()
        self.assertEqual(self.choices, ["gpu-a", "gpu-a"])
        rows = yamlio.load_mapping(backend_seats.record_path(self.env, self.home))["seats"]
        self.assertEqual(len(rows), 1)

    def test_notional_gate_checks_the_same_allocation(self):
        self.run_start()
        policy = lib("policy").PolicyStore(self.cfg / "agent-fleet" / "fleets" / "alpha").load_valid()
        now = datetime(2027, 1, 15, 8, tzinfo=timezone.utc)
        gate = notional_gate.GateIo(policy=policy, now=now, local_time=time(8), entries=lambda: [],
                                    log_started=lambda: None, read_meter=lambda _pool: self.fail("local meter"),
                                    append=lambda _line: None, tasks=lambda: [], registry_path=self.default_reg,
                                    env={**self.env, "FLEET_MONITOR_FLEET": "alpha"}, herdr_run=self.herdr_run)
        facts = notional_gate.Facts("Two", "pi", "example", "low")
        decision = notional_gate.decide(gate, facts)
        self.assertFalse(decision.allowed)
        self.assertIn("allocation 1", decision.reason)
        self.live_agents.clear()
        self.assertTrue(notional_gate.decide(gate, facts).allowed)

    def test_ambiguous_cloud_kind_refuses_entry_validation(self):
        self.registry = [{"name": name, "type": "cloud", "lanes": 1, "status": "available", "kinds": ["pi"]}
                         for name in ("plan-a", "plan-b")]
        for entry in self.document["agents"].values():
            entry.pop("backend")
        self.write_config()
        self.write_registry()
        code, _out, error = call_main(fleet_agents.main, ["entry", "validate", "--fleet", "alpha"],
                                      lambda out, err: replace(self.io, out=out, err=err))
        self.assertEqual(code, 1)
        self.assertIn("set backend", error)
        code, _out, error = self.backends_cli("validate", "--fleet", "alpha")
        self.assertEqual(code, 1)
        self.assertIn("set backend", error)

    def test_cli_preview_passes_one_chosen_backend_to_template(self):
        self.document["kinds"] = {"pi": {"setting_args": {"backend": ["--backend", "{backend}"]}}}
        self.document["agents"]["One"]["backend"] = ["gpu-a", "gpu-b"]
        self.registry.append(backend("gpu-b", lane_limits=[{"holder": "alpha", "lanes": 2, "ruling": "example:1"}]))
        self.write_config()
        self.write_registry()
        self.io = replace(self.io, env={**self.env, "HERDR_WORKSPACE_ID": "ws-a"})
        self.herdr_run.answers.update({("agent", "start", "--help"): "[possible values: claude, codex, pi]",
                                       ("pane", "list"): json.dumps({"result": {"panes": []}}),
                                       ("tab", "list"): json.dumps({"result": {"tabs": []}}),
                                       ("workspace", "list"): json.dumps({"result": {"workspaces": []}})})
        code, output, error = call_main(fleet_agents.main,
                                        ["agent", "launch", "One", "--fleet", "alpha", "--dry-run"],
                                        lambda out, err: replace(self.io, out=out, err=err))
        self.assertEqual(code, 0, error)
        commands = self.parse(output)["commands"]
        self.assertTrue(any("--backend gpu-b" in command for command in commands), commands)

    def test_cloud_backend_list_can_be_added_and_set(self):
        self.registry = [{"name": name, "type": "cloud", "lanes": 1, "status": "available"}
                         for name in ("plan-a", "plan-b")]
        self.document["agents"] = {}
        self.write_config()
        self.write_registry()
        for argv in (["entry", "add", "One", "--purpose", "code", "--kind", "pi", "--backend", "[plan-a, plan-b]"],
                     ["entry", "set", "One", "backend", "[plan-b, plan-a]"]):
            code, _out, error = call_main(fleet_agents.main, [*argv, "--fleet", "alpha"],
                                          lambda out, err: replace(self.io, out=out, err=err))
            self.assertEqual(code, 0, error)
        document = yamlio.load_mapping(self.work / "agents" / "fleet-config.yaml")
        self.assertEqual(document["agents"]["One"]["backend"], ["plan-b", "plan-a"])

    def test_invalid_record_is_not_replaced(self):
        path = backend_seats.record_path(self.env, self.home)
        path.parent.mkdir(parents=True)
        for text in ("seats: wrong\n", "seats: [broken]\n", "seats: [{fleet: alpha}]\n"):
            path.write_text(text, encoding="utf-8")
            with self.assertRaisesRegex(Exception, "invalid backend seat record"):
                self.run_start()
            self.assertEqual(path.read_text(encoding="utf-8"), text)
        row = {"fleet": "alpha", "agent": "One", "backend": "gpu-a", "started_at": "2027-01-15T08:00:00Z"}
        path.write_text(yamlio.dump_yaml({"seats": [row, row]}), encoding="utf-8")
        with self.assertRaisesRegex(Exception, "duplicate backend seats"):
            self.run_start()
        self.assertEqual(self.choices, [])

    def test_override_event_is_written_to_quartermaster_fleet(self):
        policy_path = self.cfg / "agent-fleet" / "fleets" / "alpha" / "policy.yaml"
        policy = yamlio.load_mapping(policy_path)
        policy["captains"][0]["quartermaster"] = "quartermaster"
        policy["captains"][0]["quartermaster_inbox"] = str(self.home / "resource-inbox")
        policy_path.write_text(yamlio.dump_yaml(policy), encoding="utf-8")
        other = self.home / "resource"
        (other / "agents").mkdir(parents=True)
        (other / "agents" / "fleet-config.yaml").write_text("agents: {}\n", encoding="utf-8")
        owner_path = self.write_fleet("resource", other, "ws-resource")
        owner = yamlio.load_mapping(owner_path)
        owner["quartermaster"] = {"name": "quartermaster", "inbox": str(other / "inbox"),
                                  "operator_inbox": str(other / "operator"), "urgent_push": [],
                                  "hygiene": {"branch_cap": 10, "worktree_cap": 10}}
        owner_path.write_text(yamlio.dump_yaml(owner), encoding="utf-8")
        self.run_start(over_allocation=True)
        path = self.state / "fleet-monitor" / "resource" / "event_log.yaml"
        self.assertIn("OVER-ALLOCATION alpha One gpu-a", path.read_text(encoding="utf-8"))

    def test_notional_gate_unreadable_listing_denies_local_seat(self):
        self.herdr_run.answers[("agent", "list")] = herdr.HerdrUnavailable("listing down")
        policy = lib("policy").PolicyStore(self.cfg / "agent-fleet" / "fleets" / "alpha").load_valid()
        gate = notional_gate.GateIo(policy, datetime(2027, 1, 15, tzinfo=timezone.utc), time(8), lambda: [],
                                    lambda: None, lambda _pool: self.fail("local meter"),
                                    lambda _line: None, lambda: [],
                                    env={**self.env, "FLEET_MONITOR_FLEET": "alpha"}, registry_path=self.default_reg,
                                    herdr_run=self.herdr_run)
        decision = notional_gate.decide(gate, notional_gate.Facts("One", "pi", "example", "low"))
        self.assertFalse(decision.allowed)
        self.assertIn("live herdr listing", decision.reason)

    def gate_with_unreadable_counts(self, warned):
        """Return the gate and facts for an unchecked local backend whose live counts cannot be read."""
        self.registry[0]["lane_limits"] = []
        self.write_registry()
        policy = lib("policy").PolicyStore(self.cfg / "agent-fleet" / "fleets" / "alpha").load_valid()
        gate = notional_gate.GateIo(policy, datetime(2027, 1, 15, tzinfo=timezone.utc), time(8), lambda: [],
                                    lambda: None, lambda _pool: self.fail("local meter"),
                                    lambda _line: None, lambda: [],
                                    env={**self.env, "FLEET_MONITOR_FLEET": "alpha"}, registry_path=self.default_reg,
                                    herdr_run=self.herdr_run, warn=warned.append if warned is not None else None)
        return gate, notional_gate.Facts("One", "pi", "example", "low")

    def test_notional_gate_says_so_when_unchecked_counts_are_unknown(self):
        warned: list[str] = []
        gate, facts = self.gate_with_unreadable_counts(warned)
        with mock.patch.object(backend_seats, "counts", side_effect=errors.FleetError(UNREADABLE)):
            decision = notional_gate.decide(gate, facts)
        self.assertTrue(decision.allowed)
        self.assertEqual(len(warned), 1)
        self.assertIn("live counts unknown", warned[0])
        self.assertIn("herdr workspace list unreadable", warned[0])

    def test_notional_gate_without_a_warning_channel_does_not_count_silently(self):
        gate, facts = self.gate_with_unreadable_counts(None)
        with mock.patch.object(backend_seats, "counts", side_effect=errors.FleetError(UNREADABLE)):
            decision = notional_gate.decide(gate, facts)
        self.assertFalse(decision.allowed)
        self.assertIn("herdr workspace list unreadable", decision.reason)

    def test_the_gate_built_for_a_command_warns_on_standard_error(self):
        meter_cli = lib("meter_cli")
        err = io.StringIO()
        policy = lib("policy").PolicyStore(self.cfg / "agent-fleet" / "fleets" / "alpha").load_valid()
        fleet = SimpleNamespace(fleet="alpha", policy=policy, budget_policy=policy, registry_path=None, log=None)

        def later() -> datetime:
            return datetime(2027, 1, 15, tzinfo=timezone.utc)

        gate = meter_cli.gate_io(fleet, replace(self.io, err=err, now=later))
        gate.warn("live counts unknown")
        self.assertEqual(err.getvalue(), "Warning: live counts unknown\n")

    def test_unreadable_seat_record_reports_unknown_usage(self):
        self.run_start()
        path = backend_seats.record_path(self.env, self.home)
        path.write_text("seats: broken\n", encoding="utf-8")
        code, output, error = self.backends_cli("usage")
        self.assertEqual(code, 0, error)
        data = self.parse(output)
        self.assertEqual(data["backends"][0]["fleets"][0]["live"], "unknown")
        self.assertTrue(data["warnings"])
        self.assertEqual(path.read_text(encoding="utf-8"), "seats: broken\n")

    def test_unchecked_start_does_not_require_another_fleets_readable_policy(self):
        self.registry[0]["lane_limits"] = []
        self.write_registry()
        path = self.cfg / "agent-fleet" / "fleets" / "other" / "policy.yaml"
        path.parent.mkdir(parents=True)
        path.write_text("captains: broken\n", encoding="utf-8")
        self.run_start()
        self.assertEqual(self.choices, ["gpu-a"])

    def test_notional_cli_fleet_flag_enforces_allocation_without_a_fleet_environment(self):
        self.run_start()
        policy_cli = lib("policy_cli")
        code, output, error = call_main(
            policy_cli.main,
            ["--fleet", "alpha", "notional-gate", "Two", "--kind", "pi", "--model", "example", "--effort", "low"],
            lambda out, err: policy_cli.Io(env=self.env, home=self.home, cwd=self.work,
                                           now=lambda: datetime(2027, 1, 15, tzinfo=timezone.utc), out=out, err=err,
                                           herdr_run=self.herdr_run))
        self.assertEqual(code, 3, error)
        self.assertIn("allocation 1", self.parse(output)["reason"])
