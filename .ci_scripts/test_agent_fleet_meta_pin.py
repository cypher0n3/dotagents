#!/usr/bin/env python3
"""Tests for fleet_meta.py evidence, landing, and pin (spec: docs/specs/meta-repos.md)."""

from __future__ import annotations

import subprocess
import sys
import unittest
from pathlib import Path

from agent_fleet_test_support import FakeHerdrRun, agent, agent_list_json, lib
from meta_test_support import MetaCase, git, git_run

meta_repo = lib("meta_repo")
TODOS = Path(__file__).resolve().parent.parent / "skills" / "task-management" / "scripts" / "todos.py"
locked_file = lib("meta_pin").locked_file


class UnitCase(MetaCase):
    def setUp(self) -> None:
        super().setUp()
        self.trees = {name: self.wt_add(name, f"builder-u12-{name}", f"feat/u12-{name}") for name in ("lib", "app")}
        self.commits = {name: self.world.child_commit(tree, name) for name, tree in self.trees.items()}

    def gate(self, child: str, status: int = 0, commit: str | None = None, command: str = "just ci") -> None:
        code, _, _, err = self.world.run("evidence", "--unit", "u12", "--child", child, "--commit",
                                         commit or self.commits[child], "--gate-command", command,
                                         "--exit-status", str(status))
        self.assertEqual(code, 0, err)

    def landing(self) -> tuple[int, dict]:
        code, document, _, _ = self.world.run("landing", "--unit", "u12")
        return code, document

    def pin(self, *argv: str, env: dict | None = None) -> tuple[int, dict, str]:
        code, document, _, err = self.world.run("pin", "--unit", "u12", *argv, env=env)
        return code, document, err


class EvidenceTests(UnitCase):
    def test_gate_and_request_entries_are_recorded(self) -> None:
        self.gate("lib")
        code, _, _, err = self.world.run("evidence", "--unit", "u12", "--child", "app", "--commit",
                                         self.commits["app"][:10], "--request", "https://forge/mr/7")
        self.assertEqual(code, 0, err)
        board = self.world.board.read_text(encoding="utf-8")
        self.assertIn(f"commit: {self.commits['lib']}", board)
        self.assertIn("command: just ci", board)
        self.assertIn("exit_status: 0", board)
        self.assertIn(f"commit: {self.commits['app']}", board)
        self.assertIn("passed: true", board)
        self.assertIn("time: '2026-12-18T12:00:00Z'", board)
        done = subprocess.run([sys.executable, str(TODOS), "show", "u12", "--file", str(self.world.board)],
                              capture_output=True, text=True, check=False)
        self.assertEqual(done.returncode, 0, done.stderr)

    def test_refusals(self) -> None:
        for argv, fragment in (
                (("--child", "lib", "--commit", "nope", "--gate-command", "x", "--exit-status", "0"), "not a commit"),
                (("--child", "lib", "--commit", "HEAD", "--gate-command", "x"), "needs --exit-status"),
                (("--child", "zzz", "--commit", "HEAD", "--request", "r"), "no child zzz")):
            with self.subTest(argv=argv):
                code, _, _, err = self.world.run("evidence", "--unit", "u12", *argv)
                self.assertEqual(code, 3)
                self.assertIn(fragment, err)
        code, _, _, err = self.world.run("evidence", "--unit", "u99", "--child", "lib", "--commit", "HEAD",
                                         "--request", "r")
        self.assertEqual(code, 3)
        self.assertIn("no task u99", err)


class LandingTests(UnitCase):
    def test_hold_until_every_child_is_green(self) -> None:
        code, document = self.landing()
        self.assertEqual((code, document["result"]), (3, "hold"))
        self.gate("lib")
        self.gate("app", status=1)
        code, document = self.landing()
        self.assertEqual((code, document["result"]), (3, "hold"))
        self.assertEqual([child["state"] for child in document["children"]], ["green", "red"])
        self.assertTrue(document["lands_together"])

    def test_land_in_order_then_ready_to_pin(self) -> None:
        self.gate("lib")
        self.gate("app")
        self.assertEqual(self.landing()[1]["next"], "lib")
        self.world.land(self.trees["lib"])
        code, document = self.landing()
        self.assertEqual((code, document["result"], document["next"]), (0, "land", "app"))
        self.world.land(self.trees["app"])
        self.assertEqual(self.landing(), (0, {**self.landing()[1], "result": "ready-to-pin"}))

    def test_partial_failure_is_blocked(self) -> None:
        self.gate("lib")
        self.gate("app")
        self.world.land(self.trees["lib"])
        self.gate("app", status=2)
        code, document = self.landing()
        self.assertEqual((code, document["result"]), (3, "blocked"))
        self.assertIn("landed lib; failed app", document["note"])

    def test_unknown_repo_is_refused(self) -> None:
        self.world.board.write_text("todos:\n  - id: u12\n    title: T\n    repos: [web]\n", encoding="utf-8")
        code, _, _, err = self.world.run("landing", "--unit", "u12")
        self.assertEqual(code, 3)
        self.assertIn("web", err)


class PinTests(UnitCase):
    def land_both(self) -> None:
        for child in ("lib", "app"):
            self.gate(child)
            self.world.land(self.trees[child])

    def test_pin_commits_only_the_pointers(self) -> None:
        self.land_both()
        code, document, err = self.pin("--dry-run")
        self.assertEqual((code, document["result"]), (0, "dry-run"), err)
        before = git(self.world.meta, "rev-parse", "HEAD")
        self.assertEqual(git(self.world.meta, "rev-parse", "HEAD"), before)
        code, document, err = self.pin()
        self.assertEqual((code, document["result"]), (0, "pinned"), err)
        meta = self.world.meta
        self.assertEqual(git(meta, "rev-parse", "HEAD"), document["commit"])
        self.assertEqual(git(meta, "show", "--name-only", "--format=", "HEAD").split(), ["app", "lib"])
        self.assertEqual(git(meta, "log", "-1", "--format=%s"), "pin: lib, app for Add the widget")
        body = git(meta, "log", "-1", "--format=%b").splitlines()
        self.assertEqual(body, [f"lib {self.commits['lib'][:12]} change lib",
                                f"app {self.commits['app'][:12]} change app", "unit: u12"])
        self.assertEqual(git(meta, "ls-tree", "HEAD", "lib").split()[2], self.commits["lib"])
        code, _, err = self.pin()
        self.assertEqual(code, 3)
        self.assertIn("nothing to pin", err)

    def test_refused_without_matching_evidence(self) -> None:
        self.gate("lib")
        self.world.land(self.trees["lib"])
        self.world.land(self.trees["app"])
        code, _, err = self.pin()
        self.assertEqual(code, 3)
        self.assertIn("child app: no gate evidence", err)
        self.gate("app", command="make test")
        self.assertIn("not the gate `just ci`", self.pin()[2])
        newer = self.world.child_commit(self.trees["app"], "again")
        self.world.land(self.trees["app"])
        self.gate("app", commit=self.commits["app"])
        self.assertIn(f"not the pinned {newer}", self.pin()[2])

    def test_unlanded_commit_and_unknown_gate(self) -> None:
        self.gate("lib")
        self.gate("app")
        code, _, err = self.pin("--child", f"lib={self.commits['lib']}", "--child", f"app={self.commits['app']}")
        self.assertEqual(code, 3)
        self.assertIn("is not reachable from refs/remotes/origin/main", err)
        self.world.write_config((self.world.agents / "fleet-config.yaml").read_text(encoding="utf-8")
                                .replace("    app: just ci\n", ""))
        self.land_both()
        self.assertIn("child app: meta.gates has no entry", self.pin()[2])

    def test_request_evidence_and_given_child_value(self) -> None:
        self.gate("lib")
        self.world.land(self.trees["lib"])
        self.world.land(self.trees["app"])
        self.world.run("evidence", "--unit", "u12", "--child", "app", "--commit", self.commits["app"],
                       "--request", "https://forge/mr/7")
        code, document, err = self.pin("--child", f"app={self.commits['app']}", "--dry-run")
        self.assertEqual(code, 0, err)
        self.assertIn("--child", self.pin("--child", "nope=1")[2])
        self.assertIn("takes NAME=SHA", self.pin("--child", "app")[2])
        self.assertEqual([child["name"] for child in document["children"]], ["lib", "app"])

    def test_meta_checkout_must_be_clean_on_main(self) -> None:
        self.land_both()
        (self.world.meta / "meta.md").write_text("changed\n", encoding="utf-8")
        self.assertIn("is not clean", self.pin()[2])
        git(self.world.meta, "add", "meta.md")
        self.assertIn("holds staged changes", self.pin()[2])
        git(self.world.meta, "commit", "-q", "-m", "meta change")
        git(self.world.meta, "switch", "-q", "-c", "other")
        self.assertIn("not main", self.pin()[2])

    def test_caller_must_be_the_pin_owner(self) -> None:
        self.land_both()
        code, _, err = self.pin("--dry-run", env={"HERDR_PANE_ID": "w:2"})
        self.assertEqual(code, 3)
        self.assertIn("only the pin owner (Captain) may pin; the caller on pane w:2 is Builder", err)
        self.assertEqual(self.pin("--dry-run", env={"HERDR_PANE_ID": "w:1"})[0], 0)
        self.world.write_config((self.world.agents / "fleet-config.yaml").read_text(encoding="utf-8")
                                .replace("  gates:", "  pin_owner: Builder\n  gates:"))
        self.assertEqual(self.pin("--dry-run", env={"HERDR_PANE_ID": "w:2"})[0], 0)
        self.assertIn("not a live agent", self.pin("--dry-run", env={"HERDR_PANE_ID": "w:9"})[2])

    def test_admiral_acts_as_pin_owner_without_a_captain(self) -> None:
        self.land_both()
        config = (self.world.agents / "fleet-config.yaml").read_text(encoding="utf-8")
        self.world.write_config(config.replace("Captain", "Strategy").replace("role: captain", "role: admiral"))
        self.world.herdr = FakeHerdrRun({("agent", "list"): agent_list_json(
            agent("w:1", "Strategy", "claude"), agent("w:2", "Builder", "codex"))})
        code, document, err = self.pin("--dry-run", env={"HERDR_PANE_ID": "w:1"})
        self.assertEqual(code, 0, err)
        self.assertEqual(document["result"], "dry-run")
        code, _, err = self.pin("--dry-run", env={"HERDR_PANE_ID": "w:2"})
        self.assertEqual(code, 3)
        self.assertIn("only the pin owner (Strategy)", err)

    def test_held_meta_lock_is_named(self) -> None:
        self.land_both()
        lock = Path(git(self.world.meta, "rev-parse", "--absolute-git-dir")) / "fleet-meta"
        pin_module = lib("meta_pin")
        original = pin_module.LOCK_SECONDS
        pin_module.LOCK_SECONDS = 0.1
        self.addCleanup(setattr, pin_module, "LOCK_SECONDS", original)
        with locked_file.locked(lock):
            code, _, err = self.pin()
        self.assertEqual(code, 3)
        self.assertIn("fleet-meta.lock", err)


class ReviewFixTests(UnitCase):
    def test_option_shaped_branch_is_refused_without_running_it(self) -> None:
        marker = self.world.base / "pwned"
        for branch in (f"--upload-pack=touch {marker}", "bad..name"):
            with self.subTest(branch=branch):
                git(self.world.meta, "config", "-f", ".gitmodules", "submodule.lib.branch", branch)
                self.gate("lib")
                self.gate("app")
                for argv in (("landing", "--unit", "u12"), ("pin", "--unit", "u12", "--dry-run")):
                    code, _, _, err = self.world.run(*argv)
                    self.assertEqual(code, 3, err)
                    self.assertIn("not a valid branch", err)
                self.assertFalse(marker.exists())

    def test_landing_does_not_call_unusable_evidence_green(self) -> None:
        self.gate("lib", command="make test")
        self.gate("app")
        code, document = self.landing()
        self.assertEqual((code, document["result"]), (3, "hold"))
        self.assertEqual(document["children"][0]["state"], "red")
        self.assertIn("not the gate", document["children"][0]["problem"])

    def test_staged_pointer_of_an_ignored_submodule_is_refused(self) -> None:
        for child in ("lib", "app"):
            self.gate(child)
            self.world.land(self.trees[child])
        meta = self.world.meta
        git(meta, "config", "-f", ".gitmodules", "submodule.app.ignore", "all")
        git(meta, "commit", "-q", "-am", "ignore app")
        git(meta, "update-index", "--cacheinfo", f"160000,{self.commits['app']},app")
        code, _, err = self.pin()
        self.assertEqual(code, 3)
        self.assertIn("holds staged changes", err)

    def test_fleet_suffix_of_the_caller_must_match(self) -> None:
        for child in ("lib", "app"):
            self.gate(child)
            self.world.land(self.trees[child])
        config = self.world.agents / "fleet-config.yaml"
        config.write_text("fleet: demo\n" + config.read_text(encoding="utf-8"), encoding="utf-8")
        for name, expected in (("Captain@demo", 0), ("Captain@other", 3)):
            with self.subTest(name=name):
                self.world.herdr.answers[("agent", "list")] = agent_list_json(agent("w:1", name, "claude"))
                code, _, err = self.pin("--dry-run", env={"HERDR_PANE_ID": "w:1"})
                self.assertEqual(code, expected, err)

    def test_failed_unstage_is_reported(self) -> None:
        for child in ("lib", "app"):
            self.gate(child)
            self.world.land(self.trees[child])

        def failing(argv: list[str]) -> tuple[int, str, str]:
            if argv[3] in ("commit", "reset"):
                return 1, "", f"{argv[3]} broke"
            return git_run(argv)

        code, _, _, err = self.world.run("pin", "--unit", "u12", runner=failing)
        self.assertEqual(code, 1)
        self.assertIn("commit broke", err)
        self.assertIn("reset broke", err)


class GitRunnerTests(unittest.TestCase):
    def test_old_pin_owner_role_resolves_to_the_captain_entry(self) -> None:
        owner = lib("meta_pin").pin_owner("lead", {"Commander": {"role": "captain"}})
        self.assertEqual(owner, "Commander")

    def test_pin_owner_fallback_preserves_captain_and_named_owner_precedence(self) -> None:
        resolver = lib("meta_pin").pin_owner
        entries = {"Strategy": {"role": "admiral"}}
        self.assertEqual(resolver("captain", entries), "Strategy")
        self.assertEqual(resolver("lead", entries), "Strategy")
        self.assertEqual(resolver("Builder", entries), "Builder")
        self.assertEqual(resolver("captain", {**entries, "captain": {}}), "captain")
        self.assertEqual(resolver("captain", {**entries, "Commander": {"role": "captain"}}), "Commander")
        self.assertIsNone(resolver("captain", {"Builder": {}}))
        self.assertIsNone(resolver("captain", {"admiral": {}}))

    def test_missing_program_and_failed_call(self) -> None:
        with self.assertRaises(lib("errors").FleetError):
            meta_repo.default_run(["no-such-program-xyz"])
        with self.assertRaises(lib("errors").FleetError):
            meta_repo.Git(git_run).out(Path("/"), "no-such-subcommand")


if __name__ == "__main__":
    unittest.main()
