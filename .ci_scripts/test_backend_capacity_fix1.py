#!/usr/bin/env python3
"""Red-then-green regression tests for Fix Round 1 (all 11 findings from review + tester)."""

from __future__ import annotations

import copy
import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from agent_fleet_test_support import NO_XDG_ENV, SKILL, agent, call_main, lib
from test_agent_fleet_budget import base_policy, pool_entry
from test_agent_fleet_daemon import DaemonCase

REPO = SKILL.parents[1]

agent_live = lib("agent_live")
backend_usage = lib("backend_usage")
backends = lib("backends")
fleet_agents = lib("fleet_agents")
fleet_backends = lib("fleet_backends")
herdr = lib("herdr")
policy = lib("policy")
policy_cli = lib("policy_cli")
yamlio = lib("yamlio")

NOW = datetime(2026, 12, 14, 14, 0, tzinfo=timezone.utc)


class Fix1UsageAndOpsTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name)
        self.cfg = self.home / "cfg"
        self.state = self.home / "state"
        self.env = {
            "XDG_CONFIG_HOME": str(self.cfg),
            "XDG_STATE_HOME": str(self.state),
            "HOME": str(self.home),
        }
        self.alpha_work = self.home / "alpha"
        self.alpha_work.mkdir()
        self.custom_reg = self.home / "custom" / "backends.yaml"
        self.custom_reg.parent.mkdir(parents=True)
        self.custom_reg.write_text(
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
                        "name": "example-cloud",
                        "type": "cloud",
                        "lanes": 6,
                        "status": "available",
                        "lane_limits": [{"holder": "alpha", "lanes": 4, "ruling": "log:1"}],
                    },
                ]
            }),
            encoding="utf-8",
        )
        self._write_fleet("alpha", self.alpha_work, "ws-a", registry=str(self.custom_reg))
        (self.alpha_work / "agents").mkdir(parents=True, exist_ok=True)
        (self.alpha_work / "agents" / "fleet-config.yaml").write_text(
            yamlio.dump_yaml({
                "agents": {
                    "coder": {"purpose": "code", "kind": "claude", "backend": "example-cloud"},
                }
            }),
            encoding="utf-8",
        )
        todos_path = self.alpha_work / "agents" / "_data" / "todos.yaml"
        todos_path.parent.mkdir(parents=True, exist_ok=True)
        todos_path.write_text(
            yamlio.dump_yaml({
                "todos": [
                    {"id": "t1", "status": "pending", "assignee": {"kind": "agent", "name": "coder"}},
                    {"id": "t2", "status": "pending"},  # unassigned pool card -> NOT actionable
                    {"id": "t3", "status": "pending", "assignee": {"kind": "human", "name": "op"}},
                    {"id": "t4", "status": "in_progress", "assignee": {"kind": "agent", "name": "coder"}},
                ]
            }),
            encoding="utf-8",
        )
        self.panes = {"captain-alpha": "ws-a:p0"}
        # Real herdr agent list payload uses `agent` and `agent_status` (NOT `kind`/`status`).
        self.live_agents = [
            {
                "name": "coder",
                "pane_id": "ws-a:p1",
                "workspace_id": "ws-a",
                "agent": "claude",
                "agent_status": "working",
            },
        ]

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _write_fleet(self, fleet: str, work_area: Path, ws: str, registry: str | None = None) -> Path:
        data = base_policy(pool_entry())
        data["work"].pop("todos", None)
        captain = policy.new_captain("work_area", str(work_area), NO_XDG_ENV)
        captain["name"] = f"captain-{fleet}"
        captain["workspace_id"] = ws
        captain["worker_workspace_id"] = ws
        data["captains"] = [captain]
        if registry is not None:
            data["backends"] = {"registry": registry}
        path = self.cfg / "agent-fleet" / "fleets" / fleet / "policy.yaml"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(yamlio.dump_yaml(data), encoding="utf-8")
        return path

    def _herdr_run(self, argv: list[str]) -> str:
        if argv[:2] == ["agent", "list"]:
            return json.dumps({"result": {"agents": self.live_agents}})
        if argv[:2] == ["agent", "get"]:
            name = argv[2]
            if name in self.panes:
                return json.dumps({"result": {"agent": {"name": name, "pane_id": self.panes[name]}}})
            raise herdr.HerdrUnavailable("not found")
        raise herdr.HerdrUnavailable("unexpected")

    def _backends_cli(self, *argv: str, pane: str | None = None) -> tuple[int, str, str]:
        env = {**self.env, **({"HERDR_PANE_ID": pane} if pane is not None else {})}
        return call_main(
            fleet_backends.main,
            list(argv),
            lambda out, err: fleet_backends.Io(
                env=env, home=self.home, now=lambda: NOW, out=out, err=err,
                herdr_run=self._herdr_run, fetch=lambda _u, _t: b"req 1\n",
            ),
        )

    def test_finding_1_6_7_usage_uses_real_herdr_fields_policy_registry_and_actionable_ready_tasks(self) -> None:
        # Finding 6: `usage --fleet alpha` resolves policy's backends.registry (custom_reg), not default path.
        code, out, err = self._backends_cli("usage", "--fleet", "alpha")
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
        code, out, err = self._backends_cli("list")
        self.assertEqual(code, 0, err)
        self.assertIn("example-cloud", out)

    def test_finding_3_non_operator_needs_ruling_for_endpoint_models_type_load_and_unset_load(self) -> None:
        pane = "ws-a:p0"
        self.live_agents.append({"name": "quartermaster-alpha", "pane_id": pane})
        policy_path = self.cfg / "agent-fleet" / "fleets" / "alpha" / "policy.yaml"
        configured = yamlio.plain(yamlio.load_yaml(policy_path))
        configured["quartermaster"] = {
            "name": "quartermaster-alpha", "inbox": str(self.home / "quartermaster-inbox"),
            "operator_inbox": str(self.home / "operator-inbox"), "urgent_push": [],
            "hygiene": {"branch_cap": 20, "worktree_cap": 20},
        }
        policy_path.write_text(yamlio.dump_yaml(configured), encoding="utf-8")
        for argv in (
            ("set", "gpu-a", "endpoint", "http://other.example:8080"),
            ("set", "gpu-a", "models", "--model", "m2"),
            ("set", "gpu-a", "load", "--kind", "ollama_ps", "--path", "/api/ps"),
            ("unset", "gpu-a", "load"),
            ("set", "example-cloud", "type", "cloud"),
        ):
            with self.subTest(argv=argv):
                code, _, err = self._backends_cli(*argv, pane=pane)
                self.assertEqual(code, 1, f"expected ruling refusal for {argv}")
                self.assertIn("--ruling", err)
        # With --ruling, quartermaster-role caller is allowed.
        code, _, err = self._backends_cli(
            "set", "gpu-a", "endpoint", "http://other.example:8080", "--ruling", "log:9", pane=pane,
        )
        self.assertEqual(code, 0, err)
        code, _, err = self._backends_cli("unset", "gpu-a", "load", "--ruling", "log:10", pane=pane)
        self.assertEqual(code, 0, err)

    def test_finding_4_limit_set_refuses_sum_above_backend_lanes(self) -> None:
        # example-cloud has lanes: 6, alpha has 4; setting alpha to 7 or beta to 3 must fail.
        before = self.custom_reg.read_text(encoding="utf-8")
        code, _, err = self._backends_cli("limit", "example-cloud", "alpha", "7", "--ruling", "log:9")
        self.assertEqual(code, 1)
        self.assertIn("lanes", err)
        self.assertEqual(self.custom_reg.read_text(encoding="utf-8"), before)
        code, _, err = self._backends_cli("limit", "example-cloud", "beta", "3", "--ruling", "log:9")
        self.assertEqual(code, 1)
        self.assertIn("lanes", err)
        self.assertEqual(self.custom_reg.read_text(encoding="utf-8"), before)
        # Setting beta to 2 (4 + 2 = 6 <= 6) succeeds.
        code, _, err = self._backends_cli("limit", "example-cloud", "beta", "2", "--ruling", "log:9")
        self.assertEqual(code, 0, err)

    def test_finding_8_remove_refuses_when_a_configured_fleet_policy_is_invalid(self) -> None:
        beta_policy = self.cfg / "agent-fleet" / "fleets" / "beta" / "policy.yaml"
        beta_policy.parent.mkdir(parents=True, exist_ok=True)
        beta_policy.write_text("captains: []\n", encoding="utf-8")
        before = self.custom_reg.read_text(encoding="utf-8")
        code, _, err = self._backends_cli("remove", "gpu-a")
        self.assertEqual(code, 1)
        self.assertIn("beta", err)
        self.assertEqual(self.custom_reg.read_text(encoding="utf-8"), before)

    def test_finding_9_policy_set_refuses_operator_only_budget_keys_from_pane(self) -> None:
        pane = "ws-a:p0"
        for key, value in (
            ("budget.pools.0.allowance.reserve_percent", "40"),
            ("budget.pools.0.allowance.reset_eve_hours", "4"),
            ("budget.pools.0.allowance.cheap_models.0.model", "tiny"),
            ("budget.pools.0.money", "true"),
        ):
            with self.subTest(key=key):
                env = {**self.env, "HERDR_PANE_ID": pane}
                code, _, err = call_main(
                    policy_cli.main,
                    ["--fleet", "alpha", "set", key, value],
                    lambda out, err, e=env: policy_cli.Io(
                        env=e, home=self.home, now=lambda: NOW, out=out, err=err,
                        cwd=self.home, herdr_run=self._herdr_run,
                    ),
                )
                self.assertEqual(code, 1, f"expected operator-only refusal for {key}")
                self.assertIn("operator", err.lower())
        # Operator (outside herdr, no HERDR_PANE_ID) is still allowed.
        code, _, err = call_main(
            policy_cli.main,
            ["--fleet", "alpha", "set", "budget.pools.0.allowance.reserve_percent", "40"],
            lambda out, err: policy_cli.Io(
                env=self.env, home=self.home, now=lambda: NOW, out=out, err=err,
                cwd=self.home, herdr_run=self._herdr_run,
            ),
        )
        self.assertEqual(code, 0, err)


class Fix1AllUnassignedWakeTests(DaemonCase):
    def test_finding_2_all_unassigned_fleet_still_gets_backends_section(self) -> None:
        self.board([])
        self.policy["prompting"]["cooldown_seconds"] = 0
        self.write_policy()
        (self.root / "agents").mkdir(parents=True, exist_ok=True)
        (self.root / "agents" / "fleet-config.yaml").write_text(
            yamlio.dump_yaml({"agents": {"coder": {"purpose": "code", "kind": "pi"}}}),
            encoding="utf-8",
        )
        self.world.agents = [agent("w1:p1", "captain", status="idle"), agent("w1:p2", "coder", status="working")]
        self.world.tails["w1:p2"] = "busy\n"
        self.run_ticks()
        text = self.wake_text()
        self.assertIn("  unassigned: agents 1 (1 working)\n", text)
        self.assertIn(lib("backends").WAKE_HEADING, text)
        self.assertNotIn("backend registry unreadable", text)


class Fix1AgentToolQuartermasterRoleTests(unittest.TestCase):
    def test_finding_5_fleet_agents_accepts_single_fleet_quartermaster_captain(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg = root / "cfg"
            data = copy.deepcopy(policy.DEFAULT_POLICY)
            captain_a = policy.new_captain("work_area", str(root), NO_XDG_ENV)
            captain_a["name"] = "captain-a"
            captain_a["worker_workspace_id"] = "ws-a"
            captain_b = policy.new_captain("work_area", str(root), NO_XDG_ENV)
            captain_b["name"] = "captain-b"
            captain_b["worker_workspace_id"] = "ws-b"
            data["captains"] = [captain_a, captain_b]
            data["quartermaster_captain"] = "captain-a"
            pol_path = cfg / "agent-fleet" / "fleets" / "alpha" / "policy.yaml"
            pol_path.parent.mkdir(parents=True)
            pol_path.write_text(yamlio.dump_yaml(data), encoding="utf-8")

            env = {"XDG_CONFIG_HOME": str(cfg), "HOME": str(root), "HERDR_PANE_ID": "ws-a:p0"}
            io = fleet_agents.Io(env=env, cwd=root, home=root, now=lambda: 1.0, out=None, err=None)
            entries = {
                "captain-a": {"purpose": "captain a", "kind": "pi"},
                "captain-b": {"purpose": "captain b", "kind": "pi"},
                "coder": {"purpose": "code", "kind": "pi", "captain": "captain-b"},
            }
            live = [
                herdr.Seat(pane="ws-a:p0", name="captain-a", kind="pi", state="idle", workspace="ws-a", session=""),
                herdr.Seat(pane="ws-b:p0", name="captain-b", kind="pi", state="idle", workspace="ws-b", session=""),
                herdr.Seat(pane="ws-b:p1", name="coder", kind="pi", state="idle", workspace="ws-b", session=""),
            ]
            target_coder = agent_live.Target(None, {}, "coder", entries["coder"], {}, root / "coder")
            target_captain_b = agent_live.Target(None, {}, "captain-b", entries["captain-b"], {}, root / "captain-b")
            # captain-a (single-fleet quartermaster) may act on coder (captain-b's worker) and on captain-b.
            self.assertEqual(agent_live.allow(io, target_coder, entries, live, "alpha", action="stop"), "captain-a")
            self.assertEqual(agent_live.allow(io, target_captain_b, entries, live, "alpha", action="stop"), "captain-a")


class Fix1OneFunctionAndRelayTests(unittest.TestCase):
    def test_finding_10_wake_and_usage_classify_local_vs_cloud_via_local_backend_only(self) -> None:
        called: list[str] = []
        orig = backends.local_backend

        def spy(entry: object, registry: object) -> str | None:
            called.append(str(entry.get("backend")) if isinstance(entry, dict) else "")
            return orig(entry, registry)

        reg = [
            {"name": "gpu-a", "type": "local", "endpoint": "http://gpu-a.example:8080", "models": ["m1"],
             "lanes": 4, "status": "available", "load": {"kind": "prometheus", "path": "/metrics", "metric": "req"}},
            {"name": "example-cloud", "type": "cloud", "lanes": 6, "status": "available"},
        ]
        orig_fn = backends.local_backend
        backends.local_backend = spy
        try:
            backends.section(
                backends.Reading({}, "alpha", reg, [], {"loc": "gpu-a", "cld": "example-cloud"}),
                lambda _u, _t: b"req 1\n",
                self.fail,
            )
            with tempfile.TemporaryDirectory() as tmp:
                reg_file = Path(tmp) / "backends.yaml"
                reg_file.write_text(yamlio.dump_yaml({"backends": reg}), encoding="utf-8")
                backend_usage.render_usage(
                    reg_file, {"XDG_CONFIG_HOME": tmp}, Path(tmp),
                    herdr=herdr.Herdr(lambda _a: json.dumps({"result": {"agents": []}})),
                    fetch=lambda _u, _t: b"req 1\n",
                    fleet_filter=None,
                )
        finally:
            backends.local_backend = orig_fn
        self.assertIn("gpu-a", called)
        self.assertIn("example-cloud", called)
        self.assertGreaterEqual(len(called), 4)

    def test_finding_11_cross_host_relay_is_removed_from_r_fleet_039_and_skill_docs(self) -> None:
        reqs = (REPO / "docs" / "specs" / "agent-fleet-requirements.md").read_text(encoding="utf-8")
        r039_start = reqs.index("### R-FLEET-039:")
        r040_start = reqs.index("### R-FLEET-040:")
        self.assertNotIn("cross-host relay", reqs[r039_start:r040_start].lower())
        interfaces = (SKILL / "references" / "quartermaster-interfaces.md").read_text(encoding="utf-8")
        self.assertNotIn("cross-host relay", interfaces.lower())
        skill_text = (SKILL / "SKILL.md").read_text(encoding="utf-8")
        self.assertNotIn("cross-host relay", skill_text.lower())


if __name__ == "__main__":
    unittest.main()
