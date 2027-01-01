#!/usr/bin/env python3
"""Tests for fleet_agents.py fleet rename (spec: docs/specs/fleet-rename.md; R-FLEET-232 to R-FLEET-236)."""

from __future__ import annotations

import json
import plistlib
import shutil
import unittest
from pathlib import Path
from unittest import mock

from agent_fleet_test_support import SKILL, lib
from fleet_rename_test_support import AGENTS, FakeUnits, FleetRenameCase, eventlog, places, yamlio

backends = lib("backends")
budget_records = lib("budget_records")
config_paths = lib("paths").config_paths
errors = lib("errors")
herdr = lib("herdr")
lockfile = lib("lockfile")
paths = lib("paths")
rename_record = lib("rename_record")


class PlanTests(FleetRenameCase):
    def test_dry_run_prints_the_whole_plan_and_changes_nothing(self) -> None:
        before = self.snapshot()
        code, shown, err = self.rename("alpha", "omega", "--dry-run")
        self.assertEqual(code, 0, err)
        self.assertEqual((shown["fleet"], shown["new_name"], shown["dry_run"], shown["result"]),
                         ("alpha", "omega", True, "planned"))
        joined = "\n".join(shown["steps"])
        for text in ("state folder ", "policy folder ", "policy of fleet alpha: change schedule.duties.0.result_file",
                     "policy of fleet beta: change schedule.duties.0.result_file, backends.holders",
                     "lane_limits holder of cloud", "change fleet", "change relays envoy@alpha",
                     "change fleet in 1 rows", "supersede pro-target-20261201T000000Z"):
            self.assertIn(text, joined)
        self.assertEqual(len(shown["steps"]), 9, joined)
        self.assertEqual(self.snapshot(), before)

    def test_rename_changes_every_live_place(self) -> None:
        code, shown, err = self.rename("alpha", "omega")
        self.assertEqual((code, shown.get("result")), (0, "renamed"), err)
        self.assertEqual(self.named("alpha"), [])
        self.assertFalse(self.folder("alpha").exists() or self.log.parent.exists())
        self.assertEqual(self.saved_policy("beta")["backends"]["holders"], ["beta", "omega"])
        self.assertEqual(self.saved_policy("omega")["schedule"]["duties"][0]["result_file"],
                         "fleet-monitor/omega/hygiene.yaml")
        limits = backends.load_registry(self.registry)[0]["lane_limits"]
        self.assertEqual([limit["holder"] for limit in limits], ["omega", "beta"])
        self.assertIn("# shared by both fleets", self.registry.read_text(encoding="utf-8"))
        self.assertIn("fleet: omega  # who we are", self.config("alpha").read_text(encoding="utf-8"))
        self.assertEqual(yamlio.load_mapping(self.config("beta"))["relays"], ["envoy@omega", "envoy@gamma"])
        self.assertFalse((self.cfg / "fleets" / rename_record.RECORD).exists())
        code, _shown, err = self.rename("alpha", "omega")
        self.assertEqual(code, 1)
        self.assertIn("no fleet named 'alpha'; known: beta, omega", err)

    def test_append_only_records_gain_entries_and_keep_the_old_ones(self) -> None:
        log, wakes = self.log.read_text(encoding="utf-8"), (self.log.parent / "wake_log.yaml").read_bytes()
        old = yamlio.load_mapping(self.records)["records"]
        self.assertEqual(self.rename("alpha", "omega")[0], 0)
        folder = self.state / "fleet-monitor" / "omega"
        self.assertEqual((folder / "wake_log.yaml").read_bytes(), wakes)
        after = (folder / "event_log.yaml").read_text(encoding="utf-8")
        self.assertTrue(after.startswith(log))
        lines = eventlog.entries(after)
        self.assertIn("fleet rename alpha to omega: state folder", lines[1])
        self.assertTrue(lines[-1].endswith("fleet rename alpha to omega complete"))
        records = yamlio.plain(yamlio.load_mapping(self.records))["records"]
        self.assertEqual(records[:2], yamlio.plain(old))
        copied, ended = records[2:]
        self.assertEqual((copied["scope"], copied["value"], copied["set_by"]["name"]),
                         ({"fleet": "omega"}, 60, "operator"))
        self.assertNotIn("supersedes", copied)
        self.assertEqual((ended["scope"], ended["supersedes"]), ({"fleet": "alpha"}, old[0]["id"]))
        budget_records.Store(self.records, mock.Mock()).load()

    def test_a_per_user_fleets_file_keeps_its_order_and_comments(self) -> None:
        user = self.cfg / "fleets.yaml"
        indented = AGENTS.replace("  ", "    ", 1).replace("\n    ", "\n        ")
        user.write_text(f"fleets:\n  # ours\n  alpha:\n    agents:\n  {indented}  # theirs\n  beta:\n"
                        "    relays:\n      - envoy@alpha\n", encoding="utf-8")
        code, _shown, err = self.rename("alpha", "omega")
        self.assertEqual(code, 0, err)
        text = user.read_text(encoding="utf-8")
        self.assertEqual(list(yamlio.load_mapping(user)["fleets"]), ["omega", "beta"])
        self.assertLess(text.index("# ours"), text.index("omega:"))
        self.assertLess(text.index("# theirs"), text.index("beta:"))
        self.assertIn("envoy@omega", text)

    def test_a_host_that_shares_the_name_keeps_its_limit(self) -> None:
        self.edit(self.folder("alpha") / "policy.yaml", lambda data: data.update(backends={"holders": ["desk"]}))
        code, _shown, err = self.rename("alpha", "omega")
        self.assertEqual(code, 0, err)
        self.assertEqual(backends.load_registry(self.registry)[0]["lane_limits"][0]["holder"], "alpha")
        self.assertEqual(self.saved_policy("beta")["backends"]["holders"], ["beta", "alpha"])

    def test_a_folder_at_the_old_path_and_its_own_registry_move_too(self) -> None:
        old = self.base / "cfg" / "fleet-monitor" / "alpha"
        old.parent.mkdir()
        self.folder("alpha").rename(old)
        self.registry.rename(old / "backends.yaml")
        self.edit(old / "policy.yaml", lambda data: data.update(backends={"registry": str(old / "backends.yaml")}))
        code, _shown, err = self.rename("alpha", "omega")
        self.assertEqual(code, 0, err)
        self.assertFalse(old.exists())
        moved = self.folder("omega") / "backends.yaml"
        self.assertEqual(self.saved_policy("omega")["backends"]["registry"], str(moved))
        self.assertEqual(backends.load_registry(moved)[0]["lane_limits"][0]["holder"], "omega")


class PlistTests(FleetRenameCase):
    def setUp(self) -> None:
        super().setUp()
        self.system = "Darwin"
        jobs = self.folder("alpha") / "launchd"
        jobs.mkdir()
        template = (SKILL / "references" / "launchd" / "fleet-monitor.plist").read_text(encoding="utf-8")
        for name, value in {"@HOME@": "/Users/x.alpha", "@FLEET@": "alpha", "@STATE_HOME@": str(self.state),
                            "@CONFIG_HOME@": "/c", "@DATA_HOME@": "/d", "@CACHE_HOME@": "/a"}.items():
            template = template.replace(name, value)
        self.plist = jobs / "fleet-monitor.alpha.plist"
        self.plist.write_text(template, encoding="utf-8")

    def test_plists_are_changed_and_never_loaded(self) -> None:
        login = self.home / "Library" / "LaunchAgents"
        login.mkdir(parents=True)
        (login / "fleet-monitor.alpha.plist").write_text("x", encoding="utf-8")
        code, shown, err = self.rename("alpha", "omega")
        self.assertEqual(code, 0, err)
        new = self.folder("omega") / "launchd" / "fleet-monitor.omega.plist"
        self.assertEqual([path.name for path in new.parent.iterdir()], [new.name])
        data = plistlib.loads(new.read_bytes())
        self.assertEqual((data["Label"], data["ProgramArguments"][3:5]), ("fleet-monitor.omega", ["--fleet", "omega"]))
        self.assertEqual(data["EnvironmentVariables"]["HOME"], "/Users/x.alpha")
        self.assertEqual(data["StandardErrorPath"],
                         str(self.state / "fleet-monitor" / "omega" / "fleet-monitor.stderr.log"))
        by_hand = "\n".join(shown["by_hand"])
        self.assertIn("launchctl bootstrap gui/", by_hand)
        self.assertIn(str(new), by_hand)
        self.assertIn(f"replace {login / 'fleet-monitor.alpha.plist'} with fleet-monitor.omega.plist", by_hand)
        self.assertEqual({call[1] for call in self.units.calls}, {"print"})

    def test_an_unreadable_plist_and_a_loaded_job_are_refused(self) -> None:
        self.units = FakeUnits(up=("quartermaster-hygiene.alpha",))
        code, _shown, err = self.rename("alpha", "omega")
        self.assertEqual(code, 1)
        self.assertIn("quartermaster-hygiene.alpha; stop them first: launchctl bootout gui/", err)
        self.units = FakeUnits()
        for bad in (b"not a plist", b"<plist><array/></plist>"):
            self.plist.write_bytes(bad)
            code, _shown, err = self.rename("alpha", "omega")
            self.assertEqual(code, 1)
            self.assertIn(str(self.plist), err)


class RefusalTests(FleetRenameCase):
    def assert_refused(self, message: str, *argv: str) -> None:
        before = {path: data for path, data in self.snapshot().items() if not path.endswith(".lock")}
        for extra in ((), ("--dry-run",)):
            code, shown, err = self.rename(*(argv or ("alpha", "omega")), *extra)
            self.assertEqual((code, shown), (1, {}), err)
            self.assertIn(message, err)
        self.assertEqual({path: data for path, data in self.snapshot().items() if not path.endswith(".lock")}, before)

    def test_names(self) -> None:
        self.assert_refused("must match", "alpha", "Bad Name")
        self.assert_refused("already has that name", "alpha", "alpha")
        self.assert_refused("no fleet named 'ghost'; known: alpha, beta", "ghost", "omega")
        self.assert_refused("fleet name 'beta' is already used: ", "alpha", "beta")
        self.assert_refused("fleet name 'gamma' is already used: configuration ", "alpha", "gamma")

    def test_a_running_daemon_or_seat_watch(self) -> None:
        for lock, tool in (("daemon", "fleet-monitor daemon"), ("seat-watch", "seat watch")):
            path = self.log.parent / lib("seat_watch").INSTANCE_LOCK if lock != "daemon" else self.log.parent / lock
            with self.subTest(tool=tool), lockfile.single_instance(path, errors.InstanceHeld):
                self.assert_refused(f"the {tool} of fleet alpha is running; stop it first")

    def test_an_active_unit(self) -> None:
        self.units = FakeUnits(up=("fleet-monitor-watchdog@alpha.timer",))
        self.assert_refused("stop them first: systemctl --user stop fleet-monitor-watchdog@alpha.timer")

    def test_running_agents_by_name_and_by_workspace(self) -> None:
        self.run_agent()
        self.assert_refused("still has running agents: captain in pane w1:p1")
        self.run_agent(pane="w1:p2", name="")
        self.assert_refused("unnamed agent in pane w1:p2")
        self.run_agent(pane="w9:p1")
        self.assert_refused("captain in pane w9:p1")

    def label_only_workers(self) -> None:
        self.edit(self.folder("alpha") / "policy.yaml", lambda data: data["captains"][0].update(
            worker_workspace_id=["w8"], worker_workspace_label=["Crew"]))
        self.run_agent(pane="w5:p1", name="helper")

    def test_a_running_agent_in_a_label_only_worker_workspace_blocks(self) -> None:
        self.label_only_workers()
        self.herdr.answers[("workspace", "list")] = json.dumps({"result": {"workspaces": [
            {"workspace_id": "w5", "label": "crew"}]}})
        self.assert_refused("still has running agents: helper in pane w5:p1")

    def test_an_unreadable_workspace_list_refuses_rather_than_miss_a_worker(self) -> None:
        self.label_only_workers()
        self.herdr.answers[("workspace", "list")] = herdr.HerdrUnavailable("no workspace list")
        self.assert_refused("cannot confirm fleet alpha is stopped: captain captain: degraded: "
                            "herdr workspace list unreadable")

    def test_a_workspace_two_captains_list_refuses_rather_than_guess_its_owner(self) -> None:
        def add_second(data: dict) -> None:
            first = data["captains"][0]
            first.update(worker_workspace_id=["w5"])
            second = {**first, "name": "captain2", "work_area": first["work_area"] + "2",
                      "inbox": first["inbox"] + "2", "workspace_id": "w3", "worker_workspace_id": ["w6"],
                      "worker_workspace_label": ["Crew"]}
            data["captains"].append(second)

        self.edit(self.folder("alpha") / "policy.yaml", add_second)
        self.herdr.answers[("workspace", "list")] = json.dumps({"result": {"workspaces": [
            {"workspace_id": "w5", "label": "crew"}]}})
        self.assert_refused("cannot confirm fleet alpha is stopped: captain captain: worker workspace w5 is listed "
                            "under captains captain and captain2")

    def test_a_watched_agent_in_another_workspace(self) -> None:
        (self.folder("alpha") / "hang_watch.yaml").write_text("captain:\n  - helper\n  - pane:w8:p1\n",
                                                              encoding="utf-8")
        self.run_agent(pane="w9:p1", name="helper")
        self.assert_refused("helper in pane w9:p1")
        self.run_agent(pane="w8:p1", name="")
        self.assert_refused("unnamed agent in pane w8:p1")

    def test_another_fleets_agents_do_not_block(self) -> None:
        for pane, name in (("w2:p1", "captain"), ("w1:p5", "scout")):
            self.run_agent(pane=pane, name=name)
            code, _shown, err = self.rename("alpha", "omega", "--dry-run")
            self.assertEqual(code, 0, err)

    def test_an_unreadable_herdr(self) -> None:
        self.herdr.answers[("agent", "list")] = herdr.HerdrUnavailable("no server")
        self.assert_refused("cannot confirm fleet alpha is stopped: no server")

    def test_folders_that_would_merge_or_come_back(self) -> None:
        old = self.base / "cfg" / "fleet-monitor" / "alpha"
        old.mkdir(parents=True)
        self.assert_refused("both exist; move the unused one aside by hand")

    def test_an_unfinished_folder_move(self) -> None:
        (self.cfg / "fleets" / ".alpha.unit-move.json").write_text("{}", encoding="utf-8")
        self.assert_refused("records an unfinished folder move")

    def test_an_invalid_policy_of_another_fleet(self) -> None:
        (self.folder("beta") / "policy.yaml").write_text("captains: 3\n", encoding="utf-8")
        self.assert_refused("invalid policy")

    def test_a_second_rename_at_once(self) -> None:
        lock = self.cfg / "fleets" / rename_record.RECORD
        with lockfile.single_instance(lock, errors.InstanceHeld):
            code, _shown, err = self.rename("alpha", "omega")
        self.assertEqual(code, 1)
        self.assertIn("another fleet rename is running", err)


class InterruptedTests(FleetRenameCase):
    def stop_at(self, index: int, error: BaseException | None = None) -> tuple[int, dict, str]:
        """Run a rename whose step number index fails; a disk or process failure cannot be made to order."""
        real = places.steps

        def broken(world):
            found = real(world)
            if world.old == "alpha" and index < len(found):
                step = found[index]
                fail = mock.Mock(side_effect=error or OSError("disk full"))
                found[index] = places.Step(step.place, step.change, fail)
            return found

        with mock.patch.object(places, "steps", broken):
            return self.rename("alpha", "omega")

    def content(self) -> dict:
        """Return the live content, without append-only records, locks, last good copies, and the seeded schema."""
        skipped = ("event_log.yaml", "budget-records.yaml", ".lock", "policy.schema.json")
        return {path: yamlio.plain(yamlio.load_yaml(self.base / path)) if path.endswith(".yaml") else data
                for path, data in self.snapshot().items()
                if not path.endswith(skipped) and "agent-tool-good" not in path}

    def test_a_first_step_that_fails_changes_nothing(self) -> None:
        before = self.content()
        code, shown, err = self.stop_at(0)
        self.assertEqual((code, shown), (1, {}))
        self.assertIn("nothing was changed: disk full", err)
        self.assertEqual(self.content(), before)

    def keep(self, name: str) -> Path:
        """Copy the whole host aside and return the copy."""
        kept = self.base.with_name(f"{self.base.name}-{name}")
        shutil.rmtree(kept, ignore_errors=True)
        shutil.copytree(self.base, kept)
        self.addCleanup(shutil.rmtree, kept, ignore_errors=True)
        return kept

    def put_back(self, kept: Path) -> None:
        shutil.rmtree(self.base)
        shutil.copytree(kept, self.base)

    def test_every_stop_can_be_finished_or_undone(self) -> None:
        before, start = self.content(), self.keep("start")
        total = len(self.rename("alpha", "omega", "--dry-run")[1]["steps"])
        for index in range(1, total):
            with self.subTest(index=index):
                code, shown, err = self.stop_at(index, KeyboardInterrupt() if index == 1 else None)
                self.assertEqual((code, shown["result"]), (1, "partial"), err)
                self.assertEqual((len(shown["done"]), len(shown["remaining"])), (index, total - index))
                self.assertIn(f"finish with `{shown['finish']}` or undo with `{shown['undo']}`", err)
                stopped = self.keep("stopped")
                code, shown, err = self.rename("omega", "alpha")
                self.assertEqual((code, shown.get("result")), (0, "renamed"), err)
                self.assertEqual(self.content(), before)
                self.put_back(stopped)
                code, shown, err = self.rename("alpha", "omega")
                self.assertEqual((code, shown.get("result")), (0, "renamed"), err)
                self.assertEqual(self.named("alpha"), [])
                self.put_back(start)

    def test_an_unfinished_rename_is_never_silent(self) -> None:
        self.assertEqual(self.stop_at(1)[0], 1)
        code, _shown, err = self.rename("beta", "zeta")
        self.assertEqual(code, 1)
        self.assertIn("fleet alpha is only partly renamed to omega", err)
        for name in ("alpha", "omega"):
            with self.subTest(name=name), self.assertRaisesRegex(errors.ConfigFatal, "undo with"):
                paths.config_dir(self.env, self.home, name, adopt=True)
        notes: list[str] = []
        with mock.patch.object(paths, "note_moved", notes.append):
            for name in ("alpha", "alpha", "beta"):
                paths.config_dir(self.env, self.home, name)
        self.assertLessEqual(len(notes), 1)
        paths.config_dir(self.env, self.home, "beta", adopt=True)

    def test_a_lookup_notes_the_rename_once_and_a_damaged_record_is_an_error(self) -> None:
        fleets = self.cfg / "fleets"
        rename_record.write(fleets, "alpha", "omega", "2026-12-01T00:00:00Z")
        notes: list[str] = []
        for _ in range(2):
            rename_record.guard(fleets, "alpha", refuse=False, note=notes.append)
        self.assertEqual(len(notes), 1)
        self.assertIn("fleet_agents.py fleet rename alpha omega", notes[0])
        (fleets / rename_record.RECORD).write_text("old: alpha\n", encoding="utf-8")
        with self.assertRaisesRegex(errors.FleetError, "must hold old and new"):
            rename_record.load(fleets)


class ByHandTests(FleetRenameCase):
    def test_linux_names_each_enabled_unit_and_starts_none(self) -> None:
        self.units = FakeUnits(enabled=("fleet-monitor@alpha.service", "quartermaster-hygiene@alpha.timer"))
        self.edit(self.folder("alpha") / "policy.yaml",
                  lambda data: data["captains"][0].update(workspace_label="Alpha"))
        code, shown, err = self.rename("alpha", "omega")
        self.assertEqual(code, 0, err)
        by_hand = shown["by_hand"]
        for line in ("systemctl --user disable fleet-monitor@alpha.service && systemctl --user enable --now "
                     "fleet-monitor@omega.service",
                     "systemctl --user disable quartermaster-hygiene@alpha.timer && systemctl --user enable --now "
                     "quartermaster-hygiene@omega.timer",
                     "after that, fleet_monitor_policy.py --fleet omega set captains.0.workspace_label omega",
                     f"commit {self.config('alpha')} if a repository tracks it"):
            self.assertIn(line, by_hand)
        self.assertEqual({tuple(call[:3]) for call in self.units.calls}, {("systemctl", "--user", "show")})

    def test_units_that_cannot_be_read_are_named(self) -> None:
        self.units = FakeUnits(broken="no user bus")
        code, shown, err = self.rename("alpha", "omega", "--dry-run")
        self.assertEqual(code, 0, err)
        self.assertIn("could not be read (no user bus)", shown["by_hand"][0])
        self.assertIn("systemctl --user start fleet-monitor@omega.service", shown["by_hand"][1])
        self.system = "Windows"
        self.assertIn("the way this host runs it", self.rename("alpha", "omega", "--dry-run")[1]["by_hand"][0])
        self.system = "Darwin"
        lines = self.rename("alpha", "omega", "--dry-run")[1]["by_hand"]
        self.assertIn("no user bus", lines[0])
        self.assertIn("render the launchd plists for fleet omega", lines[1])


if __name__ == "__main__":
    unittest.main()
