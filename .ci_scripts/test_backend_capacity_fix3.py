#!/usr/bin/env python3
"""Red-then-green regression tests for Fix Round 3 (`show` with invalid fleet policies)."""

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

NOW = datetime(2026, 12, 14, 15, 0, tzinfo=timezone.utc)


class Fix3ShowWithInvalidPolicyTests(unittest.TestCase):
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

    def _write_invalid_fleet(self, fleet: str) -> Path:
        path = self.cfg / "agent-fleet" / "fleets" / fleet / "policy.yaml"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("captains: []\n", encoding="utf-8")
        return path

    def _write_registry(self, path: Path, name: str) -> bytes:
        path.parent.mkdir(parents=True, exist_ok=True)
        text = yamlio.dump_yaml({
            "backends": [{"name": name, "type": "cloud", "lanes": 4, "status": "available"}]
        })
        path.write_text(text, encoding="utf-8")
        return path.read_bytes()

    def _run(self, *argv: str) -> tuple[int, str, str]:
        return call_main(
            fleet_backends.main,
            list(argv),
            lambda out, err: fleet_backends.Io(
                env=self.env, home=self.home, now=lambda: NOW, out=out, err=err,
                herdr_run=lambda _a: json.dumps({"result": {"agents": []}}),
                fetch=lambda _u, _t: b"",
            ),
        )

    def _parse(self, text: str) -> dict:
        tmp = self.home / "out.yaml"
        tmp.write_text(text, encoding="utf-8")
        return yamlio.plain(yamlio.load_yaml(tmp))

    def test_only_fleet_invalid_show_exits_0_with_unknown_and_warning(self) -> None:
        self._write_invalid_fleet("beta")
        before = self._write_registry(self.default_reg, "cloud-b")

        code, out, err = self._run("show", "cloud-b")
        self.assertEqual(code, 0, err)
        self.assertIn("Warning: fleet beta:", err)
        data = self._parse(out)
        self.assertEqual(data["name"], "cloud-b")
        self.assertEqual(data["status"], "unknown")
        self.assertEqual(data["unknown_fleets"][0]["fleet"], "beta")
        self.assertEqual(self.default_reg.read_bytes(), before)

    def test_valid_alpha_plus_invalid_beta_show_missing_in_alpha_exits_0_as_unknown(self) -> None:
        self._write_fleet("alpha", self.alpha_work, "ws-a", registry=str(self.custom_reg))
        before = self._write_registry(self.custom_reg, "cloud-a")
        self._write_invalid_fleet("beta")

        code, out, err = self._run("show", "only-in-beta")
        self.assertEqual(code, 0, err)
        self.assertIn("Warning: fleet beta:", err)
        data = self._parse(out)
        self.assertEqual(data["name"], "only-in-beta")
        self.assertEqual(data["status"], "unknown")
        self.assertEqual(data["unknown_fleets"][0]["fleet"], "beta")
        self.assertEqual(self.custom_reg.read_bytes(), before)

    def test_valid_alpha_plus_invalid_beta_show_found_in_alpha_tags_path_and_unknown_fleets(self) -> None:
        self._write_fleet("alpha", self.alpha_work, "ws-a", registry=str(self.custom_reg))
        before = self._write_registry(self.custom_reg, "cloud-a")
        self._write_invalid_fleet("beta")

        code, out, err = self._run("show", "cloud-a")
        self.assertEqual(code, 0, err)
        self.assertIn("Warning: fleet beta:", err)
        data = self._parse(out)
        self.assertEqual(data["name"], "cloud-a")
        self.assertEqual(data["registry"], str(self.custom_reg))
        self.assertEqual(data["unknown_fleets"][0]["fleet"], "beta")
        self.assertEqual(self.custom_reg.read_bytes(), before)

    def test_all_fleets_readable_and_name_missing_still_exits_1(self) -> None:
        self._write_fleet("alpha", self.alpha_work, "ws-a", registry=str(self.custom_reg))
        self._write_fleet("beta", self.beta_work, "ws-b", registry=None)
        custom_before = self._write_registry(self.custom_reg, "cloud-a")
        default_before = self._write_registry(self.default_reg, "cloud-b")

        code, _, err = self._run("show", "no-such-backend")
        self.assertEqual(code, 1)
        self.assertIn("unknown backend", err)
        self.assertIn("cloud-a", err)
        self.assertIn("cloud-b", err)
        self.assertEqual(self.custom_reg.read_bytes(), custom_before)
        self.assertEqual(self.default_reg.read_bytes(), default_before)


if __name__ == "__main__":
    unittest.main()
