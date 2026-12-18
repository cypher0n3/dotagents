"""Explicit writes retain adoption while query loaders stay pure (config-paths.md, Installed Units)."""

import unittest

from fleet_query_test_support import QueryFiles
from agent_fleet_test_support import lib


def folder_bytes(directory):
    """Snapshot every peer file; selected writes must not adopt or rewrite a peer fleet."""
    return {str(path.relative_to(directory)): path.read_bytes() for path in directory.rglob("*") if path.is_file()}


class MutationAdoptionTests(unittest.TestCase):
    """Use only isolated files and injected service guards, with ordinary successful writes."""

    def test_selected_writes_adopt_only_the_selected_fleet(self):
        for operation, argv in (("policy", ("set", "tick_seconds", "300")),
                                ("policy", ("watch", "add", "captain", "worker")),
                                ("agents", ("entry", "set", "worker", "purpose", "Checks query paths.")),
                                ("backends", ("--fleet", "alpha", "set", "cloud", "notes", "Checked."))):
            with self.subTest(operation=operation, argv=argv):
                with QueryFiles("legacy", pending=False) as files:
                    before_peer = folder_bytes(files.old / "beta")
                    stack, edges = files.guards()
                    with stack:
                        code, output, err = getattr(files, operation)(argv)
                    self.assertEqual(code, 0, err)
                    self.assertTrue(output.strip())
                    self.assertFalse((files.old / "alpha").exists())
                    self.assertTrue((files.new / "alpha" / "policy.yaml").is_file())
                    self.assertTrue((files.old / "beta").is_dir())
                    self.assertFalse((files.new / "beta").exists())
                    self.assertEqual(folder_bytes(files.old / "beta"), before_peer)
                    self.assertTrue(edges["recover_default"].called, "selected operation lost recovery/adoption")
                    self.assertFalse(edges["spawn_helper"].called)

    def test_explicit_host_registry_write_keeps_all_fleet_folders_in_place(self):
        with QueryFiles("legacy", pending=False) as files:
            before = {fleet: folder_bytes(directory) for fleet, directory in files.directories.items()}
            stack, edges = files.guards()
            with stack:
                code, _output, err = files.backends(
                    ("--registry", str(files.registry), "set", "cloud", "notes", "Host edit."))
            self.assertEqual(code, 0, err)
            self.assertIn("Host edit.", files.registry.read_text())
            self.assertFalse((files.new / "alpha").exists())
            self.assertFalse((files.new / "beta").exists())
            self.assertEqual({fleet: folder_bytes(directory) for fleet, directory in files.directories.items()}, before)
            for name, edge in edges.items():
                self.assertEqual(edge.call_args_list, [], f"host registry edit attempted fleet {name}")


class ExplicitAdoptionTests(unittest.TestCase):
    """An operation can still request adoption and interrupted-move recovery explicitly."""

    def test_explicit_single_fleet_adoption_keeps_the_operational_path(self):
        with QueryFiles("legacy", pending=False) as files:
            before_policy = (files.old / "alpha" / "policy.yaml").read_bytes()
            stack, edges = files.guards()
            with stack:
                directory = lib("paths").config_dir(files.env, files.home, "alpha", adopt=True)
            self.assertEqual(directory, files.new / "alpha")
            self.assertFalse((files.old / "alpha").exists())
            self.assertEqual((directory / "policy.yaml").read_bytes(), before_policy)
            self.assertTrue(edges["recover_default"].called)
            self.assertTrue((files.old / "beta").is_dir())
            self.assertFalse((files.new / "beta").exists())

    def test_explicit_enumeration_adopts_all_fleets_without_changing_policy_bytes(self):
        with QueryFiles("legacy", pending=False) as files:
            before = {fleet: (directory / "policy.yaml").read_bytes()
                      for fleet, directory in files.directories.items()}
            stack, edges = files.guards()
            with stack:
                directories = lib("paths").configured_fleets(files.env, files.home, adopt=True)
            self.assertEqual(directories, [(fleet, files.new / fleet) for fleet in ("alpha", "beta")])
            for fleet, directory in directories:
                self.assertFalse((files.old / fleet).exists())
                self.assertEqual((directory / "policy.yaml").read_bytes(), before[fleet])
            self.assertEqual([call.args[1] for call in edges["recover_default"].call_args_list], ["alpha", "beta"])


if __name__ == "__main__":
    unittest.main()
