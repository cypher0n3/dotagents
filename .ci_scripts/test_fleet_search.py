#!/usr/bin/env python3
"""fleet_search.py: sources, fleet scope, and the hit card (docs/specs/fleet-search.md)."""

from __future__ import annotations

import unittest

from fleet_search_test_support import SearchWorld


class SourceTests(SearchWorld):
    def setUp(self) -> None:
        super().setUp()
        self.root = self.fleet("alpha")
        self.cwd = self.root
        self.decisions(self.root, [{"letter": "A", "question": "Ship the zebra feature?", "key": "zebra-go"}],
                       [{"letter": "B", "question": "Archived zebra rule", "status": "answered",
                         "answer": {"at": "2026-12-03T10:00:00Z", "note": "Stripes"}},
                        {"letter": "C", "question": "Closed zebra", "status": "withdrawn",
                         "closed": {"at": "2026-12-04T10:00:00Z"}}])
        self.day(self.root, "2026-12-01", [{"title": "Zebra spotted", "body": "Near the gate."}])
        self.day(self.root, "2026-12-17", [{"title": "Fed it", "body": "The zebra ate."}])
        self.board(self.root, [{"id": "T1", "title": "Paint the zebra", "status": "pending"},
                               {"id": "T2", "title": "Zebra done", "status": "done"},
                               {"id": "T3", "title": "Zebra dropped", "status": "cancelled",
                                "subtasks": [{"id": "T3a", "title": "Zebra subtask", "status": "pending"}]}])
        self.message(self.root, "coder", "20261205T100000Z-captain", "Feed the zebra", subject="Zoo")
        self.message(self.root, "coder", "20261206T100000Z-captain", "Read zebra note", folder="read")
        self.message(self.root, "captain", "20261207T100000Z-coder", "Dead zebra letter", folder="dead")

    def test_every_source_is_searched_by_default(self) -> None:
        document = self.ok("zebra")
        found = set(self.ids(document))
        self.assertEqual({entry.split(":")[0] for entry in found}, {"decision", "worklog", "todos", "mail"})

    def test_archived_and_closed_cards_are_found(self) -> None:
        self.assertEqual(sorted(self.ids(self.ok("zebra", "--source", "decision"))),
                         ["decision:A", "decision:B", "decision:C"])

    def test_every_day_of_the_work_log_is_found(self) -> None:
        self.assertEqual(sorted(self.ids(self.ok("zebra", "--source", "worklog"))),
                         ["worklog:2026-12-01@usnyc:1", "worklog:2026-12-17@usnyc:1"])

    def test_done_cancelled_tasks_and_subtasks_are_found(self) -> None:
        document = self.ok("zebra", "--source", "todos")
        self.assertEqual(sorted(self.ids(document)), ["todos:T1", "todos:T2", "todos:T3", "todos:T3a"])
        subtask = next(hit for hit in document["hits"] if hit["id"] == "T3a")
        self.assertEqual(subtask["parent"], "T3")

    def test_read_and_unread_mail_are_found_and_dead_mail_is_not(self) -> None:
        document = self.ok("zebra", "--source", "mail")
        self.assertEqual(sorted(self.ids(document)),
                         ["mail:coder/20261205T100000Z-captain", "mail:coder/20261206T100000Z-captain"])
        self.assertNotIn("Dead", str(document))

    def test_source_names_narrow_by_comma_or_repeat(self) -> None:
        for argv in (("--source", "decision,todos"), ("--source", "decision", "--source", "todos"),
                     ("--sources", "todos,decision")):
            with self.subTest(argv=argv):
                document = self.ok("zebra", *argv)
                self.assertEqual({entry.split(":")[0] for entry in self.ids(document)}, {"decision", "todos"})
                self.assertEqual(document["sources"], ["decision", "todos"])

    def test_an_unknown_source_is_a_usage_error(self) -> None:
        code, _, err = self.search("zebra", "--source", "wiki")
        self.assertEqual(code, 2)
        self.assertIn("invalid choice: 'wiki'", err)
        self.assertIn("Example: fleet_search.py", err)

    def test_a_hit_names_its_fleet_file_id_and_whole_card(self) -> None:
        document = self.ok("stripes")
        self.assertEqual(len(document["hits"]), 1)
        hit = document["hits"][0]
        self.assertEqual((hit["fleet"], hit["source"], hit["id"]), ("alpha", "decision", "B"))
        self.assertEqual(hit["file"], str(self.root / "agents" / "_data" / "decisions.yaml"))
        self.assertEqual(hit["card"]["answer"], {"at": "2026-12-03T10:00:00Z", "note": "Stripes"})
        self.assertEqual(hit["card"]["question"], "Archived zebra rule")
        self.assertEqual(hit["matched_in"], ["answer"])

    def test_a_mail_card_carries_its_text_and_inbox(self) -> None:
        hit = self.ok("Feed the zebra", "--source", "mail")["hits"][0]
        self.assertEqual(hit["inbox"], "coder")
        self.assertEqual(hit["card"]["text"], "Feed the zebra\n")
        self.assertEqual(hit["card"]["subject"], "Zoo")
        self.assertEqual(hit["file"], str(self.root / "agents" / "coder" / "_inbox" / "20261205T100000Z-captain.md"))

    def test_the_document_names_fleets_sources_and_patterns(self) -> None:
        document = self.ok("-e", "zebra", "-e", "gate", "-F")
        self.assertEqual((document["fleets"], document["patterns"]), (["alpha"], ["zebra", "gate"]))
        self.assertEqual(document["sources"], ["decision", "worklog", "todos", "mail"])

    def test_a_missing_record_is_no_error(self) -> None:
        self.assertEqual(self.ok("zebra", "--source", "worklog", cwd=self.fleet("beta", policy_file=False))["hits"], [])

    def test_a_pattern_is_required_and_an_invalid_one_is_a_usage_error(self) -> None:
        for argv in ((), ("(",), ("-F",)):
            with self.subTest(argv=argv):
                code, _, err = self.search(*argv)
                self.assertEqual(code, 2, err)
                self.assertIn("Example: fleet_search.py", err)

    def test_the_positional_pattern_and_e_patterns_both_count(self) -> None:
        document = self.ok("rule", "-e", "Zebra spotted", "--source", "decision,worklog")
        self.assertEqual(sorted(self.ids(document)), ["decision:B", "worklog:2026-12-01@usnyc:1"])

    def test_smart_case_applies_to_the_whole_search(self) -> None:
        self.assertEqual(self.ids(self.ok("ZEBRA", "--source", "todos")), [])
        self.assertEqual(len(self.ok("ZEBRA", "-i", "--source", "todos")["hits"]), 4)

    def test_invert_selects_the_items_that_match_nothing(self) -> None:
        document = self.ok("zebra", "-v", "--source", "todos")
        self.assertEqual(document["hits"], [])
        self.board(self.root, [{"id": "T1", "title": "Paint the zebra"}, {"id": "T9", "title": "Feed the cat"}])
        self.assertEqual(self.ids(self.ok("zebra", "-v", "--source", "todos")), ["todos:T9"])

    def test_an_unreadable_file_is_a_problem_and_the_rest_is_still_searched(self) -> None:
        (self.root / "agents" / "_data" / "decisions.yaml").write_text("open: [\n", encoding="utf-8")
        code, document, err = self.search("zebra")
        self.assertEqual(code, 1, err)
        self.assertIn("decisions.yaml", document["problems"][0])
        self.assertNotIn("decision", {entry.split(":")[0] for entry in self.ids(document)})
        self.assertIn("todos:T1", self.ids(document))
        self.assertIn("1 problems", document["Summary"])


class ScopeTests(SearchWorld):
    def setUp(self) -> None:
        super().setUp()
        self.alpha = self.fleet("alpha")
        self.beta = self.fleet("beta", todos="agents/board.yaml")
        self.gamma = self.fleet("gamma")
        self.board(self.alpha, [{"id": "A1", "title": "Quokka in alpha"}])
        self.board(self.beta, [{"id": "B1", "title": "Quokka in beta default board"}])
        self.board(self.beta, [{"id": "B2", "title": "Quokka on the policy board"}], "agents/board.yaml")
        self.board(self.gamma, [{"id": "G1", "title": "Quokka in gamma"}])
        self.cwd = self.alpha

    def test_the_current_fleet_alone_is_searched_by_default(self) -> None:
        document = self.ok("quokka")
        self.assertEqual(self.ids(document), ["todos:A1"])
        self.assertEqual(document["hits"][0]["fleet"], "alpha")

    def test_the_current_fleet_is_found_from_a_folder_inside_it(self) -> None:
        self.assertEqual(self.ids(self.ok("quokka", cwd=self.alpha / "agents" / "coder")), ["todos:A1"])

    def test_the_config_environment_variable_names_the_fleet(self) -> None:
        env = {**self.env, "AGENT_FLEET_CONFIG": str(self.gamma / "agents" / "fleet-config.yaml")}
        document = self.ok("quokka", cwd=self.base, env=env)
        self.assertEqual([(hit["fleet"], hit["id"]) for hit in document["hits"]], [("gamma", "G1")])

    def test_fleet_names_another_fleet_and_follows_its_policy_board(self) -> None:
        document = self.ok("quokka", "--fleet", "beta")
        self.assertEqual([(hit["fleet"], hit["id"]) for hit in document["hits"]], [("beta", "B2")])

    def test_fleet_repeats(self) -> None:
        document = self.ok("quokka", "--fleet", "gamma", "--fleet", "beta")
        self.assertEqual(sorted((hit["fleet"], hit["id"]) for hit in document["hits"]),
                         [("beta", "B2"), ("gamma", "G1")])
        self.assertEqual(sorted(document["fleets"]), ["beta", "gamma"])

    def test_the_current_fleet_can_be_named_without_a_policy(self) -> None:
        lonely = self.fleet("lonely", policy_file=False)
        self.board(lonely, [{"id": "L1", "title": "Quokka alone"}])
        document = self.ok("quokka", "--fleet", "lonely", "--fleet", "gamma", cwd=lonely)
        self.assertEqual(sorted(hit["fleet"] for hit in document["hits"]), ["gamma", "lonely"])

    def test_an_unknown_fleet_is_an_error_naming_the_known_ones(self) -> None:
        code, document, err = self.search("quokka", "--fleet", "delta")
        self.assertEqual((code, document), (1, {}))
        self.assertIn("no fleet named 'delta'", err)
        self.assertIn("alpha, beta, gamma", err)

    def test_all_fleets_searches_every_fleet_on_the_host_once(self) -> None:
        document = self.ok("quokka", "--all-fleets")
        self.assertEqual(sorted((hit["fleet"], hit["id"]) for hit in document["hits"]),
                         [("alpha", "A1"), ("beta", "B2"), ("gamma", "G1")])
        self.assertEqual(sorted(document["fleets"]), ["alpha", "beta", "gamma"])

    def test_all_fleets_includes_a_current_fleet_that_has_no_policy(self) -> None:
        lonely = self.fleet("lonely", policy_file=False)
        self.board(lonely, [{"id": "L1", "title": "Quokka alone"}])
        document = self.ok("quokka", "--all-fleets", cwd=lonely)
        self.assertEqual(sorted(hit["fleet"] for hit in document["hits"]), ["alpha", "beta", "gamma", "lonely"])

    def test_all_fleets_leaves_out_a_fleet_with_no_captain_work_area_silently(self) -> None:
        target = self.config / "agent-fleet" / "fleets" / "crewless" / "policy.yaml"
        target.parent.mkdir(parents=True)
        target.write_text("quartermaster:\n  name: boss\n  inbox: /q\n  operator_inbox: /o\n  hygiene:\n"
                          "    branch_cap: 3\n    worktree_cap: 3\n", encoding="utf-8")
        code, document, err = self.search("quokka", "--all-fleets")
        self.assertEqual(code, 0, err)
        self.assertNotIn("problems", document)

    def test_a_named_fleet_with_no_work_area_is_a_problem(self) -> None:
        target = self.config / "agent-fleet" / "fleets" / "crewless" / "policy.yaml"
        target.parent.mkdir(parents=True)
        target.write_text("quartermaster:\n  name: boss\n  inbox: /q\n  operator_inbox: /o\n  hygiene:\n"
                          "    branch_cap: 3\n    worktree_cap: 3\n", encoding="utf-8")
        code, document, _ = self.search("quokka", "--fleet", "crewless")
        self.assertEqual(code, 1)
        self.assertIn("crewless", document["problems"][0])

    def test_a_fleet_named_by_the_environment_does_not_narrow_a_named_search(self) -> None:
        env = {**self.env, "AGENT_WORK_ROOT": str(self.alpha)}
        document = self.ok("quokka", "--fleet", "gamma", env=env)
        self.assertEqual([hit["fleet"] for hit in document["hits"]], ["gamma"])


class OutsideFleetTests(SearchWorld):
    def test_outside_a_fleet_the_per_user_files_are_searched(self) -> None:
        data = self.base / "data"
        self.write(data / "decision-log" / "decisions.yaml", {"open": [self.card(
            {"letter": "A", "question": "Quokka question"})], "answered": []})
        entry = {"id": 1, "kind": "done", "title": "Quokka entry", "created": "2026-12-17T09:00:00-05:00"}
        self.write(data / "work-log" / "2026-12-usnyc" / "2026-12-17.yaml",
                   {"meta": {"id": "2026-12-17"}, "entries": [entry]})
        self.board(self.base, [{"id": "U1", "title": "Quokka task"}], "todos.yaml")
        (self.base / "elsewhere").mkdir()
        document = self.ok("quokka", cwd=self.base)
        self.assertEqual(document["fleets"], ["user"])
        self.assertEqual({hit["source"] for hit in document["hits"]}, {"decision", "worklog", "todos"})
        self.assertEqual({hit["fleet"] for hit in document["hits"]}, {"user"})

    def test_the_per_user_files_follow_the_tools_variables(self) -> None:
        self.write(self.base / "mine.yaml", {"open": [self.card({"letter": "Z", "question": "Quokka mine"})],
                                             "answered": []})
        env = {**self.env, "DECISION_LOG_FILE": str(self.base / "mine.yaml")}
        self.assertEqual(self.ids(self.ok("quokka", env=env)), ["decision:Z"])


if __name__ == "__main__":
    unittest.main()
