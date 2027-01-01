#!/usr/bin/env python3
"""Tests for fleet_backends.py usage (cross-fleet capacity view)."""

from __future__ import annotations

import copy
import json
import unittest
from datetime import datetime, timezone
from pathlib import Path

from agent_fleet_test_support import NO_XDG_ENV, call_main, lib
from backends_test_support import CustomRegistryCase
from scratch_env import make_temp_dir

fleet_backends = lib("fleet_backends")
herdr = lib("herdr")
policy = lib("policy")
yamlio = lib("yamlio")

NOW = datetime(2026, 12, 14, 12, 0, tzinfo=timezone.utc)


class BackendUsageTests(unittest.TestCase):
    def setUp(self) -> None:
        self.home = make_temp_dir(self)
        self.cfg = self.home / "cfg"
        self.state = self.home / "state"
        self.env = {"XDG_CONFIG_HOME": str(self.cfg), "XDG_STATE_HOME": str(self.state)}
        self.reg_path = self.cfg / "agent-fleet" / "backends.yaml"
        self.reg_path.parent.mkdir(parents=True, exist_ok=True)
        self.reg_path.write_text(
            yamlio.dump_yaml({
                "backends": [
                    {
                        "name": "gpu-a",
                        "type": "local",
                        "endpoint": "http://gpu-a.example:8080",
                        "models": ["m1"],
                        "lanes": 4,
                        "status": "available",
                        "load": {"kind": "prometheus", "path": "/metrics", "metric": "req"},
                        "lane_limits": [{"holder": "alpha", "lanes": 3, "ruling": "log:1"}],
                    },
                    {
                        "name": "gpu-b",
                        "type": "local",
                        "endpoint": "http://gpu-b.example:11434",
                        "models": ["m2"],
                        "lanes": 2,
                        "status": "available",
                        "load": {"kind": "ollama_ps", "path": "/api/ps"},
                    },
                    {
                        "name": "example-cloud",
                        "type": "cloud",
                        "lanes": 6,
                        "status": "available",
                        "notes": "Best for long reviews.",
                        "lane_limits": [
                            {"holder": "alpha", "lanes": 4, "ruling": "log:2"},
                            {"holder": "beta", "lanes": 2, "ruling": "log:2"},
                        ],
                    },
                ]
            }),
            encoding="utf-8",
        )
        self.alpha_work = self.home / "alpha"
        self.beta_work = self.home / "beta"
        self.alpha_work.mkdir()
        self.beta_work.mkdir()
        self._write_fleet("alpha", self.alpha_work, "ws-a")
        self._write_fleet("beta", self.beta_work, "ws-b")
        self._write_agents(self.alpha_work, {
            "loc1": {"purpose": "code", "kind": "pi", "backend": "gpu-a"},
            "cld1": {"purpose": "rev", "kind": "claude", "backend": "example-cloud"},
            "cld2": {"purpose": "rev", "kind": "claude", "backend": "example-cloud"},
        })
        self._write_agents(self.beta_work, {
            "b-cld1": {"purpose": "rev", "kind": "claude", "backend": "example-cloud"},
        })
        self._write_board(self.alpha_work, [
            {"id": "t1", "status": "pending", "assignee": {"kind": "agent", "name": "loc1"}},
            {"id": "t2", "status": "pending", "assignee": {"kind": "agent", "name": "cld1"}},
            {"id": "t3", "status": "in_progress", "assignee": {"kind": "agent", "name": "cld1"}},
            {"id": "t4", "status": "blocked", "assignee": {"kind": "agent", "name": "cld2"}},
            {"id": "t5", "status": "pending", "assignee": {"kind": "agent", "name": "cld2"}, "depends_on": ["t3"]},
            {"id": "t6", "status": "pending", "assignee": {"kind": "agent", "name": "cld2"}, "depends_on": ["t7"]},
            {"id": "t7", "status": "done", "assignee": {"kind": "agent", "name": "cld2"}},
            {"id": "t8", "status": "pending"},  # unassigned -> not actionable
        ])
        self._write_board(self.beta_work, [])
        self.live_agents: list[dict] = [
            {"name": "loc1", "pane_id": "ws-a:p1", "workspace_id": "ws-a", "agent": "pi", "agent_status": "working"},
            {"name": "cld1", "pane_id": "ws-a:p2", "workspace_id": "ws-a",
             "agent": "claude", "agent_status": "working"},
            {"name": "cld2", "pane_id": "ws-a:p3", "workspace_id": "ws-a", "agent": "claude", "agent_status": "idle"},
            {"name": "b-cld1", "pane_id": "ws-b:p1", "workspace_id": "ws-b",
             "agent": "claude", "agent_status": "working"},
            {"name": "free1", "pane_id": "ws-b:p2", "workspace_id": "ws-b",
             "agent": "claude", "agent_status": "working"},
        ]
        self.herdr_down = False
        self.workspaces: list[dict] | None = None

    def _write_fleet(self, fleet: str, work_area: Path, ws: str) -> None:
        data = copy.deepcopy(policy.DEFAULT_POLICY)
        captain = policy.new_captain("work_area", str(work_area), NO_XDG_ENV)
        captain["name"] = f"captain-{fleet}"
        captain["workspace_id"] = ws
        captain["worker_workspace_id"] = ws
        data["captains"] = [captain]
        store = policy.PolicyStore(self.cfg / "agent-fleet" / "fleets" / fleet)
        store.directory.mkdir(parents=True, exist_ok=True)
        store.policy_path.write_text(yamlio.dump_yaml(data), encoding="utf-8")

    def _write_agents(self, work_area: Path, agents: dict) -> None:
        (work_area / "agents").mkdir(parents=True, exist_ok=True)
        (work_area / "agents" / "fleet-config.yaml").write_text(yamlio.dump_yaml({"agents": agents}), encoding="utf-8")

    def _write_board(self, work_area: Path, todos: list[dict]) -> None:
        todos_path = work_area / "agents" / "_data" / "todos.yaml"
        todos_path.parent.mkdir(parents=True, exist_ok=True)
        todos_path.write_text(yamlio.dump_yaml({"todos": todos}), encoding="utf-8")

    def _herdr_run(self, argv: list[str]) -> str:
        if self.herdr_down:
            raise herdr.HerdrUnavailable("herdr unreachable")
        if argv[:2] == ["agent", "list"]:
            return json.dumps({"result": {"agents": self.live_agents}})
        if argv[:2] == ["workspace", "list"] and self.workspaces is not None:
            return json.dumps({"result": {"workspaces": self.workspaces}})
        raise herdr.HerdrUnavailable("unexpected")

    def _fetch(self, url: str, _timeout: float) -> bytes:
        if url.endswith("/metrics"):
            return b"req 2\n"
        return b'{"models": [{"name": "m2"}]}'

    def run_usage(self, *argv: str, env_extra: dict[str, str] | None = None) -> tuple[int, str, str]:
        env = {**self.env, **(env_extra or {})}
        return call_main(
            fleet_backends.main,
            ["usage", *argv],
            lambda out, err: fleet_backends.Io(
                env=env, home=self.home, now=lambda: NOW, out=out, err=err,
                herdr_run=self._herdr_run, fetch=self._fetch,
            ),
        )

    def test_multi_fleet_usage_and_fleet_filter_and_read_only(self) -> None:
        code, out, err = self.run_usage(env_extra={"HERDR_PANE_ID": "%99"})
        self.assertEqual(code, 0, err)
        data = yamlio.plain(yamlio.load_yaml(self._tmp_yaml(out)))
        by_name = {item["name"]: item for item in data["backends"]}

        cloud = by_name["example-cloud"]
        self.assertEqual(cloud["notes"], "Best for long reviews.")
        self.assertEqual(cloud["lanes"], 6)
        self.assertEqual(cloud["working"], 2)
        self.assertEqual(cloud["spare"], 4)
        fleets = {f["fleet"]: f for f in cloud["fleets"]}
        # alpha: t1, t2, t6 (depends on done t7) => 3 ready_tasks
        self.assertEqual(
            fleets["alpha"],
            {"fleet": "alpha", "limit": 4, "allocation": 4, "live": 2, "working": 1, "spare": 3, "ready_tasks": 3},
        )
        self.assertEqual(
            fleets["beta"],
            {"fleet": "beta", "limit": 2, "allocation": 2, "live": 1, "working": 1, "spare": 1, "ready_tasks": 0},
        )

        # Local backends report honest load; Ollama reports unknown + models_loaded.
        self.assertEqual(by_name["gpu-a"]["load"], 2)
        self.assertEqual(by_name["gpu-b"]["load"], "unknown")
        self.assertEqual(by_name["gpu-b"]["models_loaded"], 1)

        # Unassigned agents reported.
        self.assertEqual(data["unassigned"], {"total": 1, "working": 1})

        # --fleet alpha filters fleet list.
        code, out, err = self.run_usage("--fleet", "alpha")
        self.assertEqual(code, 0, err)
        filtered = yamlio.plain(yamlio.load_yaml(self._tmp_yaml(out)))
        self.assertEqual([f["fleet"] for f in filtered["backends"][0]["fleets"]], ["alpha"])

    def label_only_alpha(self) -> None:
        """Move alpha's workers to workspace ws-c, which alpha's captain lists only by label."""
        path = self.cfg / "agent-fleet" / "fleets" / "alpha" / "policy.yaml"
        data = yamlio.plain(yamlio.load_yaml(path))
        data["captains"][0].update(worker_workspace_id=["ws-none"], worker_workspace_label=["Crew"])
        path.write_text(yamlio.dump_yaml(data), encoding="utf-8")
        for seat in self.live_agents[:3]:
            seat.update(workspace_id="ws-c", pane_id=seat["pane_id"].replace("ws-a", "ws-c"))

    def alpha_cloud(self, out: str) -> tuple[dict, dict]:
        data = yamlio.plain(yamlio.load_yaml(self._tmp_yaml(out)))
        cloud = next(item for item in data["backends"] if item["name"] == "example-cloud")
        return data, next(f for f in cloud["fleets"] if f["fleet"] == "alpha")

    def test_a_label_only_worker_workspace_counts_like_an_id_listed_one(self) -> None:
        self.label_only_alpha()
        self.workspaces = [{"workspace_id": "ws-c", "label": "crew"}]
        code, out, err = self.run_usage()
        self.assertEqual(code, 0, err)
        data, alpha = self.alpha_cloud(out)
        self.assertEqual((alpha["live"], alpha["working"]), (2, 1))
        self.assertNotIn("warnings", data)

    def test_an_unreadable_workspace_list_is_a_warning_and_never_a_silent_undercount(self) -> None:
        self.label_only_alpha()
        code, out, err = self.run_usage()
        self.assertEqual(code, 0, err)
        data, _alpha = self.alpha_cloud(out)
        self.assertTrue(any("herdr workspace list unreadable" in line for line in data["warnings"]), data)

    def test_unreadable_board_herdr_and_registry_report_unknown_never_zero(self) -> None:
        # Remove beta's board.
        (self.beta_work / "agents" / "_data" / "todos.yaml").unlink()
        code, out, err = self.run_usage()
        self.assertEqual(code, 0, err)
        data = yamlio.plain(yamlio.load_yaml(self._tmp_yaml(out)))
        cloud = next(item for item in data["backends"] if item["name"] == "example-cloud")
        beta = next(f for f in cloud["fleets"] if f["fleet"] == "beta")
        self.assertEqual(beta["ready_tasks"], "unknown")

        # Herdr unreachable -> working and spare are unknown.
        self.herdr_down = True
        code, out, err = self.run_usage()
        self.assertEqual(code, 0, err)
        data = yamlio.plain(yamlio.load_yaml(self._tmp_yaml(out)))
        cloud = next(item for item in data["backends"] if item["name"] == "example-cloud")
        self.assertEqual(cloud["working"], "unknown")
        self.assertEqual(cloud["spare"], "unknown")
        self.assertEqual(cloud["fleets"][0]["working"], "unknown")
        self.assertEqual(cloud["fleets"][0]["spare"], "unknown")

        # Unreadable registry -> prints backends: unknown and exits non-zero.
        self.reg_path.write_text("backends: [broken\n", encoding="utf-8")
        code, out, _ = self.run_usage()
        self.assertEqual(code, 1)
        data = yamlio.plain(yamlio.load_yaml(self._tmp_yaml(out)))
        self.assertEqual(data["backends"], "unknown")

    def test_usage_counts_the_seats_the_daemon_counts(self) -> None:
        # A captain's own seat is never a worker; a watched worker in another workspace is.
        self.live_agents.append({"name": "captain-alpha", "pane_id": "ws-a:p0", "workspace_id": "ws-a",
                                 "agent": "claude", "agent_status": "working"})
        self.live_agents.append({"name": "far1", "pane_id": "ws-z:p1", "workspace_id": "ws-z",
                                 "agent": "claude", "agent_status": "working"})
        self._write_agents(self.alpha_work, {
            "loc1": {"purpose": "code", "kind": "pi", "backend": "gpu-a"},
            "cld1": {"purpose": "rev", "kind": "claude", "backend": "example-cloud"},
            "cld2": {"purpose": "rev", "kind": "claude", "backend": "example-cloud"},
            "far1": {"purpose": "rev", "kind": "claude", "backend": "example-cloud"},
        })
        store = policy.PolicyStore(self.cfg / "agent-fleet" / "fleets" / "alpha")
        store.hang_watch_path().write_text(yamlio.dump_yaml({"captain-alpha": ["far1"]}), encoding="utf-8")
        code, out, err = self.run_usage()
        self.assertEqual(code, 0, err)
        data = yamlio.plain(yamlio.load_yaml(self._tmp_yaml(out)))
        cloud = next(item for item in data["backends"] if item["name"] == "example-cloud")
        alpha = next(f for f in cloud["fleets"] if f["fleet"] == "alpha")
        self.assertEqual(alpha["working"], 2)
        self.assertEqual(data["unassigned"], {"total": 1, "working": 1})

    def _kind_registry(self) -> None:
        """Give example-cloud the claude kind, so a claude seat with no entry is counted on it."""
        data = yamlio.load_mapping(self.reg_path)
        data["backends"][2]["kinds"] = ["claude"]
        self.reg_path.write_text(yamlio.dump_yaml(yamlio.plain(data)), encoding="utf-8")

    def _usage_data(self) -> dict:
        code, out, err = self.run_usage()
        self.assertEqual(code, 0, err)
        return yamlio.plain(yamlio.load_yaml(self._tmp_yaml(out)))

    def _live(self, name: str, pane: str, status: str = "working") -> None:
        self.live_agents.append({"name": name, "pane_id": pane, "workspace_id": pane.split(":")[0],
                                 "agent": "claude", "agent_status": status})

    def test_seat_with_no_entry_is_counted_by_kind_with_its_workspace_fleet(self) -> None:
        # R-FLEET-220: free1 is in beta's scope; temp1 sits beside alpha's captain outside every scope.
        self._kind_registry()
        self._live("captain-alpha", "ws-c:p1", "idle")
        self._live("temp1", "ws-c:p2")
        data = self._usage_data()
        cloud = next(item for item in data["backends"] if item["name"] == "example-cloud")
        fleets = {f["fleet"]: f for f in cloud["fleets"]}
        self.assertEqual((fleets["alpha"]["live"], fleets["alpha"]["working"]), (3, 2))
        self.assertEqual((fleets["beta"]["live"], fleets["beta"]["working"]), (2, 2))
        self.assertNotIn("unassigned", data)
        self.assertNotIn("unattributed", data)

    def test_seat_with_no_fleet_is_listed_unattributed_and_not_counted(self) -> None:
        self._kind_registry()
        self._live("stray", "ws-z:p1")
        self._live("captain-alpha", "ws-m:p1", "idle")
        self._live("captain-beta", "ws-m:p2", "idle")
        self._live("mixed", "ws-m:p3")
        data = self._usage_data()
        self.assertEqual(data["unattributed"], ["stray", "mixed"])
        cloud = next(item for item in data["backends"] if item["name"] == "example-cloud")
        self.assertEqual({f["fleet"]: f["live"] for f in cloud["fleets"]}, {"alpha": 2, "beta": 2})

    def test_unreadable_agents_map_places_no_seat_and_warns(self) -> None:
        self._kind_registry()
        self._live("captain-alpha", "ws-c:p1", "idle")
        self._live("temp1", "ws-c:p2")
        (self.beta_work / "agents" / "fleet-config.yaml").write_text("agents: [broken\n", encoding="utf-8")
        data = self._usage_data()
        cloud = next(item for item in data["backends"] if item["name"] == "example-cloud")
        alpha = next(f for f in cloud["fleets"] if f["fleet"] == "alpha")
        self.assertEqual(alpha["live"], 2)
        self.assertTrue(any("seats with no entry were not placed" in item for item in data["warnings"]),
                        data.get("warnings"))
        self.assertNotIn("unattributed", data)

    def test_temporary_agent_record_moves_a_seat_to_its_fleet(self) -> None:
        # R-FLEET-221: free1 sits in beta's worker workspace, but alpha's captain recorded it.
        self._kind_registry()
        path = lib("temp_agents").record_path(self.env, self.home)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(yamlio.dump_yaml({"seats": [{"fleet": "alpha", "agent": "free1", "pane": "ws-b:p2",
                                                     "started_at": "2026-12-14T11:00:00Z"}]}), encoding="utf-8")
        data = self._usage_data()
        cloud = next(item for item in data["backends"] if item["name"] == "example-cloud")
        self.assertEqual({f["fleet"]: f["live"] for f in cloud["fleets"]}, {"alpha": 3, "beta": 1})
        stale = {"fleet": "beta", "agent": "gone", "pane": "ws-b:p9", "started_at": "2026-12-14T11:00:00Z"}
        rows = yamlio.plain(yamlio.load_mapping(path))["seats"]
        path.write_text(yamlio.dump_yaml({"seats": [*rows, stale]}), encoding="utf-8")
        before = path.read_text(encoding="utf-8")
        self._usage_data()
        self.assertEqual(path.read_text(encoding="utf-8"), before)

    def _tmp_yaml(self, text: str) -> Path:
        path = self.home / "out.yaml"
        path.write_text(text, encoding="utf-8")
        return path


class CustomRegistryUsageTests(CustomRegistryCase):
    def test_usage_counts_real_herdr_fields_reads_the_policy_registry_and_counts_actionable_tasks(self) -> None:
        # Finding 6: `usage --fleet alpha` resolves policy's backends.registry (custom_reg), not default path.
        code, out, err = self.backends_cli("usage", "--fleet", "alpha")
        self.assertEqual(code, 0, err)
        tmp_out = self.home / "usage.yaml"
        tmp_out.write_text(out, encoding="utf-8")
        data = yamlio.plain(yamlio.load_yaml(tmp_out))
        cloud = next(item for item in data["backends"] if item["name"] == "example-cloud")
        # Finding 1: agent_status == "working" is counted as 1 working, spare 5.
        self.assertEqual(cloud["working"], 1)
        self.assertEqual(cloud["spare"], 5)
        alpha = cloud["fleets"][0]
        self.assertEqual(alpha["working"], 1)
        self.assertEqual(alpha["spare"], 3)
        # Finding 7: only t1 is actionable (assignee kind agent) + pending + unblocked.
        self.assertEqual(alpha["ready_tasks"], 1)

        # Finding 6 also applies to list without parent --fleet when single fleet configures backends.registry.
        code, out, err = self.backends_cli("list")
        self.assertEqual(code, 0, err)
        self.assertIn("example-cloud", out)


if __name__ == "__main__":
    unittest.main()
