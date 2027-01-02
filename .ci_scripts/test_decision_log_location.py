#!/usr/bin/env python3
"""Offline tests for decision-log locations, log ids, citations, evidence, strict mode, and concurrent writers."""

from __future__ import annotations

import importlib
import os
import subprocess
import sys
import textwrap
import unittest
from pathlib import Path
from unittest import mock

from decision_log_test_support import ENTRY, NOW, LogTestCase, cli

location = importlib.import_module("decision_log_lib.location")
errors = importlib.import_module("decision_log_lib.errors")


class ContextTests(LogTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.fleet = self.root / "Alpha Fleet"
        (self.fleet / "agents" / "captain").mkdir(parents=True)
        (self.fleet / "agents" / "_data").mkdir()
        (self.fleet / "agents" / "fleet-config.yaml").write_text(
            "agents:\n  captain:\n    purpose: Captains.\n    kind: pi\n", encoding="utf-8")
        self.inside = self.fleet / "repos" / "app"
        self.inside.mkdir(parents=True)
        self.outside = self.root / "elsewhere"
        self.outside.mkdir()
        self.fleet_log = self.fleet / "agents" / "_data" / "decisions.yaml"

    def context(self, env: dict, cwd: Path, strict: bool = False):
        return location.Context({"XDG_CONFIG_HOME": os.environ["XDG_CONFIG_HOME"], **env}, cwd, strict)

    def test_log_path_resolution_order(self) -> None:
        cases = (
            ({"DECISION_LOG_FILE": "/x/l.yaml", "AGENT_WORK_ROOT": str(self.fleet)}, self.inside, Path("/x/l.yaml")),
            ({"AGENT_WORK_ROOT": str(self.fleet)}, self.outside, self.fleet_log),
            ({}, self.inside, self.fleet_log),
            ({}, self.fleet, self.fleet_log),
            ({"XDG_DATA_HOME": "/data"}, self.outside, Path("/data/decision-log/decisions.yaml")),
            ({"XDG_DATA_HOME": "", "HOME": "/u"}, self.outside, Path("/u/.local/share/decision-log/decisions.yaml")),
            ({"XDG_DATA_HOME": " ", "HOME": "/u"}, self.outside, Path("/u/.local/share/decision-log/decisions.yaml")),
        )
        for env, cwd, expected in cases:
            with self.subTest(env=env, cwd=cwd):
                self.assertEqual(self.context(env, cwd).log_path(None), expected)
        self.assertEqual(self.context({}, self.outside).log_path(Path("given")), Path("given"))

    def test_work_root_without_agents_is_an_error(self) -> None:
        with self.assertRaisesRegex(errors.DecisionLogError, "holds no agents"):
            self.context({"AGENT_WORK_ROOT": str(self.outside)}, self.inside).log_path(None)

    def test_strict_mode_refuses_the_per_user_log(self) -> None:
        with self.assertRaisesRegex(errors.DecisionLogError, "strict fleet mode"):
            self.context({}, self.outside, strict=True).log_path(None)
        self.assertEqual(self.context({}, self.inside, strict=True).log_path(None), self.fleet_log)
        self.assertEqual(self.context({}, self.outside, strict=True).log_path(Path("f")), Path("f"))

    def test_default_log_ids(self) -> None:
        xdg = Path(os.environ["XDG_DATA_HOME"]) / "decision-log" / "decisions.yaml"
        env = {"XDG_DATA_HOME": os.environ["XDG_DATA_HOME"]}
        self.assertEqual(self.context(env, self.inside).default_log_id(xdg), "quartermaster")
        self.assertEqual(self.context(env, self.inside).default_log_id(self.fleet_log), "alpha-fleet")
        self.assertEqual(self.context({**env, "FLEET_MONITOR_FLEET": "Beta_1"}, self.inside)
                         .default_log_id(self.fleet_log), "beta_1")
        self.assertEqual(self.context(env, self.outside).default_log_id(self.root / "My Proj" / "d.yaml"), "my-proj")

    def test_log_id_rules(self) -> None:
        self.assertEqual(location.derive_log_id("  Ops/Team!! "), "ops-team")
        with self.assertRaisesRegex(errors.DecisionLogError, "cannot derive"):
            location.derive_log_id("!!!")
        self.assertEqual(location.check_log_id("a.b_c-1"), "a.b_c-1")
        for bad in ("Upper", "-captain", "has space", ""):
            with self.subTest(bad=bad), self.assertRaises(errors.DecisionLogError):
                location.check_log_id(bad)

    def test_recorded_by(self) -> None:
        captain = self.fleet / "agents" / "captain"
        cases = (
            ({}, self.outside, {"pane": "outside herdr"}),
            ({"HERDR_PANE_ID": "p_7"}, captain, {"pane": "p_7", "agent": "captain"}),
            ({}, captain / "sub", {"pane": "outside herdr", "agent": "captain"}),
            ({}, self.fleet / "agents" / "_data", {"pane": "outside herdr"}),
            ({}, self.fleet / "agents", {"pane": "outside herdr"}),
            ({}, self.inside, {"pane": "outside herdr"}),
        )
        (captain / "sub").mkdir()
        for env, cwd, expected in cases:
            with self.subTest(env=env, cwd=cwd):
                self.assertEqual(self.context(env, cwd).recorded_by(), expected)

    def test_recorded_by_takes_the_agent_from_the_environment(self) -> None:
        cases = (
            ({"AGENT_FLEET_AGENT": "captain"}, self.inside, {"pane": "outside herdr", "agent": "captain"}),
            ({"AGENT_FLEET_AGENT": "Captain"}, self.inside, {"pane": "outside herdr", "agent": "captain"}),
        )
        for env, cwd, expected in cases:
            with self.subTest(env=env):
                self.assertEqual(self.context(env, cwd).recorded_by(), expected)

    def test_recorded_by_refuses_disagreeing_caller_sources(self) -> None:
        (self.fleet / "agents" / "coder").mkdir()
        (self.fleet / "agents" / "fleet-config.yaml").write_text(
            "agents:\n  captain:\n    purpose: Captains.\n    kind: pi\n"
            "  coder:\n    purpose: Code.\n    kind: pi\n", encoding="utf-8")
        with self.assertRaises(errors.DecisionLogError) as raised:
            self.context({"AGENT_FLEET_AGENT": "coder"}, self.fleet / "agents" / "captain").recorded_by()
        message = str(raised.exception)
        self.assertIn("the caller sources disagree", message)
        self.assertIn("AGENT_FLEET_AGENT: coder", message)
        self.assertIn("agent folder: captain", message)


class CliLocationTests(LogTestCase):
    def run_in(self, cwd: Path, *argv: str, env: dict | None = None) -> subprocess.CompletedProcess:
        return subprocess.run([sys.executable, str(ENTRY), *argv], cwd=cwd, capture_output=True, text=True,
                              env={**os.environ, **(env or {})}, check=False)

    def test_strict_mode_flag_and_env(self) -> None:
        outside = self.root / "out"
        outside.mkdir()
        for extra, env in ((("--fleet",), None), ((), {"DECISION_LOG_FLEET": "1"})):
            with self.subTest(extra=extra, env=env):
                result = self.run_in(outside, "list", *extra, env=env)
                self.assertEqual(result.returncode, 1)
                self.assertIn("strict fleet mode", result.stderr)
        self.assertFalse((Path(os.environ["XDG_DATA_HOME"]) / "decision-log").exists())

    def test_check_errors_are_exit_1_not_stale(self) -> None:
        outside = self.root / "out"
        outside.mkdir()
        self.assertEqual(self.run_in(outside, "check", "A", "--fleet").returncode, 1)
        self.assertEqual(self.run_in(outside, "check", "A", env={"AGENT_WORK_ROOT": str(outside)}).returncode, 1)

    def test_output_names_the_resolved_file_through_a_symlink(self) -> None:
        self.ok("init", "--log-id", "ops")
        link = self.root / "link.yaml"
        link.symlink_to(self.path)
        out = self.run_in(self.root, "list", "--file", str(link)).stdout
        self.assertTrue(out.startswith(f"file: {self.path.resolve()}\nlog: ops\n"), out)
        self.assertEqual(self.run_in(self.root, "init", "--file", str(link)).returncode, 1)


class CitationTests(LogTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.ok("init", "--log-id", "ops")
        self.add()
        self.add()
        self.ok("answer", "ops:B", "--option", "A")

    def test_show_accepts_every_form(self) -> None:
        for citation in ("B", "ops:B", "ops:1"):
            with self.subTest(citation=citation):
                self.assertEqual(self.ok("show", citation)["card"]["letter"], "B")
        for ruling in ("1", "ops:1"):
            with self.subTest(ruling=ruling):
                self.assertEqual(self.ok("show", "--ruling", ruling)["card"]["letter"], "B")

    def test_list_ruling_accepts_both_forms(self) -> None:
        for ruling in ("1", "ops:1"):
            with self.subTest(ruling=ruling):
                listed = self.cards("list", "--status", "all", "--ruling", ruling)
                self.assertEqual([c["letter"] for c in listed], ["B"])
        self.arg_fails("list", "--ruling", "ops:B", message="is not a ruling number")

    def test_ruling_key_or_session_without_status_match_every_status(self) -> None:
        self.assertEqual([c["letter"] for c in self.cards("list", "--ruling", "1")], ["B"])
        self.add("Keyed?", "--key", "k1", "--session", "s1")
        self.ok("answer", "C", "--option", "A")
        self.assertEqual([c["letter"] for c in self.cards("list", "--key", "k1")], ["C"])
        self.assertEqual([c["letter"] for c in self.cards("list", "--session", "s1")], ["C"])
        self.assertEqual(self.cards("list", "--session", "s1", "--status", "open"), [])
        self.assertEqual([c["letter"] for c in self.cards("list")], ["A"])

    def test_letter_commands_take_letter_citations(self) -> None:
        self.assertEqual(self.run_cli("check", "ops:A")[0], 0)
        self.assertEqual(self.run_cli("check", "ops:B")[0], 3)
        self.assertEqual(self.ok("close", "ops:A", "--reason", "r", "--superseded-by", "ops:B")["status"],
                         "superseded")
        self.assertEqual(self.ok("archive", "ops:A", "B"), {"archived": ["A", "B"]})

    def test_bad_citations(self) -> None:
        self.arg_fails("show", "other:B", message="cites log 'other'")
        self.arg_fails("show", "ops:b-1", message="Invalid citation")
        self.arg_fails("show", "ops:\u00b2", message="Invalid citation")
        self.arg_fails("check", "ops:1", message="cites a ruling")
        self.arg_fails("answer", "ops:1", "--option", "A", message="cites a ruling")


class EvidenceTests(LogTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.ok("init", "--log-id", "ops")
        self.add()

    def test_evidence_and_recorder_are_stored_and_shown(self) -> None:
        with mock.patch.dict(os.environ, {"HERDR_PANE_ID": "p_3"}):
            self.ok("answer", "A", "--option", "B", "--evidence", "Use B, not A.", "--evidence-where", "chat #ops",
                    "--evidence-when", "2026-12-11T09:00:00Z")
        answer = self.ok("show", "A")["card"]["answer"]
        self.assertEqual(answer["evidence"], [{"quote": "Use B, not A.", "where": "chat #ops",
                                               "when": "2026-12-11T09:00:00Z"}])
        self.assertEqual(answer["recorded_by"], {"pane": "p_3"})
        self.assertEqual(self.cards("list", "--status", "answered")[0]["quote"], "Use B, not A.")

    def test_evidence_time_must_be_a_timestamp(self) -> None:
        err = self.usage_fails("answer", "A", "--option", "A", "--evidence", "x", "--evidence-where", "w",
                               "--evidence-when", "yesterday", code=1, message="invalid timestamp 'yesterday'")
        self.assertIn("--evidence-when <TIMESTAMP>", err)

    def test_evidence_time_may_not_be_more_than_five_minutes_ahead(self) -> None:
        self.arg_fails("answer", "A", "--option", "A", "--evidence", "x", "--evidence-where", "w",
                       "--evidence-when", "2026-12-11T10:05:01Z", message="more than 5 minutes in the future")
        self.ok("answer", "A", "--option", "A", "--evidence", "x", "--evidence-where", "w",
                "--evidence-when", "2026-12-11T10:05:00Z")

    def test_empty_quote_fails_validation(self) -> None:
        self.fails("answer", "A", "--option", "A", "--evidence", "", "--evidence-where", "w",
                   "--evidence-when", "2026-12-11T09:00:00Z", message="Schema validation failed")


class ConcurrentWriterTests(LogTestCase):
    def test_two_processes_never_share_a_letter_or_ruling(self) -> None:
        self.ok("init", "--log-id", "ops")
        script = textwrap.dedent("""
            import subprocess, sys
            entry, path = sys.argv[1], sys.argv[2]
            def run(*argv):
                subprocess.run([sys.executable, entry, *argv, "--file", path], check=True, capture_output=True)
            for i in range(6):
                run("add", f"{sys.argv[3]} {i}", "--option", "a", "--option", "b", "--recommend", "A",
                    "--reason", "r", "--default", "d")
        """)
        procs = [subprocess.Popen([sys.executable, "-c", script, str(ENTRY), str(self.path), name])
                 for name in ("p", "q")]
        for proc in procs:
            self.assertEqual(proc.wait(120), 0)
        letters = [card["letter"] for card in self.data()["open"]]
        self.assertEqual(sorted(letters), [chr(ord("A") + i) for i in range(12)])

    def test_init_existence_is_checked_under_the_lock(self) -> None:
        self.ok("init", "--log-id", "ops")
        before = self.path.read_text(encoding="utf-8")
        self.assertEqual(cli.main(["init", "--file", str(self.path)], now=NOW), 1)
        self.assertEqual(self.path.read_text(encoding="utf-8"), before)


if __name__ == "__main__":
    unittest.main()
