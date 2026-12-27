#!/usr/bin/env python3
"""fleet_search.py: ranking, the optional hit limit, -l, -c, and -C (docs/specs/agent-fleet.md)."""

from __future__ import annotations

import unittest

from fleet_search_test_support import SearchWorld


class RankTests(SearchWorld):
    def setUp(self) -> None:
        super().setUp()
        self.root = self.fleet("alpha")
        self.cwd = self.root

    def order(self, *argv: str) -> list[str]:
        return self.ids(self.ok("kiwi", *argv))

    def test_title_beats_description_and_description_beats_body(self) -> None:
        self.day(self.root, "2026-12-17", [{"title": "Notes", "body": "a kiwi in the body"}])
        self.decisions(self.root, [{"letter": "A", "question": "Pick one", "context": "the kiwi context"}])
        self.board(self.root, [{"id": "T1", "title": "Buy a kiwi"}])
        self.assertEqual(self.order(), ["todos:T1", "decision:A", "worklog:2026-12-17@usnyc:1"])

    def test_the_key_and_a_task_id_rank_as_titles(self) -> None:
        self.decisions(self.root, [{"letter": "A", "question": "Pick one", "context": "the kiwi context"},
                                   {"letter": "B", "question": "Other", "key": "kiwi-key"}])
        self.board(self.root, [{"id": "kiwi-task", "title": "Plain"}])
        self.assertEqual(self.order("--source", "decision,todos"), ["decision:B", "todos:kiwi-task", "decision:A"])

    def test_a_question_ranks_with_descriptions_not_titles(self) -> None:
        self.decisions(self.root, [{"letter": "A", "question": "Pick a kiwi"}])
        self.board(self.root, [{"id": "T1", "title": "Plain", "description": "kiwi and kiwi"}])
        self.assertEqual(self.order("--source", "decision,todos"), ["todos:T1", "decision:A"])

    def test_the_best_field_decides_not_the_first(self) -> None:
        self.day(self.root, "2026-12-17", [{"title": "Notes", "body": "kiwi kiwi kiwi kiwi"},
                                           {"title": "A kiwi", "body": "none"}])
        self.assertEqual(self.order(), ["worklog:2026-12-17@usnyc:2", "worklog:2026-12-17@usnyc:1"])

    def test_more_matches_rank_higher_within_a_tier(self) -> None:
        self.day(self.root, "2026-12-17", [{"title": "One", "body": "kiwi"},
                                           {"title": "Three", "body": "kiwi kiwi\nkiwi"},
                                           {"title": "Two", "body": "kiwi kiwi"}])
        self.assertEqual(self.order(), ["worklog:2026-12-17@usnyc:2", "worklog:2026-12-17@usnyc:3",
                                        "worklog:2026-12-17@usnyc:1"])

    def test_open_items_get_a_boost(self) -> None:
        self.decisions(self.root, [{"letter": "A", "question": "kiwi", "created": "2026-12-01T10:00:00Z"}],
                       [{"letter": "B", "question": "kiwi", "status": "answered",
                         "answer": {"at": "2026-12-20T10:00:00Z"}}])
        self.assertEqual(self.order(), ["decision:A", "decision:B"])

    def test_a_boost_is_not_enough_to_beat_a_better_tier(self) -> None:
        self.decisions(self.root, [{"letter": "A", "question": "Pick", "context": "kiwi"}],
                       [{"letter": "B", "question": "Other", "key": "kiwi", "status": "answered",
                         "answer": {"at": "2026-12-20T10:00:00Z"}}])
        self.assertEqual(self.order(), ["decision:B", "decision:A"])

    def test_unread_mail_and_unfinished_tasks_are_open(self) -> None:
        self.message(self.root, "coder", "20261205T100000Z-captain", "kiwi", folder="read", sent="2026-12-09T10:00:00Z")
        self.message(self.root, "coder", "20261201T100000Z-captain", "kiwi", sent="2026-12-01T10:00:00Z")
        self.board(self.root, [{"id": "T1", "title": "kiwi", "status": "done", "created": "2026-12-15T10:00:00Z"},
                               {"id": "T2", "title": "kiwi", "status": "blocked", "created": "2026-12-02T10:00:00Z"}])
        self.assertEqual(self.order("--source", "mail"),
                         ["mail:coder/20261201T100000Z-captain", "mail:coder/20261205T100000Z-captain"])
        self.assertEqual(self.order("--source", "todos"), ["todos:T2", "todos:T1"])

    def test_ties_go_newest_first_and_undated_last(self) -> None:
        self.board(self.root, [{"id": "undated", "title": "kiwi"},
                               {"id": "old", "title": "kiwi", "created": "2026-12-01T10:00:00Z"},
                               {"id": "new", "title": "kiwi", "created": "2026-12-09T10:00:00Z"},
                               {"id": "mid", "title": "kiwi", "created": "2026-12-05T10:00:00Z"}])
        self.assertEqual(self.order(), ["todos:new", "todos:mid", "todos:old", "todos:undated"])

    def test_an_append_makes_a_work_log_entry_newer(self) -> None:
        self.day(self.root, "2026-12-17", [
            {"title": "kiwi first", "appends": [{"at": "2026-12-18T09:00:00-05:00", "kind": "note", "text": "later"}]},
            {"title": "kiwi second"}])
        self.assertEqual(self.order(), ["worklog:2026-12-17@usnyc:1", "worklog:2026-12-17@usnyc:2"])

    def test_inverted_hits_follow_open_then_newest(self) -> None:
        self.board(self.root, [{"id": "done-new", "title": "plain", "status": "done",
                                "created": "2026-12-09T10:00:00Z"},
                               {"id": "open-old", "title": "plain", "created": "2026-12-01T10:00:00Z"},
                               {"id": "hit", "title": "kiwi"}])
        document = self.ok("kiwi", "-v", "--source", "todos")
        self.assertEqual(self.ids(document), ["todos:open-old", "todos:done-new"])
        self.assertNotIn("matched_lines", document["hits"][0])
        self.assertEqual(document["hits"][0]["matches"], 0)


class LimitTests(SearchWorld):
    def setUp(self) -> None:
        super().setUp()
        self.root = self.fleet("alpha")
        self.cwd = self.root
        self.board(self.root, [{"id": f"T{number}", "title": f"kiwi {number}",
                                "created": f"2026-12-{number:02d}T10:00:00Z"} for number in range(1, 6)])
        self.day(self.root, "2026-12-17", [{"title": f"Entry {number}", "body": "kiwi"} for number in range(1, 4)])

    def test_a_limit_keeps_the_best_hits_and_counts_the_ones_left_out(self) -> None:
        document = self.ok("kiwi", "--limit", "6")
        self.assertEqual(len(document["hits"]), 6)
        self.assertEqual(document["omitted"], 2)
        self.assertEqual(document["Summary"], "8 hits; 2 left out by --limit; rerun without it")
        self.assertNotIn("more", document)
        self.assertNotIn("overflow", document)

    def test_a_limit_keeps_rank_order(self) -> None:
        self.assertEqual(self.ids(self.ok("kiwi", "--limit", "2")), ["todos:T5", "todos:T4"])

    def test_there_is_no_default_limit_and_every_hit_comes_with_its_card(self) -> None:
        self.board(self.root, [{"id": f"N{number:03d}", "title": "kiwi"} for number in range(60)])
        document = self.ok("kiwi", "--source", "todos")
        self.assertEqual(len(document["hits"]), 60)
        self.assertTrue(all("card" in hit for hit in document["hits"]))
        self.assertNotIn("omitted", document)
        self.assertEqual(document["Summary"], "60 hits")
        self.assertIsNotNone(self.saved_to, "the cards are over 200 lines, so the output is saved to a file")

    def test_a_limit_at_or_above_the_hit_count_leaves_nothing_out(self) -> None:
        document = self.ok("kiwi", "--limit", "8")
        self.assertEqual((len(document["hits"]), document["Summary"]), (8, "8 hits"))
        self.assertNotIn("omitted", document)

    def test_a_limit_below_one_is_a_usage_error(self) -> None:
        code, _, err = self.search("kiwi", "--limit", "0")
        self.assertEqual(code, 2)
        self.assertIn("invalid positive integer", err)

    def test_a_limit_counts_hits_across_fleets(self) -> None:
        other = self.fleet("beta")
        self.board(other, [{"id": "B1", "title": "kiwi b"}])
        document = self.ok("kiwi", "--all-fleets", "--source", "todos", "--limit", "1")
        self.assertEqual((len(document["hits"]), document["omitted"]), (1, 5))


class ListAndCountTests(SearchWorld):
    def setUp(self) -> None:
        super().setUp()
        self.root = self.fleet("alpha")
        self.cwd = self.root
        self.board(self.root, [{"id": "T1", "title": "kiwi"}, {"id": "T2", "title": "kiwi too"}])
        self.decisions(self.root, [{"letter": "A", "question": "kiwi?"}])
        self.message(self.root, "coder", "20261205T100000Z-captain", "kiwi")

    def test_l_prints_only_source_and_id_best_first(self) -> None:
        document = self.ok("kiwi", "-l")
        self.assertEqual(set(document) - {"Summary"}, {"hits"})
        self.assertEqual(sorted(document["hits"]), ["decision:A", "mail:coder/20261205T100000Z-captain", "todos:T1",
                                                    "todos:T2"])
        self.assertEqual(document["Summary"], "4 hits")

    def test_l_ignores_the_limit_and_names_the_fleet_when_several_are_searched(self) -> None:
        other = self.fleet("beta")
        self.board(other, [{"id": "B1", "title": "kiwi"}])
        document = self.ok("kiwi", "-l", "--limit", "1", "--all-fleets", "--source", "todos")
        self.assertEqual(sorted(document["hits"]), ["alpha/todos:T1", "alpha/todos:T2", "beta/todos:B1"])

    def test_c_prints_the_hits_of_each_selected_source(self) -> None:
        document = self.ok("kiwi", "-c")
        self.assertEqual(document["counts"], {"decision": 1, "worklog": 0, "todos": 2, "mail": 1})
        self.assertNotIn("hits", document)

    def test_c_counts_only_the_selected_sources(self) -> None:
        self.assertEqual(self.ok("kiwi", "-c", "--source", "todos,mail")["counts"], {"todos": 2, "mail": 1})

    def test_c_counts_the_whole_search_not_the_limit(self) -> None:
        self.assertEqual(self.ok("kiwi", "-c", "--limit", "1")["counts"]["todos"], 2)

    def test_l_and_c_cannot_be_combined(self) -> None:
        code, _, err = self.search("kiwi", "-l", "-c")
        self.assertEqual(code, 2)
        self.assertIn("not allowed with", err)


class ContextTests(SearchWorld):
    def setUp(self) -> None:
        super().setUp()
        self.root = self.fleet("alpha")
        self.cwd = self.root
        self.day(self.root, "2026-12-17", [{"title": "Notes", "body": "one\ntwo\nthree kiwi\nfour\nfive"}])

    def lines(self, *argv: str) -> list[str]:
        return self.ok("kiwi", *argv)["hits"][0]["matched_lines"]

    def test_a_matched_line_is_field_number_and_text(self) -> None:
        self.assertEqual(self.lines(), ["body:3: three kiwi"])

    def test_context_lines_are_marked_with_a_dash(self) -> None:
        self.assertEqual(self.lines("-C", "1"), ["body:2- two", "body:3: three kiwi", "body:4- four"])
        self.assertEqual(self.lines("--context", "9"), ["body:1- one", "body:2- two", "body:3: three kiwi",
                                                        "body:4- four", "body:5- five"])

    def test_every_matching_field_is_shown(self) -> None:
        self.day(self.root, "2026-12-17", [{"title": "kiwi title", "body": "x\nkiwi y"}])
        self.assertEqual(self.lines(), ["title:1: kiwi title", "body:2: kiwi y"])

    def test_multiline_patterns_show_every_line_they_span(self) -> None:
        document = self.ok(r"two\nthree", "-U")
        self.assertEqual(document["hits"][0]["matched_lines"], ["body:2: two", "body:3: three kiwi"])

    def test_a_negative_context_is_a_usage_error(self) -> None:
        self.assertEqual(self.search("kiwi", "-C", "-1")[0], 2)


if __name__ == "__main__":
    unittest.main()
