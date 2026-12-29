#!/usr/bin/env python3
"""Relaunch, stop, caller, check, and command generation (spec: docs/specs/fleet-config.md, Agent Tool)."""

from __future__ import annotations

import copy
import json
import os
import shutil
import time
import unittest
from pathlib import Path
from io import StringIO
from unittest import mock

from agent_fleet_test_support import EMPTY_PI_SCREEN, lib
from fleet_agent_real_support import FLEET, RealRunCase, fleet_agents

from test_fleet_agent_run import MAP, command_gen, errors, flag


class NameClearTests(RealRunCase):
    def test_start_waits_until_agent_get_reports_the_name_gone(self) -> None:
        self.write_config()
        pane = self.start()
        self.configure_stub("pi", exit_delay=0.3)
        code, _out, err = self.command("agent", "relaunch", "Implementer")
        self.assertEqual(code, 0, err)
        calls = self.calls()
        starts = [index for index, call in enumerate(calls) if call[:2] == ["agent", "start"]
                  and "--help" not in call]
        self.assertEqual(len(starts), 2)
        self.assertTrue(any(call[:2] == ["agent", "get"] for call in calls[starts[0] + 1:starts[1]]))
        self.assertEqual(flag(self.starts()[-1], "--pane"), pane)

    def test_a_name_that_never_clears_is_the_timed_out_report(self) -> None:
        self.write_config()
        pane = self.start()
        competing = []

        def claim_after_exit(argv):
            result = self.real_herdr(argv)
            if argv[:2] == ["pane", "process-info"] and not competing:
                info = json.loads(result)["result"]["process_info"]
                exited = info.get("shell_pid") == info.get("foreground_process_group_id")
                if exited and any(item["text"] == "/quit" for item in self.sends):
                    deadline = time.monotonic() + 5
                    while not self.session.raw(["agent", "get", "implementer"]).returncode:
                        self.assertLess(time.monotonic(), deadline)
                        time.sleep(0.05)
                    # Another native inert process claims the released name; all dependency replies are genuine.
                    competing.append(self.start(session="competitor-session"))
            return result

        self.herdr_run = claim_after_exit
        live = __import__("agent_fleet_lib.agent_live", fromlist=["BOUND_SECONDS"])
        actual_clear = live.wait_clear

        def short_clear(io, target_pane, name, **options):
            with mock.patch.object(live, "BOUND_SECONDS", 0.5):
                return actual_clear(io, target_pane, name, **options)

        with mock.patch.object(live, "wait_clear", short_clear):
            code, out, err = self.command("agent", "relaunch", "Implementer")
        self.assertTrue(competing)
        self.assertNotEqual(competing[0], pane)
        self.assertEqual(code, 1, out + err)
        self.assertIn("timed out", err)
        self.assertIn("last step that worked", err)
        self.assertIn("exit sent", err)
        shown = self.shown(out)
        self.assertEqual(shown["last_step"], "exit sent")
        self.assertEqual(shown["session"], "sess-1")
        self.assertTrue(any("agent start" in line for line in shown["remaining"]))
        own_starts = [call for call in self.starts() if flag(call, "--pane") == pane]
        self.assertEqual(len(own_starts), 1)

    def test_a_retained_name_in_another_pane_does_not_clear_this_shell(self) -> None:
        self.write_config()
        active = self.start()
        shell = next(row["pane_id"] for row in self.rows("pane") if row["pane_id"] != active)
        io = fleet_agents.Io(env=self.env, cwd=self.work, home=self.home, now=time.time,
                             out=StringIO(), err=StringIO())
        live = __import__("agent_fleet_lib.agent_live", fromlist=["BOUND_SECONDS"])
        with mock.patch.dict(os.environ, self.env, clear=True), mock.patch.object(live, "BOUND_SECONDS", 0.5):
            self.assertFalse(live.wait_clear(io, shell, "implementer"))
        self.assertTrue(any(row["pane_id"] == active and row.get("agent") for row in self.rows("agent")))


class HomeTests(RealRunCase):
    def test_launch_refuses_a_missing_agent_home_and_creates_nothing(self) -> None:
        self.write_config()
        previous = Path(self.home_path)
        shutil.rmtree(previous)
        code, _out, err = self.command("agent", "launch", "Implementer")
        self.assertEqual(code, 1)
        self.assertIn("no folder for agent 'Implementer'", err)
        self.assertIn("fleet_agents.py add", err)
        self.assertFalse(previous.exists())
        self.assertFalse(previous.with_name("implementer").exists())
        self.assertEqual([call for call in self.calls() if call[:2] == ["tab", "create"]], [])

    def test_a_home_outside_the_agent_root_is_refused(self) -> None:
        layout = "root: agents\nlayout:\n  agents_file: \"outside/{Name}/AGENTS.md\"\n"
        self.write_config(MAP.replace("root: agents\n", layout, 1))
        (self.work / "outside" / "Implementer").mkdir(parents=True)
        code, _out, err = self.command("agent", "launch", "Implementer")
        self.assertEqual(code, 1)
        self.assertIn(str(self.work / "outside" / "Implementer"), err)
        self.assertEqual([call for call in self.calls() if call[:2] == ["tab", "create"]], [])

    def test_launch_uses_the_on_disk_agent_root(self) -> None:
        self.write_config()
        found = self.work / "Agents"
        (self.work / "agents").rename(found)
        before = sorted(path.name for path in self.work.iterdir())
        code, _out, err = self.command("agent", "launch", "Implementer")
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(sorted(path.name for path in self.work.iterdir()), before)
        self.assertFalse((self.work / "agents").exists())
        created = next(call for call in self.calls() if call[:2] == ["tab", "create"])
        self.assertEqual(flag(created, "--cwd"), str(found / "Implementer"))


class RelaunchTests(RealRunCase):
    def test_relaunch_records_the_session_after_the_start_and_resumes_it(self) -> None:
        self.write_config()
        pane = self.start()
        self.configure_stub("pi", audit_event_log=str(self.state / "fleet-monitor" / FLEET / "event_log.yaml"))
        code, out, err = self.command("agent", "relaunch", "Implementer")
        self.assertEqual((code, err), (0, ""))
        self.assertTrue(any(f"pane={pane}" in line and "session=sess-1" in line for line in self.log_lines()))
        self.assertEqual(self.shown(out)["session"], "sess-1")
        audit = json.loads((self.herdr_root / "exit-audit.json").read_text(encoding="utf-8"))
        self.assertNotIn("session=sess-1", audit["events"])
        starts = [call for call in audit["calls"] if call[:2] == ["agent", "start"] and "--help" not in call]
        self.assertEqual(len(starts), 1)
        self.assertIn("--resume", self.starts()[-1])
        self.assertIn("sess-1", self.starts()[-1])
        self.assertIn("example model", self.starts()[-1])
        self.assertTrue(any(row["pane_id"] == pane for row in self.rows("pane")))
        self.assertFalse(any("kill" in part for call in self.calls() for part in call))

    def test_fresh_omits_the_session_and_dry_run_changes_nothing(self) -> None:
        self.write_config()
        self.start()
        before = len(self.starts())
        code, out, err = self.command("agent", "relaunch", "Implementer", "--fresh", "--dry-run")
        self.assertEqual((code, err), (0, ""))
        start = next(line for line in self.shown(out)["commands"] if "agent start" in line)
        self.assertNotIn("--resume", start)
        self.assertEqual(len(self.starts()), before)
        self.assertEqual(self.sends, [])
        self.assertEqual(self.log_lines(), [])
        self.configure_stub("pi", session="sess-new")
        code, out, err = self.command("agent", "relaunch", "Implementer", "--fresh")
        self.assertEqual((code, err), (0, ""))
        self.assertNotIn("--resume", self.starts()[-1])
        self.assertEqual(self.shown(out)["session"], "sess-new")

    def test_a_resume_without_a_session_asks_for_fresh(self) -> None:
        self.write_config()
        self.start(session="")
        code, _out, err = self.command("agent", "relaunch", "Implementer")
        self.assertEqual(code, 1)
        self.assertIn("--fresh", err)
        self.assertIn("needs direction to start without context", err)
        self.assertIn("operator", err)
        self.assertEqual(self.sends, [])

    def test_a_resume_without_session_args_fails_before_any_exit(self) -> None:
        self.write_config("root: agents\nkinds:\n  pi:\n    session_args: []\n"
                          "agents:\n  Implementer:\n    purpose: Writes code.\n    kind: pi\n")
        self.start()
        code, _out, err = self.command("agent", "relaunch", "Implementer")
        self.assertEqual(code, 1)
        self.assertIn("pi", err)
        self.assertIn("--fresh", err)
        self.assertIn("session_args", err)
        self.assertEqual(self.sends, [])
        code, _out, err = self.command("agent", "relaunch", "Implementer", "--fresh")
        self.assertEqual((code, err), (0, ""))
        self.assertNotIn("--resume", self.starts()[-1])

    def test_an_agent_that_already_exited_resumes_from_the_log_or_session(self) -> None:
        self.write_config()
        pane = self.start()
        stopped, _report, stop_error = self.command("agent", "stop", "Implementer")
        self.assertEqual((stopped, stop_error), (0, ""))
        code, _out, err = self.command("agent", "relaunch", "Implementer")
        self.assertEqual((code, err), (0, ""))
        self.assertIn("sess-1", self.starts()[-1])
        self.assertEqual(flag(self.starts()[-1], "--pane"), pane)
        code, _out, err = self.command("agent", "relaunch", "Nobody")
        self.assertEqual(code, 1)
        self.assertIn("unknown agent", err)
        stopped, _report, stop_error = self.command("agent", "stop", "Implementer")
        self.assertEqual((stopped, stop_error), (0, ""))
        code, _out, err = self.command("agent", "relaunch", "Implementer", "--session", "flag-session", "--fresh")
        self.assertEqual((code, err), (0, ""))
        self.assertNotIn("--resume", self.starts()[-1])

    def test_a_working_agent_and_a_dialog_are_left_unchanged(self) -> None:
        self.write_config()
        self.start()
        for state, message in (("working", "--wait"), ("blocked", "open dialog")):
            self.configure_stub("pi", state=state)
            self.refresh_stub("pi")
            code, _out, err = self.command("agent", "relaunch", "Implementer")
            self.assertEqual(code, 1)
            self.assertIn(message, err)
            self.assertEqual(self.sends, [])
            self.assertEqual(self.log_lines(), [])

    def test_unsent_input_is_left_unchanged(self) -> None:
        self.write_config()
        self.start()
        self.configure_stub("pi", screen=EMPTY_PI_SCREEN.replace("> \n", "> \nhello\n", 1))
        self.refresh_stub("pi")
        code, _out, err = self.command("agent", "relaunch", "Implementer")
        self.assertEqual(code, 1)
        self.assertIn("unsent input", err)
        self.assertEqual(self.sends, [])

    def test_wait_lets_a_turn_end_and_a_turn_that_does_not_end_is_refused(self) -> None:
        self.write_config()
        self.start()
        screen = (Path(__file__).parent / "fixtures/herdr_screens/a_pi_working.txt").read_text(encoding="utf-8")
        self.configure_stub("pi", state="working", screen=screen)
        self.refresh_stub("pi")
        slept = []

        def finish(seconds):
            if not slept:
                self.configure_stub("pi", state="idle", screen=EMPTY_PI_SCREEN)
                self.refresh_stub("pi")
            slept.append(seconds)
            time.sleep(seconds)

        self.sleep = finish
        code, _out, err = self.command("agent", "relaunch", "Implementer", "--wait", "5")
        self.assertEqual((code, err), (0, ""))
        self.assertTrue(slept, "the working turn must have reached the production wait")
        before = len(self.sends)
        self.sleep = time.sleep
        self.configure_stub("pi", state="working", screen=screen)
        self.refresh_stub("pi")
        code, _out, err = self.command("agent", "relaunch", "Implementer", "--wait", "0.5")
        self.assertEqual(code, 1)
        self.assertIn("nothing interrupts a turn", err)
        self.assertEqual(len(self.sends), before)

    def test_exit_timeouts_report_the_last_step_and_the_session(self) -> None:
        self.write_config()
        self.start()
        self.configure_stub("pi", ignore_quits=99)
        live = __import__("agent_fleet_lib.agent_live", fromlist=["BOUND_SECONDS"])
        with mock.patch.object(live, "BOUND_SECONDS", 0.5):
            code, out, err = self.command("agent", "relaunch", "Implementer")
        self.assertEqual(code, 1)
        self.assertIn("exit sent", err)
        self.assertEqual(self.shown(out)["session"], "sess-1")
        self.assertTrue(any("sess-1" in line for line in self.shown(out)["remaining"]))

    def test_ready_timeout_reports_start_as_the_last_completed_step(self) -> None:
        self.write_config()
        self.start()

        def screen_changes_after_start(argv):
            result = self.real_herdr(argv)
            if argv[:2] == ["agent", "start"] and "--help" not in argv:
                self.configure_stub("pi", screen="An inert agent without a verified input box")
                self.refresh_stub("pi")
            return result

        self.herdr_run = screen_changes_after_start
        live = __import__("agent_fleet_lib.agent_live", fromlist=["BOUND_SECONDS"])
        actual_ready = live.wait_ready

        def short_ready(*args, **kwargs):
            # Only readiness is intentionally unavailable; native exit clearance keeps its full bound.
            with mock.patch.object(live, "BOUND_SECONDS", 0.5):
                return actual_ready(*args, **kwargs)

        with mock.patch.object(live, "wait_ready", short_ready):
            code, out, err = self.command("agent", "relaunch", "Implementer")
        self.assertEqual(code, 1)
        self.assertIn("last step that worked: start", err)
        self.assertEqual(self.shown(out)["last_step"], "start")

    def test_fresh_emits_no_session_when_the_new_agent_does_not_report_one(self) -> None:
        self.write_config()
        self.start()
        self.configure_stub("pi", session="")
        code, out, err = self.command("agent", "relaunch", "Implementer", "--fresh")
        self.assertEqual((code, err), (0, ""))
        self.assertIsNone(self.shown(out)["session"])


class StopTests(RealRunCase):
    def test_stop_exits_and_leaves_the_tab_open(self) -> None:
        self.write_config()
        pane = self.start()
        code, out, err = self.command("agent", "stop", "Implementer", "--dry-run")
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(len(self.shown(out)["commands"]), 1)
        self.assertIn("--text /quit", self.shown(out)["commands"][0])
        self.assertEqual(self.sends, [])
        code, out, err = self.command("agent", "stop", "Implementer")
        self.assertEqual((code, err), (0, ""))
        self.assertFalse(self.shown(out)["running"])
        self.assertEqual([row["text"] for row in self.sends], ["/quit"])
        self.assertTrue(any(row["pane_id"] == pane for row in self.rows("pane")))
        self.assertFalse(any(call[:2] == ["tab", "close"] for call in self.calls()))
        process = json.loads(self.session.command(["pane", "process-info", "--pane", pane]))["result"]["process_info"]
        self.assertEqual(process["shell_pid"], process["foreground_process_group_id"])

    def test_stop_and_relaunch_exit_the_live_kind(self) -> None:
        self.write_config("root: agents\nagents:\n  Implementer:\n    purpose: Writes code.\n    kind: claude\n")
        # The running pi seat never met Claude's trust dialog, so the kind change needs the record (R-FLEET-228).
        home = Path(self.home_path).resolve()
        self.home.mkdir(parents=True, exist_ok=True)
        (self.home / ".claude.json").write_text(
            json.dumps({"projects": {str(home): {"hasTrustDialogAccepted": True}}}), encoding="utf-8")
        self.start()
        for action in ("stop", "relaunch"):
            flags = ["--fresh"] if action == "relaunch" else []
            code, out, err = self.command("agent", action, "Implementer", *flags, "--dry-run")
            self.assertEqual((code, err), (0, ""))
            commands = self.shown(out)["commands"]
            self.assertIn("/quit", commands[0])
            self.assertNotIn("/exit", commands[0])
            if action == "relaunch":
                self.assertTrue(any("--kind claude" in line for line in commands))


class CallerTests(RealRunCase):
    def write_policy(self, captains: list[str], quartermaster: str | None = None) -> Path:
        """Write a valid fleet policy naming these captains and, when given, the quartermaster."""
        data = copy.deepcopy(lib("policy").DEFAULT_POLICY)
        data["captains"] = [{"name": name, "work_area": f"/work/{index}", "inbox": f"/work/{index}/inbox",
                             "workspace_id": f"w{index}", "worker_workspace_id": f"x{index}"}
                            for index, name in enumerate(captains)]
        if quartermaster:
            data["quartermaster"] = {"name": quartermaster, "inbox": "/q", "operator_inbox": "/q", "urgent_push": [],
                                     "hygiene": {"branch_cap": 20, "worktree_cap": 20}}
        directory = self.config_home / "agent-fleet" / "fleets" / FLEET
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / "policy.yaml"
        path.write_text(lib("yamlio").dump_yaml(data), encoding="utf-8")
        return path

    def test_the_operator_the_captain_and_the_quartermaster_may_act_and_others_may_not(self) -> None:
        self.write_config()
        captain = self.start(name="FleetCaptain")
        code, _out, err = self.command("agent", "launch", "Implementer", "--dry-run")
        self.assertEqual((code, err), (0, ""))
        code, _out, err = self.command("agent", "launch", "Implementer", "--dry-run",
                                       env={**self.env, "HERDR_PANE_ID": captain})
        self.assertEqual((code, err), (0, ""))
        coder = self.start()
        code, _out, err = self.command("agent", "relaunch", "Implementer", "--dry-run",
                                       env={**self.env, "HERDR_PANE_ID": coder})
        self.assertEqual(code, 1)
        self.assertIn("itself; ask FleetCaptain or the operator to run: "
                      "fleet_agents.py agent relaunch Implementer", err)
        scribe = self.start(name="Scribe")
        code, _out, err = self.command("agent", "relaunch", "Implementer", "--dry-run",
                                       env={**self.env, "HERDR_PANE_ID": scribe})
        self.assertEqual(code, 1)
        self.assertIn("FleetCaptain", err)
        code, _out, err = self.command("agent", "relaunch", "FleetCaptain", "--dry-run",
                                       env={**self.env, "HERDR_PANE_ID": coder})
        self.assertEqual(code, 1)
        self.assertIn("quartermaster", err)
        code, _out, err = self.command("agent", "relaunch", "FleetCaptain", "--dry-run")
        self.assertEqual((code, err), (0, ""))
        self.write_policy(["FleetCaptain"], quartermaster="Quartermaster")
        quartermaster = self.start(name="Quartermaster")
        code, _out, err = self.command("agent", "relaunch", "FleetCaptain", "--dry-run",
                                       env={**self.env, "HERDR_PANE_ID": quartermaster})
        self.assertEqual((code, err), (0, ""))

    def test_the_single_captain_may_act_when_the_entry_omits_captain(self) -> None:
        self.write_config("root: agents\nagents:\n  FleetCaptain:\n    purpose: Dispatches.\n    kind: pi\n"
                          "  Implementer:\n    purpose: Writes code.\n    kind: pi\n")
        captain = self.start(name="FleetCaptain")
        self.write_policy(["fleetcaptain"])
        env = {**self.env, "HERDR_PANE_ID": captain}
        code, _out, err = self.command("agent", "launch", "Implementer", "--dry-run", env=env)
        self.assertEqual((code, err), (0, ""))
        self.write_policy(["fleetcaptain", "othercaptain"])
        code, _out, err = self.command("agent", "launch", "Implementer", "--dry-run", env=env)
        self.assertEqual(code, 1)
        self.assertIn("quartermaster", err)


class CheckTests(RealRunCase):
    def test_check_reports_each_difference_and_leaves_model_and_effort_unverified(self) -> None:
        self.write_config()
        code, out, err = self.command("agent", "check")
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(self.shown(out)["differences"], [])
        self.assertEqual(self.shown(out)["fine"]["not_running"], 2)
        self.assertEqual(out.splitlines()[-1],
                         "Summary: 0 differences need a fix; 2 fine items not listed; rerun with --all")
        code, out, err = self.command("agent", "check", "--all")
        self.assertEqual((code, err), (0, ""))
        result = next(row for row in self.shown(out)["differences"] if row["name"] == "Implementer")
        self.assertEqual(result["result"], "not_running")
        self.assertEqual(result["command"], "agent launch Implementer")
        self.assertEqual((result["model"], result["effort"]), ("unverified", "unverified"))
        self.start()
        code, out, err = self.command("agent", "check")
        self.assertEqual((code, err), (0, ""))
        self.assertNotIn("wrong_", out)
        self.session.command(["pane", "close", self.pane])
        self.start(kind="claude")
        code, out, _err = self.command("agent", "check")
        self.assertEqual(code, 3)
        self.assertIn("wrong_kind", out)
        self.assertIn("agent relaunch Implementer", out)

        self.session.command(["pane", "close", self.pane])
        self.start(cwd=self.work)
        code, out, _err = self.command("agent", "check")
        self.assertEqual(code, 3)
        self.assertIn("wrong_home", out)

    def test_unlisted_requires_an_agent_home_of_this_fleet(self) -> None:
        self.write_config()
        self.start(name="outsider", cwd=self.base / "notes")
        code, out, err = self.command("agent", "check")
        self.assertEqual((code, err), (0, ""))
        self.assertNotIn("outsider", out)
        self.assertNotIn("unlisted", out)
        self.start(name="rootseat", cwd=self.work)
        code, out, err = self.command("agent", "check")
        self.assertEqual((code, err), (0, ""))
        self.assertNotIn("rootseat", out)
        self.start(name="rogue", cwd=Path(self.home_path))
        code, out, err = self.command("agent", "check")
        self.assertEqual((code, err), (3, ""))
        self.assertIn("unlisted", out)
        self.assertIn("entry add rogue", out)
        self.assertNotIn("entry add Implementer", out)


class GenerationTests(unittest.TestCase):
    def test_resume_and_fresh_and_the_launch_form(self) -> None:
        spec = {"session_args": ["--resume", "{session_uuid}"],
                "setting_args": {"model": ["--model", "{model}"]},
                "session_naming": "/name {name}", "exit_command": "/quit"}
        entry = {"model": "example model", "args": ["--flag", "two words"]}
        fresh = command_gen.Gen("Implementer", "implementer", "pi", "w1:p1", "/work/Implementer", entry, spec, "",
                                True)
        resume = command_gen.Gen("Implementer", "implementer", "pi", "w1:p1", "/work/Implementer", entry, spec,
                                 "sess 1", False)
        self.assertNotIn("resume", command_gen.start_lines(fresh)[0])
        resumed = command_gen.start_lines(resume)[0]
        self.assertIn("--resume 'sess 1'", resumed)
        self.assertIn("'example model'", resumed)
        self.assertIn("'two words'", resumed)
        launch = {**spec, "launch": {"env": {"XDG_DATA_HOME": "{seat_dir}/data"}, "command": ["xorc"],
                                     "final_args": ["{home}"]}}
        seated = {**entry, "seat_dir": "/work/seat"}
        gen = command_gen.Gen("Worker", "worker", "xorc", "w1:p2", "/work/Worker", seated, launch, "sess", False)
        lines = command_gen.start_lines(gen)
        self.assertIn("XDG_DATA_HOME=/work/seat/data", lines[0])
        self.assertIn("xorc", lines[0])
        self.assertIn("/work/Worker", lines[0])
        self.assertIn("agent rename", lines[1])
        bare = command_gen.Gen("Worker", "worker", "xorc", "w1:p2", "/work/Worker", entry, launch, "", True)
        with self.assertRaises(errors.FleetError) as raised:
            command_gen.start_lines(bare)
        self.assertIn("seat_dir", str(raised.exception))

    def test_a_resume_without_session_args_names_the_kind(self) -> None:
        spec = {"exit_command": "/quit"}
        resume = command_gen.Gen("Seat", "seat", "agy", "w1:p1", "/work/Seat", {}, spec, "conv-1", False)
        with self.assertRaises(errors.FleetError) as raised:
            command_gen.start_lines(resume)
        message = str(raised.exception)
        self.assertIn("agy", message)
        self.assertIn("--fresh", message)
        self.assertIn("session_args", message)
        fresh = command_gen.Gen("Seat", "seat", "agy", "w1:p1", "/work/Seat", {}, spec, "conv-1", True)
        self.assertNotIn("--conversation", command_gen.start_lines(fresh)[0])

    def test_run_delivery_adds_the_tui_flag_from_the_shared_helper(self) -> None:
        spec = {"exit_command": "/quit", "session_naming": "/name {name}",
                "delivery": {"mode": "run", "tui": "xorc"}}
        gen = command_gen.Gen("Worker", "worker", "custom", "w1:p1", "/work/Worker", {}, spec, "", True)
        self.assertIn("--tui xorc", command_gen.exit_line("python", "send.py", gen))
        self.assertIn("--tui xorc", command_gen.naming_line("python", "send.py", gen))
        plain = command_gen.Gen("Worker", "worker", "custom", "w1:p1", "/work/Worker", {},
                                {**spec, "delivery": {"mode": "prompt"}}, "", True)
        self.assertNotIn("--tui", command_gen.exit_line("python", "send.py", plain))


if __name__ == "__main__":
    unittest.main()
