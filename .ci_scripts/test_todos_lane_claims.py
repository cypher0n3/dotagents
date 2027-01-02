"""Functional tests for lane claims serialized by the task file lock."""

import os
import subprocess
import sys
from pathlib import Path

from fleet_config_test_support import ReaderCase
from yaml_lite_test_support import import_lib

yaml_lite = import_lib("yaml_lite")
TODOS = Path(__file__).resolve().parents[1] / "skills" / "task-management" / "scripts" / "todos.py"


class LaneClaimTests(ReaderCase):
    def setUp(self):
        super().setUp()
        self.env.update(AGENT_FLEET_AGENT="", HERDR_PANE_ID="", HERDR_ENV="")
        self.homes = {name: self.work / "agents" / "+builders" / name for name in ("juniper", "oak")}
        self.homes["captain"] = self.work / "agents" / "captain"
        for home in self.homes.values():
            home.mkdir(parents=True)
        entries = {name: {"purpose": "Builds.", "kind": "codex", "captain": "captain"}
                   for name in self.homes}
        self.write(self.work / "agents" / "fleet-config.yaml", yaml_lite.dumps({"agents": entries}))
        self.path = self.write(self.work / "agents" / "_data" / "todos.yaml",
                               "todos:\n  - id: task\n    title: Build\n    assignee: builders\n")

    def process(self, name, *args):
        return subprocess.Popen([sys.executable, str(TODOS), *args, "--file", str(self.path)],
                                cwd=self.homes[name], env={**os.environ, **self.env},
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)

    def command(self, name, *args):
        process = self.process(name, *args)
        stdout, stderr = process.communicate(timeout=20)
        return process.returncode, stdout + stderr

    def task(self):
        return yaml_lite.load(self.path)["todos"][0]

    def test_claim_retry_and_competing_peer(self):
        code, output = self.command("juniper", "start", "task")
        self.assertEqual(code, 0, output)
        self.assertEqual(self.task()["claimed_by"], "juniper")
        self.assertEqual(self.command("juniper", "start", "task")[0], 0)
        before = self.path.read_bytes()
        code, output = self.command("oak", "start", "task")
        self.assertNotEqual(code, 0)
        self.assertIn("juniper", output)
        self.assertEqual(self.path.read_bytes(), before)

    def test_a_near_name_is_neither_the_caller_nor_the_claimant(self):
        self.assertEqual(self.command("juniper", "start", "task")[0], 0)
        before = self.path.read_bytes()
        self.env["AGENT_FLEET_AGENT"] = "oak1"
        code, output = self.command("oak", "update", "task", "--status", "pending")
        self.assertNotEqual(code, 0, output)
        self.assertEqual(self.path.read_bytes(), before)
        del self.env["AGENT_FLEET_AGENT"]
        self.path.write_text(self.path.read_text().replace("claimed_by: juniper", "claimed_by: juniper-11"))
        before = self.path.read_bytes()
        code, output = self.command("juniper", "update", "task", "--status", "pending")
        self.assertNotEqual(code, 0, output)
        self.assertIn("did you mean juniper?", output)
        self.assertEqual(self.path.read_bytes(), before)

    def test_refused_claim_does_not_commit_repairs_or_make_a_copy(self):
        self.assertEqual(self.command("juniper", "start", "task")[0], 0)
        self.path.write_text(self.path.read_text().replace("in_progress", "IN_PROGRESS"))
        before = self.path.read_bytes()
        repair_tmp = self.base / "repair-tmp"
        repair_tmp.mkdir()
        self.env["TMPDIR"] = str(repair_tmp)
        files = set(repair_tmp.rglob("*"))
        for args in (("start", "task"), ("update", "task", "--status", "in_progress")):
            with self.subTest(args=args):
                code, output = self.command("oak", *args)
                self.assertEqual(code, 1, output)
                self.assertIn("juniper", output)
                self.assertEqual(self.path.read_bytes(), before)
                self.assertEqual(set(repair_tmp.rglob("*")), files)

    def test_accepted_claim_commits_repairs_without_relocking(self):
        self.assertEqual(self.command("juniper", "start", "task")[0], 0)
        self.path.write_text(self.path.read_text().replace("in_progress", "IN_PROGRESS"))
        result = subprocess.run([sys.executable, str(TODOS), "start", "task", "--file", str(self.path)],
                                cwd=self.homes["juniper"], env={**os.environ, **self.env},
                                capture_output=True, text=True, check=False, timeout=3)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("saved the original", result.stderr)
        self.assertEqual(self.task()["status"], "in_progress")

    def test_captain_releases_dead_peer_and_another_peer_claims(self):
        self.assertEqual(self.command("juniper", "start", "task")[0], 0)
        code, output = self.command("captain", "update", "task", "--status", "pending")
        self.assertEqual(code, 0, output)
        self.assertNotIn("claimed_by", self.task())
        self.assertEqual(self.command("oak", "start", "task")[0], 0)
        self.assertEqual(self.task()["claimed_by"], "oak")

    def test_peer_cannot_release_another_claim(self):
        self.assertEqual(self.command("juniper", "start", "task")[0], 0)
        before = self.path.read_bytes()
        self.assertNotEqual(self.command("oak", "update", "task", "--status", "pending")[0], 0)
        self.assertEqual(self.path.read_bytes(), before)

    def test_claimant_releases_its_own_claim(self):
        self.assertEqual(self.command("juniper", "start", "task")[0], 0)
        code, output = self.command("juniper", "update", "task", "--status", "pending")
        self.assertEqual(code, 0, output)
        self.assertNotIn("claimed_by", self.task())

    def test_leaving_in_progress_for_any_status_clears_the_claim(self):
        for status in ("done", "blocked", "cancelled"):
            with self.subTest(status=status):
                self.path.write_text("todos:\n  - id: task\n    title: Build\n    assignee: builders\n")
                self.assertEqual(self.command("juniper", "start", "task")[0], 0)
                args = ("done", "task") if status == "done" else ("update", "task", "--status", status)
                code, output = self.command("juniper", *args)
                self.assertEqual(code, 0, output)
                self.assertEqual(self.task()["status"], status)
                self.assertNotIn("claimed_by", self.task())

    def test_top_captain_releases_its_own_claim(self):
        entries = {name: {"purpose": "Builds.", "kind": "codex", "captain": "captain"}
                   for name in ("juniper", "oak")}
        entries["captain"] = {"purpose": "Leads.", "kind": "codex", "role": "captain"}
        self.write(self.work / "agents" / "fleet-config.yaml", yaml_lite.dumps({"agents": entries}))
        self.path.write_text("todos:\n  - id: task\n    title: Lead\n    assignee: captain\n")
        self.assertEqual(self.command("captain", "start", "task")[0], 0)
        self.assertEqual(self.task()["claimed_by"], "captain")
        code, output = self.command("captain", "done", "task")
        self.assertEqual(code, 0, output)
        self.assertNotIn("claimed_by", self.task())

    def test_peer_cannot_finish_another_claim(self):
        self.assertEqual(self.command("juniper", "start", "task")[0], 0)
        before = self.path.read_bytes()
        code, output = self.command("oak", "done", "task")
        self.assertNotEqual(code, 0)
        self.assertIn("only 'juniper' or captain 'captain'", output)
        self.assertEqual(self.path.read_bytes(), before)

    def test_claim_by_removed_agent_is_a_clear_error(self):
        self.assertEqual(self.command("juniper", "start", "task")[0], 0)
        self.path.write_text(self.path.read_text(encoding="utf-8").replace("claimed_by: juniper", "claimed_by: gone"),
                             encoding="utf-8")
        before = self.path.read_bytes()
        code, output = self.command("captain", "done", "task")
        self.assertNotEqual(code, 0)
        self.assertIn("claimed by 'gone', which is not an agent", output)
        self.assertNotIn("Traceback", output)
        self.assertEqual(self.path.read_bytes(), before)

    def test_blocked_reason_alone_follows_the_release_rules(self):
        self.assertEqual(self.command("juniper", "start", "task")[0], 0)
        before = self.path.read_bytes()
        code, output = self.command("oak", "update", "task", "--blocked-reason", "waiting")
        self.assertNotEqual(code, 0)
        self.assertIn("only 'juniper' or captain 'captain'", output)
        self.assertEqual(self.path.read_bytes(), before)
        code, output = self.command("juniper", "update", "task", "--blocked-reason", "waiting")
        self.assertEqual(code, 0, output)
        self.assertEqual(self.task()["status"], "blocked")
        self.assertNotIn("claimed_by", self.task())

    def test_claimed_task_without_fleet_configuration_is_refused(self):
        self.assertEqual(self.command("juniper", "start", "task")[0], 0)
        (self.work / "agents" / "fleet-config.yaml").unlink()
        before = self.path.read_bytes()
        code, output = self.command("oak", "done", "task")
        self.assertNotEqual(code, 0)
        self.assertIn("no fleet configuration was found", output)
        self.assertEqual(self.path.read_bytes(), before)

    def test_update_start_and_dry_run_have_the_same_checks(self):
        before = self.path.read_bytes()
        self.assertEqual(self.command("juniper", "start", "task", "--dry-run")[0], 0)
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(self.command("juniper", "update", "task", "--status", "in_progress")[0], 0)
        self.assertEqual(self.task()["claimed_by"], "juniper")
        self.assertNotEqual(self.command("oak", "start", "task", "--dry-run")[0], 0)

    def test_individual_assignment_rejects_other_peers(self):
        self.path.write_text("todos:\n  - id: task\n    title: Build\n    assignee: juniper\n")
        self.assertNotEqual(self.command("oak", "start", "task")[0], 0)
        self.assertEqual(self.command("juniper", "start", "task")[0], 0)
        self.assertEqual(self.task()["claimed_by"], "juniper")

    def test_concurrent_starts_have_one_winner(self):
        processes = [self.process(name, "start", "task") for name in ("juniper", "oak")]
        for process in processes:
            process.communicate(timeout=20)
        self.assertEqual(sorted(process.returncode for process in processes), [0, 1])
        self.assertIn(self.task()["claimed_by"], ("juniper", "oak"))

    def test_mapping_lane_assignment_is_claimed(self):
        self.path.write_text("todos:\n  - id: task\n    title: Build\n    assignee:\n"
                             "      kind: agent\n      agent_type: builders\n")
        code, output = self.command("oak", "start", "task")
        self.assertEqual(code, 0, output)
        self.assertEqual(self.task()["claimed_by"], "oak")

    def test_cli_assigns_and_displays_scalar_lane(self):
        code, output = self.command("captain", "add", "Second", "--id", "second", "--assignee", "builders")
        self.assertEqual(code, 0, output)
        code, output = self.command("juniper", "show", "second")
        self.assertEqual(code, 0, output)
        self.assertIn("builders", output)
        self.assertEqual(self.command("oak", "list", "agent")[0], 0)

    def test_dry_run_release_preserves_claim(self):
        self.assertEqual(self.command("juniper", "start", "task")[0], 0)
        before = self.path.read_bytes()
        code, output = self.command("captain", "update", "task", "--status", "pending", "--dry-run")
        self.assertEqual(code, 0, output)
        self.assertEqual(self.path.read_bytes(), before)

    def test_outside_an_agent_folder_and_pane_the_caller_is_the_operator(self):
        self.homes["outside"] = self.work
        code, output = self.command("outside", "start", "task")
        self.assertEqual(code, 0, output)
        self.assertIn("Note: no agent identity found; acting as the operator", output)
        self.assertEqual(self.task()["status"], "in_progress")
        self.assertNotIn("claimed_by", self.task())

    def test_explicit_board_path_outside_the_work_root_is_the_operator_too(self):
        self.homes["outside"] = self.base
        code, output = self.command("outside", "start", "task")
        self.assertEqual(code, 0, output)
        self.assertIn("acting as the operator", output)
        self.assertNotIn("claimed_by", self.task())

    def test_the_operator_releases_a_claim(self):
        self.assertEqual(self.command("juniper", "start", "task")[0], 0)
        self.homes["outside"] = self.work
        code, output = self.command("outside", "update", "task", "--status", "pending")
        self.assertEqual(code, 0, output)
        self.assertIn("acting as the operator", output)
        self.assertNotIn("claimed_by", self.task())

    def assert_refused_unidentified(self, *fragments, cwd="outside", **env):
        self.homes["outside"] = self.work
        self.homes.setdefault(cwd, self.work)
        self.env.update(env)
        before = self.path.read_bytes()
        code, output = self.command(cwd, "start", "task")
        self.assertEqual(code, 1, output)
        for fragment in fragments:
            self.assertIn(fragment, output)
        self.assertNotIn("acting as the operator", output)
        self.assertEqual(self.path.read_bytes(), before)

    def test_a_pane_caller_herdr_cannot_name_is_still_refused(self):
        self.assert_refused_unidentified("herdr pane", "set AGENT_FLEET_AGENT", HERDR_PANE_ID="no-such-pane")

    def test_a_caller_inside_herdr_without_a_pane_id_is_refused(self):
        self.assert_refused_unidentified("cannot tell which agent you are", HERDR_ENV="1")

    def test_a_named_agent_the_map_lacks_is_refused(self):
        self.assert_refused_unidentified(
            "AGENT_FLEET_AGENT names 'ghost', which is not in the agents map; fix it or unset it to act as the "
            "operator", AGENT_FLEET_AGENT="ghost")

    def test_a_caller_under_the_agents_directory_outside_every_home_is_refused(self):
        stray = self.work / "agents" / "stray"
        stray.mkdir()
        self.homes["stray"] = stray
        self.assert_refused_unidentified("cannot tell which agent you are", cwd="stray")

    def test_an_operator_release_is_recorded_on_the_task_and_a_claim_clears_it(self):
        self.assertEqual(self.command("juniper", "start", "task")[0], 0)
        self.homes["outside"] = self.work
        self.assertEqual(self.command("outside", "update", "task", "--status", "pending")[0], 0)
        self.assertEqual(self.task()["released_by"], "operator")
        self.assertNotIn("claimed_by", self.task())
        self.assertEqual(self.command("oak", "start", "task")[0], 0)
        self.assertNotIn("released_by", self.task())

    def test_an_operator_start_without_a_claim_leaves_no_release_record(self):
        self.homes["outside"] = self.work
        self.assertEqual(self.command("outside", "start", "task")[0], 0)
        self.assertNotIn("released_by", self.task())

    def test_a_lane_problem_elsewhere_is_a_note_and_one_in_the_callers_lane_is_refused(self):
        (self.work / "agents" / "+reviewers" / "pine").mkdir(parents=True)
        code, output = self.command("juniper", "start", "task")
        self.assertEqual(code, 0, output)
        self.assertIn("Note: fleet configuration problem outside your lane", output)
        self.assertIn("'pine'", output)
        self.assertEqual(self.task()["claimed_by"], "juniper")
        (self.work / "agents" / "+builders" / "elm").mkdir()
        before = self.path.read_bytes()
        code, output = self.command("oak", "start", "task")
        self.assertEqual(code, 1, output)
        self.assertIn("'elm'", output)
        self.assertEqual(self.path.read_bytes(), before)

    def test_a_task_claimed_with_no_assignee_names_the_remedy(self):
        self.path.write_text("todos:\n  - id: task\n    title: Build\n    claimed_by: juniper\n")
        code, output = self.command("juniper", "start", "task")
        self.assertEqual(code, 1, output)
        self.assertIn("task has no assignee; set one with update --assignee", output)
        self.assertNotIn("None", output)

    def test_captain_release_and_clear_assignee_still_clear_the_claim(self):
        self.assertEqual(self.command("juniper", "start", "task")[0], 0)
        code, output = self.command("captain", "update", "task", "--status", "pending", "--clear-assignee")
        self.assertEqual(code, 0, output)
        self.assertNotIn("claimed_by", self.task())

    def test_claim_preserves_the_configured_agent_spelling(self):
        config = self.work / "agents" / "fleet-config.yaml"
        config.write_text(config.read_text().replace("juniper:", "Juniper:"))
        code, output = self.command("juniper", "start", "task")
        self.assertEqual(code, 0, output)
        self.assertEqual(self.task()["claimed_by"], "Juniper")

    def test_assignment_names_match_without_regard_to_case(self):
        self.path.write_text("todos:\n  - id: task\n    title: Build\n    assignee: JUNIPER\n")
        code, output = self.command("juniper", "start", "task")
        self.assertEqual(code, 0, output)
        self.assertEqual(self.task()["claimed_by"], "juniper")

    def test_invalid_fleet_config_during_a_claim_is_a_cli_error(self):
        (self.work / "agents" / "fleet-config.yaml").write_text("bogus: true\n")
        before = self.path.read_bytes()
        code, output = self.command("juniper", "start", "task")
        self.assertEqual(code, 1, output)
        self.assertIn("Error:", output)
        self.assertNotIn("Traceback", output)
        self.assertEqual(self.path.read_bytes(), before)

    def test_invalid_default_fleet_config_is_a_cli_error(self):
        (self.work / "agents" / "fleet-config.yaml").write_text("bogus: true\n")
        result = subprocess.run([sys.executable, str(TODOS), "list"], cwd=self.homes["juniper"],
                                env={**os.environ, **self.env}, capture_output=True, text=True, check=False)
        self.assertEqual(result.returncode, 1)
        self.assertIn("Error:", result.stderr)
        self.assertNotIn("Traceback", result.stderr)
