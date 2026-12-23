"""Queries preserve fleet files and pending recovery records (config-paths.md, Old Paths; review U3-r3)."""

from __future__ import annotations

import unittest

from fleet_query_test_support import LAYOUTS, UNVERIFIED_GROK, QueryFiles
from agent_fleet_test_support import lib


class QueryPathTests(unittest.TestCase):
    """Exercise public handlers with selected/peer fleets at old and new paths."""

    def query(self, operation, argv, *, expected=0, kind="pi", caller=False, extra=""):
        for layout in LAYOUTS:
            for pending in (False, True):
                with self.subTest(operation=operation, argv=argv, layout=layout, pending=pending, caller=caller):
                    with QueryFiles(layout, pending=pending, kind=kind, extra=extra) as files:
                        files.caller = caller
                        if caller:
                            files.env["HERDR_PANE_ID"] = "%captain"
                        arguments = [str(files.registry) if item == "<registry>" else item for item in argv]
                        before = files.snapshot()
                        stack, edges = files.guards()
                        with stack:
                            code, output, err = getattr(files, operation)(arguments)
                        self.assertEqual(code, expected, err)
                        if expected == 1:
                            self.assertIn("different backend registries", err)
                        else:
                            self.assertTrue(output.strip(), "query must reach its ordinary report")
                        self.assertEqual(files.snapshot(), before,
                                         "query changed bytes, paths, file identity, mtime, journal or lock presence")
                        for name, edge in edges.items():
                            self.assertEqual(edge.call_args_list, [], f"query attempted {name}")

    def test_backend_list_and_show_preserve_legacy_selected_and_peer_fleets(self):
        for argv in (("list",), ("list", "--fleet", "alpha"), ("show", "cloud"),
                     ("show", "cloud", "--fleet", "alpha")):
            self.query("backends", argv)

    def test_backend_validation_preserves_fleet_paths_and_pending_recovery(self):
        for argv in (("validate",), ("validate", "--fleet", "alpha"),
                     ("--registry", "<registry>", "validate"),
                     ("--registry", "<registry>", "--fleet", "alpha", "validate")):
            self.query("backends", argv, expected=1 if argv == ("validate",) else 0)

    def test_backend_usage_preserves_fleet_paths_and_pending_recovery(self):
        for argv in (("usage",), ("usage", "--fleet", "alpha"),
                     ("--registry", "<registry>", "usage"),
                     ("--registry", "<registry>", "usage", "--fleet", "alpha")):
            self.query("backends", argv)

    def test_monitor_status_and_fleet_alias_preserve_files_and_recovery(self):
        for argv in (("status", "--fleet", "alpha"), ("status", "--fleet-name", "alpha")):
            self.query("status", argv, expected=3)

    def test_backend_bearing_entry_queries_preserve_policy_and_registry_paths(self):
        for argv in (("entry", "list"), ("entry", "show", "worker"),
                     ("entry", "validate"), ("entry", "validate", "--fleet-name", "alpha")):
            self.query("agents", argv)

    def test_agent_check_preserves_policy_registry_and_pending_records(self):
        self.query("agents", ("agent", "check"))

    def test_explicit_lifecycle_previews_do_not_adopt_or_recover(self):
        for argv in (("agent", "launch", "worker", "--dry-run"),
                     ("agent", "relaunch", "worker", "--fresh", "--dry-run"),
                     ("agent", "stop", "worker", "--dry-run")):
            self.query("agents", argv)

    def test_automatic_unverified_kind_previews_do_not_adopt_or_recover(self):
        for argv in (("agent", "launch", "worker"), ("agent", "relaunch", "worker", "--fresh"),
                     ("agent", "stop", "worker")):
            self.query("agents", argv, kind="grok", extra=UNVERIFIED_GROK)

    def test_preview_permission_policy_queries_do_not_adopt_or_recover(self):
        self.query("agents", ("agent", "launch", "worker", "--dry-run"), caller=True)

    def test_kickoff_query_preserves_fleet_paths_and_pending_records(self):
        self.query("kickoff", ("--fleet", "alpha"))

    def test_hygiene_without_result_preserves_fleet_paths_and_pending_records(self):
        self.query("hygiene", ("--fleet", "alpha"))


class DefaultLookupTests(unittest.TestCase):
    """Callers that omit the adoption flag receive a pure lookup, including pending records."""

    def test_single_fleet_lookup_is_read_only_by_default(self):
        for layout in LAYOUTS:
            with self.subTest(layout=layout):
                with QueryFiles(layout) as files:
                    before = files.snapshot()
                    stack, edges = files.guards()
                    with stack:
                        directory = lib("paths").config_dir(files.env, files.home, "alpha")
                    self.assertEqual(directory, files.directories["alpha"])
                    self.assertEqual(files.snapshot(), before)
                    for name, edge in edges.items():
                        self.assertEqual(edge.call_args_list, [], f"default lookup attempted {name}")

    def test_all_fleet_lookup_is_read_only_by_default(self):
        for layout in LAYOUTS:
            with self.subTest(layout=layout):
                with QueryFiles(layout) as files:
                    before = files.snapshot()
                    stack, edges = files.guards()
                    with stack:
                        directories = lib("paths").configured_fleets(files.env, files.home)
                    self.assertEqual(directories, list(files.directories.items()))
                    self.assertEqual(files.snapshot(), before)
                    for name, edge in edges.items():
                        self.assertEqual(edge.call_args_list, [], f"default enumeration attempted {name}")


if __name__ == "__main__":
    unittest.main()
