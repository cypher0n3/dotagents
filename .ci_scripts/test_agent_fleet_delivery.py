"""Fleet-monitor startup and inline wake delivery contracts."""

import contextlib
import io

from agent_fleet_test_support import agent, lib
from fleet_daemon_test_support import DaemonCase

sender = lib("sender")
fleet_monitor = lib("fleet_monitor")


class FatalStartTests(DaemonCase):
    def test_invalid_policy_stops_with_78(self) -> None:
        self.policy["tick_seconds"] = 1
        self.write_policy()
        code, err = self.run_ticks()
        self.assertEqual(code, 78)
        self.assertIn("tick_seconds", err)

    def test_missing_policy_fleet_and_tools(self) -> None:
        self.assertEqual(self.run_ticks(argv=["--fleet", "beta"])[0], 78)
        with contextlib.redirect_stderr(io.StringIO()) as usage, self.assertRaises(SystemExit) as stop:
            self.run_ticks(argv=[])
        self.assertEqual(stop.exception.code, 78)
        self.assertIn("Example: fleet_monitor.py --fleet <FLEET>", usage.getvalue())
        (self.world.home / ".agents" / "skills" / "decision-log" / "scripts" / "decision_log.py").unlink()
        code, err = self.run_ticks()
        self.assertEqual(code, 78)
        self.assertIn("decision_log.py", err)

    def test_unreadable_profiles_and_state(self) -> None:
        (self.state).mkdir(parents=True)
        (self.state / "state.yaml").write_text("- not a mapping\n", encoding="utf-8")
        self.assertEqual(self.run_ticks()[0], 78)
        (self.world.home / ".agents" / "skills" / "herdr" / "assets" / "tui-profiles.json").write_text("{")
        self.assertEqual(self.run_ticks()[0], 78)

    def test_os_error_is_an_error_line(self) -> None:
        streams = self.io()
        streams.sleep = lambda _s: (_ for _ in ()).throw(OSError("disk gone"))
        self.assertEqual(fleet_monitor.main(["--fleet", "alpha"], streams, max_ticks=1), 1)

    def test_fleet_from_environment(self) -> None:
        self.world.env["FLEET_MONITOR_FLEET"] = "alpha"
        self.assertEqual(self.run_ticks(argv=[])[0], 0)


class WakeDeliveryTests(DaemonCase):
    def test_short_wake_is_complete_inline_with_daemon_role(self) -> None:
        self.assertEqual(self.run_ticks()[0], 0)
        self.assertEqual(self.wake_files(), [])
        text = self.wake_text()
        self.assertRegex(self.last()["wake_id"], r"^\d{8}T\d{12}Z-[0-9a-f]{12}$")
        self.assertTrue(text.startswith("WAKE: work-pending, hourly-duties\nWake id: "))
        prompt = self.world.prompts()[0]
        self.assertEqual(prompt[2:], ["prompt", "captain", "--file", prompt[5], "--from", "fleet-monitor@alpha",
                                      "--external-caller", "--wait", "0", "--no-handoff"])
        self.assertEqual(self.world.prompt_text(prompt), text)
        self.assertTrue(prompt[1].endswith("herdr/scripts/herdr_send.py"))
        entry = self.last()
        self.assertEqual((entry["decision"], entry["reasons"], entry["send"]["exit"]),
                         ("wake", ["work-pending", "hourly-duties"], 0))

    def test_startup_sweep_runs_before_any_wake(self) -> None:
        self.run_ticks()
        sweep = ["pending", "drop", "--target", "captain", "--from", "fleet-monitor@alpha"]
        self.assertEqual(self.world.calls[0][2:], sweep)
        self.assertEqual(self.world.calls[1][2:], sweep)

    def test_cooldown_and_rate_limit(self) -> None:
        self.policy["prompting"]["cooldown_seconds"] = 3600
        self.write_policy()
        self.run_ticks(2)
        self.assertEqual(self.last()["skip_reason"], "cooldown")
        self.policy["prompting"].update(cooldown_seconds=0, max_prompts_per_hour=2)
        self.policy["tick_seconds"] = 10
        self.write_policy()
        self.run_ticks(2)
        self.assertEqual(self.last()["skip_reason"], "rate-limit")
        self.assertEqual(len(self.world.prompts()), 2)

    def test_cooldown_survives_a_restart(self) -> None:
        self.policy["prompting"]["cooldown_seconds"] = 1000
        self.write_policy()
        self.run_ticks()
        self.run_ticks()
        self.assertEqual(self.last()["skip_reason"], "cooldown")
        self.run_ticks()
        self.assertEqual(self.last()["decision"], "wake")

    def test_delivery_tier_two_for_a_run_kind(self) -> None:
        self.world.agents[0] = agent("w1:p1", "captain", kind="xorc")
        self.world.screens["w1:p1"] = "x\n"
        self.policy["captains"][0]["name"] = "captain"
        self.write_policy()
        self.run_ticks()
        self.assertEqual(self.last()["skip_reason"], "input-unverified:no_input_frame")
        self.assertEqual(sender.delivery_flags({"delivery": {"mode": "run", "tui": "xorc"}}), ["--tui", "xorc"])
        self.assertEqual(sender.delivery_flags({"delivery": {"mode": "prompt"}}), [])
