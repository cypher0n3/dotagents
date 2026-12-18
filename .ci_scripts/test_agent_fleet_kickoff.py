#!/usr/bin/env python3
"""Tests for kickoff, the raw-herdr audit, the board reads, the herdr reader, and the repo-hygiene counter."""

from __future__ import annotations

import copy
import io
import json
import os
import shutil
import tempfile
import time
import unittest
import unittest.mock
from datetime import datetime
from pathlib import Path

from agent_fleet_test_support import (NO_XDG_ENV, SKILL, FakeHerdrRun, agent, agent_list_json, call_main, lib,
                                      make_repo, make_work_root, run_script, script)
from git_test_support import git, scrubbed_os_environ
from scratch_env import make_temp_dir

kickoff = lib("kickoff")
herdr = lib("herdr")
board = lib("board")
hygiene = lib("hygiene")
audit = lib("audit")
repo_hygiene = lib("repo_hygiene")
policy_mod = lib("policy")
yamlio = lib("yamlio")
errors = lib("errors")

NOW = datetime(2026, 12, 11, 9, 30)
BOARD = """todos:
  - id: t1
    title: Mine pending
    status: pending
    assignee:
      kind: agent
      agent_type: coder
    repos:
      - app
  - id: t2
    title: Mine done
    status: done
    assignee:
      kind: agent
      agent_type: coder
  - id: t3
    title: Captain in progress
    status: in_progress
    repos:
      - app
    lands_together: true
    assignee:
      kind: agent
      agent_type: captain
  - id: p1
    title: Pool unit
    tags:
      - pool
  - id: p2
    title: Taken pool unit
    tags:
      - pool
    assignee:
      kind: agent
      agent_type: coder
"""


class KickoffCase(unittest.TestCase):
    def setUp(self) -> None:
        self.enterContext(scrubbed_os_environ())
        self.base = make_temp_dir(self)
        self.root = make_work_root(self.base)
        (self.root / "agents" / "fleet-config.yaml").write_text(yamlio.dump_yaml({"agents": {
            name: {"purpose": "Works.", "kind": "pi"} for name in ("captain", "coder")}}), encoding="utf-8")
        (self.root / "agents" / "_data" / "todos.yaml").write_text(BOARD, encoding="utf-8")
        (self.root / "agents" / "_data" / "decisions.yaml").write_text("", encoding="utf-8")
        self.run = FakeHerdrRun({("agent", "list"): agent_list_json(agent("w1:p1", "captain"),
                                                                    agent("w1:p2", "coder", status="working"))})
        self.env = {"HERDR_ENV": "1", **NO_XDG_ENV}

    def kick(self, argv: list[str], cwd: Path | None = None, git_runner=hygiene.git_runner) -> tuple[int, str, str]:
        return call_main(kickoff.main, argv, lambda out, err: kickoff.Io(
            env=self.env, cwd=cwd or self.root / "agents" / "coder", herdr=herdr.Herdr(self.run), git=git_runner,
            now=lambda: NOW, out=out, err=err))

    def parsed(self, text: str) -> dict:
        return yamlio.plain(yamlio.yaml_lite.loads(text))


class KickoffTests(KickoffCase):
    def test_every_section_key_is_present_for_a_worker(self) -> None:
        code, out, err = self.kick([])
        self.assertEqual((code, err), (0, ""))
        doc = self.parsed(out)
        self.assertEqual(list(doc), ["kickoff", "liveness", "todos", "inbox", "rules", "repos", "done", "Summary"])
        self.assertEqual(doc["kickoff"]["agent"], "coder")
        self.assertEqual(doc["kickoff"]["identity_from"], "cwd")
        self.assertEqual(doc["kickoff"]["when"], "2026-12-11 09:30")

    def test_captain_gets_evergreen_block_with_pool_and_audit(self) -> None:
        code, out, _ = self.kick([], cwd=self.root / "agents" / "captain")
        doc = self.parsed(out)
        self.assertEqual(code, 0)
        self.assertEqual(list(doc)[-3:], ["evergreen", "done", "Summary"])
        self.assertEqual(doc["evergreen"]["pool_unstarted"], 1)
        self.assertIn("--tag pool", doc["evergreen"]["pool"])
        self.assertEqual(doc["evergreen"]["audit"], {"unexplained": [], "documented_exceptions": []})
        self.assertIn("ALARM: under-dispatch", doc["evergreen"]["procedure"])
        self.assertIn(lib("wakefile").NO_IDLE, doc["evergreen"]["procedure"])

    def test_missing_fleet_decision_log_is_reported_with_the_fix(self) -> None:
        (self.root / "agents" / "_data" / "decisions.yaml").unlink()
        code, out, _ = self.kick([])
        doc = self.parsed(out)
        self.assertEqual(code, 0)
        self.assertEqual(list(doc)[-3:], ["decision_log", "done", "Summary"])
        self.assertEqual(doc["decision_log"]["missing"], "agents/_data/decisions.yaml")
        self.assertIn("decision_log.py init --fleet", doc["decision_log"]["fix"])

    def test_captain_name_flag(self) -> None:
        doc = self.parsed(self.kick(["--captain-name", "coder"])[1])
        self.assertIn("evergreen", doc)

    def fleet_policy(self, **work: object) -> None:
        base = self.base
        policy = copy.deepcopy(policy_mod.DEFAULT_POLICY)
        policy["captains"] = [policy_mod.new_captain("work_area", str(self.root), NO_XDG_ENV),
                              policy_mod.new_captain("work_area", "/x", NO_XDG_ENV)]
        policy["captains"][0]["name"] = "boss"
        policy["captains"][1].update(name="captain", workspace_id="w2", worker_workspace_id="w2")
        policy["work"].update(work)
        config = base / "cfg" / "agent-fleet" / "fleets" / "alpha"
        config.mkdir(parents=True, exist_ok=True)
        (config / "policy.yaml").write_text(yamlio.dump_yaml(policy), encoding="utf-8")
        path = self.root / "agents" / "fleet-config.yaml"
        data = yamlio.yaml_lite.load(path)
        data["agents"]["boss"] = {"purpose": "Dispatches.", "kind": "pi"}
        path.write_text(yamlio.dump_yaml(data), encoding="utf-8")
        self.env.update(HOME=str(base), XDG_CONFIG_HOME=str(base / "cfg"), FLEET_MONITOR_FLEET="alpha")

    def test_board_and_captain_name_come_from_the_fleet_policy(self) -> None:
        (self.root / "agents" / "_data" / "todos.yaml").rename(self.root / "agents" / "board.yaml")
        self.fleet_policy(todos="agents/board.yaml")
        (self.root / "agents" / "boss" / "_inbox" / "read").mkdir(parents=True)
        (self.root / "agents" / "boss" / "_inbox" / ".gitignore").write_text("*\n", encoding="utf-8")
        code, out, err = self.kick([], cwd=self.root / "agents" / "boss")
        self.assertEqual((code, err), (0, "Note: defaulted --fleet to alpha\n"))
        doc = self.parsed(out)
        self.assertEqual(doc["todos"]["source"], "agents/board.yaml")
        self.assertEqual(doc["evergreen"]["pool_unstarted"], 1)
        self.assertIn("--file agents/board.yaml", doc["evergreen"]["pool"])
        self.assertIn("Update agents/board.yaml", doc["rules"]["todo_hygiene"])
        code, out, _ = self.kick(["--captain-name", "captain"], cwd=self.root / "agents" / "boss")
        self.assertEqual(code, 0)
        self.assertNotIn("evergreen", self.parsed(out))

    def test_acting_admiral_keeps_captain_block_and_the_mail_drain_convention(self) -> None:
        self.fleet_policy()
        policy_path = Path(self.env["XDG_CONFIG_HOME"]) / "agent-fleet" / "fleets" / "alpha" / "policy.yaml"
        policy = yamlio.load_mapping(policy_path)
        policy["admiral"] = {
            **policy["captains"][0], "operator_inbox": str(self.root / "operator_inbox"), "urgent_push": []}
        policy["captains"] = []
        policy_path.write_text(yamlio.dump_yaml(policy), encoding="utf-8")
        inbox = self.root / "agents" / "boss" / "_inbox"
        (inbox / "read").mkdir(parents=True)
        (inbox / ".gitignore").write_text("*\n", encoding="utf-8")
        (inbox / ".temporary").write_text("not a message", encoding="utf-8")
        (inbox / "brief.md").write_text("assigned work", encoding="utf-8")
        for argv in ([], ["--captain-name", "boss"], ["--lead-name", "BOSS"]):
            with self.subTest(argv=argv):
                code, out, err = self.kick(argv, cwd=inbox.parent)
                self.assertEqual(code, 0, err)
                doc = self.parsed(out)
                self.assertIn("evergreen", doc)
                self.assertEqual(doc["inbox"]["unread"], ["brief.md"])
                self.assertEqual(doc["inbox"]["convention"],
                                 "drain with python3 ~/.agents/skills/agent-fleet/scripts/agent_mail.py drain, "
                                 "which moves each printed item to agents/boss/_inbox/read/")
                truth = doc["rules"]["sources_of_truth"]
                self.assertIn("~/.agents/skills/agent-fleet/references/fleet-rules.md#lane-limits", truth)
                self.assertTrue((SKILL / "references" / "fleet-rules.md").is_file())
                self.assertNotIn("dispatch-protocol.md", truth)

    def test_a_work_root_outside_the_fleet_or_a_bad_policy_keeps_the_defaults(self) -> None:
        self.fleet_policy(todos="agents/board.yaml")
        other = make_work_root(self.base / "elsewhere")
        (other / "agents" / "fleet-config.yaml").write_text(yamlio.dump_yaml({"agents": {
            "captain": {"purpose": "Captains.", "kind": "pi"}}}), encoding="utf-8")
        (other / "agents" / "_data" / "todos.yaml").write_text(BOARD, encoding="utf-8")
        code, out, _ = self.kick([], cwd=other / "agents" / "captain")
        self.assertEqual(code, 0)
        self.assertEqual(self.parsed(out)["todos"]["source"], "agents/_data/todos.yaml")
        self.assertIn("evergreen", self.parsed(out))
        config = Path(self.env["XDG_CONFIG_HOME"]) / "agent-fleet" / "fleets" / "alpha" / "policy.yaml"
        config.write_text("tick_seconds: 1\n", encoding="utf-8")
        code, out, err = self.kick([], cwd=self.root / "agents" / "captain")
        self.assertEqual(code, 1)
        self.assertIn("Error: fleet policy unusable", err)
        self.assertEqual(self.parsed(out)["todos"]["source"], "agents/_data/todos.yaml")

    def test_liveness_marks_you_and_skips_outside_herdr(self) -> None:
        doc = self.parsed(self.kick([])[1])
        expected = {"pane": "w1:p2", "state": "working", "name": "coder", "you": True}
        self.assertEqual(doc["liveness"]["agents"][1], expected)
        self.env = dict(NO_XDG_ENV)
        doc = self.parsed(self.kick([])[1])
        self.assertEqual(doc["liveness"]["agents"], "(not inside herdr - skipped)")

    def test_herdr_failure_is_reported_and_the_rest_prints(self) -> None:
        self.run.answers[("agent", "list")] = herdr.HerdrUnavailable("down")
        code, out, err = self.kick([])
        self.assertEqual(code, 1)
        self.assertIn("Error: herdr agent list failed", err)
        self.assertIn("todos", self.parsed(out))

    def test_todos_mine_open_and_repo_fields(self) -> None:
        todos = self.parsed(self.kick([])[1])["todos"]
        self.assertEqual((todos["open"], todos["mine"]), (2, 3))
        self.assertEqual(todos["items"][0], {"status": "pending", "id": "t1", "title": "Mine pending",
                                             "repos": ["app"]})
        captain = self.parsed(self.kick([], cwd=self.root / "agents" / "captain")[1])["todos"]["items"][0]
        self.assertTrue(captain["lands_together"])

    def test_todos_truncate_with_pointer(self) -> None:
        tasks = [{"id": f"t{i}", "title": "x", "assignee": {"kind": "agent", "agent_type": "coder"}}
                 for i in range(25)]
        (self.root / "agents" / "_data" / "todos.yaml").write_text(yamlio.dump_yaml({"todos": tasks}),
                                                                   encoding="utf-8")
        items = self.parsed(self.kick([])[1])["todos"]["items"]
        self.assertEqual(len(items), 21)
        self.assertEqual(items[-1], "... 5 more; rerun with --all or read agents/_data/todos.yaml")
        for switch in ("--all", "--full"):
            with self.subTest(switch=switch):
                self.assertEqual(len(self.parsed(self.kick([switch])[1])["todos"]["items"]), 25)

    def test_unread_inbox_is_capped_and_counted_in_the_summary(self) -> None:
        inbox = self.root / "agents" / "coder" / "_inbox"
        inbox.mkdir(exist_ok=True)
        for index in range(22):
            (inbox / f"m{index:02d}.md").write_text("x", encoding="utf-8")
        code, out, _err = self.kick([])
        self.assertEqual(code, 0)
        unread = self.parsed(out)["inbox"]["unread"]
        self.assertEqual(unread[-1], "... 2 more; rerun with --all or read agents/coder/_inbox/")
        self.assertEqual(out.splitlines()[-1], "Summary: 2 open tasks; 22 unread; 0 errors")

    def test_missing_board_is_reported(self) -> None:
        (self.root / "agents" / "_data" / "todos.yaml").unlink()
        code, out, err = self.kick([], cwd=self.root / "agents" / "captain")
        self.assertEqual(code, 1)
        self.assertIn("todo board unreadable", err)
        doc = self.parsed(out)
        self.assertIn("error", doc["todos"])
        self.assertEqual(doc["evergreen"]["pool_unstarted"], 0)

    def test_liveness_marks_the_caller_without_regard_to_name_case(self) -> None:
        self.run.answers[("agent", "list")] = agent_list_json(agent("w1:p1", "captain"), agent("w1:p2", "CODER"))
        code, out, err = self.kick([])
        self.assertEqual(code, 0, err)
        rows = self.parsed(out)["liveness"]["agents"]
        self.assertTrue(next(row for row in rows if row["name"] == "CODER")["you"])

    def test_captain_name_option_matches_without_regard_to_case(self) -> None:
        code, out, err = self.kick(["--captain-name", "CAPTAIN"], cwd=self.root / "agents" / "captain")
        self.assertEqual(code, 0, err)
        self.assertIn("evergreen", self.parsed(out))

    def test_inbox_lists_unread_only(self) -> None:
        inbox = self.root / "agents" / "coder" / "_inbox"
        (inbox / "2026-12-11-captain-task.md").write_text("x", encoding="utf-8")
        (inbox / "read" / "old.md").write_text("x", encoding="utf-8")
        doc = self.parsed(self.kick([])[1])["inbox"]
        self.assertEqual(doc["unread"], ["2026-12-11-captain-task.md"])
        self.assertEqual(doc["convention"],
                         "drain with python3 ~/.agents/skills/agent-fleet/scripts/agent_mail.py drain, "
                         "which moves each printed item to agents/coder/_inbox/read/")

    def test_unreadable_inbox_is_reported(self) -> None:
        inbox = self.root / "agents" / "coder" / "_inbox"
        (inbox / "read").rmdir()
        (inbox / ".gitignore").unlink()
        inbox.rmdir()
        inbox.write_text("not a directory", encoding="utf-8")
        code, out, err = self.kick([])
        self.assertEqual(code, 1)
        self.assertIn("inbox unreadable", err)
        self.assertIn("error", self.parsed(out)["inbox"])

    def test_rules_are_block_scalars_with_the_send_line(self) -> None:
        _, out, _ = self.kick([])
        self.assertIn("safe_send_gate: |", out)
        rules = self.parsed(out)["rules"]
        self.assertIn("references/fleet-rules.md#safe-send-integration", rules["safe_send_gate"])
        self.assertIn("agents/coder/AGENTS.md", rules["task_start_ritual"])

    def test_identity_errors(self) -> None:
        code, _, err = self.kick([], cwd=self.root)
        self.assertEqual(code, 1)
        self.assertIn("cwd is outside a known agent folder", err)
        code, _, err = self.kick([], cwd=self.root / "agents" / "_data")
        self.assertIn("cwd is outside a known agent folder", err)
        code, _, err = self.kick([], cwd=self.base)
        self.assertIn("no work root", err)

    def test_invalid_kinds_override_stops(self) -> None:
        path = self.root / "agents" / "fleet-config.yaml"
        path.write_text(path.read_text(encoding="utf-8") + "kinds:\n  pi: x\n", encoding="utf-8")
        code, out, err = self.kick([])
        self.assertEqual((code, out), (1, ""))
        self.assertIn("agent kind 'pi' in the override must be a mapping", err)
        self.assertNotIn("both", err)

    def test_work_root_from_env_still_requires_an_agent_folder(self) -> None:
        self.env["AGENT_WORK_ROOT"] = str(self.root)
        code, out, err = self.kick([], cwd=self.base)
        self.assertEqual((code, out), (1, ""))
        self.assertIn("known agent folder", err)


class KickoffRepoTests(KickoffCase):
    def test_per_repo_status_counts_and_collisions_from_agent_home(self) -> None:
        app = make_repo(self.root / "repos" / "app", branches=3)
        make_repo(self.root / "repos" / "meta")
        (app / "new.txt").write_text("x", encoding="utf-8")
        code, out, _ = self.kick([], cwd=self.root / "agents" / "coder")
        repos = self.parsed(out)["repos"]
        self.assertEqual(code, 0)
        self.assertEqual(repos[0]["name"], "app")
        self.assertEqual(repos[0]["status"], ["?? new.txt"])
        self.assertEqual((repos[0]["branches"], repos[0]["worktrees"]), (3, 1))
        self.assertEqual(repos[0]["collisions"], ["t3 (captain)"])
        self.assertEqual((repos[1]["status"], repos[1]["collisions"]), ("clean", "none"))

    def test_long_status_is_summarized(self) -> None:
        app = make_repo(self.root / "repos" / "app")
        for index in range(12):
            (app / f"f{index}.txt").write_text("x", encoding="utf-8")
        status = self.parsed(self.kick([])[1])["repos"][0]["status"]
        self.assertEqual(len(status), 11)
        self.assertIn("2 more; run git status in repos/app", status[-1])

    def test_git_failure_is_reported(self) -> None:
        (self.root / "repos" / "plain").mkdir()
        code, out, err = self.kick([])
        self.assertEqual(code, 1)
        self.assertIn("git status failed", err)
        self.assertIn("error", self.parsed(out)["repos"][0])


class AuditTests(unittest.TestCase):
    def test_clean_and_dirty_homes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = make_work_root(Path(tmp))
            (root / "agents" / "fleet-config.yaml").write_text(yamlio.dump_yaml({"agents": {
                "coder": {"purpose": "Codes.", "kind": "pi"}}}), encoding="utf-8")
            config = lib("workroot").config_for(NO_XDG_ENV, root)
            self.assertEqual(audit.raw_herdr_hits(config), {"unexplained": [], "documented_exceptions": []})
            home = root / "agents" / "coder"
            (home / "notes.md").write_text("ok\nherdr agent prompt captain hi\n"
                                           "python3 herdr_send.py prompt captain --text x\nherdr pane run w1:p1 ls\n",
                                           encoding="utf-8")
            (home / "bin.dat").write_bytes(b"\xff\xfeherdr agent prompt")
            (home / "big.txt").write_text("send-text\n" * 200_000, encoding="utf-8")
            (home / "link.md").symlink_to(home / "notes.md")
            (root / "agents" / "coder" / "_inbox" / "x.md").write_text("send-text", encoding="utf-8")
            self.assertEqual([hit["path:line"] for hit in audit.raw_herdr_hits(config)["unexplained"]],
                             ["agents/coder/notes.md:2", "agents/coder/notes.md:4"])


class BoardTests(unittest.TestCase):
    def test_reads_and_classification(self) -> None:
        tasks = [{"status": "pending", "assignee": {"kind": "agent"}}, {"assignee": {"kind": "agent"}},
                 {"status": "in_progress", "assignee": {"kind": "agent"}},
                 {"status": "blocked", "assignee": {"kind": "agent"}},
                 {"status": "pending", "assignee": {"kind": "human", "name": "op"}},
                 {"status": "done", "tags": ["pool"]}, {"tags": ["pool"]}, {"tags": ["pool"], "assignee": "x"}]
        self.assertEqual(len(board.actionable(tasks, ["pending", "in_progress", "blocked"], ["agent"])), 4)
        self.assertEqual(len(board.actionable(tasks, ["pending"], ["agent", "human"])), 4)
        self.assertEqual(len(board.blocked(tasks)), 1)
        self.assertEqual(sum(board.is_unstarted_pool(t) for t in tasks), 1)
        self.assertEqual(board.assignee_name(tasks[4]), "op")

    def test_bad_boards(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "todos.yaml"
            with self.assertRaises(errors.FleetError):
                board.load_board(path)
            path.write_text("todos:\n  - plain\n", encoding="utf-8")
            with self.assertRaises(errors.FleetError):
                board.load_board(path)
            path.write_text("meta: {}\n", encoding="utf-8")
            self.assertEqual(board.load_board(path), [])


class HerdrReaderTests(unittest.TestCase):
    def test_reader_parses_agent_list_get_and_pane_reads(self) -> None:
        run = FakeHerdrRun({
            ("agent", "list"): agent_list_json(agent("w2:p1", "a", kind="claude", agent_session={"value": "u1"}),
                                               {"name": "nopane"}),
            ("agent", "get"): json.dumps({"result": {"agent": {"agent_status": "idle"}}}),
            ("pane", "list"): json.dumps({"result": {"panes": [{"pane_id": "w1:p1"}, {}]}}),
            ("pane", "read", "w1:p1", "--source", "recent"): "a\nb\nc\n",
            ("pane", "read", "w1:p1", "--source", "visible"): "x\ny\n",
        })
        reader = herdr.Herdr(run)
        found = herdr.seats(reader.agents(), {"claude": {"state_field": "agent_status"}})
        self.assertEqual(found, [herdr.Seat("w2:p1", "a", "claude", "idle", "w2", "u1")])
        self.assertEqual(reader.agent("w1:p1"), {"agent_status": "idle"})
        self.assertEqual(reader.panes(), {"w1:p1"})
        self.assertEqual(reader.tail("w1:p1", 2), ["b", "c"])
        self.assertEqual(reader.visible("w1:p1"), ["x", "y"])
        self.assertEqual(run.calls[3], ["pane", "read", "w1:p1", "--source", "recent", "--lines", "2"])
        self.assertEqual(herdr.workspace_of({"pane_id": "w1:p1", "workspace_id": "ws"}), "ws")
        self.assertEqual(herdr.seats([{"pane_id": "p", "agent_session": {"agent": "x"}}], {})[0].state, "unknown")

    def test_bad_json_and_missing_result(self) -> None:
        for text in ("not json", "[]", json.dumps({"result": []})):
            with self.assertRaises(herdr.HerdrUnavailable):
                herdr.Herdr(FakeHerdrRun({("agent", "list"): text})).agents()

    def test_subprocess_runner(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            fake = Path(tmp) / "herdr"
            fake.write_text("#!/bin/sh\n[ \"$1\" = ok ] && { echo fine; exit 0; }\necho bad >&2\nexit 3\n",
                            encoding="utf-8")
            fake.chmod(0o755)
            with unittest.mock.patch.dict("os.environ", {"PATH": tmp}):
                self.assertEqual(herdr.subprocess_runner(["ok"]), "fine\n")
                with self.assertRaises(herdr.HerdrUnavailable) as caught:
                    herdr.subprocess_runner(["agent", "list"])
                self.assertIn("bad", str(caught.exception))
                fake.write_text("", encoding="utf-8")
                fake.chmod(0o644)
                with self.assertRaises(herdr.HerdrUnavailable):
                    herdr.subprocess_runner(["agent", "list"])
            with unittest.mock.patch.dict("os.environ", {"PATH": str(Path(tmp) / "none")}):
                with self.assertRaises(herdr.HerdrUnavailable):
                    herdr.subprocess_runner(["agent", "list"])

    def test_subprocess_runner_timeout_is_herdr_unavailable(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            fake = Path(tmp) / "herdr"
            sleep = shutil.which("sleep")
            fake.write_text(f"#!/bin/sh\n{sleep} 30 &\nexec {sleep} 30\n", encoding="utf-8")
            fake.chmod(0o755)
            start = time.monotonic()
            with unittest.mock.patch.dict("os.environ", {"PATH": tmp}):
                with self.assertRaises(herdr.HerdrUnavailable) as caught:
                    herdr.subprocess_runner(["agent", "list"], timeout=0.2)
            self.assertLess(time.monotonic() - start, 10)
            self.assertIn("timed out after 0.2 s", str(caught.exception))

    def test_subprocess_runner_os_error(self) -> None:
        with unittest.mock.patch("shutil.which", return_value="/x"), \
                unittest.mock.patch("subprocess.Popen", side_effect=OSError("boom")):
            with self.assertRaises(herdr.HerdrUnavailable):
                herdr.subprocess_runner(["agent", "list"])


class RepoHygieneTests(unittest.TestCase):
    def setUp(self) -> None:
        self.enterContext(scrubbed_os_environ())
        self.base = make_temp_dir(self)
        self.root = make_work_root(self.base)

    def run_cli(self, argv: list[str], cwd: Path | None = None,
                env: dict | None = None) -> tuple[int, dict | None, str]:
        out, err = io.StringIO(), io.StringIO()
        code = repo_hygiene.main(argv, env={**NO_XDG_ENV, **(env or {})}, cwd=cwd or self.root, git=hygiene.git_runner,
                                 out=out, err=err)
        parsed = yamlio.plain(yamlio.yaml_lite.loads(out.getvalue())) if out.getvalue() else None
        return code, parsed, err.getvalue()

    def test_counts_and_over_cap_flag(self) -> None:
        app = make_repo(self.root / "repos" / "app", branches=4)
        git(app, "worktree", "add", "-q", str(self.base / "app_wt"), "-b", "wt")
        make_repo(self.root / "repos" / "meta")
        code, doc, _ = self.run_cli(["--branch-cap", "4", "--worktree-cap", "1"])
        self.assertEqual(code, repo_hygiene.OVER_CAP_EXIT)
        self.assertEqual(doc["repos"][0], {"name": "app", "branches": 5, "branch_cap": 4, "worktrees": 2,
                                           "worktree_cap": 1, "over_cap": True})
        self.assertFalse(doc["repos"][1]["over_cap"])
        self.assertEqual(self.run_cli(["--branch-cap", "5", "--worktree-cap", "2"])[0], 0)

    def test_a_worktree_under_repos_counts_its_repository_once(self) -> None:
        app = make_repo(self.root / "repos" / "app")
        git(app, "worktree", "add", "-q", str(self.root / "repos" / "app_wt"), "-b", "wt")
        code, doc, _ = self.run_cli([])
        self.assertEqual(code, 0)
        self.assertEqual([entry["name"] for entry in doc["repos"]], ["app"])
        self.assertEqual(doc["repos"][0]["worktrees"], 2)

    def test_defaults_and_no_repos(self) -> None:
        (self.root / "repos").rmdir()
        code, doc, _ = self.run_cli([])
        self.assertEqual((code, doc), (0, {"repos": []}))
        self.assertEqual(hygiene.declared_repos(self.root), [])

    def test_git_error_entry_and_exit(self) -> None:
        (self.root / "repos" / "plain").mkdir()
        code, doc, err = self.run_cli([])
        self.assertEqual(code, 1)
        self.assertIn("error", doc["repos"][0])
        self.assertIn("Error:", err)

    def test_no_work_root_and_bad_cap(self) -> None:
        code, doc, err = self.run_cli([], cwd=self.base)
        self.assertEqual((code, doc), (1, None))
        self.assertIn("no work root", err)
        with self.assertRaises(SystemExit), unittest.mock.patch("sys.stderr", io.StringIO()):
            repo_hygiene.parse_args(["--branch-cap", "-1"])

    def fleet_env(self, hygiene_caps: dict | None) -> dict:
        base = self.base
        policy = copy.deepcopy(policy_mod.DEFAULT_POLICY)
        policy["captains"] = [policy_mod.new_captain("work_area", str(self.root), NO_XDG_ENV)]
        if hygiene_caps is not None:
            policy["quartermaster"] = {
                "name": "coord", "inbox": str(base / "c"), "operator_inbox": str(base / "c"), "urgent_push": [],
                "budget": {"over_pace_percent": 1, "behind_pace_percent": 1, "small_adjustment_max_percent": 1},
                "hygiene": hygiene_caps}
        config = base / "cfg" / "agent-fleet" / "fleets" / "alpha"
        config.mkdir(parents=True)
        (config / "policy.yaml").write_text(yamlio.dump_yaml(policy), encoding="utf-8")
        return {"HOME": str(base), "XDG_CONFIG_HOME": str(base / "cfg"), "XDG_STATE_HOME": str(base / "state")}

    def test_fleet_caps_from_policy_and_result_file(self) -> None:
        make_repo(self.root / "repos" / "app", branches=2)
        env = self.fleet_env({"branch_cap": 1, "worktree_cap": 5})
        code, doc, _ = self.run_cli(["--fleet", "alpha", "--result", "quartermaster/hygiene.yaml"], env=env)
        self.assertEqual(code, repo_hygiene.OVER_CAP_EXIT)
        self.assertEqual(doc["repos"][0], {"captain": "captain", "name": "app", "branches": 2, "branch_cap": 1,
                                           "worktrees": 1, "worktree_cap": 5, "over_cap": True})
        result = Path(env["XDG_STATE_HOME"]) / "quartermaster" / "hygiene.yaml"
        self.assertEqual(yamlio.plain(yamlio.load_yaml(result)), doc)

    def test_fleet_default_caps_flag_override_and_absolute_result(self) -> None:
        make_repo(self.root / "repos" / "app")
        env = self.fleet_env(None)
        absolute = self.base / "abs.yaml"
        code, doc, _ = self.run_cli(["--fleet", "alpha", "--worktree-cap", "0", "--result", str(absolute)], env=env)
        self.assertEqual(code, repo_hygiene.OVER_CAP_EXIT)
        self.assertEqual((doc["repos"][0]["branch_cap"], doc["repos"][0]["worktree_cap"]), (20, 0))
        self.assertTrue(absolute.is_file())

    def test_fleet_errors(self) -> None:
        env = self.fleet_env(None)
        code, doc, err = self.run_cli(["--fleet", "beta"], env=env)
        self.assertEqual((code, doc), (1, None))
        self.assertIn("Error:", err)
        blocker = self.base / "file"
        blocker.write_text("", encoding="utf-8")
        code, doc, err = self.run_cli(["--fleet", "alpha", "--result", str(blocker / "r.yaml")], env=env)
        self.assertEqual((code, doc), (1, None))
        self.assertIn("Error:", err)

    def test_missing_git(self) -> None:
        with unittest.mock.patch("shutil.which", return_value=None):
            with self.assertRaises(errors.FleetError):
                hygiene.git_runner(["status"], self.root)


class EntryPointTests(unittest.TestCase):
    def test_scripts_run_as_main(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = make_work_root(Path(tmp))
            (root / "agents" / "fleet-config.yaml").write_text(yamlio.dump_yaml({"agents": {
                "coder": {"purpose": "Codes.", "kind": "pi"}}}), encoding="utf-8")
            env = {"AGENT_WORK_ROOT": str(root), "PATH": os.environ.get("PATH", ""), **NO_XDG_ENV}
            code, out, _ = run_script("kickoff.py", [], env, root / "agents" / "coder")
            self.assertEqual(code, 0)
            self.assertIn("kickoff:", out)
            code, out, _ = run_script("repo_hygiene.py", [], env, Path(tmp))
            self.assertEqual((code, out), (0, "repos: []\n"))

    def test_scripts_import_without_running(self) -> None:
        for name in ("kickoff", "repo_hygiene"):
            self.assertTrue(hasattr(script(name), "__doc__"))


if __name__ == "__main__":
    unittest.main()
