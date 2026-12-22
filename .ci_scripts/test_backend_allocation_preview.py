"""Fleet Configuration: allocation previews preserve all state, including pending path migrations."""

from __future__ import annotations

import unittest

from fleet_query_test_support import UNVERIFIED_GROK, QueryFiles


class PreviewTests(unittest.TestCase):
    """Use fake herdr and real disposable legacy files to verify the public CLI has no preview writes."""

    def test_explicit_and_unverified_start_previews_create_no_locks(self):
        for kind in ("pi", "grok"):
            for operation in ("launch", "relaunch"):
                with self.subTest(kind=kind, operation=operation):
                    with QueryFiles("legacy", pending=True, kind=kind,
                                    extra=UNVERIFIED_GROK) as files:
                        argv = ["agent", operation, "worker"]
                        if operation == "relaunch":
                            argv.append("--fresh")
                        if kind == "pi":
                            argv.append("--dry-run")
                        before = files.snapshot()
                        stack, _edges = files.guards()
                        with stack:
                            code, output, error = files.agents(argv)
                        self.assertEqual(code, 0, error)
                        self.assertTrue(output.strip())
                        self.assertEqual(files.snapshot(), before)
