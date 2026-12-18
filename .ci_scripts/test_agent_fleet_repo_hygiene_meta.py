#!/usr/bin/env python3
"""Tests for repo-hygiene in a meta fleet: it counts the children of .gitmodules, not repos/<name>/."""

from __future__ import annotations

import copy
import io
import shutil
import unittest

from agent_fleet_test_support import NO_XDG_ENV, lib
from git_test_support import scrubbed_os_environ
from meta_test_support import MetaWorld, git
from scratch_env import make_temp_dir

hygiene = lib("hygiene")
repo_hygiene = lib("repo_hygiene")
policy_mod = lib("policy")
yamlio = lib("yamlio")


class RepoHygieneMetaTests(unittest.TestCase):
    def setUp(self) -> None:
        self.enterContext(scrubbed_os_environ())
        self.world = MetaWorld(make_temp_dir(self), layout="child-worktrees-in-meta")
        self.base = self.world.base
        app = self.world.meta / "app"
        git(app, "branch", "extra")
        git(app, "worktree", "add", "-q", str(self.world.meta / "app_worktrees" / "builder-u1"), "-b", "u1")

    def run_cli(self, argv: list[str], env: dict | None = None) -> tuple[int, dict | None, str]:
        out, err = io.StringIO(), io.StringIO()
        code = repo_hygiene.main(argv, env={**NO_XDG_ENV, **(env or {})}, cwd=self.world.root,
                                 git=hygiene.git_runner, out=out, err=err)
        parsed = yamlio.plain(yamlio.yaml_lite.loads(out.getvalue())) if out.getvalue() else None
        return code, parsed, err.getvalue()

    def fleet_env(self) -> dict:
        policy = copy.deepcopy(policy_mod.DEFAULT_POLICY)
        policy["captains"] = [policy_mod.new_captain("work_area", str(self.world.root), NO_XDG_ENV)]
        config = self.base / "cfg" / "agent-fleet" / "fleets" / "alpha"
        config.mkdir(parents=True)
        (config / "policy.yaml").write_text(yamlio.dump_yaml(policy), encoding="utf-8")
        return {"HOME": str(self.base), "XDG_CONFIG_HOME": str(self.base / "cfg")}

    def test_fleet_counts_each_child_and_its_worktrees(self) -> None:
        code, doc, err = self.run_cli(["--fleet", "alpha", "--worktree-cap", "1"], env=self.fleet_env())
        self.assertEqual(code, repo_hygiene.OVER_CAP_EXIT, err)
        self.assertEqual(doc["repos"], [
            {"captain": "captain", "name": "app", "branches": 3, "branch_cap": 20, "worktrees": 2,
             "worktree_cap": 1, "over_cap": True},
            {"captain": "captain", "name": "lib", "branches": 1, "branch_cap": 20, "worktrees": 1,
             "worktree_cap": 1, "over_cap": False}])

    def test_work_root_mode_counts_children_too(self) -> None:
        code, doc, err = self.run_cli([])
        self.assertEqual(code, 0, err)
        self.assertEqual([(entry["name"], entry["worktrees"]) for entry in doc["repos"]], [("app", 2), ("lib", 1)])

    def test_a_meta_block_the_reader_refuses_is_an_error(self) -> None:
        text = (self.world.agents / "fleet-config.yaml").read_text(encoding="utf-8")
        self.world.write_config(text.replace("path: repos/example-meta", "path: repos/example-meta/.."))
        code, doc, err = self.run_cli([])
        self.assertEqual((code, doc), (1, None))
        self.assertIn("meta", err)

    def test_an_uninitialized_child_is_a_failed_count(self) -> None:
        shutil.rmtree(self.world.meta / "lib")
        (self.world.meta / "lib").mkdir()
        code, doc, err = self.run_cli([])
        self.assertEqual(code, 1)
        self.assertEqual(doc["repos"][0]["name"], "app")
        self.assertIn("run `just sync`", doc["repos"][1]["error"])
        self.assertIn("lib", err)


if __name__ == "__main__":
    unittest.main()
