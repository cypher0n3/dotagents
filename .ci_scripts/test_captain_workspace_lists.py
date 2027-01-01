#!/usr/bin/env python3
"""A captain's workspace lists: policy keys, captain lookup, hang watch, seat-watch, setup, and rename (R-FLEET-256)."""

from __future__ import annotations

import copy
import json
import unittest
from types import SimpleNamespace
from unittest import mock

from agent_fleet_test_support import NO_XDG_ENV, agent, lib, make_work_root
from fleet_daemon_test_support import PENDING_TASK, DaemonCase
from test_agent_fleet_captain_missing import CaptainCase
from test_agent_fleet_policy import CliCase
from scratch_env import make_temp_dir
from test_agent_fleet_seat_watch import Fleet

captain_find = lib("captain_find")
captain_spaces = lib("captain_spaces")
errors = lib("errors")
fleet_scope = lib("fleet_scope")
herdr_mod = lib("herdr")
yamlio = lib("yamlio")
policy_mod = lib("policy")


def unreadable_rows() -> list[dict]:
    raise errors.FleetError("no server")


def valid(*captains: dict) -> dict:
    """Return the default policy holding one seeded captain per given override mapping."""
    data = copy.deepcopy(policy_mod.DEFAULT_POLICY)
    for index, override in enumerate(captains):
        captain = policy_mod.new_captain("work_area", f"/srv/work{index}", NO_XDG_ENV, data["captains"])
        captain.update(override)
        data["captains"].append(captain)
    return data


def add_captain(case: DaemonCase, folder: str, name: str, workers: list[str]) -> None:
    """Add a captain with its own work root and worker workspaces to the daemon case's policy."""
    root = make_work_root(case.base / folder, (name,))
    captain = policy_mod.new_captain("work_area", str(root), NO_XDG_ENV, case.policy["captains"])
    captain.update(name=name, worker_workspace_id=workers)
    captain["inbox"] = str(root / "agents" / name / "_inbox")
    case.policy["captains"].append(captain)
    case.write_policy()
    (root / "agents" / "_data" / "todos.yaml").write_text(yamlio.dump_yaml({"todos": [PENDING_TASK]}),
                                                          encoding="utf-8")


class PolicyKeyTests(CliCase):
    def test_a_single_value_loads_as_a_list_of_one_with_no_error(self) -> None:
        data = valid({"workspace_label": "Main", "worker_workspace_id": "w2", "worker_workspace_label": "Workers"})
        self.assertEqual(policy_mod.policy_errors(data), [])
        captain = policy_mod.require_valid(data, "test")["captains"][0]
        self.assertEqual((captain["workspace_label"], captain["worker_workspace_id"],
                          captain["worker_workspace_label"]), (["Main"], ["w2"], ["Workers"]))

    def test_a_policy_file_with_single_values_is_accepted_unchanged(self) -> None:
        self.seed()
        path = self.dir / "policy.yaml"
        text = path.read_text(encoding="utf-8").replace("worker_workspace_id:\n  - w1\n", "worker_workspace_id: w1\n")
        path.write_text(text, encoding="utf-8")
        self.assertEqual(self.cli("check")[0], 0)
        self.assertEqual(self.cli("get", "captains.0.worker_workspace_id")[1], "- w1\n")
        self.assertEqual(path.read_text(encoding="utf-8"), text)

    def test_admiral_acting_settings_accept_lists_and_single_values(self) -> None:
        data = valid()
        data["admiral"] = {"name": "admiral", "inbox": "/srv/a", "operator_inbox": "/srv/o", "urgent_push": [],
                           "work_area": "/srv/work", "workspace_id": "w1", "worker_workspace_id": "w2",
                           "workspace_label": ["A", "B"], "worker_workspace_label": "C"}
        required = policy_mod.require_valid(data, "test")
        acting = required["captains"][0]
        self.assertEqual((acting["worker_workspace_id"], acting["workspace_label"], acting["worker_workspace_label"]),
                         (["w2"], ["A", "B"], ["C"]))

    def test_set_takes_comma_separated_lists(self) -> None:
        self.seed()
        self.assertEqual(self.cli("set", "captains.0.worker_workspace_id", "w1,w2")[0], 0)
        self.assertEqual(self.cli("set", "captains.0.worker_workspace_label", "alpha,Beta")[0], 0)
        self.assertEqual(self.cli("set", "captains.0.workspace_label", "Main")[0], 0)
        self.assertEqual(self.cli("get", "captains.0.worker_workspace_id")[1], "- w1\n- w2\n")
        self.assertEqual(self.cli("get", "captains.0.worker_workspace_label")[1], "- alpha\n- Beta\n")
        self.assertEqual(self.cli("get", "captains.0.workspace_label")[1], "- Main\n")

    def test_a_value_repeated_in_one_list_is_refused(self) -> None:
        self.seed()
        code, _, err = self.cli("set", "captains.0.worker_workspace_id", "w1,w1")
        self.assertEqual(code, 1)
        self.assertIn("worker_workspace_id", err)

    def test_a_worker_workspace_under_two_captains_is_a_policy_error_naming_both(self) -> None:
        data = valid({"name": "one", "worker_workspace_id": ["w1", "w2"]},
                     {"name": "two", "worker_workspace_id": ["w2"]})
        found = policy_mod.policy_errors(data)
        self.assertEqual(len(found), 1, found)
        self.assertIn("'w2' is listed under captains one and two", found[0])

    def test_a_worker_label_under_two_captains_is_refused_ignoring_case(self) -> None:
        data = valid({"name": "one", "worker_workspace_label": ["Alpha"]},
                     {"name": "two", "worker_workspace_label": ["beta", "ALPHA"]})
        found = policy_mod.policy_errors(data)
        self.assertEqual(len(found), 1, found)
        self.assertIn("'ALPHA' is listed under captains one and two", found[0])

    def test_a_new_captain_is_seeded_with_a_workspace_no_list_holds(self) -> None:
        data = valid({"worker_workspace_id": ["w1", "w2"]})
        second = policy_mod.new_captain("work_area", "/srv/two", NO_XDG_ENV, data["captains"])
        self.assertEqual((second["workspace_id"], second["worker_workspace_id"]), ("w3", ["w3"]))


class SpacesTests(unittest.TestCase):
    ROWS = [{"workspace_id": "w1", "label": "Main"}, {"workspace_id": "w2", "label": "Aux"}]

    def test_labels_win_over_the_workspace_id_and_each_missing_label_is_noted(self) -> None:
        captain = {"name": "c", "workspace_id": "w9", "workspace_label": ["main", "gone", "AUX", "lost"]}
        spaces, notes = captain_spaces.own(captain, self.ROWS)
        self.assertEqual(spaces, {"w1": "main", "w2": "AUX"})
        self.assertEqual(notes, ["degraded: workspace label gone not in herdr workspace list",
                                 "degraded: workspace label lost not in herdr workspace list"])

    def test_without_a_label_the_workspace_id_serves(self) -> None:
        self.assertEqual(captain_spaces.own({"workspace_id": "w9"}, []), ({"w9": "w9"}, []))

    def test_an_unreadable_workspace_list_adds_one_note_and_no_label_workspace(self) -> None:
        captain = {"workspace_id": "w9", "worker_workspace_id": ["w5"], "worker_workspace_label": ["a", "b"]}
        spaces, notes = captain_spaces.workers(captain, [], "no server")
        self.assertEqual((spaces, notes), ({"w5": "w5"}, ["degraded: herdr workspace list unreadable: no server"]))

    def test_workers_are_every_id_and_every_resolved_label(self) -> None:
        captain = {"worker_workspace_id": ["w5"], "worker_workspace_label": ["main", "nope"]}
        spaces, notes = captain_spaces.workers(captain, self.ROWS)
        self.assertEqual(spaces, {"w5": "w5", "w1": "main"})
        self.assertEqual(notes, ["degraded: worker workspace label nope not in herdr workspace list"])

    def test_a_label_resolving_to_an_id_another_captain_lists_conflicts_only_the_captains_it_names(self) -> None:
        captains = [{"name": "one", "worker_workspace_id": ["w1"]},
                    {"name": "two", "worker_workspace_id": ["w7"], "worker_workspace_label": ["Main"]},
                    {"name": "three", "worker_workspace_id": ["w3"]}]
        found = captain_spaces.worker_owners(captains, self.ROWS)
        self.assertEqual(set(found.conflicts), {"one", "two"})
        self.assertIn("captains one and two", found.conflicts["one"])
        self.assertEqual(found.owners, {"w7": ("two", "w7"), "w3": ("three", "w3")})
        self.assertEqual(found.unreadable, frozenset())

    def test_an_unreadable_list_is_recorded_for_the_captains_with_worker_labels_only(self) -> None:
        captains = [{"name": "one", "worker_workspace_id": ["w1"]},
                    {"name": "two", "worker_workspace_id": ["w7"], "worker_workspace_label": ["Aux"]}]
        found = captain_spaces.worker_owners(captains, [], "no server")
        self.assertEqual(found.unreadable, frozenset({"two"}))
        notes = captain_spaces.Notes()
        captain_spaces.watched(captains, captain_spaces.Rows(unreadable_rows), notes)
        self.assertTrue(notes.unreadable)
        self.assertFalse(notes.conflicts)

    def test_owners_map_each_workspace_to_one_captain(self) -> None:
        captains = [{"name": "one", "worker_workspace_id": ["w1"]},
                    {"name": "two", "worker_workspace_id": ["w7"], "worker_workspace_label": ["Aux"]}]
        found = captain_spaces.worker_owners(captains, self.ROWS)
        self.assertEqual(found.owners, {"w1": ("one", "w1"), "w7": ("two", "w7"), "w2": ("two", "Aux")})
        self.assertEqual((found.notes, found.conflicts), ({"one": [], "two": []}, {}))
        self.assertEqual(captain_spaces.mine(found.owners, "two"), {"w7": "w7", "w2": "Aux"})


class ScopeTests(unittest.TestCase):
    def test_the_scope_takes_every_resolved_worker_workspace(self) -> None:
        seats = [SimpleNamespace(name=name, pane=f"{space}:p1", workspace=space)
                 for name, space in (("a", "w1"), ("b", "w2"), ("c", "w3"))]
        captain = {"name": "lead", "worker_workspace_id": ["w1"]}
        found = fleet_scope.captain_scope(seats, captain, {}, (), workers={"w1", "w2"})
        self.assertEqual([seat.name for seat in found], ["a", "b"])
        self.assertEqual([seat.name for seat in fleet_scope.captain_scope(seats, captain, {}, ())], ["a"])


class CaptainLookupTests(CaptainCase):
    def labeled(self, *labels: str, **extra: object) -> None:
        self.policy["captains"][0].update(workspace_label=list(labels), **extra)
        self.write_policy()

    def test_the_captain_is_found_in_any_listed_workspace_and_a_missing_label_is_noted(self) -> None:
        self.labeled("main", "gone", "Aux")
        self.world.workspaces = [{"workspace_id": "w7", "label": "Main"}, {"workspace_id": "w8", "label": "aux"}]
        self.world.agents = [agent("w8:p1", "captain"), agent("w7:p2", "coder")]
        self.world.tails["w8:p1"] = "out\n"
        self.tick()
        self.assertEqual(self.last()["decision"], "wake")
        self.assertIn("degraded: workspace label gone not in herdr workspace list", self.last()["warnings"])
        self.assertEqual(self.daemon.state["seat_anchor"]["captain"]["pane_id"], "w8:p1")

    def test_a_captain_in_two_listed_workspaces_is_an_error_naming_both(self) -> None:
        self.labeled("main", "aux")
        self.world.workspaces = [{"workspace_id": "w7", "label": "Main"}, {"workspace_id": "w8", "label": "aux"}]
        add_captain(self, "beta", "captain2", ["w2"])
        self.world.agents = [agent("w7:p1", "captain"), agent("w8:p1", "captain"), agent("w2:p1", "captain2")]
        self.world.tails["w2:p1"] = "out\n"
        code, err = self.run_ticks()
        self.assertEqual((code, err), (0, ""))
        first = self.decisions("captain")[-1]
        self.assertEqual(first["decision"], "error")
        self.assertIn("in workspaces main and aux", first["skip_reason"])
        self.assertEqual(self.decisions("captain2")[-1]["decision"], "wake")

    def test_a_captain_in_none_of_them_is_missing_and_the_reason_names_every_label(self) -> None:
        self.labeled("main", "aux")
        self.world.workspaces = [{"workspace_id": "w7", "label": "Main"}, {"workspace_id": "w8", "label": "aux"}]
        self.world.agents = [agent("w7:p2", "coder")]
        self.tick()
        self.assertIn("not found in workspace main, aux", self.last()["skip_reason"])

    def test_one_unresolved_label_leaves_the_others_working_and_the_captain_unmissed(self) -> None:
        self.labeled("gone", "main")
        self.world.workspaces = [{"workspace_id": "w7", "label": "Main"}]
        self.world.agents = [agent("w7:p1", "captain")]
        self.world.tails["w7:p1"] = "out\n"
        self.tick()
        self.assertEqual(self.last()["decision"], "wake")

    def test_the_sweep_counts_the_captain_listed_in_any_resolved_workspace(self) -> None:
        self.labeled("gone", "main")
        self.world.workspaces = [{"workspace_id": "w7", "label": "Main"}]
        self.world.agents = [agent("w7:p1", "captain")]
        daemon = self.live_daemon()
        ctx = daemon._context(self.world.agents, {})
        self.assertTrue(lib("daemon")._captain_returned(ctx, self.policy["captains"][0]))
        self.world.agents = []
        self.assertFalse(lib("daemon")._captain_returned(daemon._context([], {}), self.policy["captains"][0]))


class WorkerWatchTests(DaemonCase):
    def setUp(self) -> None:
        super().setUp()
        self.policy["captains"][0].update(worker_workspace_id=["w1"], worker_workspace_label=["Crew", "gone"])
        self.write_policy()
        self.world.workspaces = [{"workspace_id": "w5", "label": "crew"}]
        self.world.agents = [agent("w1:p1", "captain"), agent("w1:p2", "coder"), agent("w5:p1", "helper"),
                             agent("w9:p1", "stranger")]
        self.world.tails.update({"w5:p1": "out\n", "w9:p1": "out\n"})

    def scope(self, daemon) -> tuple[list[str], list[str]]:
        ctx = daemon._context(self.world.agents, lib("kinds").load_kinds(None))
        captain = self.policy["captains"][0]
        return ([seat.name for seat in lib("captain_tick").scope(ctx, captain)],
                captain_find.worker_workspaces(ctx, captain)[1])

    def test_hang_watch_covers_every_worker_workspace_and_notes_the_missing_label(self) -> None:
        names, notes = self.scope(self.live_daemon())
        self.assertEqual(sorted(names), ["coder", "helper"])
        self.assertEqual(notes, ["degraded: worker workspace label gone not in herdr workspace list"])

    def test_the_notes_reach_the_captains_wake_warnings(self) -> None:
        self.world.tails["w1:p1"] = "out\n"
        self.assertEqual(self.run_ticks()[0], 0)
        self.assertIn("degraded: worker workspace label gone not in herdr workspace list",
                      self.decisions()[-1]["warnings"])

    def capacity(self) -> tuple[list[str], list[str]]:
        """Return the captain's scoped agent names and the warnings of one capacity read."""
        daemon = self.live_daemon()
        ctx = daemon._context(self.world.agents, lib("kinds").load_kinds(None))
        module = lib("captain_capacity")
        warnings: list[str] = []
        self.assertIsNotNone(module.read(ctx, warnings).reading)
        return [seat.name for seat in module._scoped(ctx)[0][1]], warnings

    def test_capacity_counts_the_label_only_worker_workspace(self) -> None:
        names, _warnings = self.capacity()
        self.assertEqual(sorted(names), ["coder", "helper"])

    def test_capacity_with_an_unreadable_list_says_so_and_does_not_count_the_label_only_worker(self) -> None:
        self.world.workspaces = None
        names, warnings = self.capacity()
        self.assertEqual(names, ["coder"])
        self.assertTrue(any("herdr workspace list unreadable" in line for line in warnings), warnings)

    def test_a_single_unresolved_label_still_registers_from_the_labels_that_resolve(self) -> None:
        self.policy["captains"][0].update(workspace_label=["gone"], worker_workspace_id=["w1"],
                                          worker_workspace_label=["Crew"])
        self.write_policy()
        (self.root / "agents" / "fleet-config.yaml").write_text(
            yamlio.dump_yaml({"agents": {"captain": {"purpose": "Works.", "kind": "pi"}}}), encoding="utf-8")
        self.world.agents = [agent("w1:p1", "captain"), agent("w5:p1", "helper", status="idle")]
        self.assertEqual(self.run_ticks()[0], 0)
        config = yamlio.plain(yamlio.load_yaml(self.root / "agents" / "fleet-config.yaml"))
        self.assertIn("helper", config["agents"])

    def test_a_workspace_two_captains_list_blocks_only_those_two(self) -> None:
        add_captain(self, "beta", "captain2", ["w5"])
        add_captain(self, "gamma", "captain3", ["w3"])
        self.world.agents = [*self.world.agents, agent("w3:p1", "captain3")]
        self.world.tails["w3:p1"] = "out\n"
        self.assertEqual(self.run_ticks()[0], 0)
        for name in ("captain", "captain2"):
            entry = self.decisions(name)[-1]
            self.assertEqual(entry["decision"], "error")
            self.assertIn("captains captain and captain2", entry["skip_reason"])
        self.assertNotEqual(self.decisions("captain3")[-1]["decision"], "error")

    def test_a_conflicted_captain_runs_no_no_idle_or_missing_captain_check(self) -> None:
        add_captain(self, "beta", "captain2", ["w5"])
        add_captain(self, "gamma", "captain3", ["w3"])
        self.world.agents = [*self.world.agents, agent("w3:p1", "captain3")]
        self.world.tails["w3:p1"] = "out\n"
        noidle = lib("noidle_captain")
        with mock.patch.object(noidle, "check_captain", return_value=[]) as checked, \
                mock.patch.object(noidle, "check_missing_captain", return_value=[]) as missing:
            self.assertEqual(self.run_ticks()[0], 0)
        for called in (checked, missing):
            self.assertEqual({call.args[1]["name"] for call in called.call_args_list}, {"captain3"})

    def test_the_no_idle_count_is_unknown_while_the_workspace_list_is_unreadable(self) -> None:
        daemon = self.live_daemon()
        captain = self.policy["captains"][0]
        self.world.workspaces = None
        ctx = daemon._context(self.world.agents, lib("kinds").load_kinds(None))
        ctx.outcome_checks["captain"] = {"reason": "work", "due": 0, "ids": []}
        entries = lib("noidle_captain").check_captain(ctx, captain)
        self.assertEqual([(entry.decision, entry.skip_reason) for entry in entries],
                         [("skip", "no-idle check: worker count unknown")])
        self.assertTrue(entries[0].warnings[0].startswith("degraded: herdr workspace list unreadable"))
        self.assertEqual(ctx.outcome_checks["captain"], {"reason": "work", "due": 0, "ids": []})
        self.world.workspaces = [{"workspace_id": "w5", "label": "crew"}]
        readable = daemon._context(self.world.agents, lib("kinds").load_kinds(None))
        self.assertFalse(captain_find.workers_unknown(readable, captain))


class SeatWatchListTests(unittest.TestCase):
    def setUp(self) -> None:
        self.fleet = Fleet(make_temp_dir(self))
        captain = self.fleet.policy["captains"][0]
        captain.update(worker_workspace_id=["w1"], worker_workspace_label=["Crew", "Lost"])
        self.fleet.write_policy()
        self.rows = [{"workspace_id": "w5", "label": "crew"}]
        plain = self.fleet.herdr_run
        self.fleet.herdr_run = lambda argv: json.dumps({"result": {"workspaces": self.rows}}) \
            if argv[:2] == ["workspace", "list"] else plain(argv)

    def watch(self):
        streams = self.fleet.io()
        code = lib("seat_watch").main(["--fleet", "alpha", "--lease-minutes", "1", "--poll-seconds", "20"], streams)
        return code, streams

    def test_a_new_seat_in_a_worker_label_workspace_is_watched_and_a_missing_label_is_noted_once(self) -> None:
        self.fleet.listings = [[agent("w1:p1", "captain"), agent("w1:p2", "coder"), agent("w5:p1", "helper"),
                                agent("w9:p1", "stranger")]]
        code, streams = self.watch()
        self.assertEqual(code, 0)
        self.assertEqual(self.fleet.watch(), {"captain": ["coder", "helper"]})
        text = streams.out.getvalue()
        self.assertEqual(text.count("captain captain: worker workspace label Lost not in herdr workspace list; "
                                    "skipped"), 1, text)

    def test_a_workspace_two_captains_list_is_noted_and_skipped_and_the_lease_goes_on(self) -> None:
        second = policy_mod.new_captain("work_area", self.fleet.policy["captains"][0]["work_area"], NO_XDG_ENV,
                                        self.fleet.policy["captains"])
        second["worker_workspace_id"] = ["w5"]
        self.fleet.policy["captains"].append(second)
        self.fleet.write_policy()
        self.fleet.listings = [[agent("w1:p1", "captain"), agent("w1:p2", "coder"), agent("w5:p1", "helper")]]
        code, streams = self.watch()
        self.assertEqual(code, 0, streams.err.getvalue())
        self.assertEqual(self.fleet.watch(), {"captain": ["coder"]})
        self.assertIn("listed under captains captain and captain2", streams.out.getvalue())

    def test_a_seat_seen_while_the_list_was_unreadable_is_watched_once_it_resolves(self) -> None:
        self.rows = None
        plain = self.fleet.herdr_run

        def run(argv):
            if argv[:2] == ["workspace", "list"]:
                if self.rows is None:
                    raise herdr_mod.HerdrUnavailable("no workspace list")
                return json.dumps({"result": {"workspaces": self.rows}})
            return plain(argv)

        self.fleet.herdr_run = run
        self.fleet.listings = [[agent("w1:p1", "captain"), agent("w5:p1", "helper")]]
        self.fleet.streams = [[lambda: setattr(self, "rows", [{"workspace_id": "w5", "label": "crew"}]),
                               {"event": "pane_created", "data": {"pane_id": "w5:p1"}}]]
        code, _streams = self.watch()
        self.assertEqual(code, 0)
        self.assertEqual(self.fleet.watch(), {"captain": ["helper"]})


if __name__ == "__main__":
    unittest.main()
