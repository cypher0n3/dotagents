"""Shared filesystem and command fakes for fleet setup regression tests."""

from __future__ import annotations

import io
import subprocess
import sys
from pathlib import Path

from agent_fleet_test_support import FakeHerdrRun, agent, agent_list_json, lib

setup_check = lib("setup_check")
yaml_lite = lib("yamlio").yaml_lite
REPO = Path(__file__).resolve().parent.parent
DECISION_LOG = REPO / "skills" / "decision-log" / "scripts" / "decision_log.py"

CONFIG = """relays: []
agents:
  captain:
    role: captain
    purpose: Dispatches.
    kind: claude
  envoy:
    role: envoy
    purpose: Reports.
    kind: claude
  builder1:
    role: builder
    lane: builders
    purpose: Builds.
    kind: codex
    captain: captain
  builder2:
    role: builder
    purpose: Builds.
    kind: claude
    captain: captain
"""


class World:
    """A temporary work root in the agents/ layout, with fakes for herdr, the path, and the scheduler."""

    def __init__(self, base: Path) -> None:
        self.base = base
        self.root = base / "work"
        self.agents = self.root / "agents"
        self.env = {"HOME": str(base / "home"), "XDG_CONFIG_HOME": str(base / "cfg"), "AGENTS_HOME": str(REPO)}
        self.on_path = {"herdr", "claude", "codex"}
        self.herdr = FakeHerdrRun({("agent", "list"): agent_list_json(agent("w:1", "captain", "claude"))})
        self.units = {"is-enabled": "enabled", "is-active": "active"}
        # Not a git clone unless a test makes it one, so the skills-sync item is information only.
        self.skills_checkout = base / "skills-checkout"
        for folder in ("captain", "envoy", "+builders/builder1", "+builders/builder2"):
            (self.agents / folder / "_inbox" / "read").mkdir(parents=True)
        for inbox in self.agents.rglob("_inbox"):
            (inbox / ".gitignore").write_text("*", encoding="utf-8")
        (self.agents / ".gitignore").write_text("*.lock\n*.lock.break\n_inbox/\ntmp/\n", encoding="utf-8")
        data = self.agents / "_data"
        data.mkdir()
        (data / "todos.yaml").write_text("todos: []\n", encoding="utf-8")
        subprocess.run([sys.executable, str(DECISION_LOG), "init", "--file", str(data / "decisions.yaml")],
                       check=True, capture_output=True)
        self.write_config(CONFIG)

    def write_config(self, text: str, place: str = "agents/fleet-config.yaml") -> Path:
        path = self.root / place
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def unit_run(self, argv: list[str]) -> tuple[int, str, str]:
        return 0, self.units.get(argv[2], "") + "\n", ""

    def run(self, *argv: str, cwd: Path | None = None, all_items: bool = True) -> tuple[int, dict, list[str], str]:
        """Run the check; all_items adds --all, so the fine items most tests look up are listed."""
        argv = (*argv, "--all") if all_items else argv
        out, err = io.StringIO(), io.StringIO()
        system_io = setup_check.Io(env=self.env, cwd=cwd or self.root, herdr_run=self.herdr,
                                   which=lambda name: f"/bin/{name}" if name in self.on_path else None,
                                   unit_run=self.unit_run, system="Linux", out=out, err=err,
                                   skills_checkout=self.skills_checkout)
        try:
            code = setup_check.main(list(argv), system_io)
        except SystemExit as stop:
            code = int(stop.code or 0)
        lines = out.getvalue().splitlines()
        if lines and lines[0].startswith("Output: ") and " saved to " in lines[0]:
            lines = Path(lines[0].split(" saved to ", 1)[1]).read_text(encoding="utf-8").splitlines()
        yaml_lines = [line for line in lines if not line.startswith(("error: ", "Summary: "))]
        document = yaml_lite.loads("\n".join(yaml_lines) + "\n") if yaml_lines else {}
        return code, document or {}, lines, err.getvalue()


def item(document: dict, area: str, item_id: str) -> dict:
    """Return the one item with area and id."""
    found = [entry for entry in document["items"] if entry["area"] == area and entry["id"] == item_id]
    if len(found) != 1:
        raise AssertionError(f"{area}/{item_id}: {len(found)} items in {[e['id'] for e in document['items']]}")
    return found[0]


def findings(document: dict) -> list[str]:
    """Return area/id of every missing or wrong item."""
    return [f"{e['area']}/{e['id']}" for e in document["items"] if e["status"] in ("missing", "wrong")]
