"""Fleet Budget: Tool and Files and Writing Records command acceptance tests."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

from agent_fleet_test_support import call_main, lib, run_script
from fleet_budget_test_support import NOW, FakeHerdr, GrantCase, base_policy, fixed_timezone, policy, yamlio

cli = lib("budget_cli")
records = lib("budget_records")


class BudgetCliTests(GrantCase):
    def setUp(self):
        super().setUp()
        fixed_timezone(self)
        data = yamlio.load_yaml(self.policy_path)
        data["quartermaster"] = {"name": "boss", "inbox": "/w/q", "operator_inbox": "/w/o", "urgent_push": [],
                                 "hygiene": {"branch_cap": 3, "worktree_cap": 3}}
        self.policy_path.write_text(yamlio.dump_yaml(data), encoding="utf-8")
        self.store_path = self.home / "state" / "quartermaster" / "budget-records.yaml"

    def command(self, *argv, pane=None):
        env = {**self.env, **({"HERDR_PANE_ID": pane} if pane else {})}
        return call_main(cli.main, ["--fleet", "alpha", *argv], lambda out, err: cli.Io(
            env=env, home=self.home, now=lambda: NOW, out=out, err=err, herdr_run=self.herdr))

    def saved(self):
        return yamlio.load_yaml(self.store_path)["records"] if self.store_path.exists() else []

    def test_add_list_end_and_all_kinds(self):
        cases = (("target", "101%", "--due", "start+95h"),
                 ("ceiling", "99", "--due", "24h"), ("day-target", "60", "--day", "2026-12-13"),
                 ("grant", "8", "--until", "1h"), ("hold", "--until", "1h"),
                 ("cap", "105"), ("cost-hint", "2", "--model", "small", "--effort", "low"))
        for kind, *args in cases:
            code, _, err = self.command("add", kind, "pro", *args)
            self.assertEqual(code, 0, err)
        self.assertEqual(len(self.saved()), 7)
        self.assertIn("101", self.command("list", pane="w2:p1")[1])
        self.assertEqual(self.command("end", "pro", "target")[0], 0)
        self.assertEqual(len(yamlio.yaml_lite.loads(self.command("list", "--all")[1])["records"]), 8)
        self.assertEqual(len(yamlio.yaml_lite.loads(self.command("list")[1])["records"]), 6)
        self.assertTrue(any("BUDGET-END" in line for line in self.events()))
        self.assertEqual(self.saved()[2]["until"], "2026-12-14T00:00:00Z")

    def test_guard_paths_and_source(self):
        for pane, fake, expected in ((None, FakeHerdr(reachable=False), 0),
                                     ("w9:p1", FakeHerdr(), 0), ("w2:p1", FakeHerdr(), 1),
                                     ("w9:p1", FakeHerdr(reachable=False), 1),
                                     ("w9:p1", FakeHerdr(pane=None), 1)):
            self.herdr = fake
            code, _, err = self.command("add", "grant", "pro", "3", "--until", "1h",
                                        "--quartermaster-call", pane=pane)
            self.assertEqual(code, expected, err)
        self.herdr = FakeHerdr()
        for kind in ("cap", "target", "day-target", "ceiling", "grant"):
            for pane in ("w9:p1", "w2:p1"):
                argv = ["add", kind, "cash", "1", "--until", "1h", "--source", "operator words"]
                code, _, err = self.command(*argv, pane=pane)
                self.assertEqual(code, 1, err)
                self.assertIn("budget decisions belong", err)
        for pane in ("w9:p1", "w2:p1"):
            self.assertEqual(self.command("add", "cap", "pro", "95", "--source", "cap", pane=pane)[0], 1)
        self.assertEqual(self.command("add", "hold", "cash", "--until", "1h", "--quartermaster-call",
                                      pane="w9:p1")[0], 0)
        self.assertEqual(self.command("add", "target", "pro", "100", pane="w9:p1")[0], 1)
        code, _, err = self.command("add", "target", "pro", "100", "--source", "one\ntwo", pane="w9:p1")
        self.assertEqual(code, 0, err)
        self.assertEqual(self.saved()[-1]["source"]["text"], "one / two")

    def test_list_repairs_records_and_refuses_ambiguity_without_log_changes(self):
        self.assertEqual(self.command("add", "target", "pro", "101")[0], 0)
        original = self.store_path.read_text(encoding="utf-8")
        log = self.log.read_bytes()
        for options in ((), ("--all",)):
            self.store_path.write_text("\ufeff" + original.replace("kind: target", "kind: TARGET"), encoding="utf-8")
            code, out, err = self.command("list", *options)
            self.assertEqual(code, 0, err)
            self.assertEqual(yamlio.yaml_lite.loads(out)["records"][0]["kind"], "target")
            self.assertEqual(self.store_path.read_text(encoding="utf-8"), original)
            self.assertIn("saved the original", err)
            ambiguous = "\ufeff" + original + "records: []\n"
            self.store_path.write_text(ambiguous, encoding="utf-8")
            code, out, err = self.command("list", *options)
            self.assertEqual(code, 1)
            self.assertEqual(out, "")
            self.assertIn("duplicate key", err)
            self.assertEqual(self.store_path.read_text(encoding="utf-8"), ambiguous)
            self.assertEqual(self.log.read_bytes(), log)

    def test_list_is_one_mapping_capped_at_twenty_with_a_summary_key(self):
        empty = {"records": [], "Summary": "no records match"}
        self.assertEqual(yamlio.yaml_lite.loads(self.command("list")[1]), empty)
        self.assertEqual(self.command("add", "grant", "pro", "8", "--until", "1h")[0], 0)
        record = self.saved()[0]
        rows = [{**record, "id": f"{record['id']}-{number}"} for number in range(2, 24)]
        self.store_path.write_text(yamlio.dump_yaml({"records": rows}), encoding="utf-8")
        shown = self.full_listing()
        self.assertEqual(shown["Summary"], "22 records listed")
        self.assertEqual(len(shown["records"]), 21)
        self.assertEqual(shown["records"][-1], f"... 2 more; rerun with --all or read {self.store_path}")
        for switch in ("--all", "--full"):
            with self.subTest(switch=switch):
                self.assertEqual(len(self.full_listing(switch)["records"]), 22)

    def full_listing(self, *options):
        """Run list and return the whole document, read from the saved file when the output was over 200 lines."""
        code, out, err = self.command("list", *options)
        self.assertEqual(code, 0, err)
        self.assertTrue(out.endswith("\nSummary: 22 records listed\n"))
        first = out.splitlines()[0]
        if first.startswith("Output: "):
            saved = Path(first.split(" saved to ", 1)[1])
            self.assertTrue(saved.is_relative_to(Path(tempfile.gettempdir()) / f"agent-tool-output-{os.getuid()}"))
            out = saved.read_text(encoding="utf-8")
        return yamlio.yaml_lite.loads(out)

    def test_small_adjustment_and_invalid_arguments(self):
        self.assertEqual(self.command("add", "target", "pro", "102", "--quartermaster-call")[0], 0)
        for argv in (("target", "pro", "105", "--quartermaster-call"),
                     ("ceiling", "pro", "101", "--due", "start+1h", "--quartermaster-call"),
                     ("cap", "pro", "10", "--quartermaster-call"),
                     ("day-target", "pro", "20", "--day", "2026-12-11"),
                     ("hold", "pro", "1"), ("grant", "pro", "3"), ("target", "pro", "bad"),
                     ("cost-hint", "pro", "3", "--model", "a", "--model", "b"),
                     ("target", "missing", "2"), ("nonsense", "pro", "2")):
            code, _, err = self.command("add", *argv)
            self.assertEqual(code, 1, (argv, err))
        self.assertEqual(len(self.saved()), 1)

    def test_day_call_uses_computed_line_override_scope_and_today_only(self):
        self.log.parent.mkdir(parents=True)
        self.log.write_text(yamlio.dump_yaml([
            "2026-12-12T00:01:00Z METER pro 2026-12-12T00:01:00Z ok used=25 "
            "start=2026-12-10T00:00:00Z resets=2026-12-17T00:00:00Z",
            "2026-12-12T12:00:00Z METER pro 2026-12-12T12:00:00Z unreadable: down"
        ]), encoding="utf-8")
        # Five days remain at midnight: 25 + (100 - 25) / 5 = 40.
        code, _, err = self.command("add", "day-target", "pro", "42", "--quartermaster-call", pane="w9:p1")
        self.assertEqual(code, 0, err)
        self.assertEqual(self.command("add", "day-target", "pro", "44.01", "--quartermaster-call")[0], 1)
        self.assertEqual(self.command("add", "day-target", "pro", "44", "--quartermaster-call")[0], 0)
        self.assertEqual(self.command("add", "day-target", "pro", "41", "--scope-fleet", "beta",
                                      "--quartermaster-call")[0], 1)
        self.assertEqual(self.command("add", "day-target", "pro", "44", "--day", "2026-12-13",
                                      "--quartermaster-call")[0], 1)
        self.assertEqual(len(self.saved()), 2)

    def test_day_call_requires_readable_current_window_and_day_baseline(self):
        for lines in ([], ["2026-12-12T12:00:00Z METER pro 2026-12-12T12:00:00Z unreadable: down"],
                      ["2026-12-11T12:00:00Z METER pro 2026-12-11T12:00:00Z ok used=25 "
                       "start=2026-12-10T00:00:00Z resets=2026-12-17T00:00:00Z"]):
            self.log.parent.mkdir(parents=True, exist_ok=True)
            self.log.write_text(yamlio.dump_yaml(lines), encoding="utf-8")
            code, _, err = self.command("add", "day-target", "pro", "42", "--quartermaster-call")
            self.assertEqual(code, 1, err)
            self.assertIn("--source", err)
        self.assertEqual(self.saved(), [])

    def test_policy_lookup_admiral_holder_and_ambiguity(self):
        data = yamlio.load_yaml(self.policy_path)
        data["admiral"] = data.pop("quartermaster")
        data["captains"][0].pop("quartermaster")
        data["captains"][0].pop("quartermaster_inbox")
        self.policy_path.write_text(yamlio.dump_yaml(data), encoding="utf-8")
        code, _, err = self.command("add", "hold", "pro", "--until", "1h", "--quartermaster-call", pane="w9:p1")
        self.assertEqual(code, 0, err)
        self.assertEqual(self.saved()[0]["set_by"]["role"], "admiral")
        beta = self.policy_path.parent.parent / "beta" / "policy.yaml"
        beta.parent.mkdir()
        beta.write_text(yamlio.dump_yaml(data), encoding="utf-8")
        code, _, err = self.command("list")
        self.assertEqual(code, 1)
        self.assertIn("alpha", err)
        self.assertIn("beta", err)

    def test_reset_uses_last_readable_and_shorthand_is_ambiguous(self):
        self.log.parent.mkdir(parents=True)
        self.log.write_text(yamlio.dump_yaml([
            "2026-12-12T11:00:00Z METER pro 2026-12-12T11:00:00Z ok used=30 "
            "start=2026-12-10T00:00:00Z resets=2026-12-17T00:00:00Z",
            "2026-12-12T12:00:00Z METER pro 2026-12-12T12:00:00Z unreadable: down"]), encoding="utf-8")
        for _ in range(2):
            code, _, err = self.command("add", "grant", "pro", "2", "--until", "reset")
            self.assertEqual(code, 0, err)
        self.assertEqual(self.saved()[0]["until"], "2026-12-17T00:00:00Z")
        code, _, err = self.command("end", "pro", "grant")
        self.assertEqual(code, 1)
        self.assertIn(self.saved()[0]["id"], err)
        self.assertEqual(self.command("end", self.saved()[0]["id"], pane="w2:p1")[0], 1)

    def test_every_help_has_worked_examples(self):
        for argv in (("--help",), ("add", "--help"), ("end", "--help"), ("list", "--help")):
            code, out, _ = self.command(*argv)
            self.assertEqual(code, 0)
            for kind in records.KINDS:
                self.assertIn(kind, out)

    def test_thin_entry_help_and_batch_checks_all_operations(self):
        code, out, err = run_script("fleet_budget.py", ["--help"], self.env, self.home)
        self.assertEqual(code, 0, err)
        self.assertIn("cost-hint", out)
        document = self.home / "input.yaml"
        document.write_text(yamlio.dump_yaml([
            {"add": {"kind": "target", "pool": "pro", "value": 101, "fleet": "alpha"}},
            {"add": {"kind": "grant", "pool": "pro", "value": 5, "fleet": "alpha"}},
        ]), encoding="utf-8")
        code, _, err = call_main(
            cli.entry,
            ["--input", str(document)], lambda out, err: cli.Io(
                env=self.env, home=self.home, now=lambda: NOW, out=out, err=err, herdr_run=self.herdr))
        self.assertEqual(code, 1, err)
        self.assertEqual(self.saved(), [])

    def test_captain_routes_to_the_resource_policy_and_log(self):
        captain = base_policy()
        captain["captains"][0].update(quartermaster="boss", quartermaster_inbox="/w/q")
        beta = self.policy_path.parent.parent / "beta" / "policy.yaml"
        beta.parent.mkdir()
        beta.write_text(yamlio.dump_yaml(captain), encoding="utf-8")
        code, _, err = call_main(
            cli.main, ["add", "target", "pro", "101", "--fleet", "beta"],
            lambda out, err: cli.Io(
                env=self.env, home=self.home, now=lambda: NOW, out=out, err=err, herdr_run=self.herdr))
        self.assertEqual(code, 0, err)
        self.assertIn("BUDGET-ADD", self.events()[0])
        self.assertFalse((self.home / "state" / "fleet-monitor" / "beta" / "event_log.yaml").exists())

    def test_bad_sources_dates_times_scopes_and_no_readable_reset(self):
        cases = (("target", "pro", "1", "--source-date", "2026-12-12"),
                 ("target", "pro", "1", "--source", "words", "--source-date", "tomorrow"),
                 ("target", "pro", "1", "--source", ""),
                 ("target", "pro", "1", "--due", "start+95m"),
                 ("target", "pro", "1", "--due", "tomorrow"),
                 ("grant", "pro", "1", "--until", "reset"),
                 ("grant", "pro", "1", "--until", "yesterday"),
                 ("grant", "pro", "1", "--until", "2026-12-11T12:00:00Z"),
                 ("hold", "pro", "1", "--until", "1h"),
                 ("target", "pro", "1", "--agent", "worker"),
                 ("target", "pro", "1", "--day", "2026-12-12"),
                 ("day-target", "pro", "1", "--day", "2026-12-99"),
                 ("cap", "pro"), ("target", "pro", "nan"))
        for args in cases:
            code, _, err = self.command("add", *args)
            self.assertEqual(code, 1, (args, err))
        self.assertEqual(self.saved(), [])

    def add_dated(self, source_date):
        return self.command("add", "target", "pro", "1", "--source", "words", "--source-date", source_date)

    def test_source_date_today_and_yesterday_read_as_dates_with_a_note(self):
        for word, day in (("today", "2026-12-12"), ("Yesterday", "2026-12-11")):
            with self.subTest(word=word):
                code, _, err = self.add_dated(word)
                self.assertEqual(code, 0, err)
                self.assertIn(f"Note: read --source-date {word} as {day}", err)
                self.assertEqual(self.saved()[-1]["source"]["date"], day)

    def test_source_date_timestamp_is_cut_to_its_date_with_a_note(self):
        code, _, err = self.add_dated("2026-12-10T08:30:00Z")
        self.assertEqual(code, 0, err)
        self.assertIn("Note: read --source-date 2026-12-10T08:30:00Z as 2026-12-10", err)
        self.assertEqual(self.saved()[-1]["source"]["date"], "2026-12-10")

    def test_source_date_other_words_are_refused_with_the_form(self):
        for bad in ("tomorrow", "2026-12-99", "last week"):
            with self.subTest(bad=bad):
                code, _, err = self.add_dated(bad)
                self.assertEqual(code, 1)
                self.assertIn("YYYY-MM-DD", err)
        self.assertEqual(self.saved(), [])

    def test_escaped_source_breaks_and_default_day(self):
        code, _, err = self.command("add", "day-target", "pro", "60", "--source", r"one\ntwo")
        self.assertEqual(code, 0, err)
        self.assertEqual(self.saved()[0]["source"]["text"], "one / two")
        self.assertEqual(self.saved()[0]["day"], "2026-12-12")
        self.assertIn("defaulted --day", err)

    def test_source_reads_odd_spaces_and_refuses_control_characters(self):
        code, _, err = self.command("add", "day-target", "pro", "60", "--source", "one\u00a0two\u200b")
        self.assertEqual(code, 0, err)
        self.assertEqual(self.saved()[0]["source"]["text"], "one two")
        self.assertIn("Note: read non-breaking and other space characters in --source as spaces", err)
        code, _, err = self.command("add", "day-target", "pro", "61", "--source", "one\x1btwo")
        self.assertEqual(code, 1)
        self.assertIn("U+001B", err)

    def test_time_normalization_notes_and_argument_examples(self):
        code, _, err = self.command("add", "target", "pro", "101", "--due", "2026-12-13 12:00-05:00")
        self.assertEqual(code, 0, err)
        self.assertIn("--due", err)
        self.assertIn("2026-12-13T17:00:00Z", err)
        code, _, err = self.command("add", "grant", "pro", "2", "--until", "1h")
        self.assertEqual(code, 0, err)
        self.assertIn("--until", err)
        self.assertIn("2026-12-12T13:00:00Z", err)
        code, _, err = self.command("add", "target", "pro", "bad")
        self.assertEqual(code, 1)
        self.assertIn("Example: fleet-budget", err)
        self.assertIn("<VALUE>", err)
        code, _, err = self.command("add", "target", "missing", "100")
        self.assertEqual(code, 1)
        self.assertIn("<POOL>", err)

    def test_due_inheritance_and_bounded_ceiling(self):
        code, _, err = self.command("add", "target", "pro", "101", "--due", "start+4d")
        self.assertEqual(code, 0, err)
        self.assertEqual(self.saved()[0]["due"], "start+96h")
        self.assertEqual(self.command("add", "ceiling", "pro", "100", "--due", "start+96h",
                                      "--quartermaster-call")[0], 0)
        self.assertEqual(self.command("add", "target", "pro", "100", "--quartermaster-call")[0], 1)
        self.assertEqual(len(self.saved()), 2)


class SchemaTests(unittest.TestCase):
    def test_restop_and_optional_push(self):
        self.assertEqual(base_policy()["budget"]["restop_points"], 0.5)
        data = base_policy(restop_points=0.5)
        data["admiral"] = {"name": "boss", "inbox": "/w/i", "operator_inbox": "/w/o"}
        self.assertEqual(policy.policy_errors(data), [])
        data["quartermaster"] = {"name": "other", "inbox": "/w/q", "operator_inbox": "/w/o",
                                 "hygiene": {"branch_cap": 3, "worktree_cap": 3}}
        self.assertEqual(policy.policy_errors(data), [])
        data["budget"]["restop_points"] = -1
        self.assertTrue(policy.policy_errors(data))


if __name__ == "__main__":
    unittest.main()
