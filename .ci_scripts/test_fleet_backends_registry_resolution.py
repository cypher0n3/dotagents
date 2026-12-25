#!/usr/bin/env python3
"""Tests for how fleet_backends.py resolves each fleet's registry: reads span every fleet's registry and tag each
entry with its path, while validate and mutations refuse when fleets name differing registries or a policy is
invalid."""

from __future__ import annotations

import unittest
from pathlib import Path

from backends_test_support import BackendsCase, yamlio


class RegistryResolutionTests(BackendsCase):
    def setUp(self) -> None:
        super().setUp()
        self.custom_reg = self.home / "custom" / "backends.yaml"
        self.alpha_work = self.home / "alpha"
        self.beta_work = self.home / "beta"
        self.alpha_work.mkdir()
        self.beta_work.mkdir()

    def write_registry(self, path: Path, name: str) -> bytes:
        path.parent.mkdir(parents=True, exist_ok=True)
        text = yamlio.dump_yaml({
            "backends": [{"name": name, "type": "cloud", "lanes": 4, "status": "available"}]
        })
        path.write_text(text, encoding="utf-8")
        return path.read_bytes()

    def write_invalid_fleet(self, fleet: str) -> Path:
        path = self.cfg / "agent-fleet" / "fleets" / fleet / "policy.yaml"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("captains: []\n", encoding="utf-8")
        return path

    def test_differing_files_reads_succeed_with_paths_validate_fails_and_mutations_refuse(self) -> None:
        self.write_fleet("alpha", self.alpha_work, "ws-a", registry=str(self.custom_reg))
        self.write_fleet("beta", self.beta_work, "ws-b", registry=None)
        custom_before = self.write_registry(self.custom_reg, "cloud-a")
        default_before = self.write_registry(self.default_reg, "cloud-b")

        # `list` exits 0, shows both fleets' entries tagged with their path, leaves files untouched.
        code, out, err = self.backends_cli("list")
        self.assertEqual(code, 0, err)
        listed = self.parse(out)
        by_name = {item["name"]: item for item in listed["backends"]}
        self.assertEqual(by_name["cloud-a"]["registry"], str(self.custom_reg))
        self.assertEqual(by_name["cloud-b"]["registry"], str(self.default_reg))
        self.assertEqual(self.custom_reg.read_bytes(), custom_before)
        self.assertEqual(self.default_reg.read_bytes(), default_before)

        # `usage` exits 0, covers both fleets, tags each backend with its registry path.
        code, out, err = self.backends_cli("usage")
        self.assertEqual(code, 0, err)
        used = self.parse(out)
        u_by_name = {item["name"]: item for item in used["backends"]}
        self.assertEqual(u_by_name["cloud-a"]["registry"], str(self.custom_reg))
        self.assertEqual(u_by_name["cloud-b"]["registry"], str(self.default_reg))
        self.assertEqual(self.custom_reg.read_bytes(), custom_before)
        self.assertEqual(self.default_reg.read_bytes(), default_before)

        # `validate` exits nonzero and names both fleets and paths.
        code, _, err = self.backends_cli("validate")
        self.assertEqual(code, 1)
        self.assertIn("alpha", err)
        self.assertIn("beta", err)
        self.assertIn(str(self.custom_reg), err)
        self.assertIn(str(self.default_reg), err)

        # Mutating command (`add`) refuses, names both fleets/paths, and leaves both files byte-identical.
        code, _, err = self.backends_cli("add", "cloud-c", "--type", "cloud", "--lanes", "2")
        self.assertEqual(code, 1)
        self.assertIn("alpha", err)
        self.assertIn("beta", err)
        self.assertIn("--fleet", err)
        self.assertIn("--registry", err)
        self.assertEqual(self.custom_reg.read_bytes(), custom_before)
        self.assertEqual(self.default_reg.read_bytes(), default_before)

    def test_invalid_policy_reads_succeed_with_unknown_and_warning_validate_and_mutations_refuse(self) -> None:
        self.write_fleet("alpha", self.alpha_work, "ws-a", registry=str(self.custom_reg))
        custom_before = self.write_registry(self.custom_reg, "cloud-a")
        beta_pol = self.cfg / "agent-fleet" / "fleets" / "beta" / "policy.yaml"
        beta_pol.parent.mkdir(parents=True, exist_ok=True)
        beta_pol.write_text("captains: []\nbackends:\n  registry: /var/fleet/beta.yaml\n", encoding="utf-8")

        # `list` exits 0, shows alpha's entry, reports beta as unknown with a warning naming beta.
        code, out, err = self.backends_cli("list")
        self.assertEqual(code, 0, err)
        self.assertIn("beta", err)
        listed = self.parse(out)
        self.assertEqual(listed["backends"][0]["name"], "cloud-a")
        self.assertEqual(listed["unknown_fleets"][0]["fleet"], "beta")

        # `usage` exits 0, shows beta as unknown with a warning naming beta.
        code, out, err = self.backends_cli("usage")
        self.assertEqual(code, 0, err)
        self.assertIn("beta", err)
        used = self.parse(out)
        fleets = {f["fleet"]: f for f in used["backends"][0]["fleets"]}
        self.assertEqual(fleets["beta"]["working"], "unknown")
        self.assertEqual(fleets["beta"]["ready_tasks"], "unknown")

        # `validate` exits nonzero naming beta.
        code, _, err = self.backends_cli("validate")
        self.assertEqual(code, 1)
        self.assertIn("beta", err)

        # Mutating command (`add`) refuses naming beta and leaves alpha's file untouched.
        code, _, err = self.backends_cli("add", "cloud-c", "--type", "cloud", "--lanes", "2")
        self.assertEqual(code, 1)
        self.assertIn("beta", err)
        self.assertEqual(self.custom_reg.read_bytes(), custom_before)

    def test_two_fleets_omitting_registry_use_host_default(self) -> None:
        self.write_fleet("alpha", self.alpha_work, "ws-a", registry=None)
        self.write_fleet("beta", self.beta_work, "ws-b", registry=None)
        self.write_registry(self.default_reg, "shared-default")

        code, out, err = self.backends_cli("list")
        self.assertEqual(code, 0, err)
        self.assertIn("shared-default", out)

    def test_two_fleets_with_same_explicit_path_use_that_path(self) -> None:
        self.write_fleet("alpha", self.alpha_work, "ws-a", registry=str(self.custom_reg))
        self.write_fleet("beta", self.beta_work, "ws-b", registry=str(self.custom_reg))
        self.write_registry(self.custom_reg, "shared-custom")

        code, out, err = self.backends_cli("list")
        self.assertEqual(code, 0, err)
        self.assertIn("shared-custom", out)

    def test_no_flag_add_on_multi_fleet_host_without_quartermaster_writes_registry_and_event_log(self) -> None:
        self.write_fleet("alpha", self.alpha_work, "ws-a", registry=None)
        self.write_fleet("beta", self.beta_work, "ws-b", registry=None)
        self.write_registry(self.default_reg, "existing-cloud")

        code, out, err = self.backends_cli("add", "new-cloud", "--type", "cloud", "--lanes", "3")
        self.assertEqual(code, 0, err)
        self.assertIn("added backend new-cloud", out)
        self.assertIn("new-cloud", self.default_reg.read_text(encoding="utf-8"))
        log_path = self.state / "fleet-monitor" / "event_log.yaml"
        self.assertTrue(log_path.is_file())
        self.assertIn("BACKEND-ADD new-cloud", log_path.read_text(encoding="utf-8"))

    def test_only_fleet_invalid_show_exits_0_with_unknown_and_warning(self) -> None:
        self.write_invalid_fleet("beta")
        before = self.write_registry(self.default_reg, "cloud-b")

        code, out, err = self.backends_cli("show", "cloud-b")
        self.assertEqual(code, 0, err)
        self.assertIn("Warning: fleet beta:", err)
        data = self.parse(out)
        self.assertEqual(data["name"], "cloud-b")
        self.assertEqual(data["status"], "unknown")
        self.assertEqual(data["unknown_fleets"][0]["fleet"], "beta")
        self.assertEqual(self.default_reg.read_bytes(), before)

    def test_valid_alpha_plus_invalid_beta_show_missing_in_alpha_exits_0_as_unknown(self) -> None:
        self.write_fleet("alpha", self.alpha_work, "ws-a", registry=str(self.custom_reg))
        before = self.write_registry(self.custom_reg, "cloud-a")
        self.write_invalid_fleet("beta")

        code, out, err = self.backends_cli("show", "only-in-beta")
        self.assertEqual(code, 0, err)
        self.assertIn("Warning: fleet beta:", err)
        data = self.parse(out)
        self.assertEqual(data["name"], "only-in-beta")
        self.assertEqual(data["status"], "unknown")
        self.assertEqual(data["unknown_fleets"][0]["fleet"], "beta")
        self.assertEqual(self.custom_reg.read_bytes(), before)

    def test_valid_alpha_plus_invalid_beta_show_found_in_alpha_tags_path_and_unknown_fleets(self) -> None:
        self.write_fleet("alpha", self.alpha_work, "ws-a", registry=str(self.custom_reg))
        before = self.write_registry(self.custom_reg, "cloud-a")
        self.write_invalid_fleet("beta")

        code, out, err = self.backends_cli("show", "cloud-a")
        self.assertEqual(code, 0, err)
        self.assertIn("Warning: fleet beta:", err)
        data = self.parse(out)
        self.assertEqual(data["name"], "cloud-a")
        self.assertEqual(data["registry"], str(self.custom_reg))
        self.assertEqual(data["unknown_fleets"][0]["fleet"], "beta")
        self.assertEqual(self.custom_reg.read_bytes(), before)

    def test_all_fleets_readable_and_name_missing_still_exits_1(self) -> None:
        self.write_fleet("alpha", self.alpha_work, "ws-a", registry=str(self.custom_reg))
        self.write_fleet("beta", self.beta_work, "ws-b", registry=None)
        custom_before = self.write_registry(self.custom_reg, "cloud-a")
        default_before = self.write_registry(self.default_reg, "cloud-b")

        code, _, err = self.backends_cli("show", "no-such-backend")
        self.assertEqual(code, 1)
        self.assertIn("unknown backend", err)
        self.assertIn("cloud-a", err)
        self.assertIn("cloud-b", err)
        self.assertEqual(self.custom_reg.read_bytes(), custom_before)
        self.assertEqual(self.default_reg.read_bytes(), default_before)

    def test_explicit_registry_show_missing_is_an_error_while_another_fleet_is_invalid(self) -> None:
        self.write_fleet("alpha", self.alpha_work, "ws-a", registry=None)
        before = self.write_registry(self.custom_reg, "cloud-a")
        self.write_invalid_fleet("beta")

        code, out, err = self.backends_cli("--registry", str(self.custom_reg), "show", "nosuch")
        self.assertEqual(code, 1, out)
        self.assertIn("Error: unknown backend 'nosuch'", err)
        self.assertNotIn("Warning: fleet beta", err)
        self.assertEqual(self.custom_reg.read_bytes(), before)

    def test_explicit_registry_reads_keep_the_plain_shape_while_another_fleet_is_invalid(self) -> None:
        self.write_fleet("alpha", self.alpha_work, "ws-a", registry=None)
        self.write_registry(self.custom_reg, "cloud-a")
        self.write_invalid_fleet("beta")
        plain = {"name": "cloud-a", "type": "cloud", "lanes": 4, "status": "available"}

        code, out, err = self.backends_cli("--registry", str(self.custom_reg), "list")
        self.assertEqual(code, 0, err)
        self.assertEqual(self.parse(out), {"backends": [plain], "Summary": "1 backends listed"})
        code, out, err = self.backends_cli("--registry", str(self.custom_reg), "show", "cloud-a")
        self.assertEqual(code, 0, err)
        self.assertEqual(self.parse(out), plain)
        code, out, err = self.backends_cli("--registry", str(self.custom_reg), "usage")
        self.assertEqual(code, 0, err)
        used = self.parse(out)
        self.assertNotIn("warnings", used)
        self.assertNotIn("registry", used["backends"][0])
        self.assertNotIn("Warning: fleet beta", err)
        self.assertIn("Warning: seats with no entry were not placed:", err)
        code, _, err = self.backends_cli("--registry", str(self.custom_reg), "validate")
        self.assertEqual(code, 1)
        self.assertIn("fleet beta:", err)


if __name__ == "__main__":
    unittest.main()
