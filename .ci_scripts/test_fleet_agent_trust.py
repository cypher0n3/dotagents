#!/usr/bin/env python3
"""Trust at first start, and codex/agy sessions taken from the quit line.

Spec: docs/specs/fleet-config.md, Agent Tool.
The live panes from run 3 were already closed, so these fixtures are built from herdr's
agent_not_ready error shape and from the shapes in the live-run report and agent-kinds.yaml.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from agent_fleet_test_support import EMPTY_PI_SCREEN, lib
from test_fleet_agent_run import CLI, FLEET, NOW, RunCase, World, flag

herdr = lib("herdr")
eventlog = lib("eventlog")
trust = lib("trust")

SCREENS = Path(__file__).resolve().parent / "fixtures" / "herdr_screens"
CLAUDE_IDLE = f"{'─' * 30}\n❯\n{'─' * 30}\n"
NOT_READY = (CLI / "agent-start-not-ready.json").read_text(encoding="utf-8")
CODEX_UUID = "4aa87815-c896-4f7b-bcb3-7edc7cda77dc"
OLD_UUID = "11111111-2222-4333-8444-555555555555"
AGY_ID = "conv-live-fixture"
EXIT_LINE = "from the exit line"
CURSOR_E = Path("/", "tmp", "grok-faretest-clone", ".scratch", "live", "work", "agent_files", "falive-cursor-e")
CURSOR_F = Path("/", "tmp", "grok-faretest-clone", ".scratch", "live", "work", "agent_files", "falive-cursor-f")
CURSOR_ROOT = Path("/", "tmp", "grok-faretest-clone")
SLUG_E = "tmp-grok-faretest-clone-scratch-live-work-agent-files-falive-cursor-e"
SLUG_F = "tmp-grok-faretest-clone-scratch-live-work-agent-files-falive-cursor-f"
SLUG_ROOT = "tmp-grok-faretest-clone"


def _slug(home: Path) -> str:
    """The cursor slug the record check must use."""
    return re.sub(r"[^A-Za-z0-9]+", "-", home.resolve().as_posix()).strip("-")


def _old_slug(home: Path) -> str:
    """The slug that kept dots and underscores. It must not count as trusted."""
    return home.resolve().as_posix().lstrip("/").replace("/", "-")


def _config(name: str, kind: str) -> str:
    return (f"root: agent_files\nagents:\n  FleetLead:\n    purpose: Dispatches the fleet.\n    kind: pi\n"
            f"  {name}:\n    purpose: Does the work.\n    kind: {kind}\n")


class TrustWorld(World):
    """A herdr fake that can leave a started agent blocked on the trust dialog."""

    def __init__(self) -> None:
        super().__init__()
        self.not_ready = False
        self.launch_screen = ""
        self.session_shape = ""

    def __call__(self, argv: list[str]) -> str:
        if argv[:2] == ["agent", "start"] and "--help" not in argv and self.not_ready:
            self.trace.append("start")
            self._start(argv[2], flag(argv, "--pane"), flag(argv, "--kind"))
            self.agents[-1]["agent_status"] = "blocked"
            self.screens[flag(argv, "--pane")] = self.launch_screen
            raise herdr.HerdrUnavailable(f"herdr agent start failed: {NOT_READY.strip()}")
        text = super().__call__(argv)
        if argv[:2] == ["agent", "start"] and "--help" not in argv and not self.launch_screen:
            self._paint_idle(flag(argv, "--kind"), flag(argv, "--pane"))
        if argv[:2] == ["tab", "create"] and self.launch_screen:
            self.screens[self.panes[-1]["pane_id"]] = self.launch_screen
        return self._shape_session(argv, text)

    def _paint_idle(self, kind: str, pane: str) -> None:
        """A start replaces the shell. A claude screen that already shows ❯ stays, so an old line remains."""
        if kind == "claude" and "❯" in self.screens.get(pane, ""):
            return
        idle = {"codex": "c_codex_57cols_idle.txt", "agy": "agy_idle.txt"}.get(kind, "")
        if kind == "claude":
            self.screens[pane] = CLAUDE_IDLE
        elif idle:
            self.screens[pane] = (SCREENS / idle).read_text(encoding="utf-8")

    def _shape_session(self, argv: list[str], text: str) -> str:
        """Force agent_session to the fixture shape. The list template would otherwise fill it back in."""
        if not self.session_shape or argv[:2] not in (["agent", "list"], ["agent", "get"]):
            return text
        data = json.loads(text)
        if argv[1] == "list":
            rows = data["result"].get("agents") or []
        else:
            agent = data.get("result", {}).get("agent")
            rows = [agent] if isinstance(agent, dict) else []
        for row in rows:
            if self.session_shape == "null":
                row["agent_session"] = None
            else:
                row.pop("agent_session", None)
        return json.dumps(data)


class TrustTests(RunCase):
    def setUp(self) -> None:
        super().setUp()
        self.world = TrustWorld()

    def home_of(self, name: str) -> Path:
        return (self.work / "agent_files" / name).resolve()

    def write_settings(self, home: Path, listed: bool) -> None:
        path = self.home / ".gemini" / "antigravity-cli" / "settings.json"
        path.parent.mkdir(parents=True)
        rows = [home.as_posix()] if listed else []
        path.write_text(json.dumps({"trustedWorkspaces": rows, "unrelated": "not-in-the-error"}), encoding="utf-8")

    def write_codex_trust(self, folder: Path) -> None:
        path = self.home / ".codex" / "config.toml"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f'[projects."{folder.resolve().as_posix()}"]\ntrust_level = "trusted"\n', encoding="utf-8")

    def write_cursor_mark(self, slug: str) -> None:
        path = self.home / ".cursor" / "projects" / slug / ".workspace-trusted"
        path.parent.mkdir(parents=True)
        path.write_text("", encoding="utf-8")

    def write_cursor_trust(self, home: Path) -> None:
        self.write_cursor_mark(_slug(home))

    def queue_naming(self, result: str) -> None:
        """A naming send whose herdr_send report is not sent, with exit 0."""
        original = self.send

        def sending(argv: list[str]) -> tuple[int, str, str]:
            code, out, err = original(argv)
            if "/rename" in flag(argv, "--text"):
                return 0, json.dumps({"result": result, "message_id": "msg-queued"}), ""
            return code, out, err

        self.send = sending

    def apply_session(self, filename: str) -> None:
        data = json.loads((CLI / filename).read_text(encoding="utf-8"))
        agent = data["result"]["agent"]
        self.world.session_shape = "null" if agent.get("agent_session", "missing") is None else "missing"

    def on_quit(self, screen: str) -> None:
        original = self.send

        def sending(argv: list[str]) -> tuple[int, str, str]:
            if flag(argv, "--text") == "/quit":
                self.world.screens["w1:p1"] = screen
                self.world.scrollback["w1:p1"] = screen
            return original(argv)

        self.send = sending

    def test_agy_untrusted_home_is_refused_before_start(self) -> None:
        self.write_config(_config("Reader", "agy"))
        self.write_settings(self.home_of("Reader"), listed=False)
        code, _out, err = self.command("agent", "launch", "Reader")
        self.assertEqual(code, 1)
        self.assertIn(self.home_of("Reader").as_posix(), err)
        self.assertIn("settings.json", err)
        self.assertIn("trusted_workspaces", err)
        self.assertNotIn("not-in-the-error", err)
        self.assertEqual(self.starts(), [])
        self.assertFalse(any(call[:2] == ["tab", "create"] for call in self.world.calls))
        self.assertEqual(self.world.agents, [])

    def test_agy_trusted_home_starts(self) -> None:
        self.write_config(_config("Reader", "agy"))
        home = self.home_of("Reader")
        self.write_settings(home, listed=True)
        before = (self.home / ".gemini" / "antigravity-cli" / "settings.json").read_text(encoding="utf-8")
        code, out, err = self.command("agent", "launch", "Reader")
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(self.shown(out)["action"], "launch")
        self.assertEqual(len(self.starts()), 1)
        self.assertEqual((self.home / ".gemini" / "antigravity-cli" / "settings.json").read_text(encoding="utf-8"),
                         before)

    def test_codex_untrusted_exits_needs_trust_and_leaves_the_agent_up(self) -> None:
        self.write_config(_config("Coder", "codex"))
        self.world.not_ready = True
        self.world.launch_screen = (SCREENS / "codex_trust_dialog.txt").read_text(encoding="utf-8")
        code, out, err = self.command("agent", "launch", "Coder")
        self.assertEqual((code, err), (3, ""))
        shown = self.shown(out)
        self.assertEqual(shown["status"], "needs_trust")
        self.assertEqual(shown["pane"], self.world.agents[-1]["pane_id"])
        self.assertIn("trust", shown["step"].casefold())
        self.assertTrue(any("/rename" in line for line in shown["remaining"]))
        self.assertFalse(any("/rename" in flag(send, "--text") for send in self.sends))
        self.assertEqual(self.world.agents[-1]["name"].casefold(), "coder")
        self.assertEqual(self.clock.now, 0.0)

    def test_cursor_untrusted_exits_needs_trust_without_a_naming_send(self) -> None:
        self.write_config(_config("Painter", "cursor"))
        self.world.launch_screen = (SCREENS / "cursor_trust_dialog.txt").read_text(encoding="utf-8")
        code, out, err = self.command("agent", "launch", "Painter")
        self.assertEqual((code, err), (3, ""))
        shown = self.shown(out)
        self.assertEqual(shown["status"], "needs_trust")
        self.assertTrue(any("/rename" in line for line in shown["remaining"]))
        self.assertFalse(any("/rename" in flag(send, "--text") for send in self.sends))
        self.assertEqual(self.world.agents[-1]["agent_status"], "idle")
        self.assertEqual(self.clock.now, 0.0)

    def test_codex_trusted_record_starts_without_waiting_for_a_dialog(self) -> None:
        self.write_config(_config("Coder", "codex"))
        self.write_codex_trust(self.home_of("Coder"))
        code, out, err = self.command("agent", "launch", "Coder")
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(self.shown(out)["action"], "launch")
        self.assertTrue(any("/rename" in flag(send, "--text") for send in self.sends))
        self.assertEqual(self.clock.now, 0.0)

    def test_cursor_trusted_record_starts_without_waiting_for_a_dialog(self) -> None:
        self.write_config(_config("Painter", "cursor"))
        self.write_cursor_trust(self.home_of("Painter"))
        self.world.launch_screen = (SCREENS / "cursor_steady_57cols.txt").read_text(encoding="utf-8")
        code, out, err = self.command("agent", "launch", "Painter")
        self.assertEqual((code, err), (0, ""))
        self.assertTrue(any("/rename" in flag(send, "--text") for send in self.sends))
        self.assertEqual(self.clock.now, 0.0)

    def test_codex_idle_trust_dialog_is_needs_trust_without_a_naming_send(self) -> None:
        self.write_config(_config("Coder", "codex"))
        self.world.launch_screen = (SCREENS / "codex_trust_dialog.txt").read_text(encoding="utf-8")
        code, out, err = self.command("agent", "launch", "Coder")
        self.assertEqual((code, err), (3, ""))
        shown = self.shown(out)
        self.assertEqual(shown["status"], "needs_trust")
        self.assertEqual(self.world.agents[-1]["agent_status"], "idle")
        self.assertFalse(any("/rename" in flag(send, "--text") for send in self.sends))
        self.assertEqual(self.clock.now, 0.0)

    def test_untrusted_codex_ready_screen_names_the_agent(self) -> None:
        self.write_config(_config("Coder", "codex"))
        self.world.launch_screen = (SCREENS / "c_codex_57cols_idle.txt").read_text(encoding="utf-8")
        code, _out, err = self.command("agent", "launch", "Coder")
        self.assertEqual((code, err), (0, ""))
        self.assertTrue(any("/rename" in flag(send, "--text") for send in self.sends))
        self.assertEqual(self.clock.now, 0.0)

    def test_untrusted_codex_without_a_dialog_or_ready_screen_times_out(self) -> None:
        self.write_config(_config("Coder", "codex"))
        self.world.launch_screen = EMPTY_PI_SCREEN
        code, out, err = self.command("agent", "launch", "Coder")
        self.assertEqual(code, 1)
        self.assertIn("timed out", err)
        shown = self.shown(out)
        self.assertEqual(shown["pane"], self.world.agents[-1]["pane_id"])
        self.assertTrue(any("working output" in line for line in shown["last_lines"]))
        self.assertGreaterEqual(self.clock.now, 30.0)

    def test_a_queued_or_refused_naming_send_fails_the_step(self) -> None:
        self.write_config(_config("Coder", "codex"))
        self.write_codex_trust(self.home_of("Coder"))
        for result in ("queued", "refused"):
            with self.subTest(result=result):
                self.world.agents.clear()
                self.sends.clear()
                self.queue_naming(result)
                code, out, err = self.command("agent", "launch", "Coder")
                self.assertEqual(code, 1, err)
                shown = self.shown(out)
                self.assertTrue(any("/rename" in line and "--no-handoff" in line for line in shown["remaining"]))
                self.assertFalse(any("--disable-working" in line or "--wait 0" in line for line in shown["remaining"]))
                naming = next(send for send in self.sends if "/rename" in flag(send, "--text"))
                self.assertIn("--no-handoff", naming)
                self.assertNotIn("--disable-working", naming)

    def test_codex_trust_on_the_git_root_counts_and_a_sibling_does_not(self) -> None:
        self.write_config(_config("Coder", "codex"))
        (self.work / ".git").mkdir()
        self.world.launch_screen = (SCREENS / "c_codex_57cols_idle.txt").read_text(encoding="utf-8")
        self.write_codex_trust(self.work)
        code, _out, err = self.command("agent", "launch", "Coder")
        self.assertEqual((code, err), (0, ""))
        self.assertTrue(any("/rename" in flag(send, "--text") for send in self.sends))
        self.assertEqual(self.clock.now, 0.0)
        self.world.agents.clear()
        dialog = (SCREENS / "codex_trust_dialog.txt").read_text(encoding="utf-8")
        self.world.launch_screen = dialog
        for pane in self.world.screens:
            self.world.screens[pane] = dialog
        self.write_codex_trust(self.base / "other-repo")
        self.sends.clear()
        self.clock.now = 0.0
        code, out, err = self.command("agent", "launch", "Coder")
        self.assertEqual((code, err), (3, ""))
        self.assertEqual(self.shown(out)["status"], "needs_trust")
        self.assertFalse(any("/rename" in flag(send, "--text") for send in self.sends))

    def test_cursor_slug_collapses_runs_outside_ascii_letters_and_digits(self) -> None:
        self.assertEqual(trust.cursor_slug(CURSOR_E), SLUG_E)
        self.assertEqual(trust.cursor_slug(CURSOR_F), SLUG_F)
        self.assertEqual(trust.cursor_slug(CURSOR_ROOT), SLUG_ROOT)

    def test_cursor_mark_at_the_new_slug_is_trusted_and_the_old_slug_is_not(self) -> None:
        self.write_config(_config("Painter", "cursor"))
        home = self.home_of("Painter")
        self.world.launch_screen = (SCREENS / "cursor_steady_57cols.txt").read_text(encoding="utf-8")
        self.write_cursor_mark(_slug(home))
        code, _out, err = self.command("agent", "launch", "Painter")
        self.assertEqual((code, err), (0, ""))
        self.assertNotEqual(_slug(home), _old_slug(home))
        self.assertTrue(any("/rename" in flag(send, "--text") for send in self.sends))
        self.world.agents.clear()
        dialog = (SCREENS / "cursor_trust_dialog.txt").read_text(encoding="utf-8")
        self.world.launch_screen = dialog
        for pane in self.world.screens:
            self.world.screens[pane] = dialog
        self.sends.clear()
        self.write_cursor_mark(_old_slug(home))
        mark = self.home / ".cursor" / "projects" / _slug(home) / ".workspace-trusted"
        mark.unlink()
        code, out, err = self.command("agent", "launch", "Painter")
        self.assertEqual((code, err), (3, ""))
        self.assertEqual(self.shown(out)["status"], "needs_trust")
        self.assertFalse(any("/rename" in flag(send, "--text") for send in self.sends))

    def test_agy_relaunch_refuses_before_the_exit_when_no_session_is_known(self) -> None:
        self.write_config(_config("Reader", "agy"))
        home = self.home_of("Reader")
        self.write_settings(home, listed=True)
        self.world.add("w1:p1", "Reader", kind="agy", cwd=str(home))
        self.apply_session("agent-get-session-missing.json")
        self.world.screens["w1:p1"] = (SCREENS / "agy_idle.txt").read_text(encoding="utf-8")
        code, _out, err = self.command("agent", "relaunch", "Reader")
        self.assertEqual(code, 1)
        self.assertIn("Reader", err)
        self.assertIn("nothing was closed", err)
        self.assertIn("--session", err)
        self.assertIn("--fresh", err)
        self.assertIn("no session to resume", err)
        self.assertFalse(any(flag(send, "--text") == "/quit" for send in self.sends))
        self.sends.clear()
        code, _out, err = self.command("agent", "relaunch", "Reader", "--dry-run")
        self.assertEqual(code, 1)
        self.assertIn("nothing was closed", err)
        self.assertIn("--session", err)
        self.assertIn("--fresh", err)
        self.assertEqual(self.sends, [])

    def test_agy_relaunch_with_fresh_or_a_session_still_starts(self) -> None:
        self.write_config(_config("Reader", "agy"))
        home = self.home_of("Reader")
        self.write_settings(home, listed=True)
        self.world.add("w1:p1", "Reader", kind="agy", cwd=str(home))
        self.apply_session("agent-get-session-missing.json")
        self.world.screens["w1:p1"] = (SCREENS / "agy_idle.txt").read_text(encoding="utf-8")
        code, _out, err = self.command("agent", "relaunch", "Reader", "--fresh")
        self.assertEqual((code, err), (0, ""))
        self.assertTrue(self.starts())
        self.world.drop("Reader")
        self.world.add("w1:p1", "Reader", kind="agy", cwd=str(home))
        self.world.screens["w1:p1"] = (SCREENS / "agy_idle.txt").read_text(encoding="utf-8")
        code, _out, err = self.command("agent", "relaunch", "Reader", "--session", AGY_ID)
        self.assertEqual((code, err), (0, ""))
        self.assertTrue(any(part == f"--conversation={AGY_ID}" for part in self.starts()[-1]))

    def test_the_quit_line_id_is_what_a_later_down_relaunch_resumes(self) -> None:
        self.write_config(_config("Coder", "codex"))
        home = str(self.home_of("Coder"))
        self.world.add("w1:p1", "Coder", kind="codex", cwd=home)
        self.apply_session("agent-get-session-null.json")
        self.world.screens["w1:p1"] = (SCREENS / "c_codex_57cols_idle.txt").read_text(encoding="utf-8")
        self.world.scrollback["w1:p1"] = "codex\n"
        self.on_quit((SCREENS / "codex_quit.txt").read_text(encoding="utf-8"))
        code, _out, err = self.command("agent", "relaunch", "Coder")
        self.assertEqual((code, err), (0, ""))
        self.assertTrue(self.log_lines()[-1].endswith(f"session={CODEX_UUID}"))
        self.assertNotIn(f"session={EXIT_LINE}", "\n".join(self.log_lines()))
        self.world.drop("Coder")
        code, _out, err = self.command("agent", "relaunch", "Coder")
        self.assertEqual((code, err), (0, ""))
        self.assertIn(CODEX_UUID, self.starts()[-1])
        self.assertNotIn(EXIT_LINE, self.starts()[-1])

    def test_a_missing_quit_line_logs_unknown_and_the_next_relaunch_refuses(self) -> None:
        self.write_config(_config("Coder", "codex"))
        home = str(self.home_of("Coder"))
        self.world.add("w1:p1", "Coder", kind="codex", cwd=home)
        self.apply_session("agent-get-session-null.json")
        self.world.screens["w1:p1"] = (SCREENS / "c_codex_57cols_idle.txt").read_text(encoding="utf-8")
        code, out, err = self.command("agent", "relaunch", "Coder")
        self.assertEqual(code, 1)
        self.assertEqual(self.shown(out)["agent"], "down")
        self.assertTrue(self.log_lines()[-1].endswith("session=unknown"))
        self.assertNotIn(f"session={EXIT_LINE}", "\n".join(self.log_lines()))
        code, _out, err = self.command("agent", "relaunch", "Coder")
        self.assertEqual(code, 1)
        self.assertIn("no session to resume", err)
        self.assertIn("--fresh", err)
        self.assertEqual(self.starts(), [])
        code, _out, err = self.command("agent", "relaunch", "Coder", "--session", "explicit-id")
        self.assertEqual((code, err), (0, ""))
        self.assertIn("explicit-id", self.starts()[-1])

    def _codex_up(self) -> None:
        self.write_config(_config("Coder", "codex"))
        home = str(self.home_of("Coder"))
        self.world.add("w1:p1", "Coder", kind="codex", cwd=home)
        self.apply_session("agent-get-session-null.json")
        self.world.screens["w1:p1"] = (SCREENS / "c_codex_57cols_idle.txt").read_text(encoding="utf-8")
        self.world.scrollback["w1:p1"] = "codex\n"
        self.on_quit((SCREENS / "codex_quit.txt").read_text(encoding="utf-8"))

    def test_stop_keeps_the_quit_line_id_for_the_next_down_relaunch(self) -> None:
        self._codex_up()
        code, _out, err = self.command("agent", "relaunch", "Coder")
        self.assertEqual((code, err), (0, ""))
        code, _out, err = self.command("agent", "stop", "Coder")
        self.assertEqual((code, err), (0, ""))
        self.assertTrue(self.log_lines()[-1].endswith(f"session={CODEX_UUID}"))
        code, _out, err = self.command("agent", "relaunch", "Coder")
        self.assertEqual((code, err), (0, ""))
        self.assertIn(CODEX_UUID, self.starts()[-1])

    def test_fresh_then_stop_does_not_resume_the_old_quit_line_id(self) -> None:
        self._codex_up()
        code, _out, err = self.command("agent", "relaunch", "Coder")
        self.assertEqual((code, err), (0, ""))
        code, _out, err = self.command("agent", "relaunch", "Coder", "--fresh")
        self.assertEqual((code, err), (0, ""))
        self.assertTrue(self.log_lines()[-1].endswith("session=unknown"))
        self.assertNotIn(CODEX_UUID, self.starts()[-1])
        code, _out, err = self.command("agent", "stop", "Coder")
        self.assertEqual((code, err), (0, ""))
        started = len(self.starts())
        code, _out, err = self.command("agent", "relaunch", "Coder")
        self.assertEqual(code, 1)
        self.assertIn("no session to resume", err)
        self.assertNotIn(CODEX_UUID, err)
        self.assertEqual(len(self.starts()), started)

    def test_stop_logs_the_herdr_session_when_herdr_has_one(self) -> None:
        self.write_config(_config("Coder", "codex"))
        home = str(self.home_of("Coder"))
        self.world.add("w1:p1", "Coder", kind="codex", cwd=home, session="herdr-live")
        self.world.screens["w1:p1"] = (SCREENS / "c_codex_57cols_idle.txt").read_text(encoding="utf-8")
        path = self.state / "fleet-monitor" / FLEET / eventlog.EVENT_LOG
        eventlog.append(path, f"agents relaunch Coder pane=w1:p1 session={CODEX_UUID}", NOW, eventlog.limits(None))
        code, _out, err = self.command("agent", "stop", "Coder")
        self.assertEqual((code, err), (0, ""))
        self.assertTrue(self.log_lines()[-1].endswith("session=herdr-live"))
        self.assertFalse(self.log_lines()[-1].endswith(f"session={CODEX_UUID}"))

    def _reveal_quit(self, text: str) -> None:
        """On /quit, recent-unwrapped becomes text. The visible screen stays the idle box."""
        original = self.send

        def sending(argv: list[str]) -> tuple[int, str, str]:
            if flag(argv, "--text") == "/quit":
                self.world.scrollback["w1:p1"] = text
            return original(argv)

        self.send = sending

    def test_a_repeated_resume_echo_with_no_new_line_is_not_resumed(self) -> None:
        self.write_config(_config("Coder", "codex"))
        home = str(self.home_of("Coder"))
        self.world.add("w1:p1", "Coder", kind="codex", cwd=home)
        self.apply_session("agent-get-session-null.json")
        idle = (SCREENS / "c_codex_57cols_idle.txt").read_text(encoding="utf-8")
        self.world.screens["w1:p1"] = idle
        self.world.scrollback["w1:p1"] = idle
        echoed = f"codex\ncodex resume {OLD_UUID}\ncodex resume {OLD_UUID}\n"
        self._reveal_quit(echoed)
        code, out, err = self.command("agent", "relaunch", "Coder")
        self.assertEqual(code, 1)
        self.assertIn("down", err)
        self.assertEqual(self.starts(), [])
        self.assertNotIn(OLD_UUID, self.shown(out)["command"])

    def test_the_quit_line_after_the_resume_echo_is_the_new_id(self) -> None:
        self.write_config(_config("Coder", "codex"))
        home = str(self.home_of("Coder"))
        self.world.add("w1:p1", "Coder", kind="codex", cwd=home)
        self.apply_session("agent-get-session-null.json")
        self.world.screens["w1:p1"] = (SCREENS / "c_codex_57cols_idle.txt").read_text(encoding="utf-8")
        before = f"codex resume {OLD_UUID}\ncodex resume {CODEX_UUID}\n"
        self.world.scrollback["w1:p1"] = before
        self._reveal_quit(f"{before}codex resume {CODEX_UUID}\n")
        code, out, err = self.command("agent", "relaunch", "Coder")
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(self.shown(out)["session"], CODEX_UUID)
        self.assertIn(CODEX_UUID, self.starts()[-1])
        self.assertNotIn(OLD_UUID, self.starts()[-1])

    def _codex_idle(self) -> None:
        self.write_config(_config("Coder", "codex"))
        home = str(self.home_of("Coder"))
        self.world.add("w1:p1", "Coder", kind="codex", cwd=home, session="herdr-live")
        self.world.screens["w1:p1"] = (SCREENS / "c_codex_57cols_idle.txt").read_text(encoding="utf-8")

    def _quit_send(self, *, land_on: int) -> None:
        """The first /quit reports sent and types nothing. A later one may drop the agent."""

        def sending(argv: list[str]) -> tuple[int, str, str]:
            self.sends.append(list(argv))
            if flag(argv, "--text") == "/quit" and len([item for item in self.sends if "/quit" in item]) >= land_on:
                self.world.drop("Coder")
            return 0, json.dumps({"result": "sent"}), ""

        self.send = sending

    def test_a_missed_quit_is_sent_once_more(self) -> None:
        self._codex_idle()
        self._quit_send(land_on=2)
        code, _out, err = self.command("agent", "stop", "Coder")
        self.assertEqual((code, err), (0, ""))
        quits = [item for item in self.sends if flag(item, "--text") == "/quit"]
        self.assertEqual(len(quits), 2)
        self.assertNotIn("--again", quits[0])
        self.assertIn("--again", quits[1])
        self.assertLess(self.clock.now, 30)

    def test_a_second_missed_quit_fails_with_the_pane_text(self) -> None:
        self._codex_idle()
        self._quit_send(land_on=99)
        code, out, err = self.command("agent", "stop", "Coder")
        self.assertEqual(code, 1)
        self.assertIn("exit was not typed", err)
        shown = self.shown(out)
        self.assertTrue(shown["last_lines"])
        self.assertTrue(any("/quit" in line for line in shown["remaining"]))
        self.assertIn("--again", shown["remaining"][-1])
        quits = [item for item in self.sends if flag(item, "--text") == "/quit"]
        self.assertEqual(len(quits), 2)
        self.assertLess(self.clock.now, 30)

    def test_a_quit_is_not_typed_into_a_shell(self) -> None:
        self._codex_idle()
        self._quit_send(land_on=99)

        def slept() -> None:
            self.world.foreground["w1:p1"] = (100, 100)

        self.clock.on_sleep = slept
        code, _out, err = self.command("agent", "stop", "Coder")
        self.assertEqual((code, err), (0, ""))
        quits = [item for item in self.sends if flag(item, "--text") == "/quit"]
        self.assertEqual(len(quits), 1)
        self.assertNotIn("--again", quits[0])

    def test_a_logged_exit_line_placeholder_is_not_a_session(self) -> None:
        self.write_config(_config("Coder", "codex"))
        path = self.state / "fleet-monitor" / FLEET / eventlog.EVENT_LOG
        eventlog.append(path, f"agents relaunch Coder pane=w1:p1 session={EXIT_LINE}", NOW, eventlog.limits(None))
        code, _out, err = self.command("agent", "relaunch", "Coder")
        self.assertEqual(code, 1)
        self.assertIn("no session to resume", err)
        self.assertIn("--fresh", err)
        self.assertEqual(self.starts(), [])


if __name__ == "__main__":
    import unittest
    unittest.main()
