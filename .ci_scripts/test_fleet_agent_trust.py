#!/usr/bin/env python3
"""Trust records and lifecycle session rules, using real isolated herdr processes."""

from __future__ import annotations

import json
import re
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

from agent_fleet_test_support import EMPTY_PI_SCREEN, lib
from fleet_agent_real_support import AGY_ID, CODEX_UUID, EXIT_LINE, FLEET, NOW, SCREENS, RealRunCase, config_text
from scratch_env import make_temp_dir

trust = lib("trust")
kinds = lib("kinds")
eventlog = lib("eventlog")
errors = lib("errors")
Target = lib("agent_target").Target


def _slug(home: Path) -> str:
    """Return the trusted-workspace slug independently of the production helper."""
    return re.sub(r"[^A-Za-z0-9]+", "-", home.resolve().as_posix()).strip("-")


class TrustFileCase(unittest.TestCase):
    """A temporary user home and agent home, with no agent and no herdr simulation."""

    def setUp(self) -> None:
        self.home = make_temp_dir(self)
        self.work = self.home / "work tree"
        self.agent = self.work / "agents" / "Coder"
        self.agent.mkdir(parents=True)
        self.io = SimpleNamespace(home=self.home)

    def target(self, kind: str):
        spec = kinds.load_kinds(None)[kind]
        return Target(None, {}, "Coder", {"kind": kind}, spec, self.agent)


class TrustRecordTests(TrustFileCase):
    """Check actual trust files directly."""

    def test_cursor_slug_collapses_non_ascii_letters_and_digits(self) -> None:
        root = Path("/", "tmp", "grok-faretest-clone")
        names = [(root, "tmp-grok-faretest-clone"),
                 (root / ".scratch/live/work/agents/falive-cursor-e",
                  "tmp-grok-faretest-clone-scratch-live-work-agents-falive-cursor-e"),
                 (root / ".scratch/live/work/agents/falive-cursor-f",
                  "tmp-grok-faretest-clone-scratch-live-work-agents-falive-cursor-f")]
        for path, expected in names:
            with self.subTest(path=path):
                self.assertEqual(trust.cursor_slug(path), expected)

    def test_cursor_trust_accepts_the_new_slug_and_refuses_the_old_one(self) -> None:
        target = self.target("cursor")
        old = self.agent.as_posix().lstrip("/").replace("/", "-")
        current = _slug(self.agent)
        self.assertNotEqual(old, current)
        base = self.home / ".cursor/projects"
        wrong = base / old / ".workspace-trusted"
        wrong.parent.mkdir(parents=True)
        wrong.touch()
        self.assertTrue(trust.awaits_dialog(self.io, target))
        mark = base / current / ".workspace-trusted"
        mark.parent.mkdir(parents=True)
        mark.touch()
        self.assertFalse(trust.awaits_dialog(self.io, target))
        mark.unlink()
        self.assertTrue(trust.awaits_dialog(self.io, target))

    def test_codex_trust_on_the_git_root_counts_and_a_sibling_does_not(self) -> None:
        (self.work / ".git").mkdir()
        path = self.home / ".codex/config.toml"
        path.parent.mkdir()
        for folder, expected in [(self.work, False), (self.home / "other-repo", True)]:
            path.write_text(f'[projects."{folder.as_posix()}"]\ntrust_level = "trusted"\n', encoding="utf-8")
            self.assertEqual(trust.awaits_dialog(self.io, self.target("codex")), expected)

    def test_claude_trust_on_the_git_root_above_the_home_is_enough(self) -> None:
        (self.work / ".git").mkdir()
        path = self.home / ".claude.json"
        path.write_text(json.dumps({"projects": {str(self.work): {"hasTrustDialogAccepted": True}}}),
                        encoding="utf-8")
        self.assertNotEqual(self.agent, self.work)
        self.assertFalse(trust.awaits_dialog(self.io, self.target("claude")))


class TrustBeforeExitTests(TrustFileCase):
    """R-FLEET-228: the result for the home while the agent is still up."""

    def live(self, kind: str = "claude", cwd: str = "") -> SimpleNamespace:
        return SimpleNamespace(kind=kind, cwd=cwd or str(self.home / "elsewhere"))

    def test_a_kind_without_a_folder_dialog_has_no_result(self) -> None:
        for kind in ("pi", "agy"):
            self.assertIsNone(trust.before_exit(self.io, self.target(kind), self.live()))

    def test_the_refusal_names_the_program_the_record_and_the_retry(self) -> None:
        records = {"claude": ("&& claude,", ".claude.json"), "codex": ("&& codex,", "config.toml"),
                   "cursor": ("&& agent,", ".workspace-trusted")}
        for kind, parts in records.items():
            with self.subTest(kind=kind), self.assertRaises(errors.FleetError) as caught:
                trust.before_exit(self.io, self.target(kind), self.live(kind))
            for part in (*parts, f"mkdir -p '{self.agent.resolve()}'", "agent relaunch Coder", "agent stop Coder"):
                self.assertIn(part, str(caught.exception))

    def test_a_seat_in_the_home_passes_only_for_the_same_kind(self) -> None:
        target = self.target("claude")
        self.assertEqual(trust.before_exit(self.io, target, self.live(cwd=str(self.agent))), "running in the home")
        with self.assertRaises(errors.FleetError):
            trust.before_exit(self.io, target, self.live("codex", str(self.agent)))

    def test_a_record_this_tool_cannot_read_is_not_checked(self) -> None:
        spec = {"trust": {"step": "prompt_per_folder", "detail": "x", "record": "~/.mine/trust.db"}}
        target = Target(None, {}, "Coder", {"kind": "mine"}, spec, self.agent)
        self.assertEqual(trust.before_exit(self.io, target, self.live("mine")), "not checked")


class TrustTests(RealRunCase):
    def home_of(self, name: str) -> Path:
        """Return the configured on-disk agent home."""
        return lib("workroot").config_for(self.env, self.work, work_root=self.work).planned_home(name).resolve()

    def write_settings(self, home: Path, listed: bool) -> None:
        """Write an isolated Antigravity workspace trust record."""
        path = self.home / ".gemini/antigravity-cli/settings.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"trustedWorkspaces": [str(home)] if listed else [],
                                    "unrelated": "not-in-the-error"}), encoding="utf-8")

    def write_codex_trust(self, folder: Path) -> None:
        """Trust only FOLDER in the temporary home."""
        path = self.home / ".codex/config.toml"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f'[projects."{folder.as_posix()}"]\ntrust_level = "trusted"\n', encoding="utf-8")

    def write_cursor_trust(self, home: Path) -> None:
        """Create the real Cursor trust marker in the temporary home."""
        path = self.home / ".cursor/projects" / _slug(home) / ".workspace-trusted"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.touch()

    def naming_inputs(self) -> list[dict]:
        """Return naming text actually delivered through herdr to the stub."""
        return [item for item in self.sends if item["text"].startswith(("/rename ", "/name "))]

    def test_agy_untrusted_home_is_refused_before_start(self) -> None:
        self.write_config(config_text("Reader", "agy"))
        self.write_settings(self.home_of("Reader"), listed=False)
        before = len(self.rows("tab"))
        code, _out, err = self.command("agent", "launch", "Reader")
        self.assertEqual(code, 1)
        self.assertIn(str(self.home_of("Reader")), err)
        self.assertIn("settings.json", err)
        self.assertIn("trusted_workspaces", err)
        self.assertNotIn("not-in-the-error", err)
        self.assertEqual(self.starts(), [])
        self.assertEqual(len(self.rows("tab")), before)
        self.assertEqual(self.rows("agent"), [])

    def test_agy_trusted_home_starts_without_changing_the_record(self) -> None:
        self.write_config(config_text("Reader", "agy"))
        self.write_settings(self.home_of("Reader"), listed=True)
        path = self.home / ".gemini/antigravity-cli/settings.json"
        before = path.read_bytes()
        code, out, err = self.command("agent", "launch", "Reader")
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(self.shown(out)["action"], "launch")
        self.assertEqual(len(self.starts()), 1)
        self.assertEqual(path.read_bytes(), before)

    def assert_dialog(self, kind: str, name: str, *, state: str = "idle") -> None:
        """A real started pane remains open for the human trust step."""
        self.write_config(config_text(name, kind))
        screen = (SCREENS / (kind + "_trust_dialog.txt")).read_text(encoding="utf-8")
        self.configure_stub(kind, screen=screen, state=state)
        code, out, err = self.command("agent", "launch", name)
        self.assertEqual((code, err), (3, ""))
        shown = self.shown(out)
        self.assertEqual(shown["status"], "needs_trust")
        agents = self.rows("agent")
        self.assertEqual(shown["pane"], agents[-1]["pane_id"])
        self.assertEqual(agents[-1]["name"].casefold(), name.casefold())
        self.assertIn("trust", shown["step"].casefold())
        self.assertTrue(any("/rename" in line for line in shown["remaining"]))
        self.assertEqual(self.naming_inputs(), [])

    def test_codex_untrusted_leaves_the_blocked_agent_up(self) -> None:
        self.assert_dialog("codex", "Coder", state="blocked")

    def test_cursor_untrusted_does_not_send_a_name(self) -> None:
        self.assert_dialog("cursor", "Painter")
        self.assertEqual(self.rows("agent")[-1]["agent_status"], "idle")

    def test_codex_idle_trust_dialog_does_not_send_a_name(self) -> None:
        self.assert_dialog("codex", "Coder")
        self.assertEqual(self.rows("agent")[-1]["agent_status"], "idle")

    def test_codex_trusted_record_starts_and_names_the_agent(self) -> None:
        self.write_config(config_text("Coder", "codex"))
        self.write_codex_trust(self.home_of("Coder"))
        code, out, err = self.command("agent", "launch", "Coder")
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(self.shown(out)["action"], "launch")
        self.assertTrue(self.naming_inputs())

    def test_cursor_trusted_record_starts_and_names_the_agent(self) -> None:
        self.write_config(config_text("Painter", "cursor"))
        self.write_cursor_trust(self.home_of("Painter"))
        code, _out, err = self.command("agent", "launch", "Painter")
        self.assertEqual((code, err), (0, ""))
        self.assertTrue(self.naming_inputs())

    def test_untrusted_codex_ready_screen_names_the_agent(self) -> None:
        self.write_config(config_text("Coder", "codex"))
        code, _out, err = self.command("agent", "launch", "Coder")
        self.assertEqual((code, err), (0, ""))
        self.assertTrue(self.naming_inputs())

    def test_untrusted_codex_without_a_dialog_or_ready_screen_times_out(self) -> None:
        self.write_config(config_text("Coder", "codex"))
        self.configure_stub("codex", screen=EMPTY_PI_SCREEN)
        began = time.monotonic()
        code, out, err = self.command("agent", "launch", "Coder")
        self.assertEqual(code, 1)
        self.assertIn("timed out", err)
        shown = self.shown(out)
        self.assertEqual(shown["pane"], self.rows("agent")[-1]["pane_id"])
        self.assertTrue(any("working output" in line for line in shown["last_lines"]))
        self.assertGreaterEqual(time.monotonic() - began, 30)

    def agy_up_without_session(self) -> None:
        """Start the inert Antigravity CLI with no reported resumable identity."""
        self.write_config(config_text("Reader", "agy"))
        self.write_settings(self.home_of("Reader"), listed=True)
        self.configure_stub("agy", session="", quit_output="")
        self.start(kind="agy", name="Reader", session="")

    def test_agy_relaunch_without_a_session_refuses_before_exit(self) -> None:
        self.agy_up_without_session()
        for flags in [(), ("--dry-run",)]:
            code, _out, err = self.command("agent", "relaunch", "Reader", *flags)
            self.assertEqual(code, 1)
            for text in ("Reader", "nothing was closed", "--session", "--fresh", "no session to resume"):
                self.assertIn(text, err)
        self.assertEqual(self.sends, [])

    def test_agy_relaunch_with_fresh_or_a_session_still_starts(self) -> None:
        self.agy_up_without_session()
        code, _out, err = self.command("agent", "relaunch", "Reader", "--fresh")
        self.assertEqual((code, err), (0, ""))
        code, _out, err = self.command("agent", "relaunch", "Reader", "--session", AGY_ID)
        self.assertEqual((code, err), (0, ""))
        self.assertIn(f"--conversation={AGY_ID}", self.starts()[-1])

    def test_stop_logs_the_herdr_session_instead_of_the_old_log(self) -> None:
        self.write_config(config_text("Coder", "codex"))
        self.start(kind="codex", name="Coder", session="herdr-live")
        path = self.state / "fleet-monitor" / FLEET / eventlog.EVENT_LOG
        eventlog.append(path, f"agents relaunch Coder pane={self.pane} session={CODEX_UUID}", NOW,
                        eventlog.limits(None))
        code, _out, err = self.command("agent", "stop", "Coder")
        self.assertEqual((code, err), (0, ""))
        self.assertTrue(self.log_lines()[-1].endswith("session=herdr-live"))
        self.assertFalse(self.log_lines()[-1].endswith(f"session={CODEX_UUID}"))

    def test_a_logged_exit_line_placeholder_is_not_a_session(self) -> None:
        self.write_config(config_text("Coder", "codex"))
        path = self.state / "fleet-monitor" / FLEET / eventlog.EVENT_LOG
        eventlog.append(path, f"agents relaunch Coder pane=missing session={EXIT_LINE}", NOW,
                        eventlog.limits(None))
        code, _out, err = self.command("agent", "relaunch", "Coder")
        self.assertEqual(code, 1)
        self.assertIn("no session to resume", err)
        self.assertIn("--fresh", err)
        self.assertEqual(self.starts(), [])


if __name__ == "__main__":
    unittest.main()
