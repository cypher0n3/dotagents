#!/usr/bin/env python3
"""Tests for the fleet-monitor daemon's process lifecycle, tool resolution, pacing exemptions, and fleet log setup."""

from __future__ import annotations

import os
import signal
import time
import unittest
from pathlib import Path
from unittest import mock

from agent_fleet_test_support import NO_XDG_ENV, RULE, agent, lib, make_work_root
from fleet_daemon_test_support import DaemonCase

fleet_monitor = lib("fleet_monitor")
daemon_mod = lib("daemon")
policy_mod = lib("policy")
sender = lib("sender")
yamlio = lib("yamlio")
lockfile = lib("lockfile")


class StartupTests(DaemonCase):
    def test_tools_resolve_under_agents_root_override(self) -> None:
        other = self.base / "other-root"
        code, err = self.run_ticks(argv=["--fleet", "alpha", "--agents-root", str(other)])
        self.assertEqual(code, 78)
        self.assertIn(str(other / "skills" / "herdr" / "scripts" / "herdr_send.py"), err)
        del self.world.env["AGENTS_HOME"]
        self.run_ticks()
        repo_tool = Path(__file__).resolve().parent.parent / "skills" / "herdr" / "scripts" / "herdr_send.py"
        self.assertEqual(Path(self.world.prompts()[0][1]), repo_tool)

    def test_inside_a_herdr_pane_stops_at_startup_before_any_herdr_call(self) -> None:
        """R-FLEET-024: a daemon started in a pane exits at once instead of at its first send."""
        for key, value in (("HERDR_PANE_ID", "w1:p9"), ("HERDR_ENV", "1")):
            with self.subTest(key=key), mock.patch.dict(self.world.env, {key: value}):
                code, err = self.run_ticks()
                self.assertEqual(code, 78)
                self.assertTrue(err.startswith("Error: "), err)
                self.assertIn("run it as a service or outside herdr", err)
                self.assertEqual(self.world.calls, [])
                self.assertEqual(self.world.herdr_calls, [])
                self.assertFalse((self.state / "daemon.lock").exists())

    def test_second_instance_stops_with_78(self) -> None:
        self.state.mkdir(parents=True)
        with lockfile.locked_file.locked(self.state / "daemon", timeout=0):
            code, err = self.run_ticks()
        self.assertEqual(code, 78)
        self.assertIn("another fleet-monitor daemon", err)
        self.assertTrue((self.state / "daemon.lock").is_file())
        self.assertEqual(self.run_ticks()[0], 0)


class StopSignalTests(DaemonCase):
    def test_sigterm_logs_stopping_saves_state_and_exits_0(self) -> None:
        streams = self.io()
        streams.sleep = lambda _seconds: os.kill(os.getpid(), signal.SIGTERM)
        previous = signal.getsignal(signal.SIGTERM)
        self.assertEqual(fleet_monitor.main(["--fleet", "alpha"], streams), 0)
        self.assertEqual(signal.getsignal(signal.SIGTERM), previous)
        self.assertEqual(self.log()[-1]["skip_reason"], "stopping: SIGTERM")
        state = yamlio.plain(yamlio.load_mapping(self.state / "state.yaml"))
        self.assertIn("last_wake", state["captains"]["captain"])

    def test_sigint_before_start_saves_nothing(self) -> None:
        daemon = fleet_monitor.build_daemon("alpha", self.io())
        daemon.deps.stop.request("SIGINT")
        fleet_monitor.serve(daemon, 1)
        self.assertEqual(self.log()[-1]["skip_reason"], "stopping: SIGINT")
        self.assertFalse((self.state / "state.yaml").exists())

    def test_second_signal_only_repeats_the_request(self) -> None:
        streams = self.io()
        streams.sleep = lambda _seconds: os.kill(os.getpid(), signal.SIGTERM)
        real_save = daemon_mod.Daemon._save_state

        def save_state(daemon) -> None:
            if daemon.deps.stop:
                os.kill(os.getpid(), signal.SIGINT)
            real_save(daemon)

        with mock.patch.object(daemon_mod.Daemon, "_save_state", save_state):
            self.assertEqual(fleet_monitor.main(["--fleet", "alpha"], streams), 0)
        stops = [e for e in self.log() if e.get("skip_reason", "").startswith("stopping")]
        self.assertEqual([e["skip_reason"] for e in stops], ["stopping: SIGTERM"])

    def test_signal_during_a_send_lets_it_finish_and_skips_the_next_captain(self) -> None:
        other = make_work_root(self.base / "two", agents=("boss",))
        second = policy_mod.new_captain("work_area", str(other), NO_XDG_ENV)
        second.update(name="boss", inbox=str(other / "agents" / "boss" / "_inbox"), workspace_id="w2",
                      worker_workspace_id="w2")
        self.policy["captains"].append(second)
        self.write_policy()
        self.world.agents.append(agent("w2:p1", "boss"))
        self.world.tails["w2:p1"] = "boss"
        real_proc = self.world.proc

        def proc(argv: list[str], env: dict | None) -> tuple[int, str, str]:
            if argv[2:3] == ["prompt"]:
                os.kill(os.getpid(), signal.SIGTERM)
            return real_proc(argv, env)

        self.world.proc = proc
        self.assertEqual(fleet_monitor.main(["--fleet", "alpha"], self.io()), 0)
        self.assertEqual([p[3] for p in self.world.prompts()], ["captain"])
        self.assertEqual(self.last("captain")["decision"], "wake")
        self.assertEqual(self.decisions("boss"), [])
        self.assertEqual(self.log()[-1]["skip_reason"], "stopping: SIGTERM")

    def test_stop_flag_wait_returns_early_once_requested(self) -> None:
        flag = daemon_mod.StopFlag()
        start = time.monotonic()
        flag.wait(0.05)
        self.assertGreaterEqual(time.monotonic() - start, 0.05)
        flag.request("SIGTERM")
        flag.request("SIGINT")
        start = time.monotonic()
        flag.wait(30)
        self.assertLess(time.monotonic() - start, 1)
        self.assertEqual((bool(flag), flag.reason), (True, "SIGTERM"))


class PacingTests(DaemonCase):
    def test_hang_reasons_bypass_the_hourly_rate_limit(self) -> None:
        self.policy["prompting"].update(cooldown_seconds=0, max_prompts_per_hour=1)
        self.write_policy()
        self.run_ticks()
        self.world.advance(60)
        self.run_ticks()
        self.assertEqual(self.last()["skip_reason"], "rate-limit")
        self.world.agents[1] = agent("w1:p2", "coder", status="blocked")
        self.run_ticks()
        self.assertEqual(self.last()["decision"], "wake")
        self.assertIn("blocked:coder", self.last()["reasons"])

    def test_compacting_unverified_is_logged_once_per_run(self) -> None:
        daemon = self.live_daemon()
        daemon.tick()
        daemon.tick()
        warned = ["compacting-unverified" in entry.get("warnings", []) for entry in self.decisions()]
        self.assertEqual(warned, [True, False])
        self.run_ticks()
        self.assertIn("compacting-unverified", self.last()["warnings"])


class FleetLogTests(DaemonCase):
    def test_missing_fleet_log_is_created_once_before_the_card(self) -> None:
        self.world.screens["w1:p1"] = f"{RULE}\n> stuck draft\n{RULE}\n"
        self.run_ticks(2)
        commands = [call[2:4] for call in self.world.calls if call[2] in ("init", "add")]
        self.assertEqual(commands, [["init", "--fleet"], ["add", "--fleet"]])
        self.assertIn("decision-log-init: created the fleet decision log", str(self.log()))
        log = self.root / "agents" / "_data" / "decisions.yaml"
        log.write_text("", encoding="utf-8")
        self.world.screens["w1:p1"] = f"{RULE}\n> another draft\n{RULE}\n"
        self.run_ticks(2)
        self.assertEqual([call[2] for call in self.world.calls].count("init"), 1)

    def test_failed_fleet_log_init_names_the_fix(self) -> None:
        self.world.proc_codes["init"] = 1
        self.world.screens["w1:p1"] = f"{RULE}\n> stuck draft\n{RULE}\n"
        self.run_ticks(2)
        errors = [e["skip_reason"] for e in self.log() if e["decision"] == "error"]
        self.assertIn("decision_log.py init --fleet", errors[0])
        self.assertIn(f"AGENT_WORK_ROOT={self.root}", errors[0])


if __name__ == "__main__":
    unittest.main()
