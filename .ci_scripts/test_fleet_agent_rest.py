#!/usr/bin/env python3
"""Relaunch, stop, caller, check, and command generation (spec: docs/specs/fleet-config.md, Agent Tool)."""

from __future__ import annotations

import unittest
from pathlib import Path

from test_fleet_agent_run import EMPTY_PI_SCREEN, FLEET, MAP, NOW, RunCase, command_gen, errors, eventlog, flag


class NameClearTests(RunCase):
    def test_start_waits_until_agent_get_reports_the_name_gone(self) -> None:
        self.write_config()
        self.world.add("w1:p1", "implementer", cwd=self.home_path, session="sess-1")
        self.world.keep_agent = True
        self.world.clear_after = 2
        self.world.foreground["w1:p1"] = (100, 100)
        code, _out, err = self.command("agent", "relaunch", "Implementer")
        self.assertEqual(code, 0, err)
        self.assertEqual(self.world.trace[-2:], ["gone", "start"])
        self.assertEqual(self.starts()[-1][self.starts()[-1].index("--pane") + 1], "w1:p1")

    def test_a_name_that_never_clears_is_the_timed_out_report(self) -> None:
        self.write_config()
        self.world.add("w1:p1", "implementer", cwd=self.home_path, session="sess-1")
        self.world.keep_agent = True
        self.world.foreground["w1:p1"] = (100, 100)
        code, out, err = self.command("agent", "relaunch", "Implementer")
        self.assertEqual(code, 1)
        self.assertIn("timed out", err)
        self.assertIn("last step that worked", err)
        shown = self.shown(out)
        self.assertEqual(shown["last_step"], "exit sent")
        self.assertEqual(shown["session"], "sess-1")
        self.assertTrue(any("agent start" in line for line in shown["remaining"]))
        self.assertEqual(self.starts(), [])
        self.assertNotIn("start", self.world.trace)


class HomeTests(RunCase):
    def test_launch_creates_the_agent_home_before_opening_a_tab(self) -> None:
        self.write_config()
        home = Path(self.home_path)
        home.rmdir()
        code, _out, err = self.command("agent", "launch", "Implementer")
        self.assertEqual((code, err), (0, ""))
        self.assertTrue(home.is_dir())
        created = next(call for call in self.world.calls if call[:2] == ["tab", "create"])
        self.assertEqual(flag(created, "--cwd"), str(home))

    def test_a_home_outside_the_agent_root_is_refused(self) -> None:
        layout = "root: agent_files\nlayout:\n  agents_file: \"outside/{Name}/AGENTS.md\"\n"
        self.write_config(MAP.replace("root: agent_files\n", layout, 1))
        code, _out, err = self.command("agent", "launch", "Implementer")
        self.assertEqual(code, 1)
        self.assertIn("Error:", err)
        self.assertIn(str(self.work / "outside" / "Implementer"), err)
        self.assertFalse((self.work / "outside" / "Implementer").exists())
        self.assertEqual([call for call in self.world.calls if call[:2] == ["tab", "create"]], [])

    def test_launch_uses_the_on_disk_agent_root_and_refuses_an_outside_home(self) -> None:
        self.write_config()
        found = self.work / "Agent_Files"
        (self.work / "agent_files").rename(found)
        before = sorted(path.name for path in self.work.iterdir())
        code, _out, err = self.command("agent", "launch", "Implementer")
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(sorted(path.name for path in self.work.iterdir()), before)
        self.assertFalse((self.work / "agent_files").exists())
        created = next(call for call in self.world.calls if call[:2] == ["tab", "create"])
        self.assertEqual(flag(created, "--cwd"), str(found / "Implementer"))
        outside = "root: agent_files\nlayout:\n  agents_file: \"outside/{Name}/AGENTS.md\"\n"
        self.write_config(MAP.replace("root: agent_files\n", outside, 1))
        code, _out, err = self.command("agent", "launch", "FleetLead")
        self.assertEqual(code, 1)
        self.assertIn("Error:", err)
        self.assertIn(str(self.work / "outside" / "FleetLead"), err)
        self.assertFalse((self.work / "outside" / "FleetLead").exists())


class FreshSessionTests(RunCase):
    def test_fresh_emits_the_session_herdr_reports_for_the_new_agent(self) -> None:
        self.write_config()
        self.world.add("w1:p1", "implementer", cwd=self.home_path, session="sess-old")
        code, out, err = self.command("agent", "relaunch", "Implementer", "--fresh")
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(self.shown(out)["session"], "sess-new")
        self.world.new_session = ""
        code, out, err = self.command("agent", "relaunch", "Implementer", "--fresh")
        self.assertEqual((code, err), (0, ""))
        self.assertIsNone(self.shown(out)["session"])


class RelaunchTests(RunCase):
    def test_relaunch_records_the_session_after_the_start_and_resumes_it(self) -> None:
        self.write_config()
        self.world.add("w1:p1", "implementer", cwd=self.home_path, session="sess-1")

        original = self.send

        def sending(argv: list[str]) -> tuple[int, str, str]:
            text = flag(argv, "--text")
            if text == "/quit":
                self.assertFalse(any("session=sess-1" in line for line in self.log_lines()))
                self.assertEqual(self.starts(), [])
            return original(argv)

        self.send = sending
        code, out, err = self.command("agent", "relaunch", "Implementer")
        self.assertEqual((code, err), (0, ""))
        self.assertTrue(any("pane=w1:p1" in line and "session=sess-1" in line for line in self.log_lines()))
        self.assertEqual(self.shown(out)["session"], "sess-1")
        self.assertIn("--resume", self.starts()[-1])
        self.assertIn("sess-1", self.starts()[-1])
        self.assertIn("example model", self.starts()[-1])
        self.assertTrue(any(row["pane_id"] == "w1:p1" for row in self.world.panes))
        self.assertFalse(any("kill" in part for call in self.world.calls for part in call))

    def test_fresh_omits_the_session_and_dry_run_changes_nothing(self) -> None:
        self.write_config()
        self.world.add("w1:p1", "implementer", cwd=self.home_path, session="sess-1")
        code, out, err = self.command("agent", "relaunch", "Implementer", "--fresh", "--dry-run")
        self.assertEqual((code, err), (0, ""))
        shown = self.shown(out)
        start = next(line for line in shown["commands"] if "agent start" in line)
        self.assertNotIn("--resume", start)
        self.assertIn("--model", start)
        self.assertIn("/quit", shown["commands"][0])
        self.assertEqual(self.sends, [])
        self.assertEqual(self.log_lines(), [])
        self.assertEqual(self.starts(), [])

    def test_a_working_agent_unsent_input_and_a_dialog_are_left_unchanged(self) -> None:
        self.write_config()
        self.world.add("w1:p1", "implementer", status="working", cwd=self.home_path)
        code, _out, err = self.command("agent", "relaunch", "Implementer")
        self.assertEqual(code, 1)
        self.assertIn("--wait", err)
        self.assertEqual(self.sends, [])
        self.assertEqual(self.log_lines(), [])
        self.world.agents[0]["agent_status"] = "idle"
        self.world.screens["w1:p1"] = EMPTY_PI_SCREEN.replace("> \n", "> \nhello\n", 1)
        code, _out, err = self.command("agent", "relaunch", "Implementer")
        self.assertEqual(code, 1)
        self.assertIn("unsent input", err)
        self.world.screens["w1:p1"] = EMPTY_PI_SCREEN
        self.world.agents[0]["agent_status"] = "blocked"
        code, _out, err = self.command("agent", "relaunch", "Implementer")
        self.assertEqual(code, 1)
        self.assertIn("open dialog", err)
        self.assertEqual(self.sends, [])

    def test_wait_lets_a_turn_end_and_a_turn_that_does_not_end_is_refused(self) -> None:
        self.write_config()
        self.world.add("w1:p1", "implementer", status="working", cwd=self.home_path)

        def finish() -> None:
            self.world.agents[0]["agent_status"] = "idle"

        self.clock.on_sleep = finish
        code, _out, err = self.command("agent", "relaunch", "Implementer", "--wait", "5")
        self.assertEqual((code, err), (0, ""))
        self.assertTrue(self.sends)
        self.sends.clear()
        self.world.agents[0]["agent_status"] = "working"
        self.clock.on_sleep = None
        self.clock.now = 0.0
        code, _out, err = self.command("agent", "relaunch", "Implementer", "--wait", "0.5")
        self.assertEqual(code, 1)
        self.assertIn("nothing interrupts a turn", err)
        self.assertEqual(self.sends, [])

    def test_a_resume_without_a_session_asks_for_fresh(self) -> None:
        self.write_config()
        self.world.add("w1:p1", "implementer", cwd=self.home_path, session="")
        code, _out, err = self.command("agent", "relaunch", "Implementer")
        self.assertEqual(code, 1)
        self.assertIn("--fresh", err)
        self.assertIn("needs direction to start without context", err)
        self.assertIn("operator", err)
        self.assertEqual(self.sends, [])

    def test_an_agent_that_already_exited_resumes_from_the_log_or_session(self) -> None:
        self.write_config()
        self.world.panes.append({"pane_id": "w1:p4", "tab_id": "t4", "cwd": ""})
        path = self.state / "fleet-monitor" / FLEET / eventlog.EVENT_LOG
        eventlog.append(path, "agents relaunch Implementer pane=w1:p4 session=from-log", NOW, eventlog.limits(None))
        code, _out, err = self.command("agent", "relaunch", "Implementer")
        self.assertEqual((code, err), (0, ""))
        self.assertIn("from-log", self.starts()[-1])
        self.assertNotIn("/quit", [flag(send, "--text") for send in self.sends])
        self.world.agents.clear()
        code, _out, err = self.command("agent", "relaunch", "Implementer", "--session", "flag-session", "--fresh")
        self.assertEqual((code, err), (0, ""))
        self.assertNotIn("--resume", self.starts()[-1])
        self.world.agents.clear()
        code, _out, err = self.command("agent", "relaunch", "Nobody")
        self.assertEqual(code, 1)
        self.assertIn("unknown agent", err)

    def test_a_resume_without_session_args_fails_before_any_exit(self) -> None:
        self.write_config("root: agent_files\nkinds:\n  pi:\n    session_args: []\n"
                          "agents:\n  Implementer:\n    purpose: Writes code.\n    kind: pi\n")
        self.world.add("w1:p1", "implementer", cwd=self.home_path, session="sess-1")
        code, _out, err = self.command("agent", "relaunch", "Implementer")
        self.assertEqual(code, 1)
        self.assertIn("pi", err)
        self.assertIn("--fresh", err)
        self.assertIn("session_args", err)
        self.assertEqual(self.sends, [])
        code, out, err = self.command("agent", "relaunch", "Implementer", "--fresh")
        self.assertEqual((code, err), (0, ""))
        self.assertNotIn("--resume", self.starts()[-1])

    def test_exit_and_ready_timeouts_report_the_last_step_and_the_session(self) -> None:
        self.write_config()
        self.world.add("w1:p1", "implementer", cwd=self.home_path, session="sess-1")
        self.world.keep_agent = True
        code, out, err = self.command("agent", "relaunch", "Implementer")
        self.assertEqual(code, 1)
        self.assertIn("exit sent", err)
        shown = self.shown(out)
        self.assertEqual(shown["session"], "sess-1")
        self.assertTrue(any("sess-1" in line for line in shown["remaining"]))
        self.world.keep_agent = False
        self.world.stay_working = True
        self.clock.now = 0.0
        code, out, err = self.command("agent", "relaunch", "Implementer")
        self.assertEqual(code, 1)
        self.assertIn("last step that worked: start", err)
        self.assertEqual(self.shown(out)["last_step"], "start")


class StopTests(RunCase):
    def test_stop_exits_and_leaves_the_tab_open(self) -> None:
        self.write_config()
        self.world.add("w1:p1", "implementer", cwd=self.home_path, session="sess-1")
        code, out, err = self.command("agent", "stop", "Implementer", "--dry-run")
        self.assertEqual((code, err), (0, ""))
        commands = self.shown(out)["commands"]
        self.assertEqual(commands, [command for command in commands if "--text /quit" in command])
        self.assertEqual(len(commands), 1)
        self.assertEqual(self.sends, [])
        code, out, err = self.command("agent", "stop", "Implementer")
        self.assertEqual((code, err), (0, ""))
        self.assertFalse(self.shown(out)["running"])
        self.assertEqual([flag(send, "--text") for send in self.sends], ["/quit"])
        self.assertTrue(any(row["pane_id"] == "w1:p1" for row in self.world.panes))
        self.assertFalse(any(call[:2] == ["tab", "close"] for call in self.world.calls))
        self.assertFalse(self.world.agents)

    def test_stop_and_relaunch_exit_the_live_kind(self) -> None:
        self.write_config("root: agent_files\nagents:\n  Implementer:\n    purpose: Writes code.\n    kind: claude\n")
        self.world.add("w1:p1", "implementer", kind="pi", cwd=self.home_path, session="sess-1")
        code, out, err = self.command("agent", "stop", "Implementer", "--dry-run")
        self.assertEqual((code, err), (0, ""))
        commands = self.shown(out)["commands"]
        self.assertEqual(len(commands), 1)
        self.assertIn("/quit", commands[0])
        self.assertNotIn("/exit", commands[0])
        code, out, err = self.command("agent", "relaunch", "Implementer", "--fresh", "--dry-run")
        self.assertEqual((code, err), (0, ""))
        commands = self.shown(out)["commands"]
        self.assertIn("/quit", commands[0])
        self.assertNotIn("/exit", commands[0])
        self.assertTrue(any("--kind claude" in line for line in commands))


class CallerTests(RunCase):
    def test_the_operator_the_lead_and_the_coordinator_may_act_and_others_may_not(self) -> None:
        self.write_config()
        self.world.add("w1:p1", "fleetlead", cwd=str(self.work / "agent_files" / "FleetLead"))
        code, _out, err = self.command("agent", "launch", "Implementer", "--dry-run")
        self.assertEqual((code, err), (0, ""))
        env = {**self.env, "HERDR_PANE_ID": "w1:p1"}
        code, _out, err = self.command("agent", "launch", "Implementer", "--dry-run", env=env)
        self.assertEqual((code, err), (0, ""))
        self.world.add("w1:p2", "implementer", cwd=self.home_path)
        code, _out, err = self.command("agent", "relaunch", "Implementer", "--dry-run",
                                       env={**self.env, "HERDR_PANE_ID": "w1:p2"})
        self.assertEqual(code, 1)
        self.assertIn("itself", err)
        self.world.add("w1:p3", "scribe")
        code, _out, err = self.command("agent", "relaunch", "Implementer", "--dry-run",
                                       env={**self.env, "HERDR_PANE_ID": "w1:p3"})
        self.assertEqual(code, 1)
        self.assertIn("FleetLead", err)
        code, _out, err = self.command("agent", "relaunch", "FleetLead", "--dry-run",
                                       env={**self.env, "HERDR_PANE_ID": "w1:p2"})
        self.assertEqual(code, 1)
        self.assertIn("coordinator", err)
        code, _out, err = self.command("agent", "relaunch", "FleetLead", "--dry-run")
        self.assertEqual((code, err), (0, ""))
        directory = self.config_home / "fleet-monitor" / FLEET
        directory.mkdir(parents=True)
        directory.joinpath("policy.yaml").write_text("coordinator:\n  name: Coordinator\n", encoding="utf-8")
        self.world.add("w1:p8", "Coordinator")
        code, _out, err = self.command("agent", "relaunch", "FleetLead", "--dry-run",
                                       env={**self.env, "HERDR_PANE_ID": "w1:p8"})
        self.assertEqual((code, err), (0, ""))

    def test_the_single_lead_may_act_when_the_entry_omits_lead(self) -> None:
        self.write_config("root: agent_files\nagents:\n  FleetLead:\n    purpose: Dispatches.\n    kind: pi\n"
                          "  Implementer:\n    purpose: Writes code.\n    kind: pi\n")
        self.world.add("w1:p1", "fleetlead", cwd=str(self.work / "agent_files" / "FleetLead"))
        directory = self.config_home / "fleet-monitor" / FLEET
        directory.mkdir(parents=True)
        policy = directory / "policy.yaml"
        policy.write_text("leads:\n  - name: fleetlead\n", encoding="utf-8")
        env = {**self.env, "HERDR_PANE_ID": "w1:p1"}
        code, _out, err = self.command("agent", "launch", "Implementer", "--dry-run", env=env)
        self.assertEqual((code, err), (0, ""))
        policy.write_text("leads:\n  - name: fleetlead\n  - name: otherlead\n", encoding="utf-8")
        code, _out, err = self.command("agent", "launch", "Implementer", "--dry-run", env=env)
        self.assertEqual(code, 1)
        self.assertIn("coordinator", err)


class CheckTests(RunCase):
    def test_check_reports_each_difference_and_leaves_model_and_effort_unverified(self) -> None:
        self.write_config("root: agent_files\nagents:\n  FleetLead:\n    purpose: Dispatches.\n    kind: pi\n"
                          "  Implementer:\n    purpose: Writes code.\n    kind: pi\n    lead: FleetLead\n")
        code, out, err = self.command("agent", "check")
        self.assertEqual((code, err), (0, ""))
        results = {row["name"]: row for row in self.shown(out)["differences"]}
        self.assertEqual(results["Implementer"]["result"], "not_running")
        self.assertEqual(results["Implementer"]["command"], "agent launch Implementer")
        self.assertEqual((results["Implementer"]["model"], results["Implementer"]["effort"]),
                         ("unverified", "unverified"))
        self.world.add("w1:p1", "implementer", cwd=self.home_path)
        code, out, err = self.command("agent", "check")
        self.assertEqual(code, 0)
        self.assertNotIn("wrong_", out)
        self.world.agents[0]["agent"] = "claude"
        code, out, err = self.command("agent", "check")
        self.assertEqual(code, 3)
        self.assertIn("wrong_kind", out)
        self.assertIn("agent relaunch Implementer", out)
        self.world.agents[0]["agent"] = "pi"
        self.world.agents[0]["cwd"] = str(self.work)
        code, out, err = self.command("agent", "check")
        self.assertEqual(code, 3)
        self.assertIn("wrong_home", out)
        scribe = self.work / "agent_files" / "Scribe"
        scribe.mkdir()
        self.world.add("w1:p5", "ghost", cwd=str(scribe))
        code, out, err = self.command("agent", "check")
        self.assertEqual(code, 3)
        self.assertIn("unlisted", out)
        self.assertIn("entry add Scribe", out)

    def test_unlisted_requires_an_agent_home_of_this_fleet(self) -> None:
        self.write_config("root: agent_files\nagents:\n  Implementer:\n    purpose: Writes code.\n    kind: pi\n")
        outside = self.base / "notes"
        self.world.add("w1:p5", "outsider", cwd=str(outside))
        code, out, err = self.command("agent", "check")
        self.assertEqual((code, err), (0, ""))
        self.assertNotIn("outsider", out)
        self.assertNotIn("unlisted", out)
        self.world.agents.clear()
        self.world.add("w1:p6", "rootseat", cwd=str(self.work))
        code, out, err = self.command("agent", "check")
        self.assertEqual((code, err), (0, ""))
        self.assertNotIn("rootseat", out)
        self.assertNotIn("unlisted", out)
        self.world.agents.clear()
        self.world.add("w1:p7", "rogue", cwd=self.home_path)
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
