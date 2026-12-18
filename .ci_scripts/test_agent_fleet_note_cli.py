#!/usr/bin/env python3
"""Tests for fleet_notify.py note (R-FLEET-162 through R-FLEET-169)."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from agent_fleet_test_support import FakeNotifyHost, agent, agent_list_json, call_main, lib

note_cli = lib("note_cli")
notes = lib("notes")
policy_mod = lib("policy")
sender = lib("sender")
herdr = lib("herdr")
paths = lib("paths")
yamlio = lib("yamlio")
yaml_lite = lib("yamlio").yaml_lite

NOW = 1_797_429_900.0  # 2026-12-16T14:05:00Z


class NoteCase(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.work = self.root / "work"
        (self.work / "agents").mkdir(parents=True)
        self.env = {"HOME": str(self.root / "home"), "XDG_CONFIG_HOME": str(self.root / "cfg"),
                    "XDG_STATE_HOME": str(self.root / "state"), "XDG_DATA_HOME": str(self.root / "data"),
                    "HERDR_PANE_ID": "w1:p1"}
        captain = policy_mod.new_captain("work_area", str(self.work), self.env)
        self.policy = dict(policy_mod.DEFAULT_POLICY, captains=[captain])
        self.agents = [agent("w1:p1", "captain"), agent("w1:p2", "coder"), agent("w1:p3", "coord")]
        self.host = FakeNotifyHost(commands=("notify-send",), bus=True)
        self.clock = NOW
        self.herdr_down = False
        tool = paths.resolve_tool(paths.agents_root(self.env, self.root / "home"), *paths.DECISION_LOG)
        self.decisions = sender.DecisionLog(tool, sender.proc_runner, self.env)
        self.log = self.decisions.fleet_log(str(self.work))

    def write_policy(self) -> None:
        directory = self.root / "cfg" / "agent-fleet" / "fleets" / "alpha"
        directory.mkdir(parents=True, exist_ok=True)
        (directory / "policy.yaml").write_text(yamlio.dump_yaml(self.policy), encoding="utf-8")

    def herdr_run(self, argv: list[str]) -> str:
        if self.herdr_down:
            raise herdr.HerdrUnavailable("connection refused")
        self.assertEqual(argv[:2], ["agent", "list"])
        return agent_list_json(*self.agents)

    def note(self, *argv: str) -> tuple[int, str, str]:
        self.write_policy()
        code, out, err = call_main(note_cli.main, ["note", "--fleet", "alpha", *argv], lambda out, err: note_cli.Io(
            env=self.env, home=self.root / "home", now=lambda: self.clock, out=out, err=err, herdr_run=self.herdr_run,
            proc=sender.proc_runner, notify_host=self.host.host()))
        return code, out, err

    def send(self, level: str = "urgent", title: str = "alpha: push blocked", body: str = "CI fails. Approve?",
             *extra: str) -> tuple[int, str, str]:
        return self.note("--level", level, "--title", title, "--body", body, *extra)

    def cards(self) -> list[dict]:
        return [card for card in notes.log_cards(self.log) if str(card.get("key", "")).startswith("note:")]

    def events(self) -> list[str]:
        path = self.root / "state" / "fleet-monitor" / "alpha" / "event_log.yaml"
        return [line.split(" ", 1)[1] for line in lib("eventlog").entries(path.read_text(encoding="utf-8"))]


class SendTests(NoteCase):
    def test_a_captain_s_note_is_carded_first_then_shown_with_its_file_link_last(self) -> None:
        log_file = self.root / "ci log.txt"
        log_file.write_text("x", encoding="utf-8")
        seen: list[bool] = []
        record = self.host.run

        def run(argv: list[str]) -> object:
            seen.append(bool(self.cards()))
            return record(argv)

        self.host.run = run
        code, out, err = self.send("urgent", "alpha: push blocked", "CI fails after the rebase.\\nApprove?",
                                   "--link", str(log_file))
        self.assertEqual(code, 0, err)
        self.assertEqual(seen, [True])
        [card] = self.cards()
        key = "note:alpha:captain:20261216T140500000000Z"
        self.assertEqual((card["key"], card["type"], card["owner"], card["requester"], card["question"]),
                         (key, "question", "operator", "captain", "alpha: push blocked"))
        url = log_file.resolve().as_uri()
        self.assertEqual(card["context"], f"CI fails after the rebase.\nApprove?\n\nLevel: urgent\nLink: {url}")
        self.assertEqual(self.host.runs, [["notify-send", "--urgency", "critical", "--", "alpha: push blocked",
                                           f"CI fails after the rebase.\nApprove?\n{url}"]])
        self.assertEqual(yaml_lite.loads(out), {"key": key, "level": "urgent", "outcome": "sent", "shown": True})
        self.assertEqual(self.events(), [f"NOTIFY {key} sent"])

    def test_an_fyi_note_is_normal_urgency(self) -> None:
        self.assertEqual(self.send("fyi")[0], 0)
        self.assertEqual(self.host.runs[0][:3], ["notify-send", "--urgency", "normal"])

    def test_a_second_urgent_note_within_15_minutes_is_carded_but_not_shown(self) -> None:
        self.assertEqual(self.send()[0], 0)
        self.clock += 899
        code, out, err = self.send()
        self.assertEqual(code, 4)
        self.assertIn("Error: the note was not shown: rate limit", err)
        self.assertEqual(yaml_lite.loads(out)["outcome"], "skipped: rate limit")
        self.assertEqual(len(self.cards()), 2)
        self.assertEqual(len(self.host.runs), 1)
        self.clock += 1
        self.assertEqual(self.send()[0], 0)
        self.assertIn("+1 more since", self.host.runs[-1][-1])

    def test_quiet_hours_hold_an_fyi_note_and_send_an_urgent_one(self) -> None:
        self.policy["notify"] = {"quiet_hours": {"start": "22:00", "end": "07:00"}}
        self.host.minutes = 23 * 60
        code, _, err = self.send("fyi")
        self.assertEqual(code, 4)
        self.assertIn("not shown: quiet hours", err)
        self.assertEqual(self.send("urgent")[0], 0)
        self.assertEqual(len(self.host.runs), 1)

    def test_a_note_not_shown_names_the_notifier_s_reason(self) -> None:
        self.policy["notify"] = {"desktop": "off"}
        code, _, err = self.send()
        self.assertEqual(code, 4)
        self.assertIn("not shown: desktop off", err)
        self.assertEqual(len(self.cards()), 1)
        self.host.commands = set()
        self.policy["notify"] = {"desktop": "auto"}
        self.clock += 1000
        self.assertIn("not shown: notify-send not found", self.send()[2])


class TitleTests(NoteCase):
    def test_the_card_and_the_notification_show_the_same_one_line_title(self) -> None:
        self.assertEqual(self.send("urgent", "alpha:\npush\tblocked\x1b")[0], 0)
        self.assertEqual(self.cards()[0]["question"], "alpha: push blocked")
        self.assertEqual(self.host.runs[0][-2], "alpha: push blocked")


class MarkupTests(NoteCase):
    def test_a_note_with_markup_characters_reaches_notify_send_escaped(self) -> None:
        self.assertEqual(self.send("urgent", "alpha: a & <b>", "x < y & z")[0], 0)
        self.assertEqual(self.host.runs[0][-2:], ["alpha: a &amp; &lt;b&gt;", "x &lt; y &amp; z"])
        self.assertEqual(self.cards()[0]["question"], "alpha: a & <b>")


class RefusalTests(NoteCase):
    def assert_nothing_written(self) -> None:
        self.assertEqual(self.cards(), [])
        self.assertEqual(self.host.runs, [])

    def test_over_limit_text_is_refused_naming_the_limit(self) -> None:
        code, _, err = self.send("urgent", "t" * 61)
        self.assertEqual(code, 1)
        self.assertIn("argument --title: has 61 characters; the limit is 60 (notify.notes.title_max)", err)
        self.assertIn("Example: fleet_notify.py note", err)
        self.assertFalse(self.log.exists())
        self.assert_nothing_written()

    def test_the_policy_sets_the_limits(self) -> None:
        self.policy["notify"] = {"notes": {"body_max": 5}}
        code, _, err = self.send("fyi", "t", "123456")
        self.assertEqual(code, 1)
        self.assertIn("the limit is 5 (notify.notes.body_max)", err)
        self.assertEqual(self.send("fyi", "t", "12345")[0], 0)

    def test_a_link_that_is_no_path_and_not_https_is_refused(self) -> None:
        code, _, err = self.send("fyi", "t", "b", "--link", "http://x.example")
        self.assertEqual(code, 1)
        self.assertIn("neither an existing local path nor an https:// URL", err)
        self.assert_nothing_written()

    def test_a_parser_error_keeps_exit_code_2(self) -> None:
        code, _, err = self.send("loud")
        self.assertEqual(code, 2)
        self.assertIn("invalid choice", err)
        self.assert_nothing_written()

    def test_a_caller_with_no_pane_or_an_unknown_pane_is_refused(self) -> None:
        for pane, why in (("", "the caller has no herdr pane (HERDR_PANE_ID is unset)"),
                          ("w9:p9", "pane w9:p9 is not a live agent")):
            with self.subTest(pane=pane):
                self.env["HERDR_PANE_ID"] = pane
                code, _, err = self.send()
                self.assertEqual(code, 1)
                self.assertIn(f"only the fleet's captain or quartermaster may send a note; {why}", err)
                self.assert_nothing_written()

    def test_herdr_down_refuses(self) -> None:
        self.herdr_down = True
        code, _, err = self.send()
        self.assertEqual(code, 1)
        self.assertIn("herdr cannot list its seats", err)
        self.assert_nothing_written()


class SenderTests(NoteCase):
    def test_a_coder_is_refused_until_its_captain_is_hung(self) -> None:
        self.env["HERDR_PANE_ID"] = "w1:p2"
        code, _, err = self.send()
        self.assertEqual(code, 1)
        self.assertIn("a coder may send one only while the daemon reports its captain captain missing or hung", err)
        self.assertEqual(self.cards(), [])
        self.decisions.init_log(str(self.work))
        self.assertEqual(self.decisions.open_hung_captain_card(str(self.work), "no-idle:captain", "captain")[0], 0)
        code, _, err = self.send()
        self.assertEqual(code, 0, err)
        [card] = self.cards()
        self.assertEqual(card["requester"], "coder")
        self.assertTrue(card["context"].endswith("\nCaptain: captain is hung"))
        self.assertEqual(self.host.runs[0][-1], "CI fails. Approve?\nCaptain: captain is hung")

    def test_a_sender_name_with_a_space_is_slugged_and_its_rate_limit_still_holds(self) -> None:
        self.agents[1] = agent("w1:p2", "my coder")
        self.env["HERDR_PANE_ID"] = "w1:p2"
        self.decisions.init_log(str(self.work))
        self.assertEqual(self.decisions.open_hung_captain_card(str(self.work), "no-idle:captain", "captain")[0], 0)
        code, out, err = self.send()
        self.assertEqual(code, 0, err)
        self.assertEqual(yaml_lite.loads(out)["key"], "note:alpha:my-coder:20261216T140500000000Z")
        self.assertEqual(self.cards()[0]["requester"], "my coder")
        self.clock += 60
        self.assertEqual(self.send()[0], 4)

    def test_a_sender_name_with_nothing_left_after_slugging_is_refused(self) -> None:
        self.agents[1] = agent("w1:p2", "★★")
        self.env["HERDR_PANE_ID"] = "w1:p2"
        self.decisions.init_log(str(self.work))
        self.decisions.open_hung_captain_card(str(self.work), "no-idle:captain", "captain")
        code, _, err = self.send()
        self.assertEqual(code, 1)
        self.assertIn("has no letter, digit, '.', '_', or '-' to key its note by", err)
        self.assertEqual(self.cards(), [])

    def test_the_quartermaster_writes_to_the_first_captain_s_log(self) -> None:
        self.policy["quartermaster"] = {
            "name": "coord", "inbox": str(self.root / "ci"), "operator_inbox": str(self.root / "oi"), "urgent_push": [],
            "budget": {"over_pace_percent": 1, "behind_pace_percent": 1, "small_adjustment_max_percent": 1},
            "hygiene": {"branch_cap": 20, "worktree_cap": 20}}
        self.env["HERDR_PANE_ID"] = "w1:p3"
        self.assertEqual(self.send()[0], 0)
        self.assertEqual(self.cards()[0]["key"], "note:alpha:coord:20261216T140500000000Z")


if __name__ == "__main__":
    unittest.main()
