"""Shared fleet-monitor daemon fixtures: a fake fleet world, its policy and board, and the no-idle ladder cases."""

from __future__ import annotations

import copy
import io
import os
import unittest
from pathlib import Path

from agent_fleet_test_support import NO_XDG_ENV, FakeNotifyHost, FleetWorld, agent, lib, make_work_root
from scratch_env import make_temp_dir

fleet_monitor = lib("fleet_monitor")
policy_mod = lib("policy")
yamlio = lib("yamlio")
eventlog = lib("eventlog")

PENDING_TASK = {"id": "t1", "title": "Build", "status": "pending", "assignee": {"kind": "agent", "agent_type": "coder"}}
WINDOW = 600


class DaemonCase(unittest.TestCase):
    def setUp(self) -> None:
        self.base = base = make_temp_dir(self)
        self.world = FleetWorld(base)
        self.notify = FakeNotifyHost()
        self.root = make_work_root(base)
        self.inbox = self.root / "agents" / "captain" / "_inbox"
        (self.root / "agents" / "fleet-config.yaml").write_text(yamlio.dump_yaml({"agents": {
            name: {"purpose": "Works.", "kind": "pi"} for name in ("captain", "coder")}}), encoding="utf-8")
        self.config = base / "cfg" / "agent-fleet" / "fleets" / "alpha"
        # The host-shared backend registry (docs/specs/config-paths.md, Layout).
        self.registry_file = base / "cfg" / "agent-fleet" / "backends.yaml"
        self.registry_file.parent.mkdir(parents=True)
        self.state = base / "state" / "fleet-monitor" / "alpha"
        self.policy = copy.deepcopy(policy_mod.DEFAULT_POLICY)
        self.policy["gates"]["min_other_agents_working"] = 3
        self.policy["captains"] = [policy_mod.new_captain("work_area", str(self.root), NO_XDG_ENV)]
        self.policy["prompting"]["cooldown_seconds"] = 300
        self.write_policy()
        self.registry_file.write_text("backends: []\n", encoding="utf-8")
        self.world.agents = [agent("w1:p1", "captain", status="idle"), agent("w1:p2", "coder", status="idle")]
        self.world.tails = {"w1:p1": "captain output\n", "w1:p2": "coder output\n"}
        self.board([PENDING_TASK])

    def write_policy(self) -> None:
        self.config.mkdir(parents=True, exist_ok=True)
        (self.config / "policy.yaml").write_text(yamlio.dump_yaml(self.policy), encoding="utf-8")

    def kinds_override(self, overrides: dict) -> None:
        path = self.root / "agents" / "fleet-config.yaml"
        data = yamlio.load_mapping(path)
        data["kinds"] = overrides
        path.write_text(yamlio.dump_yaml(data), encoding="utf-8")

    def board(self, tasks: list[dict]) -> None:
        (self.root / "agents" / "_data" / "todos.yaml").write_text(yamlio.dump_yaml({"todos": tasks}),
                                                                   encoding="utf-8")

    def io(self) -> fleet_monitor.Io:
        return fleet_monitor.Io(
            env=self.world.env, home=self.world.home, herdr_run=self.world.herdr_run, proc=self.world.proc,
            now=self.world.now, sleep=self.world.sleep, err=io.StringIO(), notify_host=self.notify.host(),
            units=lambda _argv: (0, "inactive", ""))

    def run_ticks(self, ticks: int = 1, argv: list[str] | None = None) -> tuple[int, str]:
        streams = self.io()
        code = fleet_monitor.main(argv if argv is not None else ["--fleet", "alpha"], streams, max_ticks=ticks)
        return code, streams.err.getvalue()

    def live_daemon(self):
        daemon = fleet_monitor.build_daemon("alpha", self.io())
        daemon.start()
        return daemon

    def log(self) -> list[dict]:
        path = self.state / "wake_log.yaml"
        return yamlio.plain(yamlio.load_yaml(path)) if path.is_file() else []

    def decisions(self, captain: str = "captain") -> list[dict]:
        return [entry for entry in self.log() if entry.get("captain") == captain]

    def last(self, captain: str = "captain") -> dict:
        return self.decisions(captain)[-1]

    def wake_files(self) -> list[Path]:
        return sorted(self.inbox.glob("*-wake.md"))

    def wake_text(self, target: str | None = None) -> str:
        """Read the last wake body from its inline message or notified file."""
        calls = [call for call in self.world.prompts() if target is None or call[3] == target]
        text = self.world.prompt_text(calls[-1])
        if text.startswith("WAKE: "):
            return text
        path = text.removeprefix("WAKE ").split(": ", 1)[0]
        return (self.root / path).read_text(encoding="utf-8")


class LadderCase(DaemonCase):
    def setUp(self) -> None:
        super().setUp()
        self.daemon = None
        self.second = None

    def tick(self, advance: float = 0) -> None:
        """Advance the fake clock and run one tick of one live daemon, so in-memory pane tracking persists."""
        if self.daemon is None:
            self.daemon = self.live_daemon()
        self.world.advance(advance)
        self.daemon.tick()

    def tick_twice(self, advance: float) -> list[str]:
        """Tick the live daemon and a second instance that loaded the same state, at the same moment."""
        self.world.advance(advance)
        self.daemon.tick()
        self.second.tick()
        return [entry.get("skip_reason", "") for entry in self.log()]

    def events(self, name: str) -> list[str]:
        path = self.state / eventlog.EVENT_LOG
        lines = eventlog.entries(path.read_text(encoding="utf-8")) if path.is_file() else []
        texts = [line.split(" ", 1)[1] for line in lines]
        return [" ".join(text.split(" ")[:3]) if text.startswith("REVIEW-WAKE ") else text for text in texts
                if text.split(" ")[0] in ("REVIEW-WAKE", "CHECKED", "MISS") and f" {name} " in f"{text} "]


class CaptainLadderCase(LadderCase):
    """A captain with an empty board and a duty window; holds no tests of its own."""

    def setUp(self) -> None:
        super().setUp()
        self.board([])
        self.policy["prompting"]["duty_seconds"] = 660
        self.write_policy()

    def cards(self, command: str) -> list[list[str]]:
        return [call for call in self.world.calls if call[2:3] == [command] and "no-idle:captain" in call]


class QuartermasterCase(LadderCase):
    """A fleet with a quartermaster seat and one hygiene duty; holds no tests of its own."""

    def setUp(self) -> None:
        super().setUp()
        self.coord_inbox = self.base / "coord_inbox"
        self.operator_inbox = self.base / "operator_inbox"
        self.policy["quartermaster"] = {
            "name": "coord", "inbox": str(self.coord_inbox), "operator_inbox": str(self.operator_inbox),
            "urgent_push": [], "budget": {"over_pace_percent": 10, "behind_pace_percent": 10,
                                          "small_adjustment_max_percent": 5},
            "hygiene": {"branch_cap": 20, "worktree_cap": 20}}
        self.policy["schedule"] = {"duties": [{"name": "hygiene-count", "every_minutes": 600,
                                               "result_file": "quartermaster/hygiene.yaml", "max_age_minutes": 9000}]}
        self.write_policy()
        self.world.agents.append(agent("w0:p1", "coord"))
        self.world.tails["w0:p1"] = "c"
        self.board([{**PENDING_TASK, "status": "in_progress"}])

    def result(self, text: str = "repos: []\n") -> None:
        path = Path(self.world.env["XDG_STATE_HOME"]) / "quartermaster" / "hygiene.yaml"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        os.utime(path, (self.world.clock, self.world.clock))

    def outcome(self, kind: str) -> None:
        wake_id = next(entry["wake_id"] for entry in reversed(self.decisions("coord")) if "wake_id" in entry)
        eventlog.append(self.state / eventlog.EVENT_LOG, f"OUTCOME coord duty={wake_id} kind={kind}",
                        self.world.clock + 1, eventlog.Limits())
