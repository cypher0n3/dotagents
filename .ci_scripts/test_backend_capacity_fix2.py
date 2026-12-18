#!/usr/bin/env python3
"""Red-then-green regression tests for Fix Round 2 + Addendum (read vs write registry resolution + eventlog.Limits)."""

from __future__ import annotations

import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from agent_fleet_test_support import NO_XDG_ENV, call_main, lib
from test_agent_fleet_budget import base_policy, pool_entry

fleet_backends = lib("fleet_backends")
herdr = lib("herdr")
policy = lib("policy")
yamlio = lib("yamlio")

NOW = datetime(2026, 12, 14, 14, 30, tzinfo=timezone.utc)


class Fix2RegistryResolutionAndEventLogTests(unittest.TestCase):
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
        self.default_reg = self.cfg / "agent-fleet" / "backends.yaml"
        self.custom_reg = self.home / "custom" / "backends.yaml"
        self.alpha_work = self.home / "alpha"
        self.beta_work = self.home / "beta"
        self.alpha_work.mkdir()
        self.beta_work.mkdir()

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

    def _write_registry(self, path: Path, name: str) -> bytes:
        path.parent.mkdir(parents=True, exist_ok=True)
        text = yamlio.dump_yaml({
            "backends": [{"name": name, "type": "cloud", "lanes": 4, "status": "available"}]
        })
        path.write_text(text, encoding="utf-8")
        return path.read_bytes()

    def _herdr_run(self, argv: list[str]) -> str:
        if argv[:2] == ["agent", "list"]:
            return json.dumps({"result": {"agents": []}})
        raise herdr.HerdrUnavailable("unexpected")

    def _run(self, *argv: str) -> tuple[int, str, str]:
        return call_main(
            fleet_backends.main,
            list(argv),
            lambda out, err: fleet_backends.Io(
                env=self.env, home=self.home, now=lambda: NOW, out=out, err=err,
                herdr_run=self._herdr_run, fetch=lambda _u, _t: b"",
            ),
        )

    def _parse_yaml(self, text: str) -> dict:
        tmp = self.home / "parsed.yaml"
        tmp.write_text(text, encoding="utf-8")
        return yamlio.plain(yamlio.load_yaml(tmp))

    def test_differing_files_reads_succeed_with_paths_validate_fails_and_mutations_refuse(self) -> None:
        self._write_fleet("alpha", self.alpha_work, "ws-a", registry=str(self.custom_reg))
        self._write_fleet("beta", self.beta_work, "ws-b", registry=None)
        custom_before = self._write_registry(self.custom_reg, "cloud-a")
        default_before = self._write_registry(self.default_reg, "cloud-b")

        # `list` exits 0, shows both fleets' entries tagged with their path, leaves files untouched.
        code, out, err = self._run("list")
        self.assertEqual(code, 0, err)
        listed = self._parse_yaml(out)
        by_name = {item["name"]: item for item in listed["backends"]}
        self.assertEqual(by_name["cloud-a"]["registry"], str(self.custom_reg))
        self.assertEqual(by_name["cloud-b"]["registry"], str(self.default_reg))
        self.assertEqual(self.custom_reg.read_bytes(), custom_before)
        self.assertEqual(self.default_reg.read_bytes(), default_before)

        # `usage` exits 0, covers both fleets, tags each backend with its registry path.
        code, out, err = self._run("usage")
        self.assertEqual(code, 0, err)
        used = self._parse_yaml(out)
        u_by_name = {item["name"]: item for item in used["backends"]}
        self.assertEqual(u_by_name["cloud-a"]["registry"], str(self.custom_reg))
        self.assertEqual(u_by_name["cloud-b"]["registry"], str(self.default_reg))
        self.assertEqual(self.custom_reg.read_bytes(), custom_before)
        self.assertEqual(self.default_reg.read_bytes(), default_before)

        # `validate` exits nonzero and names both fleets and paths.
        code, _, err = self._run("validate")
        self.assertEqual(code, 1)
        self.assertIn("alpha", err)
        self.assertIn("beta", err)
        self.assertIn(str(self.custom_reg), err)
        self.assertIn(str(self.default_reg), err)

        # Mutating command (`add`) refuses, names both fleets/paths, and leaves both files byte-identical.
        code, _, err = self._run("add", "cloud-c", "--type", "cloud", "--lanes", "2")
        self.assertEqual(code, 1)
        self.assertIn("alpha", err)
        self.assertIn("beta", err)
        self.assertIn("--fleet", err)
        self.assertIn("--registry", err)
        self.assertEqual(self.custom_reg.read_bytes(), custom_before)
        self.assertEqual(self.default_reg.read_bytes(), default_before)

    def test_invalid_policy_reads_succeed_with_unknown_and_warning_validate_and_mutations_refuse(self) -> None:
        self._write_fleet("alpha", self.alpha_work, "ws-a", registry=str(self.custom_reg))
        custom_before = self._write_registry(self.custom_reg, "cloud-a")
        beta_pol = self.cfg / "agent-fleet" / "fleets" / "beta" / "policy.yaml"
        beta_pol.parent.mkdir(parents=True, exist_ok=True)
        beta_pol.write_text("captains: []\nbackends:\n  registry: /var/fleet/beta.yaml\n", encoding="utf-8")

        # `list` exits 0, shows alpha's entry, reports beta as unknown with a warning naming beta.
        code, out, err = self._run("list")
        self.assertEqual(code, 0, err)
        self.assertIn("beta", err)
        listed = self._parse_yaml(out)
        self.assertEqual(listed["backends"][0]["name"], "cloud-a")
        self.assertEqual(listed["unknown_fleets"][0]["fleet"], "beta")

        # `usage` exits 0, shows beta as unknown with a warning naming beta.
        code, out, err = self._run("usage")
        self.assertEqual(code, 0, err)
        self.assertIn("beta", err)
        used = self._parse_yaml(out)
        fleets = {f["fleet"]: f for f in used["backends"][0]["fleets"]}
        self.assertEqual(fleets["beta"]["working"], "unknown")
        self.assertEqual(fleets["beta"]["ready_tasks"], "unknown")

        # `validate` exits nonzero naming beta.
        code, _, err = self._run("validate")
        self.assertEqual(code, 1)
        self.assertIn("beta", err)

        # Mutating command (`add`) refuses naming beta and leaves alpha's file untouched.
        code, _, err = self._run("add", "cloud-c", "--type", "cloud", "--lanes", "2")
        self.assertEqual(code, 1)
        self.assertIn("beta", err)
        self.assertEqual(self.custom_reg.read_bytes(), custom_before)

    def test_two_fleets_omitting_registry_use_host_default(self) -> None:
        self._write_fleet("alpha", self.alpha_work, "ws-a", registry=None)
        self._write_fleet("beta", self.beta_work, "ws-b", registry=None)
        self._write_registry(self.default_reg, "shared-default")

        code, out, err = self._run("list")
        self.assertEqual(code, 0, err)
        self.assertIn("shared-default", out)

    def test_two_fleets_with_same_explicit_path_use_that_path(self) -> None:
        self._write_fleet("alpha", self.alpha_work, "ws-a", registry=str(self.custom_reg))
        self._write_fleet("beta", self.beta_work, "ws-b", registry=str(self.custom_reg))
        self._write_registry(self.custom_reg, "shared-custom")

        code, out, err = self._run("list")
        self.assertEqual(code, 0, err)
        self.assertIn("shared-custom", out)

    def test_no_flag_add_on_multi_fleet_host_without_quartermaster_writes_registry_and_event_log(self) -> None:
        self._write_fleet("alpha", self.alpha_work, "ws-a", registry=None)
        self._write_fleet("beta", self.beta_work, "ws-b", registry=None)
        self._write_registry(self.default_reg, "existing-cloud")

        code, out, err = self._run("add", "new-cloud", "--type", "cloud", "--lanes", "3")
        self.assertEqual(code, 0, err)
        self.assertIn("added backend new-cloud", out)
        self.assertIn("new-cloud", self.default_reg.read_text(encoding="utf-8"))
        log_path = self.state / "fleet-monitor" / "event_log.yaml"
        self.assertTrue(log_path.is_file())
        self.assertIn("BACKEND-ADD new-cloud", log_path.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
