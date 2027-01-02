#!/usr/bin/env python3
"""Offline tests for decision-log question cards, sessions, promotion, answer revisions, and export."""

from __future__ import annotations

import unittest
from datetime import timedelta

from decision_log_test_support import NOW, LogTestCase, yaml_lite

OPERATOR = ("--evidence", "Use B. It is simpler.", "--evidence-where", "grill-me session",
            "--evidence-when", "2026-12-11T09:59:00Z")


class QuestionCase(LogTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.ok("init", "--log-id", "ops")

    def question(self, text: str = "Which store?", *extra: str) -> dict:
        """Add a question owned by the operator with context; return the add result."""
        return self.ok("add", text, "--type", "question", "--owner", "operator", "--context", "We need one.",
                       *extra)

    def card(self, letter: str) -> dict:
        return self.ok("show", letter)["card"]


class AddQuestionTests(QuestionCase):
    def test_question_needs_no_options_and_writes_its_fields(self) -> None:
        self.assertEqual(self.question("Q?", "--blocks", "t1"), {"letter": "A", "created": True})
        card = self.data()["open"][0]
        self.assertEqual(list(card), ["letter", "type", "question", "context", "owner", "status", "blocks",
                                      "created"])
        self.assertEqual((card["type"], card["owner"], card["context"]), ("question", "operator", "We need one."))

    def test_question_may_carry_options_and_a_recommendation(self) -> None:
        self.question("Q?", "--option", "Files", "--option", "SQLite", "--recommend", "B", "--reason", "Queries.")
        card = self.card("A")
        self.assertEqual([o["id"] for o in card["options"]], ["A", "B"])
        self.assertEqual(card["recommendation"], {"option": "B", "reason": "Queries."})

    def test_question_errors(self) -> None:
        err = self.usage_fails("add", "Q?", "--type", "question", "--owner", "operator", code=1,
                               message="the following arguments are required: --context")
        self.assertIn("--context <CONTEXT>", err)
        self.usage_fails("add", "Q?", "--type", "question", "--context", "c", code=1,
                         message="the following arguments are required: --owner")
        self.arg_fails("add", "Q?", "--type", "question", "--owner", "research", "--context", "c", "--default", "d",
                       message="no silent default")
        self.arg_fails("add", "Q?", "--type", "question", "--owner", "o", "--context", "c", "--option", "a",
                       "--option", "b", "--recommend", "A", message="go together")
        self.arg_fails("add", "Q?", "--type", "question", "--owner", "o", "--context", "c", "--recommend", "A",
                       "--reason", "r", message="names none of the card's options")
        self.arg_fails("add", "Q?", "--option", "a", "--option", "b", "--recommend", "A", "--reason", "r",
                       "--default", "d", "--deadline", "1h", "--type", "question", "--owner", "o", "--context", "c",
                       message="no silent default")
        self.arg_fails("add", "Q?", "--type", "question", "--owner", "o", "--context", "c", "--deadline", "1h",
                       message="--deadline needs --default")

    def test_check_uses_the_same_exit_codes(self) -> None:
        self.question()
        self.assertEqual(self.run_cli("check", "A")[0], 0)
        self.ok("close", "A", "--reason", "moot")
        self.assertEqual(self.run_cli("check", "A")[0], 3)
        self.assertEqual(self.run_cli("check", "B")[0], 4)


class SessionTests(QuestionCase):
    def test_ask_labels_sub_questions_and_follow_ups(self) -> None:
        self.assertEqual(self.question("One?", "--session", "s1")["ask"], "Q1")
        self.assertEqual(self.question("Two?", "--session", "s1")["ask"], "Q2")
        self.assertEqual(self.question("Elsewhere?", "--session", "s2")["ask"], "Q1")
        self.assertEqual(self.question("One, part a?", "--parent", "A")["ask"], "Q1a")
        self.assertEqual(self.question("One, part b?", "--parent", "ops:A", "--session", "s1")["ask"], "Q1b")
        self.assertEqual(self.question("Three?", "--session", "s1", "--follows", "B")["ask"], "Q3")
        card = self.card("F")
        self.assertEqual((card["session"], card["follows"]), ("s1", "B"))
        self.assertEqual((self.card("D")["parent"], self.card("D")["session"]), ("A", "s1"))
        self.assertNotIn("parent", self.card("A"))

    def test_follow_up_outside_a_session(self) -> None:
        self.question()
        self.question("Then?", "--follows", "A")
        card = self.card("B")
        self.assertEqual(card["follows"], "A")
        self.assertNotIn("ask", card)

    def test_placement_errors(self) -> None:
        self.question("Loose?")
        self.question("One?", "--session", "s1")
        self.question("Part?", "--parent", "B")
        self.fails("add", "x", "--type", "question", "--owner", "o", "--context", "c", "--parent", "A",
                   message="not a top-level card of a session")
        self.fails("add", "x", "--type", "question", "--owner", "o", "--context", "c", "--parent", "C",
                   message="not a top-level card of a session")
        self.fails("add", "x", "--type", "question", "--owner", "o", "--context", "c", "--parent", "B",
                   "--session", "s2", message="in session 's1', not 's2'")
        self.fails("add", "x", "--type", "question", "--owner", "o", "--context", "c", "--follows", "Q",
                   message="No card with letter Q")

    def test_twenty_six_sub_questions_at_most(self) -> None:
        self.question("Parent?", "--session", "s")
        for index in range(26):
            self.question(f"Sub {index}?", "--parent", "A")
        self.assertEqual(self.card("AA")["ask"], "Q1z")
        self.fails("add", "x", "--type", "question", "--owner", "o", "--context", "c", "--parent", "A",
                   message="already has 26 sub-questions")


class ListTests(QuestionCase):
    def setUp(self) -> None:
        super().setUp()
        self.question("One?", "--session", "s1")
        self.add("A decision?", "--session", "s1")
        self.question("One, part a?", "--parent", "A")
        self.question("Unrelated?")

    def test_list_by_type(self) -> None:
        questions = self.cards("list", "--type", "question")
        self.assertEqual([c["letter"] for c in questions], ["A", "D"])
        self.assertEqual([c["letter"] for c in questions[0]["subquestions"]], ["C"])
        self.assertEqual([c["letter"] for c in self.cards("list", "--type", "decision")], ["B"])

    def test_list_by_session_nests_sub_questions_in_ask_order(self) -> None:
        self.ok("answer", "A", "--note", "Files.", *OPERATOR, "--operator")
        self.ok("archive", "A")
        listed = self.cards("list", "--session", "s1", "--status", "all")
        self.assertEqual([(c["letter"], c["ask"]) for c in listed], [("A", "Q1"), ("B", "Q2")])
        self.assertEqual(listed[0]["section"], "answered")
        self.assertEqual([(c["letter"], c["ask"]) for c in listed[0]["subquestions"]], [("C", "Q1a")])
        self.assertEqual(listed[0]["owner"], "operator")
        self.assertEqual((listed[0]["ruling"], listed[0]["quote"]), (1, "Use B. It is simpler."))

    def test_sub_question_without_its_parent_is_listed_flat(self) -> None:
        self.ok("close", "A", "--reason", "moot")
        self.assertEqual([c["letter"] for c in self.cards("list", "--session", "s1", "--status", "open")], ["C", "B"])

    def test_search_reads_context(self) -> None:
        self.assertEqual([c["letter"] for c in self.cards("list", "--search", "need one", "--type", "question",
                                                          "--session", "s1")], ["A"])
        self.assertEqual(self.cards("list", "--search", "no such context"), [])


class PromoteTests(QuestionCase):
    def test_promote_keeps_options_and_recommendation(self) -> None:
        self.question("Q?", "--option", "a", "--option", "b", "--recommend", "B", "--reason", "r",
                      "--session", "s")
        self.assertEqual(self.ok("promote", "A", "--default", "Use b.", "--deadline", "1h"),
                         {"letter": "A", "type": "decision"})
        card = self.data()["open"][0]
        self.assertEqual(list(card), ["letter", "type", "session", "ask", "question", "context", "owner", "options",
                                      "recommendation", "silent_default", "status", "created"])
        self.assertEqual(card["silent_default"], {"text": "Use b.", "deadline": "2026-12-11T11:00:00Z"})
        self.assertEqual(card["recommendation"]["option"], "B")

    def test_promote_supplies_or_replaces_choices(self) -> None:
        self.question()
        self.ok("promote", "A", "--option", "x", "--option", "y", "--recommend", "A", "--reason", "r",
                "--default", "d")
        self.assertEqual([o["text"] for o in self.card("A")["options"]], ["x", "y"])

    def test_promote_errors(self) -> None:
        self.question()
        self.arg_fails("promote", "A", "--default", "d", message="A decision needs")
        self.arg_fails("promote", "A", "--option", "x", "--option", "y", "--recommend", "A", "--reason", "r",
                       message="A decision needs")
        self.question("Q?", "--option", "a", "--option", "b", "--recommend", "B", "--reason", "r")
        self.arg_fails("promote", "B", "--option", "x", "--option", "y", "--default", "d", message="A decision needs")
        self.add()
        self.fails("promote", "C", "--default", "d", message="already a decision")
        self.ok("close", "A", "--reason", "moot")
        self.fails("promote", "A", "--default", "d", message="is withdrawn, not open")


class AnswerTests(QuestionCase):
    def test_question_answer_takes_a_ruling_only_from_the_operator(self) -> None:
        self.question("Agent?")
        self.question("Operator?")
        self.assertEqual(self.ok("answer", "A", "--note", "Found it in the docs.", "--by", "research"),
                         {"letter": "A", "status": "answered"})
        self.assertEqual(self.ok("answer", "B", "--note", "B.", *OPERATOR, "--operator"),
                         {"letter": "B", "status": "answered", "ruling": 1})
        self.assertNotIn("ruling", self.card("A")["answer"])
        self.assertEqual(self.data()["meta"]["last_ruling"], 1)

    def test_decision_answer_always_takes_a_ruling(self) -> None:
        self.add()
        self.assertEqual(self.ok("answer", "A", "--option", "B", "--operator")["ruling"], 1)

    def test_question_option_must_exist(self) -> None:
        self.question()
        self.arg_fails("answer", "A", "--option", "A", message="'A' names none of the card's options")

    def test_revise_keeps_the_full_history(self) -> None:
        self.add()
        self.ok("answer", "A", "--option", "A")
        later = NOW + timedelta(hours=1)
        result = self.ok("answer", "A", "--option", "B", "--revise", *OPERATOR, now=later)
        self.assertEqual(result, {"letter": "A", "status": "answered", "ruling": 2, "revisions": 1})
        self.ok("answer", "A", "--note", "Back to A.", "--revise", now=later + timedelta(hours=1))
        card = self.card("A")
        self.assertEqual([r["ruling"] for r in card["revisions"]], [1, 2])
        self.assertEqual(card["revisions"][1]["evidence"][0]["quote"], "Use B. It is simpler.")
        self.assertEqual(card["answer"]["ruling"], 3)
        self.assertEqual(list(card)[-2:], ["answer", "revisions"])
        self.assertEqual(self.ok("show", "--ruling", "1")["card"]["letter"], "A")
        self.assertEqual([c["letter"] for c in self.cards("list", "--status", "all", "--ruling", "2")], ["A"])

    def test_revise_errors(self) -> None:
        self.add()
        self.fails("answer", "A", "--option", "A", "--revise", message="--revise needs an answered card")
        self.ok("close", "A", "--reason", "moot")
        self.fails("answer", "A", "--option", "A", message="is withdrawn, not open")


class ExportTests(QuestionCase):
    def build_session(self) -> None:
        self.add("Which store? Pick one now.", "--session", "s1", "--owner", "operator")
        self.question("Where does it live?", "--parent", "A", "--option", "Home", "--option", "Work",
                      "--recommend", "A", "--reason", "Closer.")
        self.question("Any limits?", "--session", "s1", "--follows", "A")
        self.ok("answer", "A", "--option", "A")
        self.ok("answer", "A", "--option", "B", "--note", "Changed my mind.", "--revise", *OPERATOR)
        self.ok("answer", "B", "--option", "B", "--by", "captain", "--evidence", "It says work.", "--evidence-where",
                "README", "--evidence-when", "2026-12-11T09:00:00Z")

    def test_export_markdown(self) -> None:
        self.build_session()
        code, out, err = self.run_cli("export", "--session", "s1")
        self.assertEqual(code, 0, err)
        self.assertEqual(out, EXPECTED_EXPORT)
        self.assertEqual(self.run_cli("export", "--session", "s1", "--format", "markdown")[1], out)

    def test_export_unknown_session(self) -> None:
        self.fails("export", "--session", "none", message="No cards in session 'none'")

    def test_closed_card_shows_its_reason(self) -> None:
        self.question("Q?", "--session", "s")
        self.ok("close", "A", "--reason", "Moot now. Dropped.")
        out = self.run_cli("export", "--session", "s")[1]
        self.assertIn("- Closed: Moot now.\n  Dropped.\n", out)


EXPECTED_EXPORT = """## Resolved Questions

The questions of session `s1` in decision log `ops`, in the order they were asked.

### Q1

- Card: `ops:A`, a decision, answered
- Question: Which store?
  Pick one now.
- Owner: operator
- Options:
  - A: Left (recommended)
  - B: Right
- Recommendation: A
  - Shorter.
- Silent default: Go left.
- Decision: B, Right
  - Note: Changed my mind.
  - Ruling: `ops:2`
  - Evidence, given in grill-me session at 2026-12-11T09:59:00Z:
    - "Use B.
      It is simpler."
- Revisions, oldest first:
  - Revision 1: A, Left
    - Ruling: `ops:1`
    - Evidence, given in operator session at 2026-12-11T09:59:00Z:
      - "Go with it."

#### Q1a

- Card: `ops:B`, a question, answered
- Question: Where does it live?
- Context: We need one.
- Owner: operator
- Options:
  - A: Home (recommended)
  - B: Work
- Recommendation: A
  - Closer.
- Answer: B, Work
  - By: captain
  - Evidence, given in README at 2026-12-11T09:00:00Z:
    - "It says work."

### Q2

- Card: `ops:C`, a question, open
- Follows up: Q1 (`ops:A`)
- Question: Any limits?
- Context: We need one.
- Owner: operator
"""


class ValidationTests(QuestionCase):
    def edit(self, change) -> None:
        data = yaml_lite.load(self.path)
        change(data["open"][0])
        self.path.write_text(yaml_lite.dumps(data), encoding="utf-8")

    def test_hand_edits_that_break_type_and_session_rules_are_refused(self) -> None:
        cases = {
            "Question A lacks owner": lambda card: card.pop("owner"),
            "Question A has a silent default": lambda card: card.update(silent_default={"text": "d"}),
            "Decision A lacks options, recommendation, silent_default": lambda card: card.update(type="decision"),
            "ask label exactly when": lambda card: card.update(session="s"),
            "top-level parent card": lambda card: card.update(parent="A"),
            "follows unknown card": lambda card: card.update(follows="Q"),
            "revisions but no answer": lambda card: card.update(revisions=[{
                "note": "n", "evidence": {"quote": "q", "where": "w", "when": "2026-12-11T10:00:00Z"},
                "recorded_by": {"pane": "p"}, "at": "2026-12-11T10:00:00Z"}]),
        }
        for message, change in cases.items():
            with self.subTest(message=message):
                self.path.unlink()
                self.ok("init", "--log-id", "ops")
                self.question()
                self.edit(change)
                self.fails("list", message=message)

    def test_decision_answer_without_a_ruling_is_refused(self) -> None:
        self.add()
        self.ok("answer", "A", "--option", "A")
        self.edit(lambda card: card["answer"].pop("ruling"))
        self.fails("list", message="answer without a ruling number")


if __name__ == "__main__":
    unittest.main()
