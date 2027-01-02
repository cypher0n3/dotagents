#!/usr/bin/env python3
"""Offline tests for decision-log ruling cards: adding, superseding, finding, exporting, and checking them."""

from __future__ import annotations

import unittest
from datetime import timedelta

from decision_log_test_support import NOW, LogTestCase, store, yaml_lite

EVIDENCE_BLOCK = {"quote": "q", "where": "w", "when": "2026-12-11T09:59:00Z"}
RULING = ("add", "Use YAML for logs.", "--type", "ruling", "--evidence", "YAML it is.", "--evidence-where",
          "operator session", "--evidence-when", "2026-12-11T09:59:00Z")


class RulingAddTests(LogTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.ok("init", "--log-id", "ops")

    def test_ruling_card_is_answered_and_takes_the_next_ruling_number(self) -> None:
        self.assertEqual(self.ok(*RULING, "--scope", "all logs", "--tag", "format", "--tag", "yaml"),
                         {"letter": "A", "created": True})
        data = self.data()
        card = data["open"][0]
        self.assertEqual(list(card), ["letter", "type", "statement", "evidence", "scope", "tags", "ruling", "status",
                                      "created"])
        self.assertEqual((card["type"], card["status"], card["ruling"]), ("ruling", "answered", 1))
        self.assertEqual(card["evidence"], [{"quote": "YAML it is.", "where": "operator session",
                                             "when": "2026-12-11T09:59:00Z"}])
        self.assertEqual((card["scope"], card["tags"]), ("all logs", ["format", "yaml"]))
        self.assertEqual(data["meta"]["last_ruling"], 1)

    def test_optional_fields_are_omitted_and_rulings_count_on(self) -> None:
        self.add()
        self.ok("answer", "A", "--option", "A")
        self.ok(*RULING)
        card = self.data()["open"][1]
        self.assertEqual((card["ruling"], card["letter"]), (2, "B"))
        for name in ("scope", "tags", "key"):
            self.assertNotIn(name, card)

    def test_tags_may_come_in_one_option(self) -> None:
        self.ok(*RULING, "--tag", "a", "b")
        self.assertEqual(self.data()["open"][0]["tags"], ["a", "b"])

    def test_evidence_where_and_when_default(self) -> None:
        self.ok("add", "S.", "--type", "ruling", "--evidence", "Q.", "--evidence-where", "x")
        self.assertEqual(self.data()["open"][0]["evidence"][0]["when"], "2026-12-11T10:00:00Z")

    def test_evidence_is_required_and_non_empty(self) -> None:
        for argv in (("add", "S.", "--type", "ruling"), ("add", "S.", "--type", "ruling", "--evidence", "")):
            with self.subTest(argv=argv):
                self.arg_fails(*argv, message="--evidence")
        self.assertEqual(self.data()["open"], [])

    def test_forbidden_flags_are_usage_errors_that_write_nothing(self) -> None:
        for flags in (("--option", "A", "--option", "B"), ("--recommend", "A"), ("--owner", "operator"),
                      ("--context", "c"), ("--default", "d"), ("--deadline", "24h"), ("--reason", "r")):
            with self.subTest(flags=flags):
                self.arg_fails(*RULING, *flags, message=flags[0])
        self.assertEqual(self.data()["open"], [])

    def test_ruling_flags_are_refused_on_other_types(self) -> None:
        for flags in (("--scope", "s"), ("--tag", "t"), ("--evidence", "q")):
            with self.subTest(flags=flags):
                self.arg_fails("add", "Q?", "--option", "L", "--option", "R", "--recommend", "A", "--reason", "r",
                               "--default", "d", *flags, message=flags[0])

    def test_future_evidence_is_refused(self) -> None:
        self.arg_fails("add", "S.", "--type", "ruling", "--evidence", "Q.", "--evidence-where", "x",
                       "--evidence-when", "2026-12-11T11:00:00Z", message="future")

    def test_key_reports_the_existing_ruling_card(self) -> None:
        self.ok(*RULING, "--key", "k")
        before = self.path.read_bytes()
        self.assertEqual(self.ok(*RULING, "--key", "k"), {"letter": "A", "created": False})
        self.assertEqual(self.path.read_bytes(), before)

    def test_key_is_free_again_after_the_ruling_card_is_superseded(self) -> None:
        self.ok(*RULING, "--key", "k")
        self.ok("add", "New.", "--type", "ruling", "--evidence", "e", "--evidence-where", "w", "--evidence-when",
                "2026-12-11T09:00:00Z", "--supersedes", "A")
        self.assertEqual(self.ok(*RULING, "--key", "k"), {"letter": "C", "created": True})

    def test_ruling_flags_of_other_cards_are_usage_errors(self) -> None:
        for flags in (("--session", "s"), ("--parent", "A"), ("--follows", "A"), ("--blocks", "t1"),
                      ("--requester", "captain")):
            with self.subTest(flags=flags):
                self.arg_fails(*RULING, *flags, message=flags[0])

    def test_at_makes_a_historical_ruling_card(self) -> None:
        self.ok(*RULING, "--at", "2026-12-01T08:00:00Z")
        card = self.data()["open"][0]
        self.assertEqual((card["created"], card["historical"]), ("2026-12-01T08:00:00Z", True))


class RulingStateTests(LogTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.ok("init", "--log-id", "ops")
        self.ok(*RULING)

    def test_answer_is_refused_with_the_append_hint_without_writing(self) -> None:
        before = self.path.read_text(encoding="utf-8")
        for argv in (("answer", "A", "--note", "x"), ("answer", "A", "--note", "x", "--revise")):
            with self.subTest(argv=argv):
                self.fails(*argv, message="Card A is a ruling; use answer A --append TEXT to add the operator's "
                                          "follow-up.")
        self.assertEqual(self.path.read_text(encoding="utf-8"), before)

    def test_promote_close_and_interim_are_refused_without_writing(self) -> None:
        for argv in (("promote", "A", "--option", "x", "--option", "y", "--recommend", "A", "--reason", "r",
                      "--default", "d"),
                     ("close", "A", "--reason", "gone"), ("interim", "A", "--option", "A", "--reason", "r")):
            with self.subTest(argv=argv):
                self.fails(*argv, message="Card A is answered, not open")

    def test_supersedes_closes_an_answered_ruling_card(self) -> None:
        self.assertEqual(self.ok("add", "Use TOML.", "--type", "ruling", "--evidence", "TOML now.",
                                 "--evidence-where", "w", "--supersedes", "A"), {"letter": "B", "created": True})
        old = self.data()["open"][0]
        self.assertEqual(old["status"], "superseded")
        self.assertEqual((old["closed"]["superseded_by"], old["ruling"]), ("B", 1))
        self.assertEqual(self.data()["open"][1]["ruling"], 2)

    def test_supersedes_refuses_an_unknown_or_closed_card_and_writes_nothing(self) -> None:
        self.fails("add", "x", "--type", "ruling", "--evidence", "e", "--evidence-where", "w", "--evidence-when",
                   "2026-12-11T09:00:00Z", "--supersedes", "Z",
                   message="No card with letter Z")
        self.ok("add", "New.", "--type", "ruling", "--evidence", "e", "--evidence-where", "w", "--supersedes", "A")
        self.fails("add", "x", "--type", "ruling", "--evidence", "e", "--evidence-where", "w", "--evidence-when",
                   "2026-12-11T09:00:00Z", "--supersedes", "A",
                   message="Card A is superseded, not open")

    def test_supersedes_closes_an_open_card_too(self) -> None:
        self.add()
        self.ok("add", "New.", "--type", "ruling", "--evidence", "e", "--evidence-where", "w", "--supersedes", "B")
        self.assertEqual(self.data()["open"][1]["status"], "superseded")

    def test_archive_moves_ruling_cards(self) -> None:
        self.ok("archive", "A")
        data = self.data()
        self.assertEqual((data["open"], data["answered"][0]["letter"]), ([], "A"))


class RulingFindTests(LogTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.ok("init", "--log-id", "ops")
        self.add()
        self.ok("answer", "A", "--option", "B")
        self.ok(*RULING, "--scope", "logs", "--tag", "format")

    def test_list_by_ruling_status_and_search(self) -> None:
        for argv in (("list", "--ruling", "2"), ("list", "--ruling", "ops:2"),
                     ("list", "--status", "answered", "--type", "ruling"),
                     ("list", "--status", "answered", "--search", "YAML")):
            with self.subTest(argv=argv):
                self.assertEqual([card["letter"] for card in self.cards(*argv)], ["B"])

    def test_search_finds_scope_tags_and_evidence(self) -> None:
        for text in ("logs", "format", "YAML it"):
            with self.subTest(text=text):
                self.assertIn("B", [card["letter"] for card in self.cards("list", "--status", "all", "--search",
                                                                          text)])

    def test_summary_fields(self) -> None:
        summary = self.cards("list", "--ruling", "2")[0]
        self.assertEqual(summary, {"letter": "B", "type": "ruling", "status": "answered", "section": "open",
                                   "statement": "Use YAML for logs.", "scope": "logs", "tags": ["format"],
                                   "changed_at": "2026-12-11T10:00:00Z", "quote": "YAML it is.", "ruling": 2})

    def test_show_by_letter_citation_and_ruling(self) -> None:
        for argv in (("show", "B"), ("show", "ops:2"), ("show", "--ruling", "2")):
            with self.subTest(argv=argv):
                self.assertEqual(self.ok(*argv)["card"]["statement"], "Use YAML for logs.")

    def test_check_reports_a_ruling_card_as_resolved(self) -> None:
        self.assertEqual(self.run_cli("check", "B")[0], 3)


class RulingExportTests(LogTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.ok("init", "--log-id", "ops")

    def test_rulings_export_mixes_both_kinds_in_ruling_number_order(self) -> None:
        self.ok(*RULING, "--scope", "logs", "--tag", "format")
        self.add()
        self.ok("answer", "B", "--option", "A")
        code, out, err = self.run_cli("export", "--rulings")
        self.assertEqual(code, 0, err)
        self.assertLess(out.index("`ops:1`"), out.index("`ops:2`"))
        self.assertIn("- Statement: Use YAML for logs.", out)
        self.assertIn("- Scope: logs", out)
        self.assertIn("- Tags: format", out)
        self.assertIn("- Question: Which way?", out)

    def test_rulings_export_skips_superseded_cards_and_refuses_an_empty_log(self) -> None:
        self.fails("export", "--rulings", message="No rulings")
        self.ok(*RULING)
        self.ok("add", "New.", "--type", "ruling", "--evidence", "e", "--evidence-where", "w", "--supersedes", "A")
        out = self.run_cli("export", "--rulings")[1]
        self.assertNotIn("Use YAML", out)
        self.assertIn("New.", out)

    def test_export_needs_exactly_one_of_session_and_rulings(self) -> None:
        self.usage_fails("export", code=2, message="--session")
        self.usage_fails("export", "--rulings", "--session", "s", code=2, message="not allowed")


class RepeatedRulingTests(LogTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.ok("init", "--log-id", "ops")
        self.add()
        self.ok("answer", "A", "--option", "A")

    def test_an_unrelated_repeat_in_one_card_is_caught_but_an_append_chain_is_not(self) -> None:
        follow = ("--evidence-where", "w", "--evidence-when", "2026-12-11T09:59:30Z")
        self.ok("answer", "A", "--append", "One.", *follow)
        self.ok("answer", "A", "--append", "Two.", *follow)
        store.validate(self.data())
        data = self.data()
        data["meta"]["last_ruling"] = 2
        data["open"][0]["revisions"][1]["ruling"] = 2
        with self.assertRaisesRegex(Exception, "repeats ruling 1"):
            store.validate(data)

    def test_a_run_of_equal_numbers_may_sit_anywhere_in_the_card(self) -> None:
        follow = ("--evidence-where", "w", "--evidence-when", "2026-12-11T09:59:30Z")
        self.ok("answer", "A", "--append", "One.", *follow)
        self.ok("answer", "A", "--option", "B", "--evidence", "B.", "--revise", *follow)
        store.validate(self.data())


class RulingAppendTests(LogTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.ok("init", "--log-id", "ops")
        self.ok(*RULING)

    def append(self, text: str = "Also for exports.", *extra: str) -> object:
        return self.ok("answer", "A", "--append", text, "--evidence-where", "chat", "--evidence-when",
                       "2026-12-11T09:59:30Z", *extra)

    def test_append_extends_the_statement_and_keeps_the_ruling_id(self) -> None:
        self.assertEqual(self.append(), {"letter": "A", "status": "answered", "ruling": 1, "revisions": 1})
        card = self.data()["open"][0]
        self.assertEqual(card["statement"], "Use YAML for logs.\nAlso for exports.")
        self.assertEqual(card["ruling"], 1)
        self.assertEqual([entry["quote"] for entry in card["evidence"]], ["YAML it is.", "Also for exports."])
        self.assertEqual(card["evidence"][1]["where"], "chat")
        self.assertEqual(self.data()["meta"]["last_ruling"], 1)

    def test_old_values_are_kept_in_revisions_in_order(self) -> None:
        self.append("One.")
        self.append("Two.")
        card = self.data()["open"][0]
        self.assertEqual([entry["statement"] for entry in card["revisions"]],
                         ["Use YAML for logs.", "Use YAML for logs.\nOne."])
        self.assertEqual([len(entry["evidence"]) for entry in card["revisions"]], [1, 2])
        self.assertEqual({entry["ruling"] for entry in card["revisions"]}, {1})
        self.assertEqual(self.ok("show", "--ruling", "1")["card"]["letter"], "A")

    def test_each_revision_records_when_and_by_whom_it_was_replaced(self) -> None:
        self.ok("answer", "A", "--append", "One.", "--evidence-where", "w", "--evidence-when",
                "2026-12-11T09:59:30Z", now=NOW + timedelta(hours=1))
        self.append("Two.")
        first, second = self.data()["open"][0]["revisions"]
        self.assertEqual((first["at"], second["at"]), ("2026-12-11T11:00:00Z", "2026-12-11T10:00:00Z"))
        for entry in (first, second):
            self.assertIn("pane", entry["recorded_by"])

    def test_changed_at_follows_the_latest_append_so_since_finds_it(self) -> None:
        later = NOW + timedelta(hours=1)
        self.assertEqual(self.cards("list", "--status", "answered")[0]["changed_at"], "2026-12-11T10:00:00Z")
        self.ok("answer", "A", "--append", "One.", "--evidence-where", "w", "--evidence-when",
                "2026-12-11T09:59:30Z", now=later)
        summary = self.cards("list", "--status", "answered", "--since", "2026-12-11T10:30:00Z", now=later)
        self.assertEqual([(card["letter"], card["changed_at"]) for card in summary], [("A", "2026-12-11T11:00:00Z")])

    def test_option_by_and_record_are_refused_without_writing(self) -> None:
        before = self.path.read_text(encoding="utf-8")
        for flag, value in (("--option", "A"), ("--by", "me"), ("--record", "r")):
            with self.subTest(flag=flag):
                self.arg_fails("answer", "A", "--append", "x", flag, value, "--evidence-where", "w", message=flag)
        self.assertEqual(self.path.read_text(encoding="utf-8"), before)

    def test_a_future_evidence_time_is_refused(self) -> None:
        self.arg_fails("answer", "A", "--append", "x", "--evidence-when", "2027-01-01T00:00:00Z",
                       "--evidence-where", "w", message="future")

    def test_a_superseded_ruling_card_is_refused(self) -> None:
        self.ok("add", "New.", "--type", "ruling", "--evidence", "e", "--evidence-where", "w", "--supersedes", "A")
        self.fails("answer", "A", "--append", "x", "--evidence-where", "w",
                   "--evidence-when", "2026-12-11T09:59:30Z", message="Card A is superseded, not answered")

    def test_search_finds_every_evidence_quote_and_list_shows_the_first(self) -> None:
        self.append("Findable words.")
        found = self.cards("list", "--status", "answered", "--search", "Findable")
        self.assertEqual([card["letter"] for card in found], ["A"])
        self.assertEqual(self.cards("list", "--ruling", "1")[0]["quote"], "YAML it is.")

    def test_export_lists_every_evidence_entry(self) -> None:
        self.append()
        out = self.run_cli("export", "--rulings")[1]
        self.assertIn('"YAML it is."', out)
        self.assertIn('"Also for exports."', out)
        self.assertEqual(out.count("- Evidence, given in"), 2)

    def test_an_old_single_mapping_evidence_is_repaired_to_a_list(self) -> None:
        data = yaml_lite.load(self.path)
        data["open"][0]["evidence"] = dict(data["open"][0]["evidence"][0])
        self.path.write_text(yaml_lite.dumps(data), encoding="utf-8")
        code, _, err = self.run_cli("answer", "A", "--append", "More.", "--evidence-where", "w",
                                    "--evidence-when", "2026-12-11T09:59:30Z")
        self.assertEqual(code, 0, err)
        self.assertIn("read the evidence of ruling card A as a one-entry list", err)
        card = self.data()["open"][0]
        self.assertEqual([entry["quote"] for entry in card["evidence"]], ["YAML it is.", "More."])

    def test_an_old_mapping_in_a_ruling_revision_is_repaired_to_a_list(self) -> None:
        self.append()
        data = yaml_lite.load(self.path)
        revision = data["open"][0]["revisions"][0]
        revision["evidence"] = dict(revision["evidence"][0])
        self.path.write_text(yaml_lite.dumps(data), encoding="utf-8")
        code, _, err = self.run_cli("show", "A")
        self.assertEqual(code, 0, err)
        self.assertIn("read the evidence of a revision in ruling card A as a one-entry list", err)


class RulingCheckTests(LogTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.ok("init", "--log-id", "ops")
        self.ok(*RULING)

    def broken(self, **changes: object) -> dict:
        data = self.data()
        card = data["open"][0]
        for name, value in changes.items():
            if value is None:
                del card[name]
            else:
                card[name] = value
        return data

    def test_a_valid_ruling_card_passes(self) -> None:
        store.validate(self.data())

    def test_invalid_ruling_cards_are_refused(self) -> None:
        extra_options = [{"id": "A", "text": "x"}]
        cases = {
            "no statement": {"statement": None},
            "no ruling number": {"ruling": None},
            "empty quote": {"evidence": [{"quote": "", "where": "w", "when": "2026-12-11T09:59:00Z"}]},
            "empty evidence list": {"evidence": []},
            "evidence mapping": {"evidence": EVIDENCE_BLOCK},
            "no evidence": {"evidence": None},
            "open status": {"status": "open"},
            "withdrawn status": {"status": "withdrawn", "closed": {"reason": "r", "at": "2026-12-11T10:00:00Z"}},
            "question": {"question": "Q?"},
            "options": {"options": extra_options},
            "recommendation": {"recommendation": {"option": "A", "reason": "r"}},
            "answer": {"answer": {"note": "n", "evidence": [EVIDENCE_BLOCK], "recorded_by": {"pane": "p"},
                                  "at": "2026-12-11T10:00:00Z"}},
            "duplicate tags": {"tags": ["a", "a"]},
        }
        for name, changes in cases.items():
            with self.subTest(name=name), self.assertRaises(Exception):
                store.validate(self.broken(**changes))

    def test_a_silent_default_is_refused(self) -> None:
        with self.assertRaises(Exception):
            store.validate(self.broken(silent_default={"text": "d"}))

    def test_two_answered_ruling_cards_may_not_share_a_key(self) -> None:
        data = self.broken(key="k")
        data["open"].append({**data["open"][0], "letter": "B", "ruling": 2})
        data["meta"]["last_ruling"] = 2
        with self.assertRaises(Exception):
            store.validate(data)
        data["open"][1]["status"] = "superseded"
        data["open"][1]["closed"] = {"reason": "r", "superseded_by": "A", "at": "2026-12-11T10:00:00Z"}
        store.validate(data)

    def test_an_answered_ruling_and_an_open_card_may_not_share_a_key(self) -> None:
        self.add()
        data = self.broken(key="k")
        data["open"][1]["key"] = "k"
        with self.assertRaises(Exception):
            store.validate(data)

    def test_ruling_fields_are_refused_on_other_types(self) -> None:
        self.add()
        data = self.data()
        data["open"][1]["statement"] = "x"
        with self.assertRaises(Exception):
            store.validate(data)

    def test_duplicate_ruling_numbers_are_refused(self) -> None:
        data = self.data()
        data["open"].append({**data["open"][0], "letter": "B"})
        with self.assertRaises(Exception):
            store.validate(data)

    def test_text_round_trips_through_yaml(self) -> None:
        self.assertEqual(yaml_lite.loads(self.path.read_text(encoding="utf-8"))["open"][0]["ruling"], 1)


if __name__ == "__main__":
    unittest.main()
