#!/usr/bin/env python3
"""Tests for list --ref, --any, --search, and the refs command (spec: task-management.md, Ref Queries)."""

from __future__ import annotations

import os
import unittest
from unittest import mock

from todos_ref_test_support import RefCase, yaml_lite


class RefFilterTest(RefCase):
    """list --ref in every form, combined, and with inheritance (R-TODOS-105, R-TODOS-106)."""

    def test_kind_alone_matches_any_ref_of_that_kind(self) -> None:
        self.assertEqual(sorted(self.listed("--ref", "chapter")), ["ch3", "scene2"])
        self.assertEqual(self.listed("--ref", "chapter", "--status", "done"), ["scene1"])

    def test_exact_id(self) -> None:
        self.assertEqual(sorted(self.listed("--ref", "chapter:3")), ["ch3", "scene2"])
        self.assertEqual(self.listed("--ref", "chapter:30"), [])

    def test_prefix(self) -> None:
        self.assertEqual(self.listed("--ref", "issue:cypher0n3/dotagents#*"), ["fix"])
        self.assertEqual(self.listed("--ref", "issue:CORE-*"), ["fix"])
        self.assertEqual(self.listed("--ref", "issue:ZZ-*"), [])

    def test_tracker_narrows_and_no_tracker_matches_across(self) -> None:
        self.assertEqual(self.listed("--ref", "issue@jira-acme:CORE-*"), ["fix"])
        self.assertEqual(self.listed("--ref", "issue@github:CORE-*"), [])
        self.assertEqual(self.listed("--ref", "issue@github"), ["fix"])

    def test_repeated_refs_and_by_default(self) -> None:
        self.assertEqual(sorted(self.listed("--ref", "book", "--ref", "chapter")), ["ch3", "scene2"])
        self.assertEqual(self.listed("--ref", "chapter", "--ref", "issue"), [])

    def test_any_ors_the_refs(self) -> None:
        self.assertEqual(sorted(self.listed("--ref", "chapter", "--ref", "issue", "--any")), ["ch3", "fix", "scene2"])

    def test_query_kind_typo_is_corrected(self) -> None:
        code, out, err = self.cli("list", "--ref", "chaptr:3")
        self.assertEqual(code, 0, err)
        self.assertIn("read chaptr as chapter", err)
        self.assertIn("ref=chapter:3", out)

    def test_query_unknown_kind_fails(self) -> None:
        code, _, err = self.cli("list", "--ref", "zebra")
        self.assertEqual(code, 1)
        self.assertIn("Unknown ref kind 'zebra'", err)


class SearchTest(RefCase):
    """list --search over titles, descriptions, and ref IDs (R-TODOS-107)."""

    def test_title_description_and_ref_ids(self) -> None:
        self.assertEqual(self.listed("--search", "BLANK PAGE", "-i"), ["fix"])
        self.assertEqual(self.listed("--search", "chapter three"), ["ch3"])
        self.assertEqual(self.listed("--search", "core-12"), ["fix"])

    def test_inherited_ref_ids_match(self) -> None:
        self.assertEqual(sorted(self.listed("--search", "novel")), ["book", "ch3", "scene2"])

    def test_search_combines_with_ref(self) -> None:
        self.assertEqual(self.listed("--search", "closing", "--ref", "chapter:3"), ["scene2"])


class RefsCommandTest(RefCase):
    """The refs listing and rollup (R-TODOS-108, R-TODOS-109)."""

    def refs(self, *argv: str) -> tuple[dict, str]:
        code, out, err = self.cli("refs", *argv)
        self.assertEqual(code, 0, err)
        return yaml_lite.loads(out), out

    def test_listing_counts_open_and_done_with_inheritance(self) -> None:
        document, out = self.refs()
        rows = {row["ref"]: (row["open"], row["done"]) for row in document["refs"]}
        self.assertEqual(rows, {
            "book:novel": (3, 1),
            "chapter:3": (2, 1),
            "issue@github:cypher0n3/dotagents#80": (1, 0),
            "issue@jira-acme:CORE-1234": (1, 0),
        })
        self.assertTrue(out.rstrip().endswith("Summary: 4 refs in use"))

    def test_rollup(self) -> None:
        document, out = self.refs("chapter:3")
        self.assertEqual((document["tasks"], document["done"], document["open"]), (3, 1, 2))
        items = {item["id"]: item for item in document["items"]}
        self.assertEqual(set(items), {"ch3", "scene1", "scene2"})
        self.assertNotIn("from", items["ch3"])
        self.assertEqual(items["scene1"]["from"], "ch3")
        self.assertEqual(items["scene1"]["status"], "done")
        self.assertIn("Summary: chapter:3 has 3 tasks, 1 done", out)

    def test_rollup_link_for_an_exact_ref(self) -> None:
        document, _ = self.refs("issue@github:cypher0n3/dotagents#80")
        self.assertEqual(document["link"], "https://github.com/cypher0n3/dotagents/issues/80")

    def test_rollup_with_no_match(self) -> None:
        document, _ = self.refs("chapter:99")
        self.assertEqual((document["tasks"], document["done"], document["open"]), (0, 0, 0))
        self.assertEqual(document["items"], [])

    def test_rollup_follows_a_move(self) -> None:
        code, _, err = self.cli("move", "scene2", "--root")
        self.assertEqual(code, 0, err)
        document, _ = self.refs("chapter:3")
        self.assertEqual(document["tasks"], 2)
        listing, _ = self.refs()
        rows = {row["ref"]: (row["open"], row["done"]) for row in listing["refs"]}
        self.assertEqual(rows["book:novel"], (2, 1))

    def test_empty_board(self) -> None:
        self.write("todos: []\n")
        document, out = self.refs()
        self.assertEqual(document["refs"], [])
        self.assertIn("Summary: no refs in use", out)

    def test_long_listing_is_capped(self) -> None:
        tasks = "".join(f"  - id: t{n}\n    title: T{n}\n    refs:\n      - kind: bug\n        id: b{n:02}\n"
                        for n in range(25))
        self.write(f"todos:\n{tasks}")
        document, _ = self.refs()
        self.assertEqual(len(document["refs"]), 21)
        self.assertIn("5 more", document["refs"][-1])
        document, _ = self.refs("--all")
        self.assertEqual(len(document["refs"]), 25)

    def test_saved_output_when_very_long(self) -> None:
        tasks = "".join(f"  - id: t{n}\n    title: T{n}\n    refs:\n      - kind: bug\n        id: b{n:03}\n"
                        for n in range(120))
        self.write(f"todos:\n{tasks}")
        with mock.patch.dict(os.environ, {"XDG_STATE_HOME": str(self.root / "state")}):
            code, out, _ = self.cli("refs", "--all")
        self.assertEqual(code, 0)
        self.assertIn("lines saved to", out)


if __name__ == "__main__":
    unittest.main()
