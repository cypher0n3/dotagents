#!/usr/bin/env python3
"""Tests for the fleet-monitor policy, its validation, the policy CLI, and the hang watch list writer."""

from __future__ import annotations

import json
import tempfile
import unittest
import unittest.mock
from datetime import datetime, timedelta, timezone
from pathlib import Path

from agent_fleet_test_support import NO_XDG_ENV, call_main, lib, run_script, script
from backends_test_support import CustomRegistryCase
from scratch_env import make_temp_dir

policy = lib("policy")
policy_cli = lib("policy_cli")
watchlist = lib("watchlist")
lockfile = lib("lockfile")
errors = lib("errors")
yamlio = lib("yamlio")
repair_kinds = lib("repair_kinds")

NOW = datetime(2026, 12, 11, 9, 30, 15, tzinfo=timezone.utc)


class CliCase(unittest.TestCase):
    def setUp(self) -> None:
        self.home = make_temp_dir(self)
        self.env = {"XDG_CONFIG_HOME": str(self.home / "cfg"), "FLEET_MONITOR_FLEET": "alpha"}
        self.dir = self.home / "cfg" / "agent-fleet" / "fleets" / "alpha"

    def cli(self, *argv: str) -> tuple[int, str, str]:
        """Run the policy CLI; the note that --fleet defaulted to $FLEET_MONITOR_FLEET is checked and dropped."""
        code, out, err = call_main(policy_cli.main, list(argv), lambda out, err: policy_cli.Io(
            env=self.env, home=self.home, now=lambda: NOW, out=out, err=err))
        note = f"Note: defaulted --fleet to {self.env['FLEET_MONITOR_FLEET']}\n" if "--fleet" not in argv and \
            self.env.get("FLEET_MONITOR_FLEET") else ""
        self.assertTrue(err.startswith(note), err)
        return code, out, err.removeprefix(note)

    def seed(self) -> None:
        self.assertEqual(self.cli("set", "captains.0.work_area", str(self.home))[0], 0)


class PolicyCliTests(CliCase):
    def test_first_set_must_make_a_valid_policy(self) -> None:
        code, _, err = self.cli("set", "tick_seconds", "300")
        self.assertEqual(code, 1)
        self.assertIn("captains", err)
        self.assertFalse((self.dir / "policy.yaml").exists())

    def test_seed_writes_policy_and_schema(self) -> None:
        self.seed()
        self.assertTrue((self.dir / "policy.yaml").is_file())
        schema = json.loads((self.dir / "policy.schema.json").read_text(encoding="utf-8"))
        self.assertEqual(schema["title"], "Fleet Monitor Policy")
        code, out, err = self.cli("check")
        self.assertEqual((code, err), (0, ""))
        path = self.dir / "policy.yaml"
        self.assertTrue(out.startswith(f"policy OK: {path}\nWarning: captains.0.name 'captain' may be"), out)

    def test_set_and_get_each_type(self) -> None:
        self.seed()
        self.assertEqual(self.cli("set", "prompting.cooldown_seconds", "120")[0], 0)
        self.assertEqual(self.cli("get", "prompting.cooldown_seconds")[1], "120\n")
        self.assertEqual(self.cli("set", "work.statuses", "pending, in_progress,")[0], 0)
        self.assertEqual(self.cli("get", "work.statuses")[1], "- pending\n- in_progress\n")
        self.assertEqual(self.cli("set", "captains.0.name", "boss")[0], 0)
        self.assertIn("name: boss", self.cli("get", "captains.0")[1])

    def test_renaming_a_captain_moves_a_default_inbox_and_keeps_a_chosen_one(self) -> None:
        self.seed()
        self.assertEqual(self.cli("set", "captains.0.name", "boss")[0], 0)
        # The work area resolves, so a symlinked temp directory, such as macOS /var, reads as its real path.
        self.assertEqual(self.cli("get", "captains.0.inbox")[1], f"{self.home.resolve()}/agents/boss/_inbox\n")
        self.cli("set", "captains.0.inbox", "/srv/mail")
        self.cli("set", "captains.0.name", "chief")
        self.assertEqual(self.cli("get", "captains.0.inbox")[1], "/srv/mail\n")

    def test_captains_are_addressed_by_index(self) -> None:
        self.seed()
        self.assertIn("starts from its work_area", self.cli("set", "captains.1.name", "two")[2])
        self.assertIn("past the end", self.cli("set", "captains.5.work_area", "/x")[2])
        self.assertEqual(self.cli("set", "captains.1.work_area", "/srv/two")[0], 0)
        self.assertEqual(self.cli("get", "captains.1.work_area")[1], "/srv/two\n")
        self.assertIn("is a section", self.cli("set", "captains.0", "x")[2])
        self.assertIn("no value", self.cli("get", "captains.7.name")[2])
        self.assertIn("unknown policy key", self.cli("get", "captains.0.colour")[2])

    def test_a_new_index_on_any_list_adds_an_item_of_that_list(self) -> None:
        self.seed()
        duty = ("schedule.duties.0.name", "hygiene-count", "schedule.duties.0.every_minutes", "60",
                "schedule.duties.0.result_file", "hygiene.yaml", "schedule.duties.0.max_age_minutes", "90")
        self.assertEqual(self.cli("set", *duty)[0], 0)
        self.assertEqual(self.cli("get", "schedule.duties.0.every_minutes")[1], "60\n")
        self.assertEqual(self.cli("set", "schedule.duties.1.name", "status-note", "schedule.duties.1.at",
                                  "09:00,17:00", "schedule.duties.1.result_file", "status.yaml",
                                  "schedule.duties.1.max_age_minutes", "600")[0], 0)
        self.assertEqual(self.cli("get", "schedule.duties.1.at")[1], "- '09:00'\n- '17:00'\n")
        self.assertIn("name: status-note", self.cli("get", "schedule.duties.1")[1])

    def test_a_new_list_item_missing_a_required_field_is_refused(self) -> None:
        self.seed()
        code, _, err = self.cli("set", "schedule.duties.0.name", "hygiene-count")
        self.assertEqual(code, 1)
        self.assertIn("result_file", err)
        self.assertIn("no value", self.cli("get", "schedule.duties.0.name")[2])
        self.assertIn("past the end", self.cli("set", "schedule.duties.3.name", "x")[2])

    def test_a_new_captain_is_seeded_with_an_unused_name_and_workspace(self) -> None:
        self.seed()
        self.cli("set", "captains.0.worker_workspace_id", "w2")
        self.assertEqual(self.cli("set", "captains.1.work_area", "/srv/two")[0], 0)
        second = self.cli("get", "captains.1")[1]
        for line in ("name: captain2", "inbox: /srv/two/agents/captain2/_inbox", "workspace_id: w3",
                     "worker_workspace_id:\n  - w3"):
            self.assertIn(line, second)
        code, _, err = self.cli("set", "captains.1.worker_workspace_id", "w2")
        self.assertEqual(code, 1)
        self.assertIn("worker_workspace_id 'w2' is listed under captains captain and captain2", err)

    def test_set_refuses_invalid_values(self) -> None:
        self.seed()
        for key, value in (("stall.seconds", "5"), ("tick_seconds", "abc"), ("captains.0.name", "Bad Name"),
                           ("captains.0.work_area", "relative/path"), ("captains.0.inbox", "rel"),
                           ("hang_watch.file", "../x.yaml"),
                           ("gates.max_agents_working", "0"), ("gates.max_agents_working", "abc"),
                           ("nope", "1"), ("gates", "x"), ("tick_seconds", "[1")):
            code, _, err = self.cli("set", key, value)
            self.assertEqual(code, 1, key)
            self.assertTrue(err.startswith("Error: "), key)
        self.assertEqual(self.cli("get", "tick_seconds")[1], "600\n")

    def test_set_from_file_for_multi_line_values(self) -> None:
        self.seed()
        text = self.home / "verify.txt"
        text.write_text("line one\nline two\n", encoding="utf-8")
        self.assertEqual(self.cli("set", "prompt.verify_line", "--file", str(text))[0], 0)
        self.assertIn("verify_line: |\n    line one\n    line two\n", (self.dir / "policy.yaml").read_text())
        code, _, err = self.cli("set", "prompt.verify_line", "--file", str(self.home / "missing.txt"))
        self.assertEqual(code, 1)
        self.assertIn("cannot read", err)
        code, _, _ = self.cli("set", "tick_seconds", "--file", str(text))
        self.assertEqual(code, 1)

    def test_quartermaster_pair_is_set_together(self) -> None:
        """Self-Coordinating Captain: one set call writes both keys and validates once."""
        self.seed()
        code, out, err = self.cli("set", "captains.0.quartermaster", "coord",
                                  "captains.0.quartermaster_inbox", "/srv/coord")
        self.assertEqual((code, err), (0, ""))
        self.assertIn("set captains.0.quartermaster ", out)
        self.assertIn("set captains.0.quartermaster_inbox ", out)
        self.assertEqual(self.cli("get", "captains.0.quartermaster")[1], "coord\n")
        self.assertEqual(self.cli("get", "captains.0.quartermaster_inbox")[1], "/srv/coord\n")
        self.assertEqual(self.cli("check")[0], 0)

    def test_either_quartermaster_key_alone_prints_the_pair_command_and_writes_nothing(self) -> None:
        self.seed()
        path = self.dir / "policy.yaml"
        before = path.read_text(encoding="utf-8")
        command = "set captains.0.quartermaster NAME captains.0.quartermaster_inbox PATH"
        for argv in (("captains.0.quartermaster", "coord"), ("captains.0.quartermaster_inbox", "/srv/coord")):
            code, _, err = self.cli("set", *argv)
            self.assertEqual(code, 1, argv)
            self.assertIn("quartermaster and quartermaster_inbox must be set together", err)
            self.assertIn(command, err)
            self.assertEqual(path.read_text(encoding="utf-8"), before)

    def test_an_odd_number_of_set_arguments_is_a_usage_error(self) -> None:
        self.seed()
        path = self.dir / "policy.yaml"
        before = path.read_text(encoding="utf-8")
        code, _, err = self.cli("set", "tick_seconds", "120", "captains.0.name")
        self.assertEqual(code, 1)
        self.assertIn("error: set takes KEY VALUE pairs", err)
        self.assertEqual(path.read_text(encoding="utf-8"), before)
        self.assertEqual(self.cli("get", "tick_seconds")[1], "600\n")

    def test_a_failing_later_pair_leaves_the_file_untouched(self) -> None:
        self.seed()
        path = self.dir / "policy.yaml"
        before = path.read_text(encoding="utf-8")
        code, _, err = self.cli("set", "tick_seconds", "120", "captains.0.quartermaster", "coord")
        self.assertEqual(code, 1)
        self.assertIn("must be set together", err)
        self.assertEqual(path.read_text(encoding="utf-8"), before)
        self.assertEqual(self.cli("get", "tick_seconds")[1], "600\n")

    def test_unset_removes_a_setting_back_to_its_default(self) -> None:
        """R-FLEET-177: unset removes a key in a validated write and the schema default applies again."""
        self.seed()
        self.cli("set", "hang_watch.miss_ticks", "5")
        code, out, err = self.cli("unset", "hang_watch.miss_ticks")
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(out, f"unset hang_watch.miss_ticks in {self.dir / 'policy.yaml'}\n")
        self.assertEqual(self.cli("get", "hang_watch.miss_ticks")[0], 1)
        self.assertNotIn("miss_ticks", (self.dir / "policy.yaml").read_text(encoding="utf-8"))
        self.assertEqual(self.cli("check")[0], 0)

    def test_unset_removes_a_section_and_a_list_item(self) -> None:
        self.seed()
        self.cli("set", "captains.1.work_area", str(self.home / "second"))
        self.cli("set", "prompt.header", "hello")
        self.assertEqual(self.cli("unset", "prompt", "captains.0")[0], 0)
        text = (self.dir / "policy.yaml").read_text(encoding="utf-8")
        self.assertNotIn("hello", text)
        self.assertEqual(self.cli("get", "captains.0.work_area")[1], f"{self.home / 'second'}\n")
        self.assertEqual(self.cli("get", "captains.1")[0], 1)

    def test_unset_removes_a_quartermaster_pair_named_together(self) -> None:
        self.seed()
        self.cli("set", "captains.0.quartermaster", "coord", "captains.0.quartermaster_inbox", "/srv/coord")
        path = self.dir / "policy.yaml"
        before = path.read_text(encoding="utf-8")
        code, _, err = self.cli("unset", "captains.0.quartermaster")
        self.assertEqual(code, 1)
        self.assertTrue(err.startswith("Error: "), err)
        self.assertIn("must be set together", err)
        self.assertEqual(path.read_text(encoding="utf-8"), before)
        self.assertEqual(self.cli("unset", "captains.0.quartermaster", "captains.0.quartermaster_inbox")[0], 0)
        self.assertNotIn("quartermaster", path.read_text(encoding="utf-8"))

    def test_unset_refuses_required_unknown_and_invalid_keys_without_writing(self) -> None:
        self.seed()
        path = self.dir / "policy.yaml"
        before = path.read_text(encoding="utf-8")
        for key, message in (("tick_seconds", "tick_seconds is required"),
                             ("captains.0.inbox", "captains.0.inbox is required"),
                             ("captains", "captains is required"),
                             ("captains.0", "at least one captain is required"),
                             ("no_such_key", "unknown policy key"),
                             ("budget.grants", "fleet-budget add grant")):
            code, out, err = self.cli("unset", key)
            self.assertEqual((code, out), (1, ""), key)
            self.assertTrue(err.startswith("Error: ") and message in err, (key, err))
            self.assertEqual(path.read_text(encoding="utf-8"), before, key)

    def test_unset_refuses_an_operator_only_key_from_a_pane(self) -> None:
        self.seed()
        self.env["HERDR_PANE_ID"] = "p1"
        code, _, err = self.cli("unset", "budget.quiet_hours")
        self.assertEqual(code, 1)
        self.assertIn("operator-only", err)

    def test_unset_of_an_absent_key_changes_nothing(self) -> None:
        self.assertEqual(self.cli("unset", "notify.urgency"),
                         (0, f"notify.urgency is not set in {self.dir / 'policy.yaml'}\n", ""))
        self.assertFalse((self.dir / "policy.yaml").exists())
        self.seed()
        path = self.dir / "policy.yaml"
        before = path.read_text(encoding="utf-8")
        for key in ("notify.urgency", "captains.5", "quartermaster", "captains.3.name"):
            self.assertEqual(self.cli("unset", key)[0], 0, key)
        self.assertEqual(path.read_text(encoding="utf-8"), before)

    def test_unset_command_name_is_folded(self) -> None:
        self.seed()
        self.cli("set", "prompt.header", "hello")
        code, _, err = self.cli("--fleet", "alpha", "UNSET", "prompt.header")
        self.assertEqual((code, err), (0, "Note: read UNSET as command unset\n"))
        self.assertNotIn("hello", (self.dir / "policy.yaml").read_text(encoding="utf-8"))

    def test_show_prompt_and_missing_policy(self) -> None:
        code, _, err = self.cli("show")
        self.assertEqual(code, 1)
        self.assertIn("set captains.0.work_area", err)
        self.seed()
        self.assertIn("tick_seconds: 600", self.cli("show")[1])
        sample = self.cli("prompt")[1]
        self.assertTrue(sample.startswith("WAKE: work-pending, stall-likely:<agent>, hourly-duties\n"))
        self.assertIn('Hourly duties: see AGENTS.md "Handling a WAKE".', sample)

    def test_empty_prompt_templates_survive_a_round_trip(self) -> None:
        self.seed()
        self.assertIn("header: ''", (self.dir / "policy.yaml").read_text(encoding="utf-8"))
        self.assertEqual(self.cli("check")[0], 0)
        self.assertEqual(self.cli("get", "prompt.verify_line")[1], "\n")

    def test_comments_survive_a_set(self) -> None:
        self.seed()
        path = self.dir / "policy.yaml"
        path.write_text("# operator note\n" + path.read_text(encoding="utf-8"), encoding="utf-8")
        self.cli("set", "tick_seconds", "120")
        self.assertTrue(path.read_text(encoding="utf-8").startswith("# operator note\n"))

    def test_check_reports_a_hand_edit(self) -> None:
        self.seed()
        path = self.dir / "policy.yaml"
        path.write_text(path.read_text(encoding="utf-8").replace("tick_seconds: 600", "tick_seconds: 1"))
        code, _, err = self.cli("check")
        self.assertEqual(code, 1)
        self.assertIn("tick_seconds", err)
        with self.assertRaises(errors.FleetError):
            policy.PolicyStore(self.dir).load_valid()

    def test_fleet_name_rules(self) -> None:
        self.env.pop("FLEET_MONITOR_FLEET")
        code, _, err = self.cli("show")
        self.assertEqual(code, 1)
        self.assertIn("the following arguments are required: --fleet", err)
        self.assertIn("Example: fleet_monitor_policy.py show --fleet <FLEET>", err)
        self.assertEqual(self.cli("--fleet", "Bad!", "show")[0], 1)
        self.assertEqual(self.cli("--fleet", "beta", "set", "captains.0.work_area", str(self.home))[0], 0)
        self.assertTrue((self.home / "cfg" / "agent-fleet" / "fleets" / "beta" / "policy.yaml").is_file())

    def test_default_xdg_location(self) -> None:
        self.env = {"FLEET_MONITOR_FLEET": "alpha", "HOME": str(self.home)}
        self.seed()
        self.assertTrue((self.home / ".config" / "agent-fleet" / "fleets" / "alpha" / "policy.yaml").is_file())


class WatchCliTests(CliCase):
    def watch_file(self) -> Path:
        return self.dir / "hang_watch.yaml"

    def test_add_remove_show_with_backups(self) -> None:
        self.assertEqual(self.cli("watch", "show")[1], "{}\n")
        self.assertEqual(self.cli("watch", "add", "captain", "coder")[0], 0)
        self.assertEqual(list(self.dir.glob("hang_watch.yaml.bak-*")), [])
        self.cli("watch", "add", "captain", "coder")
        self.cli("watch", "add", "captain", "reviewer")
        self.cli("watch", "add", "captain-b", "builder")
        self.assertEqual(yamlio.plain(yamlio.load_mapping(self.watch_file())),
                         {"captain": ["coder", "reviewer"], "captain-b": ["builder"]})
        backups = sorted(path.name for path in self.dir.glob("hang_watch.yaml.bak-*"))
        self.assertEqual(backups, ["hang_watch.yaml.bak-20261211T093015Z-add-captain-b-builder",
                                   "hang_watch.yaml.bak-20261211T093015Z-add-captain-reviewer"])
        self.cli("watch", "remove", "captain-b", "builder")
        before = sorted(self.dir.glob("hang_watch.yaml.bak-*"))
        self.assertEqual(self.cli("watch", "remove", "captain-b", "ghost")[0], 0)
        self.assertEqual(self.cli("watch", "remove", "captain", "ghost")[0], 0)
        self.assertEqual(sorted(self.dir.glob("hang_watch.yaml.bak-*")), before)
        self.assertEqual(self.cli("watch", "show")[1], "captain:\n  - coder\n  - reviewer\n")
        self.assertFalse(list(self.dir.glob("*.lock")) == [])

    def test_backups_are_pruned_to_keep(self) -> None:
        self.seed()
        self.cli("set", "backups.keep", "2")
        for index in range(5):
            self.cli("watch", "add", "captain", f"a{index}")
        self.assertEqual(len(list(self.dir.glob("hang_watch.yaml.bak-*"))), 2)

    def test_watch_captain_must_be_in_the_policy(self) -> None:
        self.seed()
        code, _, err = self.cli("watch", "add", "stranger", "coder")
        self.assertEqual(code, 1)
        self.assertIn("not in the policy", err)

    def test_last_removal_leaves_an_empty_file_that_still_loads(self) -> None:
        self.cli("watch", "add", "captain", "coder")
        self.cli("watch", "remove", "captain", "coder")
        self.assertEqual(self.watch_file().read_text(encoding="utf-8"), "")
        self.assertEqual(self.cli("watch", "add", "captain", "coder")[0], 0)
        self.assertEqual(self.cli("watch", "show")[1], "captain:\n  - coder\n")

    def test_pane_entries_are_watched_by_pane_id(self) -> None:
        self.seed()
        self.assertEqual(self.cli("watch", "add", "captain", "pane:wJ:p6")[0], 0)
        self.assertEqual(self.cli("watch", "show")[1], "captain:\n  - pane:wJ:p6\n")
        self.assertEqual(self.cli("watch", "remove", "captain", "pane:wJ:p6")[0], 0)
        self.assertEqual(sorted(path.name for path in self.dir.glob("hang_watch.yaml.bak-*")),
                         ["hang_watch.yaml.bak-20261211T093015Z-remove-captain-pane_wJ_p6"])
        self.assertIn("pane:<pane id>", self.cli("watch", "add", "captain", "pane:")[2])
        self.assertEqual(self.cli("watch", "add", "captain", "pane:w1;rm")[0], 1)

    def test_backup_names_use_utc(self) -> None:
        self.watch_file().parent.mkdir(parents=True)
        self.watch_file().write_text("", encoding="utf-8")
        local = datetime(2026, 12, 11, 4, 30, 15, tzinfo=timezone(timedelta(hours=-5)))
        self.assertEqual(watchlist.backup(self.watch_file(), local, "t").name, "hang_watch.yaml.bak-20261211T093015Z-t")

    def test_bad_names_and_bad_file_are_refused(self) -> None:
        self.assertEqual(self.cli("watch", "add", "../Captain", "coder")[0], 1)
        self.assertEqual(self.cli("watch", "add", "captain", "bad name")[0], 1)
        self.dir.mkdir(parents=True)
        self.watch_file().write_text("captain: coder\n", encoding="utf-8")
        code, _, err = self.cli("watch", "add", "captain", "x")
        self.assertEqual(code, 1)
        self.assertIn("invalid hang watch list", err)
        self.assertEqual(self.watch_file().read_text(encoding="utf-8"), "captain: coder\n")

    def test_watch_file_follows_the_policy(self) -> None:
        self.seed()
        self.cli("set", "hang_watch.file", "watch.yaml")
        self.cli("watch", "add", "captain", "coder")
        self.assertTrue((self.dir / "watch.yaml").is_file())
        self.watch_file().write_text("- x\n", encoding="utf-8")
        self.assertEqual(self.cli("check")[0], 0)
        (self.dir / "watch.yaml").write_text("- x\n", encoding="utf-8")
        self.assertEqual(self.cli("check")[0], 1)


class WatchListTests(unittest.TestCase):
    def test_validation_messages(self) -> None:
        self.assertEqual(watchlist.watch_errors({"captain": ["a", "b"]}), [])
        self.assertEqual(len(watchlist.watch_errors(["x"])), 1)
        self.assertIn("unique", watchlist.watch_errors({"captain": ["a", "a"]})[0])
        self.assertIn("captain", watchlist.watch_errors({"../Captain": []})[0])
        self.assertIn("list of entries", watchlist.watch_errors({"captain": [1]})[0])

    def test_refused_edit_leaves_the_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "w.yaml"
            with self.assertRaises(errors.FleetError):
                watchlist.edit_watch(path, watchlist.WatchEdit("add", "../Captain", "x", NOW))
            self.assertFalse(path.exists())
            self.assertIsNone(watchlist.backup(path, NOW, "t"))


class PolicyFunctionTests(unittest.TestCase):
    def valid(self, **changes: object) -> dict:
        return {**policy.DEFAULT_POLICY, "captains": [policy.new_captain("work_area", "/srv/work",
                                                                         NO_XDG_ENV)], **changes}

    def test_default_policy_is_valid_once_a_captain_exists(self) -> None:
        self.assertEqual(policy.policy_errors(self.valid()), [])
        self.assertIn("at least one captain", policy.policy_errors(policy.DEFAULT_POLICY)[0])

    def test_quartermaster_and_schedule_rules(self) -> None:
        quartermaster = {"name": "coord", "inbox": "/i", "operator_inbox": "/o", "urgent_push": [],
                         "hygiene": {"branch_cap": 20, "worktree_cap": 20}}
        schedule = {"quiet_hours": {"start": "22:00", "end": "07:00"},
                    "duties": [{"name": "hygiene-count", "every_minutes": 60, "result_file": "h.yaml",
                                "max_age_minutes": 90},
                               {"name": "status-note", "at": ["09:00", "13:00", "18:00"], "result_file": "s.yaml",
                                "max_age_minutes": 600}]}
        self.assertEqual(policy.policy_errors(self.valid(quartermaster=quartermaster, schedule=schedule)), [])
        fleet_budget = {"over_pace_percent": 10, "behind_pace_percent": 20, "small_adjustment_max_percent": 5}
        self.assertEqual(policy.policy_errors(self.valid(quartermaster=quartermaster, budget=fleet_budget)), [])
        self.assertTrue(policy.policy_errors(self.valid(budget={"behind_pace_percent": -1})))
        bad = {**quartermaster, "name": "bad coord", "inbox": "rel"}
        self.assertEqual(len(policy.policy_errors(self.valid(quartermaster=bad))), 2)
        bad_schedule = {"quiet_hours": {"start": "25:00", "end": "07:00"},
                        "duties": [{"name": "x", "result_file": "r", "max_age_minutes": 1, "at": ["9am"]},
                                   {"name": "y", "result_file": "r", "max_age_minutes": 1}]}
        self.assertEqual(len(policy.policy_errors(self.valid(schedule=bad_schedule))), 3)

    def test_role_level_budget_is_refused_and_names_the_fleet_budget(self) -> None:
        quartermaster = {"name": "coord", "inbox": "/i", "operator_inbox": "/o", "urgent_push": [],
                         "hygiene": {"branch_cap": 20, "worktree_cap": 20}}
        admiral = {"name": "adm", "inbox": "/a", "operator_inbox": "/o", "urgent_push": [],
                   "hygiene": {"branch_cap": 20, "worktree_cap": 20}}
        for role, block in (("quartermaster", quartermaster), ("admiral", admiral)):
            with self.subTest(role=role):
                old = {**block, "budget": {"behind_pace_percent": 30}}
                self.assertEqual(policy.policy_errors(self.valid(**{role: old})),
                                 [f"$.{role}.budget: budget settings moved to the top-level budget; set "
                                  "budget.over_pace_percent, budget.behind_pace_percent, and "
                                  "budget.small_adjustment_max_percent there and remove this key"])

    def test_prompt_section_is_optional_and_accepts_empty_strings(self) -> None:
        self.assertEqual(policy.policy_errors(self.valid(prompt={"header": "", "verify_line": ""})), [])
        no_prompt = self.valid()
        del no_prompt["prompt"]
        self.assertEqual(policy.policy_errors(no_prompt), [])
        self.assertNotEqual(policy.policy_errors(self.valid(prompt={"header": 1})), [])

    def test_no_idle_violation_prompt_key_is_validated(self) -> None:
        self.assertEqual(policy.policy_errors(self.valid(prompt={"no_idle_violation": "Act now."})), [])
        self.assertNotEqual(policy.policy_errors(self.valid(prompt={"no_idle_violation": 1})), [])

    def test_validation_fills_absent_settings_from_the_schema(self) -> None:
        filled = policy.require_valid(self.valid(), "test")
        self.assertEqual(filled["backups"], {"keep": 10})
        self.assertEqual(filled["hang_watch"]["miss_ticks"], 3)
        self.assertEqual(filled["no_idle"], {"outcome_window_minutes": 10, "missing_captain_refire_hours": 4})
        self.assertEqual(filled["notify"]["notes"]["urgent"], {"per_sender_seconds": 900, "quiet_hours": "send"})
        self.assertEqual(filled["budget"], {"over_pace_percent": 5, "behind_pace_percent": 15,
                                            "small_adjustment_max_percent": 2, "breach_margin_points": 1,
                                            "jump_points": 5, "restop_points": 0.5, "reset_near_points": 5,
                                            "reset_expiry_days": 3, "meter_down_reads": 3,
                                            "amount_alert_percents": [50, 90]})
        self.assertNotIn("quartermaster", filled)
        self.assertNotIn("schedule", filled)
        kept = policy.require_valid(self.valid(backups={"keep": 4}), "test")
        self.assertEqual(kept["backups"], {"keep": 4})

    def test_validation_leaves_list_items_as_given(self) -> None:
        pool = {"name": "pro", "allowance": {"weekly_percent": 50}}
        filled = policy.with_defaults({"budget": {"pools": [pool]}})
        self.assertEqual(filled["budget"]["pools"], [pool])

    def test_a_schema_default_reaches_the_daemon(self) -> None:
        schema = policy.policy_schema()
        schema["properties"]["no_idle"]["properties"]["outcome_window_minutes"]["default"] = 25
        with unittest.mock.patch.object(lib("policy_defaults"), "policy_schema", return_value=schema):
            filled = policy.require_valid(self.valid(), "test")
        self.assertEqual(lib("noidle").window(filled), 25 * 60)

    def test_get_key_errors(self) -> None:
        with self.assertRaises(errors.FleetError):
            policy.get_key({}, "tick_seconds")
        with self.assertRaises(errors.FleetError):
            policy.get_key({}, "nope")

    def test_set_key_creates_sections_and_lists(self) -> None:
        self.assertEqual(policy.set_key({"stall": 1}, "stall.seconds", 60, NO_XDG_ENV), {"stall": {"seconds": 60}})
        created = policy.set_key({"captains": "x"}, "captains.0.work_area", "/w", NO_XDG_ENV)
        self.assertEqual(created["captains"][0]["work_area"], "/w")
        with self.assertRaises(errors.FleetError):
            policy.new_captain("work_area", 5, NO_XDG_ENV)
        with self.assertRaises(errors.FleetError):
            policy.set_key({}, "captains.0", {"name": "x"}, NO_XDG_ENV)


class LockTests(unittest.TestCase):
    def test_lock_failure_is_a_fleet_error(self) -> None:
        timeout = lockfile.locked_file.LockTimeout("busy")
        with tempfile.TemporaryDirectory() as tmp, \
                unittest.mock.patch.object(lockfile.locked_file, "locked", side_effect=timeout):
            with self.assertRaises(errors.FleetError):
                with lockfile.locked(Path(tmp) / "x.yaml"):
                    pass

    def test_prune_keeps_the_newest(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "w.yaml"
            for stamp in ("1", "2", "3"):
                path.with_name(f"w.yaml.bak-{stamp}-t").write_text("", encoding="utf-8")
            self.assertEqual([p.name for p in lockfile.prune_backups(path, 1)], ["w.yaml.bak-1-t", "w.yaml.bak-2-t"])
            self.assertEqual(lockfile.prune_backups(path, 5), [])

    def test_load_valid_of_an_empty_file_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = policy.PolicyStore(Path(tmp))
            store.policy_path.write_text("", encoding="utf-8")
            with self.assertRaises(errors.FleetError):
                store.load_valid()


class RepairKindsTests(unittest.TestCase):
    def test_event_repair_names_the_line_of_each_requoted_item_even_when_items_repeat(self) -> None:
        text = '- "2026 a"\n- 2026 b\n- 2026 b\n'
        repairs = repair_kinds.EVENTS.normalise(["2026 a", "2026 b", "2026 b"], text)
        self.assertEqual(repairs, ["re-quoted the item at line 2 with double quotes",
                                   "re-quoted the item at line 3 with double quotes"])


class EntryPointTests(unittest.TestCase):
    def test_script_runs_as_main(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            env = {"HOME": tmp, "XDG_CONFIG_HOME": tmp, "FLEET_MONITOR_FLEET": "alpha"}
            code, _, err = run_script("fleet_monitor_policy.py", ["show"], env, Path(tmp))
            self.assertEqual(code, 1)
            self.assertIn("Error: no policy", err)
            self.assertTrue(hasattr(script("fleet_monitor_policy"), "__doc__"))


class OperatorOnlyBudgetKeyTests(CustomRegistryCase):
    def test_policy_set_refuses_operator_only_budget_keys_from_a_pane(self) -> None:
        pane = "ws-a:p0"
        for key, value in (
            ("budget.pools.0.allowance.reserve_percent", "40"),
            ("budget.pools.0.allowance.reset_eve_hours", "4"),
            ("budget.pools.0.allowance.cheap_models.0.model", "tiny"),
            ("budget.pools.0.money", "true"),
        ):
            with self.subTest(key=key):
                env = {**self.env, "HERDR_PANE_ID": pane}
                code, _, err = call_main(
                    policy_cli.main,
                    ["--fleet", "alpha", "set", key, value],
                    lambda out, err, e=env: policy_cli.Io(
                        env=e, home=self.home, now=lambda: NOW, out=out, err=err,
                        cwd=self.home, herdr_run=self.herdr_run,
                    ),
                )
                self.assertEqual(code, 1, f"expected operator-only refusal for {key}")
                self.assertIn("operator", err.lower())
        # Operator (outside herdr, no HERDR_PANE_ID) is still allowed.
        code, _, err = call_main(
            policy_cli.main,
            ["--fleet", "alpha", "set", "budget.pools.0.allowance.reserve_percent", "40"],
            lambda out, err: policy_cli.Io(
                env=self.env, home=self.home, now=lambda: NOW, out=out, err=err,
                cwd=self.home, herdr_run=self.herdr_run,
            ),
        )
        self.assertEqual(code, 0, err)


if __name__ == "__main__":
    unittest.main()
