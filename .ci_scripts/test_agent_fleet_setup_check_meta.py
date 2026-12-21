#!/usr/bin/env python3
"""The meta area of fleet_setup_check.py runs the fleet_meta.py check (spec: docs/draft_specs/fleet-setup-check.md)."""

from __future__ import annotations

import io
import shutil
import unittest

from agent_fleet_test_support import lib
from meta_test_support import MetaCase, git_run

setup_check = lib("setup_check")
yaml_lite = lib("yamlio").yaml_lite


class SetupMetaAreaTests(MetaCase):
    def run_setup(self) -> tuple[int, list[dict], str]:
        out, err = io.StringIO(), io.StringIO()
        system_io = setup_check.Io(env=self.world.env, cwd=self.world.root, herdr_run=self.world.herdr,
                                   which=lambda name: f"/bin/{name}", unit_run=lambda argv: (0, "", ""),
                                   system="Linux", out=out, err=err, git_run=git_run)
        code = setup_check.main(["--fleet", "demo", "--all"], system_io)
        lines = [line for line in out.getvalue().splitlines() if not line.startswith(("error: ", "Summary: "))]
        document = yaml_lite.loads("\n".join(lines) + "\n")
        return code, [dict(entry) for entry in document["items"] if entry["area"] == "meta"], err.getvalue()

    def test_clean_meta_repository_is_present(self) -> None:
        _, items, _ = self.run_setup()
        self.assertEqual([(entry["id"], entry["status"]) for entry in items], [("meta-check", "present")])

    def test_findings_keep_the_check_ids(self) -> None:
        (self.world.meta / "meta.md").unlink()
        (self.world.meta / "AGENTS.override.md").unlink()
        code, items, _ = self.run_setup()
        self.assertEqual(code, 3)
        self.assertEqual([(entry["id"], entry["status"]) for entry in items],
                         [("file-meta.md", "missing"), ("warning", "info")])
        self.assertIn("step", items[0])

    def test_inbox_is_created_once_by_the_inboxes_area(self) -> None:
        shutil.rmtree(self.world.agents / "builder" / "_inbox")
        _, items, _ = self.run_setup()
        self.assertEqual([entry["id"] for entry in items], ["meta-check"])
        self.assertTrue((self.world.agents / "builder" / "_inbox" / "read").is_dir())

    def test_bad_meta_block_is_a_config_finding(self) -> None:
        self.world.write_config("meta:\n  path: /abs\nagents: {}\n")
        _, items, _ = self.run_setup()
        self.assertEqual(items, [])


if __name__ == "__main__":
    unittest.main()
