#!/usr/bin/env python3
"""Permanent captain input aliases and canonical policy output."""

from datetime import datetime, timezone
import importlib
import tempfile
import unittest
from pathlib import Path

from agent_fleet_test_support import call_main, lib

fleet_terms = lib("policy").fleet_terms
fleet_config = lib("policy").fleet_config
cli_tolerance = lib("policy_cli").cli_tolerance

policy_cli = lib("policy_cli")


class CaptainAliasesTests(unittest.TestCase):
    def test_old_policy_key_writes_canonical_captain_key(self):
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            env = {"XDG_CONFIG_HOME": str(home / "cfg")}
            code, _, err = call_main(
                policy_cli.main, ["--fleet", "alpha", "set", "leads.0.work_area", str(home)],
                lambda out, err: policy_cli.Io(
                    env=env, home=home, now=lambda: datetime.now(timezone.utc), out=out, err=err))
            self.assertEqual(code, 0, err)
            text = (home / "cfg/agent-fleet/fleets/alpha/policy.yaml").read_text(encoding="utf-8")
            self.assertIn("captains:", text)
            self.assertNotIn("leads:", text)
            self.assertIn("name: captain", text)

    def test_existing_legacy_policy_reads_without_mutation_and_rewrites_canonical(self):
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            env = {"XDG_CONFIG_HOME": str(home / "cfg")}

            def run(*args):
                return call_main(policy_cli.main, ["--fleet", "alpha", *args],
                                 lambda out, err: policy_cli.Io(
                                     env=env, home=home, now=lambda: datetime.now(timezone.utc), out=out, err=err))

            self.assertEqual(run("set", "captains.0.work_area", str(home))[0], 0)
            path = home / "cfg/agent-fleet/fleets/alpha/policy.yaml"
            original = path.read_text(encoding="utf-8").replace("captains:", "leads:")
            path.write_text(original, encoding="utf-8")
            code, out, err = run("get", "leads.0.name")
            self.assertEqual((code, out), (0, "captain\n"), err)
            code, out, err = run("show")
            self.assertEqual(code, 0, err)
            self.assertIn("captains:", out)
            self.assertEqual(path.read_text(encoding="utf-8"), original)
            self.assertEqual(run("set", "leads.0.name", "boss")[0], 0)
            self.assertIn("captains:", path.read_text(encoding="utf-8"))
            self.assertNotIn("leads:", path.read_text(encoding="utf-8"))

    def test_policy_aliases_preserve_names_and_prefer_canonical_fields(self):
        document = {"leads": [{"name": "lead", "coordinator": "old"}],
                    "captains": [{"name": "lead", "coordinator": "qm"}],
                    "coordinator_lead": "lead", "lead_anchor": {"lead": {"pane": "w1:p1"}},
                    "no_idle": {"missing_lead_refire_hours": 12}}
        normalized = fleet_terms.policy(document)
        self.assertNotIn("leads", normalized)
        self.assertEqual(normalized["captains"], [{"name": "lead", "quartermaster": "qm"}])
        self.assertEqual(normalized["quartermaster_captain"], "lead")
        self.assertEqual(normalized["captain_anchor"], {"lead": {"pane": "w1:p1"}})
        self.assertEqual(normalized["no_idle"], {"missing_captain_refire_hours": 12})
        self.assertEqual(fleet_terms.key("leads.0.coordinator_inbox"), "captains.0.quartermaster_inbox")

    def test_config_aliases_preserve_agent_names_and_unknown_roles(self):
        document = {"fleets": {"one": {"agents": {
            "lead": {"lead": "lead", "role": "LEAD"},
            "other": {"role": "coordinator"}, "third": {"role": "reviewer"}}}}}
        entries = fleet_terms.config(document)["fleets"]["one"]["agents"]
        self.assertEqual(entries["lead"], {"captain": "lead", "role": "captain"})
        self.assertEqual(entries["other"]["role"], "quartermaster")
        self.assertEqual(entries["third"]["role"], "reviewer")
        self.assertIsNone(fleet_terms.role(None))
        for value in ("CAPTAIN", "QUARTERMASTER", "ADMIRAL"):
            self.assertEqual(fleet_terms.role(value), value.lower())
        self.assertEqual(fleet_terms.config({"agents": 2, "fleets": []}), {"agents": 2, "fleets": []})
        self.assertEqual(fleet_terms.policy({"leads": 2}), {"captains": 2})

    def test_environment_aliases_prefer_canonical_names(self):
        env = fleet_terms.environment({"TEST_LEAD": "old", "TEST_CAPTAIN": "new",
                                       "TEST_COORDINATOR": "qm", "LEADER_WAKE_FLEET": "old-daemon"})
        self.assertEqual(env["TEST_CAPTAIN"], "new")
        self.assertEqual(env["TEST_QUARTERMASTER"], "qm")
        self.assertEqual(env["LEADER_WAKE_FLEET"], "old-daemon")

    def test_old_and_new_captain_flags_select_same_argument(self):
        kickoff = lib("kickoff")
        for switch in ("--lead-name", "--captain-name"):
            args = cli_tolerance.parse(kickoff.build_parser(), [switch, "boss"])
            self.assertEqual(args.captain_name, "boss")
        agents = lib("fleet_agents")
        for switch in ("--lead", "--captain"):
            args = cli_tolerance.parse(agents._parser(), ["entry", "list", switch, "boss"])
            self.assertEqual(args.captain, "boss")

    def test_old_fleet_config_fields_load_as_canonical(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "agents").mkdir()
            path = root / "agents/fleet-config.yaml"
            path.write_text("agents:\n  lead:\n    purpose: Dispatch\n    kind: codex\n"
                            "    role: lead\n  worker:\n    purpose: Build\n    kind: codex\n"
                            "    lead: lead\n", encoding="utf-8")
            config = fleet_config.load({}, root, flag=str(path), work_root=root)
            self.assertEqual(config.entries["lead"]["role"], "captain")
            self.assertEqual(config.entries["worker"]["captain"], "lead")

    def test_legacy_grant_authority_has_canonical_role(self):
        document = {"budget": {"grants": [{"granted_by": {"role": "coordinator", "name": "supply"}}]}}
        self.assertEqual(fleet_terms.policy(document)["budget"]["grants"][0]["granted_by"],
                         {"role": "quartermaster", "name": "supply"})

    def test_sender_names_preserve_legacy_role_words_in_output_and_filters(self):
        message = importlib.import_module("herdr_lib.message")
        pending = importlib.import_module("herdr_lib.pending")
        for old, new in (("lead", "captain"), ("coordinator", "quartermaster")):
            self.assertEqual(message.format_message("hello", f"{old}@alpha", "w1:p1", False, False),
                             f"[agent {old}@alpha@w1:p1, not operator] hello")
            self.assertTrue(pending.sender_matches(f"{old}@alpha", old.upper()))
            self.assertFalse(pending.sender_matches(f"{old}@alpha", f"{new}@alpha"))


if __name__ == "__main__":
    unittest.main()
