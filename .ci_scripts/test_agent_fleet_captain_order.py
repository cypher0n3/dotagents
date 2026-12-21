#!/usr/bin/env python3
"""Tests for the captain lookup order (R-FLEET-064) and the missing-captain card amendments (R-FLEET-049)."""

from __future__ import annotations

import unittest
from unittest import mock

from agent_fleet_test_support import agent, lib
from fleet_daemon_test_support import DaemonCase
from test_agent_fleet_captain_missing import CaptainCase, tab, unnamed
from scratch_env import make_temp_dir

herdr_mod = lib("herdr")
kinds_mod = lib("kinds")
captain_lookup = lib("captain_lookup")
policy_mod = lib("policy")
server_instance = lib("server_instance")

WINDOW = 600
INSTANCE = "4242:99"


def anchored(pane: str, name: str = "captain", session: str = "s1", **extra: object) -> dict:
    """Return a herdr agent record with the anchor fields: terminal, cwd, and session."""
    fields = {"terminal_id": "term_1", "cwd": "/work", "agent_session": {"value": session}, **extra}
    return agent(pane, name, kind="claude", **fields)


class InstanceCase(CaptainCase):
    def setUp(self) -> None:
        super().setUp()
        self.instance = INSTANCE
        patcher = mock.patch.object(server_instance, "instance",
                                    side_effect=lambda _socket: server_instance.Instance(self.instance, "no server"))
        patcher.start()
        self.addCleanup(patcher.stop)


class WorkspaceLabelTests(InstanceCase):
    def test_label_resolves_the_workspace_case_insensitively(self) -> None:
        self.policy["captains"][0]["workspace_label"] = "main"
        self.write_policy()
        self.world.workspaces = [{"workspace_id": "w7", "label": "Main"}, {"workspace_id": "w1", "label": "other"}]
        self.world.agents = [agent("w7:p1", "captain"), agent("w1:p1", "captain"), agent("w1:p2", "coder")]
        self.world.tails["w7:p1"] = "out\n"
        self.tick()
        self.assertEqual(self.last()["decision"], "wake")
        self.assertEqual(self.daemon.state["seat_anchor"]["captain"]["pane_id"], "w7:p1")

    def test_an_unknown_label_is_missing(self) -> None:
        self.policy["captains"][0]["workspace_label"] = "gone"
        self.write_policy()
        self.world.workspaces = [{"workspace_id": "w1", "label": "main"}]
        self.tick()
        self.assertIn("not found in workspace gone", self.last()["skip_reason"])
        self.assertIn("degraded: workspace label gone not in herdr workspace list", self.last()["warnings"])
        self.tick(WINDOW)
        card = " ".join(next(call for call in self.world.calls if "captain-missing:captain" in call))
        self.assertIn("degraded: workspace label gone not in herdr workspace list", card)

    def test_an_unreadable_workspace_list_is_missing_with_a_warning(self) -> None:
        self.policy["captains"][0]["workspace_label"] = "main"
        self.write_policy()
        self.world.workspaces = None
        self.tick()
        self.assertTrue(self.last()["skip_reason"].startswith("captain-missing:"))
        self.assertIn("degraded: herdr workspace list unreadable: workspace list refused", self.last()["warnings"])


class AnchorTests(InstanceCase):
    def setUp(self) -> None:
        super().setUp()
        self.world.agents = [anchored("w1:p1"), agent("w1:p2", "coder")]

    def drop_name(self, **changes: object) -> None:
        self.world.agents[0] = anchored("w1:p1", name="", **changes)

    def test_a_name_match_records_the_anchor(self) -> None:
        self.tick()
        self.assertEqual(self.daemon.state["seat_anchor"]["captain"],
                         {"server_instance": INSTANCE, "pane_id": "w1:p1", "terminal_id": "term_1", "kind": "claude",
                          "cwd": "/work", "session": "s1"})

    def test_a_stable_named_captain_reads_the_server_instance_once(self) -> None:
        for _ in range(4):
            self.tick(4000)
        self.assertEqual(server_instance.instance.call_count, 1)
        self.world.agents[0] = anchored("w1:p1", session="s2")
        self.tick(4000)
        self.assertEqual(server_instance.instance.call_count, 1)
        self.assertEqual(self.daemon.state["seat_anchor"]["captain"]["session"], "s2")
        self.world.agents[0] = anchored("w1:p1", cwd="/moved")
        self.tick(4000)
        self.assertEqual(server_instance.instance.call_count, 2)
        self.assertEqual(self.daemon.state["seat_anchor"]["captain"]["cwd"], "/moved")

    def test_an_anchor_without_an_instance_retries_once_per_window(self) -> None:
        self.instance = ""
        self.tick()
        self.assertEqual(set(self.daemon.state["seat_anchor"]["captain"]),
                         {"server_instance", "pane_id", "terminal_id", "kind", "cwd", "session"})
        self.assertEqual(self.daemon.state["seat_anchor"]["captain"]["server_instance"], "")
        restarted = self.live_daemon()
        restarted.tick()
        self.assertEqual(server_instance.instance.call_count, 2)
        self.tick(300)
        self.assertEqual(server_instance.instance.call_count, 2)
        self.tick(300)
        self.assertEqual(server_instance.instance.call_count, 3)
        self.instance = INSTANCE
        self.tick(WINDOW)
        self.assertEqual(server_instance.instance.call_count, 4)
        self.assertEqual(self.daemon.state["seat_anchor"]["captain"]["server_instance"], INSTANCE)
        self.tick(WINDOW)
        self.assertEqual(server_instance.instance.call_count, 4)
        self.world.rename_error = "rename refused"
        self.drop_name()
        self.tick(4000)
        self.assertEqual(self.world.prompts()[-1][3], "w1:p1")

    def test_the_anchor_finds_a_captain_whose_name_was_dropped(self) -> None:
        self.world.rename_error = "rename refused"
        self.tick()
        self.drop_name()
        self.tick(4000)
        self.assertEqual(self.last()["decision"], "wake")
        self.assertEqual(self.world.prompts()[-1][3], "w1:p1")
        self.assertIn("captain found by its anchor, not exact agent name; run herdr agent "
                      "rename w1:p1 captain in this wake",
                      self.wake_text())

    def test_an_anchor_with_the_name_intact_writes_no_rename_line(self) -> None:
        self.tick()
        self.world.agents[0] = anchored("w1:p1", workspace_id="w9")
        self.tick(4000)
        self.assertEqual(self.last()["decision"], "wake")
        self.assertNotIn("herdr agent rename", self.wake_text())

    def test_a_new_session_on_the_anchor_is_the_same_captain_and_logged(self) -> None:
        self.world.rename_error = "rename refused"
        self.tick()
        self.drop_name(session="s2")
        self.tick(4000)
        self.assertEqual(self.last()["decision"], "wake")
        self.assertIn("captain-session-changed: captain: s1 -> s2", self.last()["warnings"])
        self.assertEqual(self.daemon.state["seat_anchor"]["captain"]["session"], "s2")

    def test_a_server_change_voids_the_anchor(self) -> None:
        self.world.rename_error = "rename refused"
        self.tick()
        self.instance = "5151:7"
        self.drop_name()
        self.tick(4000)
        self.assertTrue(self.last()["skip_reason"].startswith("captain-missing:"))

    def test_an_unknown_server_instance_voids_the_anchor_with_a_note(self) -> None:
        self.world.rename_error = "rename refused"
        self.instance = ""
        self.tick()
        self.drop_name()
        self.tick(4000)
        self.assertTrue(self.last()["skip_reason"].startswith("captain-missing:"))
        self.assertIn("anchor-unverified: no server", self.last()["warnings"])

    def test_any_differing_anchor_field_voids_it(self) -> None:
        for change in ({"cwd": "/elsewhere"}, {"terminal_id": "term_2"}, {"agent": "pi"}):
            with self.subTest(change=change):
                self.world.agents[0] = anchored("w1:p1")
                self.tick(4000)
                self.drop_name(**change)
                self.tick(4000)
                entries = [entry for entry in self.decisions() if entry["time"] == self.last()["time"]]
                self.assertTrue(any(entry.get("skip_reason", "").startswith("captain-missing:") for entry in entries))


class WorkerKindTests(InstanceCase):
    def test_fallback_skips_worker_only_kinds(self) -> None:
        self.kinds_override({"pi": {"worker_only": True}})
        self.world.agents = [unnamed("w1:p1", "w1:t1", "captain", kind="pi"), agent("w1:p2", "coder")]
        self.tick()
        self.assertTrue(self.last()["skip_reason"].startswith("captain-missing:"))
        self.world.agents[0] = unnamed("w1:p1", "w1:t1", "captain", kind="claude")
        self.world.tails["w1:p1"] = "out\n"
        self.tick(4000)
        self.assertEqual(self.last()["decision"], "wake")

    def test_schema_accepts_worker_only(self) -> None:
        kinds = kinds_mod.merge_kinds(kinds_mod.load_kinds(None), {"pi": {"worker_only": True}})
        kinds_mod.validate_kinds({"agent_kinds": kinds})
        with self.assertRaises(lib("errors").FleetError):
            kinds_mod.validate_kinds({"agent_kinds": {**kinds, "pi": {**kinds["pi"], "worker_only": "yes"}}})


class TitleStripTests(unittest.TestCase):
    def test_strips_controls_and_leading_spinner_glyphs(self) -> None:
        cases = {"⠋ captain": "captain", "✳ captain": "captain", "· ◐ captain": "captain",
                 "\x1b[0mcaptain": "[0mcaptain", "captain\x07": "captain", "✢✽  captain ✳": "captain ✳",
                 "plain": "plain"}
        for title, stripped in cases.items():
            with self.subTest(title=title):
                self.assertEqual(captain_lookup.strip_title(title), stripped)

    def test_title_values_use_the_stripped_title(self) -> None:
        seat = herdr_mod.Seat(pane="p", name="", kind="claude", state="idle", workspace="w1", session="",
                              title="⠄ captain")
        self.assertEqual(captain_lookup.title_values(seat), {"captain"})


class ServerInstanceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.proc = make_temp_dir(self)
        (self.proc / "net").mkdir()
        (self.proc / "net" / "unix").write_text(
            "Num       RefCount Protocol Flags    Type St Inode Path\n"
            "0000: 00000002 00000000 00010000 0001 01 777 /run/herdr.sock\n"
            "0000: 00000003 00000000 00000000 0001 03 888 /run/herdr.sock\n"
            "0000: 00000002 00000000 00010000 0001 01 999 /run/other.sock\n", encoding="utf-8")
        for pid, inode in (("10", "999"), ("42", "777"), ("43", "888")):
            fds = self.proc / pid / "fd"
            fds.mkdir(parents=True)
            (fds / "3").symlink_to(f"socket:[{inode}]")
            fields = " ".join(["S", *(["0"] * 18), "123456", "0"])
            (self.proc / pid / "stat").write_text(f"{pid} (herdr server) {fields}\n", encoding="utf-8")
        (self.proc / "self").mkdir()

    def test_reads_the_listening_owner_pid_and_start_time(self) -> None:
        self.assertEqual(server_instance.instance("/run/herdr.sock", self.proc).value, "42:123456")

    def test_unknown_socket_or_no_socket_is_empty_with_a_note(self) -> None:
        found = server_instance.instance("/run/none.sock", self.proc)
        self.assertEqual(found, server_instance.Instance("", "no process found listening on /run/none.sock"))
        self.assertEqual(server_instance.instance("", self.proc).value, "")
        (self.proc / "42" / "stat").write_text("42 (x) S\n", encoding="utf-8")
        self.assertTrue(server_instance.instance("/run/herdr.sock", self.proc).note.startswith("server instance"))

    def test_without_proc_lsof_and_ps_give_the_instance(self) -> None:
        calls = []

        def run(argv: list[str]) -> tuple[int, str, str]:
            calls.append(argv)
            return (0, "42\n77\n", "") if argv[0] == "lsof" else (0, "Sun Dec  6 15:46:25 2026\n", "")
        found = server_instance.instance("/run/herdr.sock", self.proc / "absent", run)
        self.assertEqual(found.value, "42:Sun Dec  6 15:46:25 2026")
        self.assertEqual(calls, [["lsof", "-t", "--", "/run/herdr.sock"], ["ps", "-o", "lstart=", "-p", "42"]])

    def test_without_proc_failures_are_empty_with_a_note(self) -> None:
        absent = self.proc / "absent"
        lsof_fails = server_instance.instance("/s", absent, lambda argv: (1, "", ""))
        self.assertEqual(lsof_fails, server_instance.Instance("", "lsof found no server on /s: exit 1"))
        ps_fails = server_instance.instance("/s", absent, lambda argv: (0, "9", "") if argv[0] == "lsof"
                                            else (1, "", "no such process"))
        self.assertEqual(ps_fails.note, "ps cannot read the start time of pid 9: no such process")

    def test_run_command_is_bounded_and_never_raises(self) -> None:
        self.assertEqual(server_instance.run_command(["true"])[0], 0)
        self.assertEqual(server_instance.run_command(["/nonexistent/cmd"])[0], 127)
        with mock.patch.object(server_instance, "COMMAND_TIMEOUT_SECONDS", 0.2):
            self.assertEqual(server_instance.run_command(["sleep", "5"])[0], 127)

    def test_herdr_reads_the_socket_from_status(self) -> None:
        def run(argv: list[str]) -> str:
            self.assertEqual(argv, ["status", "--json"])
            return '{"server": {"socket": "/run/herdr.sock"}}'
        found = server_instance.Instance("1:2")
        with mock.patch.object(server_instance, "instance", return_value=found) as read:
            self.assertEqual(herdr_mod.Herdr(run).server_instance(), found)
        read.assert_called_once_with("/run/herdr.sock")
        self.assertTrue(herdr_mod.Herdr(lambda argv: "not json").server_instance().note.startswith("herdr status"))


class RefireTests(InstanceCase):
    def setUp(self) -> None:
        super().setUp()
        self.world.agents = self.world.agents[1:]

    def keyed(self, command: str, key: str) -> int:
        return sum(1 for call in self.world.calls if call[2:3] == [command] and key in call)

    def test_backoff_never_outgrows_the_window(self) -> None:
        self.policy["tick_seconds"] = 300
        self.write_policy()
        for _ in range(6):
            self.tick(700)
        self.assertLessEqual(self.daemon.state["captains"]["captain"]["missing_delay"], WINDOW)

    def test_a_card_refires_every_four_hours_and_all_close_on_recovery(self) -> None:
        self.tick()
        self.tick(WINDOW)
        self.assertEqual(self.keyed("add", "captain-missing:captain"), 1)
        for _ in range(7):
            self.tick(1800)
        self.assertEqual(self.keyed("add", "captain-missing:captain:1"), 0)
        self.tick(1800)
        self.assertEqual(self.keyed("add", "captain-missing:captain:1"), 1)
        self.world.agents.insert(0, agent("w1:p1", "captain"))
        self.tick(60)
        self.assertEqual(self.keyed("close", "captain-missing:captain"), 1)
        self.assertEqual(self.keyed("close", "captain-missing:captain:1"), 1)

    def test_refire_hours_come_from_policy(self) -> None:
        self.policy.setdefault("no_idle", {})["missing_captain_refire_hours"] = 1
        self.write_policy()
        self.tick()
        self.tick(WINDOW)
        self.tick(3600)
        self.assertEqual(self.keyed("add", "captain-missing:captain:1"), 1)


class RenameAvailabilityTests(InstanceCase):
    def test_without_rename_the_card_and_wake_say_restart(self) -> None:
        self.world.rename_ok = False
        self.world.agents = [unnamed("w1:p1", "w1:t1", "x"), agent("w1:p2", "coder")]
        self.world.tails["w1:p1"] = "out\n"
        self.tick()
        self.assertIn("restart the captain's agent under the name captain", self.last()["skip_reason"])
        self.assertNotIn("herdr agent rename", self.last()["skip_reason"])
        self.tick(WINDOW)
        card = " ".join(next(call for call in self.world.calls if "captain-missing:captain" in call))
        self.assertIn("restart the captain's agent under the name captain", card)
        self.world.tabs = [tab("w1:t1", "captain")]
        self.tick(4000)
        text = self.wake_text()
        self.assertIn("restart the agent in pane w1:p1 under the name captain in this wake", text)
        self.assertNotIn("herdr agent rename", text)

    def test_rename_is_checked_once_at_start(self) -> None:
        self.tick()
        self.tick(60)
        checks = [call for call in self.world.herdr_calls if call[:3] == ["agent", "rename", "--help"]]
        self.assertEqual(len(checks), 1)


class PolicySchemaTests(DaemonCase):
    def test_new_policy_keys_validate(self) -> None:
        self.policy["captains"][0]["workspace_label"] = "main"
        self.policy["no_idle"] = {"missing_captain_refire_hours": 2}
        policy_mod.require_valid(self.policy, "policy.yaml")
        self.policy["no_idle"] = {"missing_captain_refire_hours": 0}
        with self.assertRaises(lib("errors").FleetError):
            policy_mod.require_valid(self.policy, "policy.yaml")


if __name__ == "__main__":
    unittest.main()
