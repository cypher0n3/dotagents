#!/usr/bin/env python3
"""Offline tests for decision-log option references (docs/specs/decision-log.md, Option References)."""

from __future__ import annotations

import importlib
import unittest

from decision_log_test_support import EVIDENCE, LogTestCase, yaml_lite

option_refs = importlib.import_module("decision_log_lib.option_refs")
errors = importlib.import_module("decision_log_lib.errors")

OPTIONS = [{"id": "A", "text": "Use Postgres"}, {"id": "B", "text": "Use SQLite"}]


class ParseReferenceTests(unittest.TestCase):
    def test_letters_prefixes_and_texts(self) -> None:
        for given, expected in (("B", ("B", "")), ("b", ("B", "")), (" b ", ("B", "")), ("(b)", ("B", "")),
                                ("b)", ("B", "")), ("b.", ("B", "")), ("b:", ("B", "")), ("b-", ("B", "")),
                                ("option b", ("B", "")), ("Option B)", ("B", "")), ("option (c)", ("C", "")),
                                ("A) Use SQLite", (None, "Use SQLite")), ("(a) x y", (None, "x y")),
                                ("(b)foo", (None, "foo")),
                                ("option b: Use it", (None, "Use it")), ("B-tree", (None, "B-tree")),
                                ("Bob", (None, "Bob")), ("option about", (None, "option about")),
                                ("AA", (None, "AA")), ("é", (None, "é"))):
            with self.subTest(given=given):
                self.assertEqual(option_refs.parse_reference(given), expected)


class ResolveTests(unittest.TestCase):
    def resolve(self, value: str, options: list | None = None) -> tuple[str | None, list[str]]:
        notes: list[str] = []
        return option_refs.resolve(OPTIONS if options is None else options, value, "--option", notes), notes

    def test_each_resolution_step(self) -> None:
        for given, found in (("A", "A"), ("b", "B"), ("option b", "B"), ("use sqlite ", "B"), ("A) use sqlite", "B"),
                             ("postgres", None), ("Use Postgress", None), ("MySQL", None)):
            with self.subTest(given=given):
                self.assertEqual(self.resolve(given)[0], found)

    def test_a_fix_is_noted_and_an_exact_letter_is_not(self) -> None:
        self.assertEqual(self.resolve("A"), ("A", []))
        self.assertEqual(self.resolve("use SQLite"), ("B", ["read use SQLite as option B"]))

    def test_a_letter_the_card_lacks_lists_the_options(self) -> None:
        for given, options, listed in (("C", OPTIONS, "A (Use Postgres), B (Use SQLite)"), ("(a)", [], "none")):
            with self.subTest(given=given):
                with self.assertRaises(errors.ArgumentError) as caught:
                    self.resolve(given, options)
                self.assertEqual(str(caught.exception),
                                 f"argument --option: {given!r} names none of the card's options; options are {listed}")
                self.assertEqual(caught.exception.fix, ("--option", "A") if options else None)

    def test_equal_texts_are_ambiguous_and_name_the_candidates(self) -> None:
        with self.assertRaises(errors.ArgumentError) as caught:
            self.resolve("xy", [{"id": "A", "text": "xy"}, {"id": "B", "text": "XY "}])
        self.assertEqual(str(caught.exception),
                         "argument --option: invalid option 'xy': it matches A (xy), B (XY ); give one letter")

    def test_only_an_equal_text_names_an_option(self) -> None:
        for given, text in (("node", "Use node"), ("no", "Use node"), ("use", "Use node"),
                            ("Postgress 15", "Postgres 15"), ("Postgres 16", "Postgres 15")):
            with self.subTest(given=given):
                self.assertIsNone(self.resolve(given, [{"id": "A", "text": text}])[0])


class CleanTextsTests(unittest.TestCase):
    def test_prefixes_stripped_and_duplicates_collapsed(self) -> None:
        notes: list[str] = []
        texts = option_refs.clean_texts(["A) Left", "b. Right", "B-tree", "left", "(c)"], notes)
        self.assertEqual(texts, ["Left", "Right", "B-tree", "(c)"])
        self.assertEqual(notes, ["read option A) Left as Left", "read option b. Right as Right",
                                 "collapsed option left into Left"])


class AnswerOptionTests(LogTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.ok("init")
        self.ok("add", "Which store?", "--option", "Use Postgres", "--option", "Use SQLite", "--recommend", "A",
                "--reason", "r", "--default", "d")

    def answer(self, *argv: str) -> tuple[dict, str]:
        code, _, err = self.run_cli("answer", "A", *argv, *EVIDENCE)
        self.assertEqual(code, 0, err)
        return self.data()["open"][0], err

    def test_stray_option_positional_shows_option_in_example(self) -> None:
        err = self.usage_fails("answer", "A", "B", code=2, message="unrecognized arguments: B")
        self.assertIn("Example: decision_log.py answer A --option B --evidence", err)
        err = self.usage_fails("answer", "A", "Use", "node", code=2, message="unrecognized arguments: Use node")
        self.assertIn("Example: decision_log.py answer A --option 'Use node' --evidence", err)

    def test_text_resolves_with_a_note(self) -> None:
        card, err = self.answer("--option", "B) use sqlite")
        self.assertEqual(card["answer"]["option"], "B")
        self.assertIn("Note: read B) use sqlite as option B\n", err)
        self.assertNotIn("option_history", card)

    def test_near_misses_become_new_options(self) -> None:
        card, err = self.answer("--option", "Use Postgress")
        self.assertEqual((card["options"][2], card["answer"]["option"]), ({"id": "C", "text": "Use Postgress"}, "C"))
        card, _ = self.answer("--option", "Use Postgres 16", "--revise")
        self.assertEqual((card["options"][3], card["answer"]["option"]), ({"id": "D", "text": "Use Postgres 16"}, "D"))

    def test_a_letter_the_card_lacks_is_a_usage_error(self) -> None:
        for letter in ("C", "f", "option d"):
            with self.subTest(letter=letter):
                err = self.arg_fails("answer", "A", "--option", letter, "--note", "n", *EVIDENCE,
                                     message=f"argument --option: {letter!r} names none of the card's options; "
                                             "options are A (Use Postgres), B (Use SQLite)")
                self.assertIn(" --option A ", err)
                self.assertEqual(len(self.data()["open"][0]["options"]), 2)

    def test_unmatched_text_is_added_after_its_prefix(self) -> None:
        card, err = self.answer("--option", "option d: MySQL", "--note", "n")
        self.assertEqual(card["options"][2], {"id": "C", "text": "MySQL"})
        self.assertIn("Note: added option C: MySQL\n", err)
        card, _ = self.answer("--option", "Redis", "--option-text", "Use Redis", "--revise")
        self.assertEqual(card["options"][3], {"id": "D", "text": "Use Redis"})

    def test_option_text_alone_adds_an_option(self) -> None:
        card, err = self.answer("--option-text", "Files")
        self.assertEqual((card["options"][2], card["answer"]["option"]), ({"id": "C", "text": "Files"}, "C"))
        self.assertIn("Note: added option C: Files\n", err)
        self.assertEqual(card["option_history"][0],
                         {"at": "2026-12-11T10:00:00Z", "options": OPTIONS, "given": "Files"})

    def test_option_text_matching_the_resolved_option_is_accepted(self) -> None:
        card, err = self.answer("--option", "B", "--option-text", " use sqlite")
        self.assertEqual((card["answer"]["option"], len(card["options"])), ("B", 2))
        self.assertNotIn("Note:", err.replace("Note: defaulted", ""))

    def test_option_text_differing_from_the_resolved_option_is_ambiguous(self) -> None:
        err = self.arg_fails("answer", "A", "--option", "B", "--option-text", "Files", *EVIDENCE,
                             message="invalid 'Files': --option names option B (Use SQLite); answer it with "
                                     "--option B alone, or add the new option with --option-text Files alone")
        self.assertIn("--option-text <OPTION_TEXT>", err)

    def test_option_history_keeps_the_options_before_and_the_exact_input(self) -> None:
        self.answer("--option", " Files ")
        card, _ = self.answer("--option-text", "Redis", "--revise")
        self.assertEqual(card["option_history"], [
            {"at": "2026-12-11T10:00:00Z", "options": OPTIONS, "given": " Files "},
            {"at": "2026-12-11T10:00:00Z", "options": [*OPTIONS, {"id": "C", "text": "Files"}], "given": "Redis"}])
        self.assertEqual(card["answer"]["option"], "D")
        self.assertEqual(list(card).index("option_history"), list(card).index("options") + 1)

    def test_a_card_holding_twenty_six_options_refuses_an_addition(self) -> None:
        options = [arg for i in range(26) for arg in ("--option", f"o{i}")]
        self.ok("add", "Q", *options, "--recommend", "A", "--reason", "r", "--default", "d")
        self.arg_fails("answer", "B", "--option", "new", *EVIDENCE, message="already holds 26 options")


class QuestionWithoutOptionsTests(LogTestCase):
    def test_option_text_adds_option_a_and_a_letter_is_refused(self) -> None:
        self.ok("init")
        self.ok("add", "Q?", "--type", "question", "--owner", "o", "--context", "c")
        self.arg_fails("answer", "A", "--option", "A", *EVIDENCE,
                       message="'A' names none of the card's options; options are none")
        code, _, err = self.run_cli("answer", "A", "--option-text", "Yes", *EVIDENCE)
        self.assertEqual(code, 0, err)
        card = self.data()["open"][0]
        self.assertEqual((card["options"], card["answer"]["option"]), ([{"id": "A", "text": "Yes"}], "A"))
        self.assertEqual(card["option_history"], [{"at": "2026-12-11T10:00:00Z", "options": [], "given": "Yes"}])


class RetriedAddTests(LogTestCase):
    BASE = ("--recommend", "A", "--reason", "r", "--default", "d")

    def setUp(self) -> None:
        super().setUp()
        self.ok("init")
        self.ok("add", "Q", "--option", "x", "--option", "y", *self.BASE)

    def test_a_repeat_returns_the_open_card_and_writes_nothing(self) -> None:
        before = self.path.read_bytes()
        code, out, err = self.run_cli("add", "Q", "--option", "A) x", "--option", "y", *self.BASE)
        self.assertEqual(code, 0, err)
        self.assertEqual((yaml_lite.loads(out)["letter"], yaml_lite.loads(out)["created"]), ("A", False))
        self.assertIn("Note: returned the existing card, which already holds this request\n", err)
        self.assertEqual(self.path.read_bytes(), before)

    def test_a_different_request_or_a_resolved_card_opens_a_new_card(self) -> None:
        for argv in (("Q", "--option", "y", "--option", "x"), ("Q2", "--option", "x", "--option", "y"),
                     ("Q", "--type", "question", "--owner", "o", "--context", "c", "--option", "x", "--option", "y",
                      "--recommend", "A", "--reason", "r")):
            with self.subTest(argv=argv):
                base = () if "question" in argv else self.BASE
                self.assertTrue(self.ok("add", *argv, *base)["created"])
        self.ok("answer", "A", "--option", "A", *EVIDENCE)
        self.assertEqual(self.ok("add", "Q", "--option", "x", "--option", "y", *self.BASE)["created"], True)


class AddOptionTests(LogTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.ok("init")

    def test_prefixes_stripped_duplicates_collapsed_and_recommend_resolved(self) -> None:
        code, _, err = self.run_cli("add", "Q", "--option", "A) Left", "--option", "B-tree", "--option", " left ",
                                    "--recommend", "b-tree", "--reason", "r", "--default", "d")
        self.assertEqual(code, 0, err)
        card = self.data()["open"][0]
        self.assertEqual(card["options"], [{"id": "A", "text": "Left"}, {"id": "B", "text": "B-tree"}])
        self.assertEqual(card["recommendation"]["option"], "B")
        self.assertEqual(err, "Note: read option A) Left as Left\nNote: collapsed option  left  into Left\n"
                              "Note: read b-tree as option B\n")

    def test_collapse_counts_before_the_option_rules(self) -> None:
        self.arg_fails("add", "Q", "--option", "x", "--option", "X", "--recommend", "A", "--reason", "r",
                       "--default", "d", message="at least two --option")

    def test_unresolved_recommendation_is_refused(self) -> None:
        err = self.arg_fails("add", "Q", "--option", "x1", "--option", "y1", "--recommend", "zebra", "--reason", "r",
                             "--default", "d", message="argument --recommend: 'zebra' names none of the card's "
                                                       "options; options are A (x1), B (y1)")
        self.assertIn(" --recommend A ", err)

    def test_near_miss_recommendation_is_refused(self) -> None:
        for given in ("Postgress 15", "Postgres 16"):
            with self.subTest(given=given):
                self.arg_fails("add", "Q", "--option", "Postgres 15", "--option", "Other", "--recommend", given,
                               "--reason", "r", "--default", "d",
                               message=f"{given!r} names none of the card's options; "
                                       "options are A (Postgres 15), B (Other)")

    def test_promote_cleans_its_options(self) -> None:
        self.ok("add", "Q", "--type", "question", "--owner", "o", "--context", "c")
        code, _, err = self.run_cli("promote", "A", "--option", "(a) Up", "--option", "b: Down", "--recommend",
                                    "down", "--reason", "r", "--default", "d")
        self.assertEqual(code, 0, err)
        card = self.data()["open"][0]
        self.assertEqual(card["options"], [{"id": "A", "text": "Up"}, {"id": "B", "text": "Down"}])
        self.assertEqual(card["recommendation"]["option"], "B")


if __name__ == "__main__":
    unittest.main()
