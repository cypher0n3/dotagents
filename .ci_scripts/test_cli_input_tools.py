#!/usr/bin/env python3
"""Command input through each tool's own script (docs/specs/cli-tolerance.md, Command Input)."""

from __future__ import annotations

import importlib
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from git_test_support import clean_git_env
from yaml_lite_test_support import REPO, import_lib, yaml_lite

SKILLS = REPO / "skills"
TODOS = SKILLS / "task-management" / "scripts" / "todos.py"
DECISION_LOG = SKILLS / "decision-log" / "scripts" / "decision_log.py"
FLEET = SKILLS / "agent-fleet" / "scripts"


class ScriptCase(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.env = clean_git_env({"PATH": os.environ.get("PATH", ""), "HOME": str(self.root / "home"),
                                  "XDG_CONFIG_HOME": str(self.root / "config"),
                                  "XDG_STATE_HOME": str(self.root / "state"),
                                  "XDG_DATA_HOME": str(self.root / "data"),
                                  "DOTAGENTS_CLI_STDIN_WAIT_SECONDS": "5"})

    def run_script(self, script: Path, *argv: str, piped: str | None = None) -> subprocess.CompletedProcess:
        stdin = {"input": piped} if piped is not None else {"stdin": subprocess.DEVNULL}
        return subprocess.run([sys.executable, str(script), *argv], cwd=self.root, env=self.env, text=True,
                              capture_output=True, check=False, timeout=60, **stdin)

    def document(self, text: str) -> str:
        path = self.root / "ops.yaml"
        path.write_text(text, encoding="utf-8")
        return str(path)

    def statuses(self, result: subprocess.CompletedProcess) -> list[tuple[str, str]]:
        return [(entry["op"], entry["status"]) for entry in yaml_lite.loads(result.stdout)["operations"]]


class TodosInputTests(ScriptCase):
    def setUp(self) -> None:
        super().setUp()
        self.board = self.root / "todos.yaml"
        self.env["TODOS_FILE"] = str(self.board)
        self.assertEqual(self.run_script(TODOS, "init").returncode, 0)

    def titles(self) -> list[str]:
        return [task["title"] for task in yaml_lite.loads(self.board.read_text(encoding="utf-8"))["todos"]]

    def test_a_document_adds_several_tasks_in_order(self) -> None:
        result = self.run_script(TODOS, "--input", self.document(
            "- add: {title: Fix the build, priority: high}\n- add: {title: Write the notes}\n"))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.statuses(result), [("1 add", "done"), ("2 add", "done")])
        self.assertEqual(self.titles(), ["Fix the build", "Write the notes"])

    def test_a_piped_document_is_read_when_no_operation_is_named(self) -> None:
        result = self.run_script(TODOS, piped="add:\n  title: Piped task\n")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.titles(), ["Piped task"])

    def test_a_shell_read_loop_keeps_its_input(self) -> None:
        loop = (f'printf "a\\nb\\n" | while read -r t; do "{sys.executable}" "{TODOS}" --file t.yaml add "$t" '
                '|| exit 1; done')
        self.assertEqual(self.run_script_text("init", "--file", "t.yaml").returncode, 0)
        result = subprocess.run(["bash", "-c", loop], cwd=self.root, env=self.env, text=True, capture_output=True,
                                check=False, timeout=60)
        self.assertEqual(result.returncode, 0, result.stderr)
        tasks = yaml_lite.loads((self.root / "t.yaml").read_text(encoding="utf-8"))["todos"]
        self.assertEqual([task["title"] for task in tasks], ["a", "b"])

    def run_script_text(self, *argv: str) -> subprocess.CompletedProcess:
        return self.run_script(TODOS, *argv)

    def test_a_document_key_beats_the_environment(self) -> None:
        chosen = self.root / "chosen.yaml"
        self.assertEqual(self.run_script(TODOS, "init", "--file", str(chosen)).returncode, 0)
        result = self.run_script(TODOS, "--input", self.document(f"add: {{title: Doc wins, file: {chosen}}}\n"))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual([task["title"] for task in yaml_lite.loads(chosen.read_text(encoding="utf-8"))["todos"]],
                         ["Doc wins"])
        self.assertEqual(self.titles(), [])

    def test_a_flag_beats_the_document(self) -> None:
        chosen = self.root / "chosen.yaml"
        self.assertEqual(self.run_script(TODOS, "init", "--file", str(chosen)).returncode, 0)
        result = self.run_script(TODOS, "--file", str(self.board), "--input",
                                 self.document(f"add: {{title: Flag wins, file: {chosen}}}\n"))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.titles(), ["Flag wins"])

    def test_false_on_a_two_way_switch_gives_its_no_form(self) -> None:
        board = self.root / "review.yaml"
        self.assertEqual(self.run_script(TODOS, "init", "--file", str(board)).returncode, 0)
        added = self.run_script(TODOS, "--file", str(board), "add", "Review me", "--assignee-kind", "agent",
                                "--agent-type", "coder", "--requires-human-review")
        self.assertEqual(added.returncode, 0, added.stderr)
        task_id = yaml_lite.loads(added.stdout)["id"]
        result = self.run_script(TODOS, "--file", str(board), "--input",
                                 self.document(f"update: {{task_id: {task_id}, requires-human-review: false}}\n"))
        self.assertEqual(result.returncode, 0, result.stderr)
        task = yaml_lite.loads(board.read_text(encoding="utf-8"))["todos"][0]
        self.assertFalse(task["assignee"].get("requires_human_review", False))

    def test_an_invalid_document_adds_nothing(self) -> None:
        result = self.run_script(TODOS, "--input", self.document("- add: {title: Good}\n- add: {titel: Bad}\n"))
        self.assertEqual(result.returncode, 2)
        self.assertIn("Error: operation 2 add: key titel: unknown option", result.stderr)
        self.assertEqual(self.titles(), [])


class DecisionLogInputTests(ScriptCase):
    def test_a_document_runs_init_then_list_on_the_command_line_file(self) -> None:
        log = self.root / "decisions.yaml"
        result = self.run_script(DECISION_LOG, "--file", str(log), "--input",
                                 self.document("- init: {title: Batch}\n- list: {}\n"))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.statuses(result), [("1 init", "done"), ("2 list", "done")])
        self.assertTrue(log.is_file())

    def test_an_unknown_subcommand_runs_nothing(self) -> None:
        log = self.root / "decisions.yaml"
        result = self.run_script(DECISION_LOG, "--file", str(log), "--input",
                                 self.document("- init: {}\n- anwser: {}\n"))
        self.assertEqual(result.returncode, 2)
        self.assertIn("Error: operation 2 anwser: unknown subcommand anwser", result.stderr)
        self.assertFalse(log.exists())


class ArgumentCheckTests(ScriptCase):
    """A tool's own argument checks after parsing run before any operation, so nothing is written."""

    def test_a_question_card_missing_owner_stops_the_batch_before_the_first_add(self) -> None:
        log = self.root / "decisions.yaml"
        self.assertEqual(self.run_script(DECISION_LOG, "init", "--file", str(log)).returncode, 0)
        before = log.read_text(encoding="utf-8")
        result = self.run_script(DECISION_LOG, "--file", str(log), "--input", self.document(
            "- add: {question: First?, type: question, owner: ana, context: why}\n"
            "- add: {question: Second?, type: question}\n"))
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn("Error: operation 2 add: the following arguments are required: --owner, --context", result.stderr)
        self.assertEqual(log.read_text(encoding="utf-8"), before)

    def test_a_todos_check_stops_the_batch_before_the_first_add(self) -> None:
        board = self.root / "todos.yaml"
        self.assertEqual(self.run_script(TODOS, "init", "--file", str(board)).returncode, 0)
        before = board.read_text(encoding="utf-8")
        result = self.run_script(TODOS, "--file", str(board), "--input", self.document(
            "- add: {title: Fine}\n- add: {title: Odd, status: pending, blocked-reason: waiting}\n"))
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn("Error: operation 2 add:", result.stderr)
        self.assertEqual(board.read_text(encoding="utf-8"), before)

    def test_a_missing_fleet_stops_the_batch_before_the_first_append(self) -> None:
        result = self.run_script(FLEET / "event_log.py", "--input", self.document(
            "- append: {fleet: alpha, text: first}\n- append: {text: no fleet}\n"))
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn("Error: operation 2 append:", result.stderr)
        self.assertFalse((self.root / "state" / "fleet-monitor" / "alpha" / "event_log.yaml").exists())

    def test_a_fleet_agents_check_leaves_the_earlier_operations_unrun(self) -> None:
        self.env["FLEET_MONITOR_FLEET"] = "alpha"
        cases = {"entry set": "- entry: {remove: {name: Implementer}}\n- entry: {set: {name: "
                 "FleetCaptain, key: model}}\n",
                 "agent launch": "- entry: {remove: {name: Implementer}}\n- agent: {launch: {name: x, wait: -1}}\n"}
        for command, text in cases.items():
            with self.subTest(command=command):
                result = self.run_script(FLEET / "fleet_agents.py", "--input", self.document(text))
                self.assertEqual((result.returncode, result.stdout), (2, ""), result.stderr)
                self.assertIn(f"Error: operation 2 {command}:", result.stderr)

    def test_a_fleet_backends_check_leaves_the_earlier_operations_unrun(self) -> None:
        cases = {"set load": "- set: {name: local, key: load}\n",
                 "set lanes": "- set: {name: local, key: lanes, value: many}\n",
                 "limit": "- limit: {name: local, move: 0, from: alpha, to: beta}\n",
                 "limit pair": "- limit: {name: local, move: 1, from: alpha, to: alpha}\n",
                 "limit holder": "- limit: {name: local}\n"}
        for case, text in cases.items():
            with self.subTest(case=case):
                result = self.run_script(FLEET / "fleet_backends.py", "--input", self.document(
                    "- set: {name: local, key: status, value: up}\n" + text))
                self.assertEqual((result.returncode, result.stdout), (2, ""), result.stderr)
                self.assertIn(f"Error: operation 2 {case.split()[0]}:", result.stderr)

    def test_a_herdr_role_check_stops_the_batch(self) -> None:
        result = self.run_script(SKILLS / "herdr" / "scripts" / "herdr_send.py", "--input", self.document(
            "- prompt: {target: coder, msg: hi, from: operator}\n"))
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn("Error: operation 1 prompt: --from operator is reserved", result.stderr)


class FleetToolInputTests(ScriptCase):
    def test_event_log_appends_each_operation_and_stops_at_a_failure(self) -> None:
        result = self.run_script(FLEET / "event_log.py", "--input", self.document(
            "- append: {fleet: alpha, text: first}\n- append: {fleet: Bad Name, text: second}\n"
            "- append: {fleet: alpha, text: third}\n"))
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.statuses(result), [("1 append", "done"), ("2 append", "failed"), ("3 append", "skipped")])
        log = (self.root / "state" / "fleet-monitor" / "alpha" / "event_log.yaml").read_text(encoding="utf-8")
        self.assertIn("first", log)
        self.assertNotIn("third", log)

    def test_every_fleet_tool_reads_a_document(self) -> None:
        cases = {"kickoff.py": "bogus: 1\n", "fleet_monitor_policy.py": "show: {bogus: 1}\n",
                 "meter_reader.py": "pool: claude\nbogus: 1\n", "fleet_monitor.py": "bogus: 1\n",
                 "fleet_monitor_watchdog.py": "bogus: 1\n", "seat_watch.py": "bogus: 1\n",
                 "repo_hygiene.py": "bogus: 1\n", "event_log.py": "append: {text: x, bogus: 1}\n",
                 "fleet_agents.py": "entry: {list: {bogus: 1}}\n", "fleet_backends.py": "list: {bogus: 1}\n",
                 "fleet_notify.py": "note: {level: fyi, title: t, body: b, bogus: 1}\n"}
        for script, text in cases.items():
            with self.subTest(script=script):
                result = self.run_script(FLEET / script, "--input", self.document(text))
                self.assertEqual(result.returncode, 2, result.stderr)
                self.assertIn("key bogus: unknown option", result.stderr)


class HerdrSendInputTests(ScriptCase):
    def test_herdr_send_reads_a_document(self) -> None:
        result = self.run_script(SKILLS / "herdr" / "scripts" / "herdr_send.py", "--input",
                                 self.document("prompt: {target: coder, msg: hi, bogus: 1}\n"))
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn("Error: operation 1 prompt: key bogus: unknown option", result.stderr)


class FleetNotifyInputTests(ScriptCase):
    """fleet_notify.py note takes its body, or its whole note, on standard input through the shared helper."""

    def test_piped_text_is_the_body(self) -> None:
        result = self.run_script(FLEET / "fleet_notify.py", "note", "--fleet", "alpha", "--level", "fyi", "--title",
                                 "t", piped="CI fails.\nApprove?\n")
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("Note: read stdin as the message", result.stderr)
        self.assertIn("no policy at", result.stderr)

    def test_a_piped_note_mapping_is_a_document(self) -> None:
        result = self.run_script(FLEET / "fleet_notify.py", "note", piped=(
            "fleet: alpha\nlevel: urgent\ntitle: 'alpha: push blocked'\nbody: |\n  CI fails.\n"))
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertNotIn("read stdin as the message", result.stderr)
        self.assertEqual(self.statuses(result), [("1 note", "failed")])

    def test_a_document_with_a_bad_level_is_refused_before_anything_runs(self) -> None:
        result = self.run_script(FLEET / "fleet_notify.py", "note", "--input", self.document(
            "fleet: alpha\nlevel: loud\ntitle: t\nbody: b\n"))
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn("Error: operation 1 note: argument --level: invalid choice", result.stderr)


class HelpTests(ScriptCase):
    def test_every_tool_lists_input_in_its_help(self) -> None:
        scripts = [TODOS, DECISION_LOG, SKILLS / "herdr" / "scripts" / "herdr_send.py",
                   *(FLEET / name for name in ("kickoff.py", "fleet_monitor_policy.py", "meter_reader.py",
                                               "event_log.py", "fleet_monitor.py", "fleet_monitor_watchdog.py",
                                               "seat_watch.py", "repo_hygiene.py", "fleet_agents.py",
                                               "fleet_backends.py", "fleet_notify.py"))]
        for script in scripts:
            with self.subTest(script=script.name):
                result = self.run_script(script, "--help")
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn("--input FILE", result.stdout)


class ToolErrorTests(unittest.TestCase):
    """Every tool's own error class derives from the shared base, so a batch records it instead of losing the result."""

    def test_each_tool_error_derives_from_the_shared_base(self) -> None:
        base = import_lib("cli_tolerance").ToolError
        importlib.import_module("herdr_test_support")
        sys.path.insert(0, str(SKILLS / "decision-log" / "scripts"))
        sys.path.insert(0, str(SKILLS / "work-log" / "scripts"))
        sys.path.insert(0, str(FLEET))
        classes = {
            "file_repair": ["RepairError"], "agent_fleet_lib.errors": ["FleetError"],
            "agent_fleet_lib.bounded": ["Rejected"], "agent_fleet_lib.meter": ["Unreadable"],
            "agent_fleet_lib.agent_run": ["NeedsTrust"], "agent_fleet_lib.notional_gate": ["Denied"],
            "decision_log_lib.errors": ["DecisionLogError"], "work_log_lib.errors": ["WorkLogError"],
            "herdr_lib.errors": ["SendError"],
            "herdr_lib.events": ["EventStreamError"], "herdr_lib.commands": ["WaitTimeout"]}
        for module, names in classes.items():
            for name in names:
                with self.subTest(error=name):
                    self.assertTrue(issubclass(getattr(importlib.import_module(module), name), base))


class OneHomeTests(unittest.TestCase):
    """Input handling lives in skills/_lib/cli_tolerance alone: no tool reads stdin or parses --input itself."""

    def test_no_tool_reads_stdin_or_parses_input_on_its_own(self) -> None:
        helper = SKILLS / "_lib" / "cli_tolerance"
        offenders = []
        for path in sorted(SKILLS.rglob("*.py")):
            if helper in path.parents:
                continue
            text = path.read_text(encoding="utf-8")
            offenders.extend(f"{path.relative_to(REPO)}: {needle}" for needle in ("sys.stdin", '"--input"')
                             if needle in text)
        self.assertEqual(offenders, [])


if __name__ == "__main__":
    unittest.main()
