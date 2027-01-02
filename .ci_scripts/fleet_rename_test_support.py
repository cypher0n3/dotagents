"""A temporary host with two fleets, alpha and beta, for the fleet rename tests; herdr and the scheduler are fakes."""

from __future__ import annotations

import copy
import importlib
import json
import os
import unittest
from pathlib import Path
from unittest import mock

from agent_fleet_test_support import FakeHerdrRun, agent, agent_list_json, call_main, lib, make_work_root
from scratch_env import make_temp_dir

fleet_agents = lib("fleet_agents")
eventlog = lib("eventlog")
policy = lib("policy")
places = lib("fleet_rename_places")
yamlio = lib("yamlio")
TOOL = yamlio.yaml_lite.Tool("agent-fleet", "fleet_agents.py")
yaml_lite = importlib.import_module("yaml_lite")

NOW = 1_800_000_000.0
AGENTS = """\
  captain:
    purpose: Dispatches the fleet.
    kind: pi
"""
REGISTRY = """\
# shared by both fleets
backends:
  - name: cloud
    type: cloud
    lanes: 4
    status: available
    lane_limits:
      - holder: alpha
        lanes: 2
        ruling: log:1
      - holder: beta
        lanes: 1
        ruling: log:1
"""
RECORD = {"pool": "pro", "kind": "target", "value": 60, "source": {"text": "keep to 60", "date": "2026-12-01"},
          "set_by": {"role": "operator", "name": "operator", "pane": "outside herdr"},
          "set_at": "2026-12-01T00:00:00Z"}


class FakeUnits:
    """Answers the read-only scheduler queries, which no test may send to this host's own scheduler."""

    def __init__(self, up: tuple[str, ...] = (), enabled: tuple[str, ...] = (), broken: str = "") -> None:
        self.up, self.enabled, self.broken = up, enabled, broken
        self.calls: list[list[str]] = []

    def __call__(self, argv: list[str]) -> tuple[int, str, str]:
        self.calls.append(argv)
        if self.broken:
            return 1, "", self.broken
        if argv[0] == "launchctl":
            label = argv[2].rsplit("/", 1)[1]
            if label in self.up:
                return 0, f"{argv[2]} = {{\n\tstate = waiting\n}}\n", ""
            return 113, "", f'Could not find service "{label}" in domain'
        blocks = [f"Id={unit}\nActiveState={'active' if unit in self.up else 'inactive'}\n"
                  f"UnitFileState={'enabled' if unit in self.enabled else ''}\n" for unit in argv if "@" in unit]
        return 0, "\n".join(blocks), ""


class FleetRenameCase(unittest.TestCase):
    """Alpha, with every place that holds a fleet name, beside beta, which refers to alpha."""

    def setUp(self) -> None:
        self.base = make_temp_dir(self)
        self.home = self.base / "home"
        self.home.mkdir()
        self.cfg = self.base / "cfg" / "agent-fleet"
        self.state = self.base / "state"
        self.env = {"HOME": str(self.home), "XDG_CONFIG_HOME": str(self.base / "cfg"),
                    "XDG_STATE_HOME": str(self.state)}
        self.units = FakeUnits()
        self.system = "Linux"
        self.herdr = FakeHerdrRun({("agent", "list"): agent_list_json()})
        self.works = {}
        for name, space in (("alpha", "w1"), ("beta", "w2")):
            self.works[name] = make_work_root(self.base / f"{name}-root", ("captain",))
            self.config(name).write_text(f"fleet: {name}  # who we are\nagents:\n{AGENTS}", encoding="utf-8")
            self.write_policy(name, space)
        self.edit(self.config("beta"), lambda data: data.update(relays=["envoy@alpha", "envoy@gamma"]))
        self.edit(self.config("beta"), lambda data: data["agents"].update(
            scout={"purpose": "Looks.", "kind": "pi"}))
        self.registry = self.cfg / "backends.yaml"
        self.registry.write_text(REGISTRY, encoding="utf-8")
        (self.log.parent).mkdir(parents=True)
        self.log.write_text('- "2026-12-01T00:00:00Z WAKE captain@alpha"\n', encoding="utf-8")
        (self.log.parent / "wake_log.yaml").write_text("- time: '2026-12-01'\n  decision: wake alpha\n",
                                                       encoding="utf-8")
        shared = self.state / "quartermaster"
        yamlio.write_checked(shared / "backend-seats.yaml", {"seats": [
            {"fleet": name, "agent": "captain", "backend": "cloud", "started_at": "2026-12-01T00:00:00Z"}
            for name in ("alpha", "beta")]}, TOOL)
        self.records = shared / "budget-records.yaml"
        stamp = "20261201T000000Z"
        yamlio.write_checked(self.records, {"records": [
            {"id": f"pro-target-{stamp}", **RECORD, "scope": {"fleet": "alpha"}},
            {"id": f"pro-target-{stamp}-2", **RECORD, "scope": {}}]}, TOOL)

    @property
    def log(self) -> Path:
        return self.state / "fleet-monitor" / "alpha" / "event_log.yaml"

    def config(self, fleet: str) -> Path:
        return self.works[fleet] / "agents" / "fleet-config.yaml"

    def folder(self, fleet: str) -> Path:
        return self.cfg / "fleets" / fleet

    def edit(self, path: Path, change) -> None:
        data = yamlio.load_mapping(path)
        change(data)
        yamlio.write_checked(path, data, TOOL)

    def write_policy(self, name: str, space: str) -> None:
        data = copy.deepcopy(policy.DEFAULT_POLICY)
        work = self.works[name]
        data["captains"] = [{"name": "captain", "work_area": str(work), "inbox": str(work / "inbox"),
                             "workspace_id": space, "worker_workspace_id": [space]}]
        data["backends"] = {"holders": [name, "alpha"]} if name != "alpha" else {}
        data["schedule"] = {"duties": [{"name": "hygiene", "every_minutes": 60, "max_age_minutes": 90,
                                        "result_file": "fleet-monitor/alpha/hygiene.yaml"}]}
        self.folder(name).mkdir(parents=True)
        yamlio.write_checked(self.folder(name) / "policy.yaml", data, TOOL)

    def saved_policy(self, name: str) -> dict:
        return policy.PolicyStore(self.folder(name)).load_valid()

    def rename(self, *argv: str) -> tuple[int, dict, str]:
        """Run fleet rename; return its exit code, its parsed output, and its error text."""
        def make_io(out, err):
            return fleet_agents.Io(env=self.env, cwd=self.works["alpha"], home=self.home, now=lambda: NOW, out=out,
                                   err=err, herdr_run=self.herdr, units_run=self.units, system=self.system)

        with mock.patch.dict(os.environ, self.env, clear=False):
            code, out, err = call_main(fleet_agents.main, ["fleet", "rename", *argv], make_io)
        return code, yaml_lite.loads(out) if out else {}, err

    def run_agent(self, pane: str = "w1:p1", name: str = "captain") -> None:
        """Show one live agent in herdr, in the workspace the pane ID names."""
        self.herdr.answers.update({
            ("agent", "list"): agent_list_json(agent(pane, name)),
            ("pane", "list"): json.dumps({"result": {"panes": [{"pane_id": pane}]}}),
            ("pane", "process-info"): json.dumps({"result": {"process_info": {
                "shell_pid": 1, "foreground_process_group_id": 2}}})})

    def snapshot(self) -> dict[str, bytes | None]:
        """Return every file and folder of the host with its bytes, lock files included."""
        return {str(path.relative_to(self.base)): path.read_bytes() if path.is_file() else None
                for path in sorted(self.base.rglob("*"))}

    def named(self, name: str) -> list[str]:
        """Return the live files that still hold name as a word, append-only records left out."""
        history = {"event_log.yaml", "wake_log.yaml", "budget-records.yaml"}
        return [path for path, data in self.snapshot().items()
                if data and name.encode() in data.replace(f"{name}-root".encode(), b"")
                and Path(path).name not in history and "agent-tool-good" not in path]
