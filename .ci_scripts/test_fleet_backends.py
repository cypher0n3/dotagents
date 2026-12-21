#!/usr/bin/env python3
"""Tests for the local/cloud backend registry schema and the fleet_backends.py CLI tool."""

from __future__ import annotations

import copy
import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from agent_fleet_test_support import NO_XDG_ENV, SKILL, call_main, lib
from backends_test_support import CustomRegistryCase
from scratch_env import make_temp_dir

backends = lib("backends")
errors = lib("errors")
fleet_backends = lib("fleet_backends")
herdr = lib("herdr")
policy = lib("policy")
policy_cli = lib("policy_cli")
yamlio = lib("yamlio")

EXAMPLE = SKILL / "references" / "backend-registry-example.yaml"
NOW = datetime(2026, 12, 14, 12, 0, tzinfo=timezone.utc)


def local_entry(**changes: object) -> dict:
    item: dict = {
        "name": "gpu-a",
        "type": "local",
        "endpoint": "http://gpu-server-a.example:8080",
        "models": ["m1"],
        "lanes": 4,
        "status": "available",
        "load": {"kind": "prometheus", "path": "/metrics", "metric": "llamacpp:requests_processing"},
        "lane_limits": [{"holder": "alpha", "lanes": 2, "ruling": "example-log:1"}],
    }
    item.update(changes)
    return item


def cloud_entry(**changes: object) -> dict:
    item: dict = {
        "name": "example-cloud",
        "type": "cloud",
        "lanes": 6,
        "status": "available",
        "notes": "Best for long reviews.",
        "lane_limits": [
            {"holder": "alpha", "lanes": 4, "ruling": "example-log:2"},
            {"holder": "beta", "lanes": 2, "ruling": "example-log:2"},
        ],
    }
    item.update(changes)
    return item


class LocalAndCloudSchemaTests(unittest.TestCase):
    def test_public_example_covers_local_and_cloud_and_is_valid(self) -> None:
        data = yamlio.plain(yamlio.load_yaml(EXAMPLE))
        self.assertEqual(backends.registry_errors(data), [])
        types = {entry["type"] for entry in data["backends"]}
        self.assertEqual(types, {"local", "cloud"})

    def test_required_and_refused_keys_by_type_and_notes_length(self) -> None:
        self.assertEqual(backends.registry_errors({"backends": [local_entry(), cloud_entry()]}), [])
        bad = {
            "missing type": {"backends": [{k: v for k, v in local_entry().items() if k != "type"}]},
            "bad type": {"backends": [local_entry(type="hybrid")]},
            "local missing endpoint": {"backends": [{k: v for k, v in local_entry().items() if k != "endpoint"}]},
            "local missing models": {"backends": [{k: v for k, v in local_entry().items() if k != "models"}]},
            "local empty models": {"backends": [local_entry(models=[])]},
            "cloud with endpoint": {"backends": [cloud_entry(endpoint="https://api.example")]},
            "cloud with models": {"backends": [cloud_entry(models=["m1"])]},
            "cloud with load": {"backends": [cloud_entry(load={"kind": "ollama_ps", "path": "/api/ps"})]},
            "notes over 500 chars": {"backends": [cloud_entry(notes="x" * 501)]},
        }
        for label, data in bad.items():
            with self.subTest(label):
                self.assertTrue(backends.registry_errors(data), f"expected error for {label}")
        self.assertEqual(backends.registry_errors({"backends": [cloud_entry(notes="x" * 500)]}), [])

    def test_default_registry_path_is_host_shared(self) -> None:
        env = {"XDG_CONFIG_HOME": "/cfg"}
        self.assertEqual(backends.registry_path({}, env), Path("/cfg/agent-fleet/backends.yaml"))
        self.assertEqual(backends.registry_path({"backends": {"registry": "/etc/b.yaml"}}, env), Path("/etc/b.yaml"))


class PolicyBackendsRemovedTests(unittest.TestCase):
    def test_fleet_monitor_policy_has_no_backends_subcommand(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            env = {"XDG_CONFIG_HOME": str(home / "cfg"), "FLEET_MONITOR_FLEET": "alpha"}
            code, _, err = call_main(
                policy_cli.main,
                ["backends", "show"],
                lambda out, err: policy_cli.Io(env=env, home=home, now=lambda: NOW, out=out, err=err),
            )
            self.assertNotEqual(code, 0)
            self.assertIn("invalid choice", err)


class FleetBackendsCliTests(unittest.TestCase):
    def setUp(self) -> None:
        self.home = make_temp_dir(self)
        self.cfg = self.home / "cfg"
        self.state = self.home / "state"
        self.env: dict[str, str] = {
            "XDG_CONFIG_HOME": str(self.cfg),
            "XDG_STATE_HOME": str(self.state),
        }
        self.registry_file = self.cfg / "agent-fleet" / "backends.yaml"
        self.work_alpha = self.home / "alpha_work"
        self.work_alpha.mkdir()
        self._write_fleet("alpha", self.work_alpha, quartermaster="coord")
        self.panes: dict[str, str] = {"coord": "%10", "captain-a": "%20"}

    def _write_fleet(self, fleet: str, work_area: Path, quartermaster: str | None = None) -> None:
        data = copy.deepcopy(policy.DEFAULT_POLICY)
        captain = policy.new_captain("work_area", str(work_area), NO_XDG_ENV)
        captain["name"] = f"captain-{fleet}"
        if quartermaster:
            captain["quartermaster"] = quartermaster
            captain["quartermaster_inbox"] = str(self.home / "coord_inbox")
        data["captains"] = [captain]
        store = policy.PolicyStore(self.cfg / "agent-fleet" / "fleets" / fleet)
        store.directory.mkdir(parents=True, exist_ok=True)
        store.policy_path.write_text(yamlio.dump_yaml(data), encoding="utf-8")

    def _herdr_run(self, argv: list[str]) -> str:
        if argv[:2] == ["agent", "list"]:
            agents = [{"name": name, "pane_id": pane} for name, pane in self.panes.items()]
            return json.dumps({"result": {"agents": agents}})
        if argv[:2] == ["agent", "get"]:
            name = argv[2]
            if name in self.panes:
                return f'{{"result": {{"agent": {{"name": "{name}", "pane_id": "{self.panes[name]}"}}}}}}\n'
            raise herdr.HerdrUnavailable("not found")
        raise herdr.HerdrUnavailable("unexpected")

    def run_cli(self, *argv: str, env_extra: dict[str, str] | None = None) -> tuple[int, str, str]:
        env = {**self.env, **(env_extra or {})}
        return call_main(
            fleet_backends.main,
            list(argv),
            lambda out, err: fleet_backends.Io(
                env=env,
                home=self.home,
                now=lambda: NOW,
                out=out,
                err=err,
                herdr_run=self._herdr_run,
            ),
        )

    def test_add_list_show_set_unset_and_comments_preserved(self) -> None:
        code, _, err = self.run_cli(
            "add", "gpu-a", "--type", "local", "--lanes", "4",
            "--endpoint", "http://gpu-a.example:8080", "--model", "m1",
        )
        self.assertEqual(code, 0, err)
        # Prepend a comment to verify comment preservation on subsequent edits.
        original = "# host backends\n" + self.registry_file.read_text(encoding="utf-8")
        self.registry_file.write_text(original, encoding="utf-8")

        code, _, err = self.run_cli(
            "add", "example-cloud", "--type", "cloud", "--lanes", "6",
            "--notes", "Best for long reviews.",
        )
        self.assertEqual(code, 0, err)
        self.assertTrue(self.registry_file.read_text(encoding="utf-8").startswith("# host backends\n"))

        # Duplicate add is refused and names `set`.
        code, _, err = self.run_cli("add", "example-cloud", "--type", "cloud", "--lanes", "4")
        self.assertEqual(code, 1)
        self.assertIn("set", err)

        # List with and without --type.
        code, out, err = self.run_cli("list")
        self.assertEqual(code, 0, err)
        self.assertIn("gpu-a", out)
        self.assertIn("example-cloud", out)
        self.assertEqual(out.splitlines()[-1], "Summary: 2 backends listed")
        self.assertEqual(self.run_cli("list", "--all")[1], out)
        code, out, _ = self.run_cli("list", "--type", "cloud")
        self.assertEqual(code, 0)
        self.assertNotIn("gpu-a", out)
        self.assertIn("example-cloud", out)

        # Show known and unknown.
        code, out, _ = self.run_cli("show", "example-cloud")
        self.assertEqual(code, 0)
        self.assertIn("Best for long reviews.", out)
        code, _, err = self.run_cli("show", "missing")
        self.assertEqual(code, 1)
        self.assertIn("gpu-a", err)
        self.assertIn("example-cloud", err)

        # Set scalar, models, load, and unset.
        self.assertEqual(self.run_cli("set", "gpu-a", "status", "reserved")[0], 0)
        self.assertEqual(self.run_cli("set", "gpu-a", "models", "--model", "m2", "--model", "m3")[0], 0)
        self.assertEqual(
            self.run_cli("set", "gpu-a", "load", "--kind", "prometheus", "--path", "/metrics", "--metric", "req")[0],
            0,
        )
        self.assertEqual(self.run_cli("unset", "gpu-a", "load")[0], 0)
        self.assertEqual(self.run_cli("unset", "example-cloud", "notes")[0], 0)

        # Event log recorded mutations without leaking endpoints.
        log_path = self.state / "fleet-monitor" / "alpha" / "event_log.yaml"
        log_text = log_path.read_text(encoding="utf-8")
        self.assertIn("gpu-a", log_text)
        self.assertNotIn("gpu-a.example", log_text)

    def test_add_and_set_cloud_kinds_and_refuse_them_on_local(self) -> None:
        code, _, err = self.run_cli(
            "add", "example-cloud", "--type", "cloud", "--lanes", "6", "--kind", "claude", "--kind", "codex",
        )
        self.assertEqual(code, 0, err)
        self.assertEqual(backends.load_registry(self.registry_file)[0]["kinds"], ["claude", "codex"])
        code, _, err = self.run_cli("set", "example-cloud", "kinds", "--kind", "grok")
        self.assertEqual(code, 0, err)
        self.assertEqual(backends.load_registry(self.registry_file)[0]["kinds"], ["grok"])
        log_path = self.state / "fleet-monitor" / "alpha" / "event_log.yaml"
        self.assertIn("BACKEND-SET example-cloud kinds", log_path.read_text(encoding="utf-8"))

        code, _, err = self.run_cli("set", "example-cloud", "kinds")
        self.assertEqual(code, 1)
        self.assertIn("--kind", err)

        code, _, err = self.run_cli(
            "add", "gpu-a", "--type", "local", "--lanes", "4",
            "--endpoint", "http://gpu-a.example:8080", "--model", "m1", "--kind", "claude",
        )
        self.assertEqual(code, 1)
        self.assertIn("kinds: not allowed for local backends", err)
        self.assertEqual(
            self.run_cli(
                "add", "gpu-a", "--type", "local", "--lanes", "4",
                "--endpoint", "http://gpu-a.example:8080", "--model", "m1",
            )[0],
            0,
        )
        before = self.registry_file.read_text(encoding="utf-8")
        code, _, err = self.run_cli("set", "gpu-a", "kinds", "--kind", "claude")
        self.assertEqual(code, 1)
        self.assertIn("kinds: not allowed for local backends", err)
        self.assertEqual(self.registry_file.read_text(encoding="utf-8"), before)

    def test_set_load_takes_exactly_one_kind(self) -> None:
        self.assertEqual(
            self.run_cli(
                "add", "gpu-a", "--type", "local", "--lanes", "4",
                "--endpoint", "http://gpu-a.example:8080", "--model", "m1",
            )[0],
            0,
        )
        code, _, err = self.run_cli(
            "set", "gpu-a", "load", "--kind", "prometheus", "--kind", "ollama_ps", "--path", "/metrics",
        )
        self.assertEqual(code, 1)
        self.assertIn("exactly one --kind", err)

    def test_invalid_change_leaves_file_untouched(self) -> None:
        self.assertEqual(
            self.run_cli("add", "example-cloud", "--type", "cloud", "--lanes", "6")[0],
            0,
        )
        before = self.registry_file.read_text(encoding="utf-8")
        code, _, _ = self.run_cli("set", "example-cloud", "status", "broken")
        self.assertEqual(code, 1)
        self.assertEqual(self.registry_file.read_text(encoding="utf-8"), before)
        code, _, _ = self.run_cli("set", "example-cloud", "notes", "x" * 501)
        self.assertEqual(code, 1)
        self.assertEqual(self.registry_file.read_text(encoding="utf-8"), before)

    def test_limit_set_move_and_remove(self) -> None:
        self.assertEqual(self.run_cli("add", "example-cloud", "--type", "cloud", "--lanes", "6")[0], 0)
        self.assertEqual(self.run_cli("limit", "example-cloud", "alpha", "4", "--ruling", "log:1")[0], 0)
        self.assertEqual(self.run_cli("limit", "example-cloud", "beta", "2", "--ruling", "log:1")[0], 0)

        # Move 2 from alpha to beta atomically, keeping total 6.
        code, _, err = self.run_cli(
            "limit", "example-cloud", "--move", "2", "--from", "alpha", "--to", "beta", "--ruling", "log:2",
        )
        self.assertEqual(code, 0, err)
        data = backends.load_registry(self.registry_file)[0]
        limits = {item["holder"]: item["lanes"] for item in data["lane_limits"]}
        self.assertEqual(limits, {"alpha": 2, "beta": 4})

        # Moving more than available fails and leaves file untouched.
        before = self.registry_file.read_text(encoding="utf-8")
        code, _, _ = self.run_cli(
            "limit", "example-cloud", "--move", "5", "--from", "alpha", "--to", "beta", "--ruling", "log:3",
        )
        self.assertEqual(code, 1)
        self.assertEqual(self.registry_file.read_text(encoding="utf-8"), before)

        # Remove beta limit.
        self.assertEqual(self.run_cli("limit", "example-cloud", "beta", "--remove")[0], 0)
        data = backends.load_registry(self.registry_file)[0]
        self.assertEqual([item["holder"] for item in data["lane_limits"]], ["alpha"])

    def test_remove_refuses_when_agent_entry_names_backend_and_validate_cross_checks(self) -> None:
        self.assertEqual(self.run_cli("add", "example-cloud", "--type", "cloud", "--lanes", "6")[0], 0)
        (self.work_alpha / "agents").mkdir(exist_ok=True)
        (self.work_alpha / "agents" / "fleet-config.yaml").write_text(
            yamlio.dump_yaml({"agents": {"coder": {"purpose": "code", "kind": "pi", "backend": "example-cloud"}}}),
            encoding="utf-8",
        )
        self.assertEqual(self.run_cli("validate")[0], 0)
        code, _, err = self.run_cli("remove", "example-cloud")
        self.assertEqual(code, 1)
        self.assertIn("coder", err)

        # Unknown backend in agent entry fails validate.
        (self.work_alpha / "agents").mkdir(exist_ok=True)
        (self.work_alpha / "agents" / "fleet-config.yaml").write_text(
            yamlio.dump_yaml({"agents": {"coder": {"purpose": "code", "kind": "pi", "backend": "ghost"}}}),
            encoding="utf-8",
        )
        code, _, err = self.run_cli("validate")
        self.assertEqual(code, 1)
        self.assertIn("ghost", err)

        # Once unreferenced, remove succeeds.
        code, _, err = self.run_cli("remove", "example-cloud")
        self.assertEqual(code, 0, err)
        self.assertEqual(backends.load_registry(self.registry_file), [])

    def test_caller_guard_and_ruling_requirements(self) -> None:
        self.assertEqual(self.run_cli("add", "example-cloud", "--type", "cloud", "--lanes", "6")[0], 0)
        # Non-quartermaster pane can read, but cannot write.
        self.assertEqual(self.run_cli("list", env_extra={"HERDR_PANE_ID": "%20"})[0], 0)
        code, _, err = self.run_cli("set", "example-cloud", "status", "away", env_extra={"HERDR_PANE_ID": "%20"})
        self.assertEqual(code, 1)
        self.assertIn("coord", err)

        # Quartermaster pane can change status and notes without --ruling.
        self.assertEqual(
            self.run_cli("set", "example-cloud", "status", "away", env_extra={"HERDR_PANE_ID": "%10"})[0],
            0,
        )
        self.assertEqual(
            self.run_cli("set", "example-cloud", "notes", "Updated", env_extra={"HERDR_PANE_ID": "%10"})[0],
            0,
        )
        # Quartermaster needs --ruling for add, set lanes, and remove.
        code, _, err = self.run_cli(
            "add", "cloud-b", "--type", "cloud", "--lanes", "2", env_extra={"HERDR_PANE_ID": "%10"},
        )
        self.assertEqual(code, 1)
        self.assertIn("--ruling", err)
        self.assertEqual(
            self.run_cli(
                "add", "cloud-b", "--type", "cloud", "--lanes", "2", "--ruling", "log:5",
                env_extra={"HERDR_PANE_ID": "%10"},
            )[0],
            0,
        )
        code, _, err = self.run_cli("set", "cloud-b", "lanes", "4", env_extra={"HERDR_PANE_ID": "%10"})
        self.assertEqual(code, 1)
        self.assertIn("--ruling", err)
        self.assertEqual(
            self.run_cli("set", "cloud-b", "lanes", "4", "--ruling", "log:6", env_extra={"HERDR_PANE_ID": "%10"})[0],
            0,
        )
        code, _, err = self.run_cli("remove", "cloud-b", env_extra={"HERDR_PANE_ID": "%10"})
        self.assertEqual(code, 1)
        self.assertIn("--ruling", err)
        self.assertEqual(
            self.run_cli("remove", "cloud-b", "--ruling", "log:7", env_extra={"HERDR_PANE_ID": "%10"})[0],
            0,
        )


class CustomRegistryGuardTests(CustomRegistryCase):
    def test_non_operator_needs_a_ruling_for_endpoint_models_type_and_load(self) -> None:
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
            ("set", "example-cloud", "kinds", "--kind", "claude"),
            ("unset", "gpu-a", "load"),
            ("set", "example-cloud", "type", "cloud"),
        ):
            with self.subTest(argv=argv):
                code, _, err = self.backends_cli(*argv, pane=pane)
                self.assertEqual(code, 1, f"expected ruling refusal for {argv}")
                self.assertIn("--ruling", err)
        # With --ruling, quartermaster-role caller is allowed.
        code, _, err = self.backends_cli(
            "set", "gpu-a", "endpoint", "http://other.example:8080", "--ruling", "log:9", pane=pane,
        )
        self.assertEqual(code, 0, err)
        code, _, err = self.backends_cli("unset", "gpu-a", "load", "--ruling", "log:10", pane=pane)
        self.assertEqual(code, 0, err)

    def test_limit_refuses_a_sum_above_the_backend_lanes(self) -> None:
        # example-cloud has lanes: 6, alpha has 4; setting alpha to 7 or beta to 3 must fail.
        before = self.custom_reg.read_text(encoding="utf-8")
        code, _, err = self.backends_cli("limit", "example-cloud", "alpha", "7", "--ruling", "log:9")
        self.assertEqual(code, 1)
        self.assertIn("lanes", err)
        self.assertEqual(self.custom_reg.read_text(encoding="utf-8"), before)
        code, _, err = self.backends_cli("limit", "example-cloud", "beta", "3", "--ruling", "log:9")
        self.assertEqual(code, 1)
        self.assertIn("lanes", err)
        self.assertEqual(self.custom_reg.read_text(encoding="utf-8"), before)
        # Setting beta to 2 (4 + 2 = 6 <= 6) succeeds.
        code, _, err = self.backends_cli("limit", "example-cloud", "beta", "2", "--ruling", "log:9")
        self.assertEqual(code, 0, err)

    def test_remove_refuses_when_a_configured_fleet_policy_is_invalid(self) -> None:
        beta_policy = self.cfg / "agent-fleet" / "fleets" / "beta" / "policy.yaml"
        beta_policy.parent.mkdir(parents=True, exist_ok=True)
        beta_policy.write_text("captains: []\n", encoding="utf-8")
        before = self.custom_reg.read_text(encoding="utf-8")
        code, _, err = self.backends_cli("remove", "gpu-a")
        self.assertEqual(code, 1)
        self.assertIn("beta", err)
        self.assertEqual(self.custom_reg.read_text(encoding="utf-8"), before)


if __name__ == "__main__":
    unittest.main()
