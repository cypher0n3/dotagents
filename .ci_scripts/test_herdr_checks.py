#!/usr/bin/env python3
"""Tests for herdr_send checks module."""

from __future__ import annotations

import os
import unittest
from pathlib import Path
from unittest import mock

from herdr_test_support import FakeRunner, check_screen

from herdr_lib.checks import (
    check_herdr_env,
    check_lines_empty,
    check_not_blocked,
    check_state_allowed,
    find_input_frame,
    get_agent_snapshot,
    list_agents,
    load_tui_profile,
    read_visible_screen,
    resolve_target,
    screen_lines,
    verify_state_unchanged,
)
from herdr_lib.errors import SendError
from herdr_lib.runner import list_workspaces
from herdr_lib.exit_codes import (
    EXIT_BLOCKED,
    EXIT_BUSY,
    EXIT_HERDR_ERROR,
    EXIT_NOT_IN_HERDR,
    EXIT_TARGET_ERROR,
    EXIT_WORKING_REFUSED,
)


class CheckHerdrEnvTest(unittest.TestCase):
    """Test check_herdr_env."""

    def test_passes_when_env_set(self) -> None:
        with mock.patch.dict(os.environ, {"HERDR_ENV": "1"}):
            check_herdr_env()

    def test_fails_when_env_missing(self) -> None:
        with mock.patch.dict(os.environ, {}, clear=True):
            with self.assertRaises(SendError) as ctx:
                check_herdr_env()
            self.assertEqual(ctx.exception.exit_code, EXIT_NOT_IN_HERDR)

    def test_fails_when_env_wrong_value(self) -> None:
        with mock.patch.dict(os.environ, {"HERDR_ENV": "0"}):
            with self.assertRaises(SendError) as ctx:
                check_herdr_env()
            self.assertEqual(ctx.exception.exit_code, EXIT_NOT_IN_HERDR)


class ListAgentsTest(unittest.TestCase):
    """Test list_agents."""

    def test_returns_agents_list(self) -> None:
        runner = FakeRunner()
        runner.add_response({"result": {"agents": [{"pane_id": "w1:p1"}]}})
        agents = list_agents(runner)
        self.assertEqual(agents, [{"pane_id": "w1:p1"}])

    def test_handles_herdr_error(self) -> None:
        runner = FakeRunner()
        runner.add_error("connection failed")
        with self.assertRaises(SendError) as ctx:
            list_agents(runner)
        self.assertEqual(ctx.exception.exit_code, EXIT_HERDR_ERROR)


class ListWorkspacesTest(unittest.TestCase):
    """Test list_workspaces."""

    def test_accepts_either_result_shape(self) -> None:
        for result in ({"workspaces": [{"id": "w1"}]}, [{"id": "w1"}]):
            with self.subTest(result=result):
                runner = FakeRunner()
                runner.add_response({"result": result})
                self.assertEqual(list_workspaces(runner), [{"id": "w1"}])

    def test_names_the_failed_listing(self) -> None:
        runner = FakeRunner()
        runner.add_error("connection failed")
        with self.assertRaises(SendError) as ctx:
            list_workspaces(runner)
        self.assertEqual(ctx.exception.exit_code, EXIT_HERDR_ERROR)
        self.assertIn("Failed to list workspaces: connection failed", str(ctx.exception))


class ResolveTargetTest(unittest.TestCase):
    """Test resolve_target."""

    def test_fails_when_no_agents(self) -> None:
        runner = FakeRunner()
        runner.add_response({"result": {"agents": []}})
        with self.assertRaises(SendError) as ctx:
            resolve_target(runner, "coder", None, None)
        self.assertEqual(ctx.exception.exit_code, EXIT_TARGET_ERROR)
        self.assertIn("No agents found", ctx.exception.message)

    def test_resolves_by_pane_id(self) -> None:
        runner = FakeRunner()
        runner.add_response({
            "result": {
                "agents": [
                    {"pane_id": "w1:p1", "name": "coder", "agent": "claude", "agent_session": {"kind": "id"}},
                ],
            },
        })
        pane_id, name, kind = resolve_target(runner, "w1:p1", None, None)
        self.assertEqual(pane_id, "w1:p1")
        self.assertEqual(name, "coder")
        self.assertEqual(kind, "claude")

    def test_resolves_by_name(self) -> None:
        runner = FakeRunner()
        runner.add_response({
            "result": {
                "agents": [
                    {"pane_id": "w1:p1", "name": "coder", "agent": "codex", "agent_session": {"kind": "id"}},
                ],
            },
        })
        pane_id, name, kind = resolve_target(runner, "coder", None, None)
        self.assertEqual(pane_id, "w1:p1")
        self.assertEqual(kind, "codex")

    def test_fails_when_not_found(self) -> None:
        runner = FakeRunner()
        runner.add_response({"result": {"agents": [{"pane_id": "w1:p1", "name": "other"}]}})
        with self.assertRaises(SendError) as ctx:
            resolve_target(runner, "coder", None, None)
        self.assertEqual(ctx.exception.exit_code, EXIT_TARGET_ERROR)
        self.assertIn("not found", ctx.exception.message)

    def test_fails_when_ambiguous(self) -> None:
        runner = FakeRunner()
        runner.add_response({
            "result": {
                "agents": [
                    {"pane_id": "w1:p1", "name": "coder"},
                    {"pane_id": "w1:p2", "name": "coder"},
                ],
            },
        })
        with self.assertRaises(SendError) as ctx:
            resolve_target(runner, "coder", None, None)
        self.assertEqual(ctx.exception.exit_code, EXIT_TARGET_ERROR)
        self.assertIn("matches 2", ctx.exception.message)

    def test_fails_when_own_pane(self) -> None:
        runner = FakeRunner()
        runner.add_response({
            "result": {
                "agents": [
                    {"pane_id": "w1:p1", "name": "self"},
                ],
            },
        })
        with self.assertRaises(SendError) as ctx:
            resolve_target(runner, "w1:p1", None, "w1:p1")
        self.assertEqual(ctx.exception.exit_code, EXIT_TARGET_ERROR)
        self.assertIn("own pane", ctx.exception.message)

    def test_fails_when_kind_mismatch(self) -> None:
        runner = FakeRunner()
        runner.add_response({
            "result": {
                "agents": [
                    {"pane_id": "w1:p1", "name": "coder", "agent": "claude", "agent_session": {"kind": "id"}},
                ],
            },
        })
        with self.assertRaises(SendError) as ctx:
            resolve_target(runner, "coder", "xorc", None)
        self.assertEqual(ctx.exception.exit_code, EXIT_TARGET_ERROR)
        self.assertIn("Expected kind", ctx.exception.message)

    def test_skips_agents_without_pane_id(self) -> None:
        runner = FakeRunner()
        runner.add_response({
            "result": {
                "agents": [
                    {"name": "coder"},
                    {"pane_id": "w1:p1", "name": "coder", "agent": "claude", "agent_session": {"kind": "id"}},
                ],
            },
        })
        pane_id, _, _ = resolve_target(runner, "coder", None, None)
        self.assertEqual(pane_id, "w1:p1")


class GetAgentSnapshotTest(unittest.TestCase):
    """Test get_agent_snapshot."""

    def test_returns_agent_data(self) -> None:
        runner = FakeRunner()
        runner.add_response({
            "result": {
                "agent": {
                    "pane_id": "w1:p1",
                    "agent_status": "idle",
                    "interactive_ready": True,
                    "state_change_seq": 42,
                },
            },
        })
        agent = get_agent_snapshot(runner, "w1:p1")
        self.assertEqual(agent["agent_status"], "idle")
        self.assertEqual(agent["state_change_seq"], 42)

    def test_fails_when_no_agent_data(self) -> None:
        runner = FakeRunner()
        runner.add_response({"result": {}})
        with self.assertRaises(SendError) as ctx:
            get_agent_snapshot(runner, "w1:p1")
        self.assertEqual(ctx.exception.exit_code, EXIT_HERDR_ERROR)

    def test_allows_missing_interactive_ready(self) -> None:
        # herdr 0.9.5 omits interactive_ready for some live Claude panes.
        runner = FakeRunner()
        runner.add_response({
            "result": {
                "agent": {
                    "agent_status": "idle",
                    "state_change_seq": 42,
                },
            },
        })
        agent = get_agent_snapshot(runner, "w1:p1")
        self.assertNotIn("interactive_ready", agent)
        check_state_allowed(agent, disable_working=False)

    def test_fails_when_missing_state_change_seq(self) -> None:
        runner = FakeRunner()
        runner.add_response({
            "result": {
                "agent": {
                    "agent_status": "idle",
                    "interactive_ready": True,
                },
            },
        })
        with self.assertRaises(SendError) as ctx:
            get_agent_snapshot(runner, "w1:p1")
        self.assertEqual(ctx.exception.exit_code, EXIT_WORKING_REFUSED)
        self.assertIn("state_change_seq", ctx.exception.message)

    def test_fails_when_missing_agent_status(self) -> None:
        runner = FakeRunner()
        runner.add_response({
            "result": {
                "agent": {
                    "interactive_ready": True,
                    "state_change_seq": 42,
                },
            },
        })
        with self.assertRaises(SendError) as ctx:
            get_agent_snapshot(runner, "w1:p1")
        self.assertEqual(ctx.exception.exit_code, EXIT_WORKING_REFUSED)
        self.assertIn("agent_status", ctx.exception.message)

    def test_fails_when_herdr_error(self) -> None:
        runner = FakeRunner()
        runner.add_error("connection failed")
        with self.assertRaises(SendError) as ctx:
            get_agent_snapshot(runner, "w1:p1")
        self.assertEqual(ctx.exception.exit_code, EXIT_HERDR_ERROR)
        self.assertIn("Failed to get agent state", ctx.exception.message)


class CheckNotBlockedTest(unittest.TestCase):
    """Test check_not_blocked."""

    def test_passes_when_not_blocked(self) -> None:
        runner = FakeRunner()
        agent = {"agent_status": "idle"}
        check_not_blocked(agent, runner, "w1:p1")

    def test_fails_when_blocked(self) -> None:
        runner = FakeRunner()
        runner.add_response("Approve this change?")
        agent = {"agent_status": "blocked"}
        with self.assertRaises(SendError) as ctx:
            check_not_blocked(agent, runner, "w1:p1")
        self.assertEqual(ctx.exception.exit_code, EXIT_BLOCKED)
        self.assertIn("Approve", ctx.exception.message)

    def test_handles_read_failure(self) -> None:
        runner = FakeRunner()
        runner.add_error("read failed")
        agent = {"agent_status": "blocked"}
        with self.assertRaises(SendError) as ctx:
            check_not_blocked(agent, runner, "w1:p1")
        self.assertEqual(ctx.exception.exit_code, EXIT_BLOCKED)
        self.assertIn("unavailable", ctx.exception.message)


class CheckStateAllowedTest(unittest.TestCase):
    """Test check_state_allowed."""

    def test_passes_when_idle(self) -> None:
        agent = {"agent_status": "idle", "interactive_ready": True}
        check_state_allowed(agent, disable_working=False)

    def test_passes_when_working_and_allowed(self) -> None:
        agent = {"agent_status": "working", "interactive_ready": True}
        check_state_allowed(agent, disable_working=False)

    def test_fails_when_unknown(self) -> None:
        agent = {"agent_status": "unknown", "interactive_ready": True}
        with self.assertRaises(SendError) as ctx:
            check_state_allowed(agent, disable_working=False)
        self.assertEqual(ctx.exception.exit_code, EXIT_WORKING_REFUSED)
        self.assertIn("unknown", ctx.exception.message)

    def test_fails_when_not_interactive_ready(self) -> None:
        agent = {"agent_status": "idle", "interactive_ready": False}
        with self.assertRaises(SendError) as ctx:
            check_state_allowed(agent, disable_working=False)
        self.assertEqual(ctx.exception.exit_code, EXIT_WORKING_REFUSED)
        self.assertIn("not interactive_ready", ctx.exception.message)

    def test_fails_when_working_and_disabled(self) -> None:
        agent = {"agent_status": "working", "interactive_ready": True}
        with self.assertRaises(SendError) as ctx:
            check_state_allowed(agent, disable_working=True)
        self.assertEqual(ctx.exception.exit_code, EXIT_WORKING_REFUSED)
        self.assertIn("working", ctx.exception.message)


class VerifyStateUnchangedTest(unittest.TestCase):
    """Test verify_state_unchanged."""

    def test_passes_when_unchanged(self) -> None:
        agent = {"state_change_seq": 42}
        verify_state_unchanged(agent, 42)

    def test_fails_when_changed(self) -> None:
        agent = {"state_change_seq": 43}
        with self.assertRaises(SendError) as ctx:
            verify_state_unchanged(agent, 42)
        self.assertEqual(ctx.exception.exit_code, EXIT_BUSY)
        self.assertIn("42 -> 43", ctx.exception.message)


class LoadTuiProfileTest(unittest.TestCase):
    """Test load_tui_profile."""

    def test_loads_profile_by_kind(self) -> None:
        profile = load_tui_profile("claude", None)
        self.assertEqual(profile["steer"], "none_verified")
        self.assertIn("idle_chrome_patterns", profile)

    def test_loads_profile_by_override(self) -> None:
        profile = load_tui_profile("claude", "xorc")
        self.assertEqual(profile["note"], "Herdr has no xorc kind; use --tui xorc explicitly")

    def test_fails_when_profile_not_found(self) -> None:
        with self.assertRaises(SendError) as ctx:
            load_tui_profile("unknown", None)
        self.assertEqual(ctx.exception.exit_code, EXIT_BUSY)
        self.assertIn("No TUI profile", ctx.exception.message)


class ReadVisibleScreenTest(unittest.TestCase):
    """Test read_visible_screen."""

    def test_returns_lines(self) -> None:
        runner = FakeRunner()
        runner.add_response("line1\nline2")
        lines = read_visible_screen(runner, "w1:p1")
        self.assertEqual(lines, ["line1", "line2"])

    def test_handles_read_error(self) -> None:
        runner = FakeRunner()
        runner.add_error("read failed")
        with self.assertRaises(SendError) as ctx:
            read_visible_screen(runner, "w1:p1")
        self.assertEqual(ctx.exception.exit_code, EXIT_HERDR_ERROR)


class ClaudeSuggestionTest(unittest.TestCase):
    """A faint suggested prompt in Claude Code's empty input box reads empty; typed text still refuses."""

    SCREENS = Path(__file__).parent / "fixtures" / "herdr_screens"

    def read(self, name: str) -> list[str]:
        runner = FakeRunner()
        runner.add_response((self.SCREENS / f"claude_{name}.ansi").read_text(encoding="utf-8"))
        lines = read_visible_screen(runner, "w1:p1", load_tui_profile("claude", None))
        self.assertEqual(runner.calls[0][0], ["pane", "read", "w1:p1", "--source", "visible", "--ansi"])
        return lines

    def test_empty_box_and_suggestion_read_empty(self) -> None:
        for name in ("empty", "suggestion"):
            with self.subTest(name):
                check_lines_empty(self.read(name), load_tui_profile("claude", None))

    def test_typed_text_refuses(self) -> None:
        for name in ("typed", "typed_after_suggestion"):
            with self.subTest(name), self.assertRaises(SendError) as ctx:
                check_lines_empty(self.read(name), load_tui_profile("claude", None))
            self.assertEqual(ctx.exception.reason, "typed_text")

    def test_profile_without_the_flag_keeps_faint_text_and_reads_plain(self) -> None:
        runner = FakeRunner()
        runner.add_response("> draft")
        read_visible_screen(runner, "w1:p1", load_tui_profile("codex", None))
        self.assertEqual(runner.calls[0][0], ["pane", "read", "w1:p1", "--source", "visible"])
        self.assertEqual(screen_lines("\x1b[2mfaint\x1b[0m", None), ["faint"])

    def test_faint_state_follows_sgr_codes(self) -> None:
        claude = {"faint_is_suggestion": True}
        cases = {
            "a\x1b[2mb\x1b[22mc": "ac",
            "a\x1b[1;2mb\x1b[mc": "ac",
            "\x1b[38;2;2;2;2ma\x1b[38;5;2mb\x1b[48:5:2mc": "abc",
            "\x1b]0;title\x07a\x1b[Kb": "ab",
        }
        for raw, plain in cases.items():
            with self.subTest(raw):
                self.assertEqual(screen_lines(raw, claude), [plain])
        self.assertEqual(screen_lines("\x1b[2ma\nb\x1b[0mc", claude), ["", "c"])


class PiStatusRuleTest(unittest.TestCase):
    """pi labels the rule above its input box with its turn status; any label still frames the box."""

    SCREENS = Path(__file__).parent / "fixtures" / "herdr_screens"

    def test_a_retrying_rule_frames_the_empty_box(self) -> None:
        lines = (self.SCREENS / "c_pi_retrying.txt").read_text(encoding="utf-8").splitlines()
        check_lines_empty(lines, load_tui_profile("pi", None))

    def test_other_status_labels_frame_the_box(self) -> None:
        rule = "─" * 40
        for label in ("⠇ Working", "⠋ Working... (escape to cancel)", "⠹ Retrying (1/3) in 2s... (escape to cancel)"):
            with self.subTest(label):
                status = f"── {label} {rule}"
                lines = ["output", rule, "message", "", status, "", "─" * len(status), "ctx 1%"]
                check_lines_empty(lines, load_tui_profile("pi", None))

    def test_a_rule_with_status_and_cwd_labels_frames_the_box(self) -> None:
        rule = "─" * 40
        status = f"── ⠇ Working {rule} ~/projects/repo/worker (main) • worker {rule}"
        lines = ["output", rule, "message", "", status, "", "─" * len(status), "ctx 1%"]
        check_lines_empty(lines, load_tui_profile("pi", None))

    def test_any_labels_between_the_rule_ends_frame_the_box(self) -> None:
        rule = "─" * 40
        for status in (f"── ⠇ Working {rule} ~/projects/repo (main) • worker {rule} 3 queued ──",
                       f"──[ busy ]{rule}[ 12s ]──", f"─ {rule}▸ new layout ◂{rule} ─"):
            with self.subTest(status):
                lines = ["output", rule, "message", "", status, "", "─" * len(status), "ctx 1%"]
                check_lines_empty(lines, load_tui_profile("pi", None))

    def test_a_typed_rule_like_line_leaves_the_box_not_empty(self) -> None:
        rule = "─" * 40
        lines = ["output", f"── ⠇ Working {rule}", f"── my note {rule}", "draft", rule, "ctx 1%"]
        with self.assertRaises(SendError):
            check_lines_empty(lines, load_tui_profile("pi", None))

    def test_typed_equals_dividers_never_pass_for_the_top_rule(self) -> None:
        rule = "─" * 40
        drafts = (["> fix this", "== a == b ====================", ""], ["> notes", "====================x=", ">"],
                  ["> plain", "=" * 30, ""])
        for kind in ("pi", "agy", "xorc", "claude"):
            for draft in drafts:
                with self.subTest(kind=kind, draft=draft), self.assertRaises(SendError):
                    check_lines_empty(["output", rule, *draft, rule, "ctx 1%"], load_tui_profile(kind, None))

    def test_pasted_rules_in_a_draft_never_pass_for_the_top_rule(self) -> None:
        rule = "─" * 80
        drafts = (["> fix the bug", "──── step 1 ──── step 2 ────────────────", ""], ["> notes", "─" * 30, ">"])
        for kind in ("pi", "agy", "xorc", "claude"):
            for draft in drafts:
                with self.subTest(kind=kind, draft=draft), self.assertRaises(SendError):
                    check_lines_empty(["output", rule, *draft, rule, "ctx 1%"], load_tui_profile(kind, None))

    def test_indented_near_width_rules_in_a_draft_never_pass_for_the_top_rule(self) -> None:
        bottom = "─" * 80
        top = "─" * 70 + " worker ─"
        screens = ([top, "❯ hello", "  " + "─" * 78, "  ", bottom], [top, "❯ hello", "  " + "─" * 78, "  >", bottom],
                   [top, "> hello", "  " + "─" * 78, "  Model: x", bottom], [top, "❯ 你好", "  " + "─" * 76, "", bottom],
                   [bottom, "> hello", " " + "─" * 79, " ", bottom])
        for kind in ("pi", "agy", "xorc", "claude"):
            for screen in screens:
                with self.subTest(kind=kind, screen=screen), self.assertRaises(SendError):
                    check_lines_empty(screen, load_tui_profile(kind, None))

    def test_known_gap_a_column_0_pane_width_rule_in_a_pi_draft_reads_empty(self) -> None:
        # Documented gap in safe-send.md: a draft cannot be told from the box here. Pinned so a change is deliberate.
        screen = ["─" * 80, "hello", "─" * 78, "", "─" * 80, "ctx 1%"]
        check_lines_empty(screen, load_tui_profile("pi", None))

    def test_typed_text_under_a_status_rule_refuses(self) -> None:
        rule = "─" * 40
        status = f"── ⠇ Working... (escape to cancel) {rule}"
        lines = ["output", status, "draft", "─" * len(status), "ctx 1%"]
        with self.assertRaises(SendError) as ctx:
            check_lines_empty(lines, load_tui_profile("pi", None))
        self.assertEqual(ctx.exception.reason, "typed_text")


class FindInputFrameTest(unittest.TestCase):
    """Test find_input_frame."""

    def test_finds_frame_between_rules(self) -> None:
        lines = [
            "output",
            "──────────────────────",
            "> ",
            "──────────────────────",
            "more output",
        ]
        frame = find_input_frame(lines, r"^[─━=]{20,}$")
        self.assertEqual(frame, ["> "])

    def test_fails_when_fewer_than_two_rules(self) -> None:
        lines = ["──────────────────────", "> "]
        with self.assertRaises(SendError) as ctx:
            find_input_frame(lines, r"^[─━=]{20,}$")
        self.assertEqual(ctx.exception.exit_code, EXIT_BUSY)
        self.assertIn("No input frame", ctx.exception.message)

    def test_fails_when_frame_is_empty(self) -> None:
        lines = [
            "──────────────────────",
            "──────────────────────",
            "output",
        ]
        with self.assertRaises(SendError) as ctx:
            find_input_frame(lines, r"^[─━=]{20,}$")
        self.assertEqual(ctx.exception.exit_code, EXIT_BUSY)


class CheckScreenEmptyTest(unittest.TestCase):
    """Test the claude profile's empty-input check on whole screens."""

    def test_passes_when_input_empty(self) -> None:
        screen = "──────────────────────\n> \n──────────────────────\n"
        check_screen(screen, "claude")

    def test_passes_with_known_chrome(self) -> None:
        screen = "──────────────────────\n❯ \n──────────────────────\nModel: claude-4\n"
        check_screen(screen, "claude")

    def test_an_empty_box_holds_one_line(self) -> None:
        screen = "──────────────────────\n❯ \n\n──────────────────────\n"
        with self.assertRaises(SendError) as ctx:
            check_screen(screen, "claude")
        self.assertEqual(ctx.exception.reason, "typed_text")

    def test_fails_when_input_has_text(self) -> None:
        screen = "──────────────────────\n> \n/goal-dire\n──────────────────────\n"
        with self.assertRaises(SendError) as ctx:
            check_screen(screen, "claude")
        self.assertEqual(ctx.exception.exit_code, EXIT_BUSY)
        self.assertIn("unsubmitted text", ctx.exception.message)

    def test_fails_on_half_typed_slash_command(self) -> None:
        screen = "──────────────────────\n> \n/comp\n──────────────────────\n"
        with self.assertRaises(SendError) as ctx:
            check_screen(screen, "claude")
        self.assertEqual(ctx.exception.exit_code, EXIT_BUSY)


if __name__ == "__main__":
    unittest.main()
