#!/usr/bin/env python3
"""Tests for fleet_agents.py entry commands (spec: docs/specs/fleet-config.md, Agent Tool)."""

from __future__ import annotations

import importlib
import io
import os
import threading
import unittest
from pathlib import Path
from unittest import mock

from agent_fleet_test_support import call_main, lib, make_work_root, run_script
from scratch_env import make_temp_dir

fleet_agents = lib("fleet_agents")
eventlog = lib("eventlog")
yamlio = lib("yamlio")
yaml_lite = importlib.import_module("yaml_lite")

NOW = 1_800_000_000.0
FLEET = "alpha"
MAP = """\
# fleet agents
root: agents  # layout root
agents:
  FleetCaptain:
    purpose: Dispatches the fleet.
    kind: pi
  Implementer:  # coder
    purpose: Writes code.
    kind: pi
    captain: FleetCaptain
"""


class EntryCase(unittest.TestCase):
    def setUp(self) -> None:
        self.base = make_temp_dir(self)
        self.work = make_work_root(self.base, ("Implementer", "FleetCaptain"))
        self.home = self.base / "home"
        self.config_home = self.base / "cfg"
        self.state = self.base / "state"
        self.env = {"HOME": str(self.home), "XDG_CONFIG_HOME": str(self.config_home),
                    "XDG_STATE_HOME": str(self.state), "FLEET_MONITOR_FLEET": FLEET}
        self.path = self.work / "agents" / "fleet-config.yaml"

    def write_config(self, text: str = MAP) -> None:
        self.path.write_text(text, encoding="utf-8")

    def command(self, *argv: str, env: dict | None = None) -> tuple[int, str, str]:
        def make_io(out, err):
            return fleet_agents.Io(env=env or self.env, cwd=self.work, home=self.home,
                                   now=lambda: NOW, out=out, err=err)

        with mock.patch.dict(os.environ, env or self.env, clear=False):
            return call_main(fleet_agents.main, list(argv), make_io)

    def log_lines(self) -> list[str]:
        path = self.state / "fleet-monitor" / FLEET / eventlog.EVENT_LOG
        return eventlog.entries(path.read_text(encoding="utf-8")) if path.is_file() else []

    def shown(self, out: str) -> dict:
        loaded = yaml_lite.loads(out)
        self.assertIsInstance(loaded, dict)
        return loaded


class ReadTests(EntryCase):
    def test_list_and_show_resolve_home_and_inbox_in_any_case(self) -> None:
        self.write_config()
        code, out, err = self.command("entry", "list")
        self.assertEqual((code, err), (0, ""))
        listed = self.shown(out)
        self.assertEqual(set(listed), {"FleetCaptain", "Implementer"})
        home = self.work / "agents" / "Implementer"
        inbox = self.work / "agents" / "Implementer" / "_inbox"
        self.assertEqual((listed["Implementer"]["home"], listed["Implementer"]["inbox"]), (str(home), str(inbox)))
        code, out, err = self.command("entry", "show", "IMPLEMENTER")
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(set(self.shown(out)), {"Implementer"})

    def test_list_captain_filters_without_regard_to_case(self) -> None:
        self.write_config()
        code, out, _err = self.command("entry", "list", "--captain", "fleetcaptain")
        self.assertEqual(code, 0)
        self.assertEqual(set(self.shown(out)), {"Implementer"})
        code, out, _err = self.command("entry", "list", "--captain", "Implementer")
        self.assertEqual((code, set(self.shown(out))), (0, set()))

    def test_unknown_name_names_no_roster_when_nothing_is_close(self) -> None:
        self.write_config()
        before = self.path.read_bytes()
        code, _out, err = self.command("entry", "show", "Nobody")
        self.assertEqual(code, 1)
        self.assertIn("unknown agent 'Nobody'", err)
        self.assertNotIn("Implementer", err)
        self.assertNotIn("FleetCaptain", err)
        self.assertIn("entry list", err)
        self.assertEqual(self.path.read_bytes(), before)

    def test_a_near_name_is_refused_and_named_never_acted_on(self) -> None:
        self.write_config()
        before = self.path.read_bytes()
        for args in (("show", "Implmenter"), ("remove", "Implementer1"), ("set", "Implementer1", "purpose", "x")):
            with self.subTest(args=args):
                code, _out, err = self.command("entry", *args)
                self.assertEqual(code, 1, err)
                self.assertIn("did you mean Implementer?", err)
                self.assertEqual(self.path.read_bytes(), before)
        code, _out, err = self.command("entry", "show", " Implementer ")
        self.assertEqual(code, 0, err)
        self.assertIn("Note: read name ' Implementer ' as 'Implementer'", err)
        code, _out, err = self.command("entry", "show", "Captain")
        self.assertEqual(code, 1)
        self.assertIn("did you mean FleetCaptain?", err)
        self.assertNotIn("Implementer", err)
        self.assertEqual(self.log_lines(), [])

    def test_case_clash_is_an_error_and_user_agents_win_whole(self) -> None:
        self.write_config("agents:\n  Implementer:\n    purpose: Writes code.\n    kind: pi\n"
                          "  implementer:\n    purpose: Also writes code.\n    kind: pi\n")
        before = self.path.read_bytes()
        code, _out, err = self.command("entry", "list")
        self.assertEqual(code, 1)
        self.assertIn("differ only in case", err)
        self.assertEqual(self.path.read_bytes(), before)
        user = self.config_home / "agent-fleet" / "fleet-config.yaml"
        user.parent.mkdir(parents=True)
        user.write_text("agents:\n  Sneak:\n    purpose: no\n    kind: pi\n", encoding="utf-8")
        self.write_config()
        code, out, err = self.command("entry", "list")
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(set(self.shown(out)), {"Sneak"})

    def test_the_script_lists_entries(self) -> None:
        self.write_config()
        code, out, err = run_script("fleet_agents.py", ["entry", "list"], self.env, self.work)
        self.assertEqual((code, err), (0, ""))
        self.assertIn("Implementer", out)


class WriteTests(EntryCase):
    def test_entry_writer_canonicalizes_pin_owner_role_and_keeps_named_owners(self) -> None:
        for owner, canonical in (("lead", "captain"), ("LEAD", "captain"),
                                 ("FleetCaptain", "FleetCaptain"), ("coordinator", "coordinator")):
            with self.subTest(owner=owner):
                document = yaml_lite.loads(MAP)
                document["meta"] = {"path": "meta", "pin_owner": owner}
                self.write_config(yaml_lite.dumps(document))
                code, _out, err = self.command("entry", "set", "Implementer", "purpose", "Builds.")
                self.assertEqual(code, 0, err)
                written = yaml_lite.load(self.path)
                self.assertEqual(written["meta"]["pin_owner"], canonical)

    def test_entry_writer_canonicalizes_pin_owner_roles_in_every_fleet(self) -> None:
        self.path = self.work / "agents" / "fleets.yaml"
        fleets = {}
        for name, owner in (("alpha", "lead"), ("beta", "LEAD"), ("gamma", "FleetCaptain")):
            fleets[name] = yaml_lite.loads(MAP)
            fleets[name]["meta"] = {"path": "meta", "pin_owner": owner}
        self.write_config(yaml_lite.dumps({"fleets": fleets}))
        code, _out, err = self.command("entry", "set", "Implementer", "purpose", "Builds.")
        self.assertEqual(code, 0, err)
        written = yaml_lite.load(self.path)["fleets"]
        self.assertEqual({name: entry["meta"]["pin_owner"] for name, entry in written.items()},
                         {"alpha": "captain", "beta": "captain", "gamma": "FleetCaptain"})
        self.assertEqual(written["beta"]["agents"]["Implementer"]["purpose"], "Writes code.")

    def test_unset_role_removes_the_field_without_a_value_argument(self) -> None:
        self.write_config(MAP + "    role: lead\n")
        code, _out, err = self.command("entry", "unset", "Implementer", "role")
        self.assertEqual(code, 0, err)
        written = yaml_lite.load(self.path)
        self.assertNotIn("role", written["agents"]["Implementer"])
        self.assertEqual(written["agents"]["Implementer"]["captain"], "FleetCaptain")
        self.assertIn('agents unset Implementer role old="captain" new=absent', self.log_lines()[-1])
        before = self.path.read_bytes()
        code, _out, err = self.command("entry", "unset", "Implementer", "role")
        self.assertEqual(code, 1)
        self.assertIn("has no role", err)
        self.assertEqual(self.path.read_bytes(), before)

    def test_add_set_unset_and_remove_record_old_and_new(self) -> None:
        code, _out, err = self.command(
            "entry", "add", "Implementer", "--purpose", "Writes code.", "--kind", "pi", "--captain", "FleetCaptain")
        self.assertEqual(code, 1)
        self.assertIn("captain FleetCaptain does not exist", err)
        self.assertFalse(self.path.is_file())
        code, out, err = self.command("entry", "add", "FleetCaptain", "--purpose", "Dispatches the fleet.",
                                      "--kind", "pi")
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(self.shown(out)["action"], "add")
        code, _out, err = self.command(
            "entry", "add", "implementer", "--purpose", "Writes code.", "--kind", "Pi", "--captain", "fleetcaptain")
        self.assertEqual((code, err), (0, ""))
        code, _out, err = self.command("entry", "add", "IMPLEMENTER", "--purpose", "x", "--kind", "pi")
        self.assertEqual(code, 1)
        self.assertIn("already exists", err)
        self.assertIn("entry set", err)
        code, _out, err = self.command("entry", "set", "implementer", "purpose", "Writes the change.")
        self.assertEqual((code, err), (0, ""))
        text = self.path.read_text(encoding="utf-8")
        self.assertIn("Writes the change.", text)
        self.assertIn("kind: Pi", text)
        code, _out, err = self.command("entry", "unset", "Implementer", "captain")
        self.assertEqual((code, err), (0, ""))
        self.assertNotIn("captain:", self.path.read_text(encoding="utf-8"))
        home = self.work / "agents" / "Implementer"
        inbox = self.work / "agents" / "Implementer" / "_inbox"
        code, _out, err = self.command("entry", "remove", "implementer")
        self.assertEqual((code, err), (0, ""))
        self.assertTrue(home.is_dir())
        self.assertTrue(inbox.is_dir())
        self.assertNotIn("implementer:", self.path.read_text(encoding="utf-8"))
        lines = self.log_lines()
        self.assertEqual(len(lines), 5)
        self.assertIn("agents add FleetCaptain old=absent new=", lines[0])
        self.assertIn("agents add implementer old=absent new=", lines[1])
        self.assertIn('"kind": "Pi"', lines[1])
        self.assertIn('"captain": "fleetcaptain"', lines[1])
        self.assertIn('agents set implementer purpose old="Writes code." new="Writes the change."', lines[2])
        self.assertIn("agents unset Implementer captain old=", lines[3])
        self.assertIn("new=absent", lines[3])
        self.assertIn("agents remove implementer old=", lines[4])
        self.assertTrue(lines[4].endswith("new=absent"))

    def test_a_refused_change_leaves_the_file_and_its_comments(self) -> None:
        self.write_config()
        before = self.path.read_bytes()
        refused = (
            ("entry", "set", "Implementer", "home", "somewhere"),
            ("entry", "set", "Implementer", "purpose", "x" * 301),
            ("entry", "unset", "Implementer", "purpose"),
            ("entry", "remove", "Nobody"),
        )
        fragments = ("unknown key 'home'", "longer than", "required property", "unknown agent")
        for argv, fragment in zip(refused, fragments, strict=True):
            with self.subTest(argv=argv):
                code, _out, err = self.command(*argv)
                self.assertEqual(code, 1)
                self.assertIn(fragment, err)
                self.assertEqual(self.path.read_bytes(), before)
                self.assertEqual(self.log_lines(), [])

    def test_a_valid_edit_keeps_comments_and_untouched_keys(self) -> None:
        self.write_config(MAP + "    args: [--example-flag]\n")
        code, _out, err = self.command("entry", "set", "Implementer", "model", "example-model")
        self.assertEqual((code, err), (0, ""))
        code, _out, err = self.command("entry", "set", "Implementer", "effort", "high")
        self.assertEqual((code, err), (0, ""))
        text = self.path.read_text(encoding="utf-8")
        self.assertIn("example-model", text)
        self.assertIn("effort: high", text)
        code, _out, err = self.command("entry", "set", "Implementer", "seat_dir", "seats/implementer")
        self.assertEqual((code, err), (0, ""))
        text = self.path.read_text(encoding="utf-8")
        self.assertIn("# fleet agents", text)
        self.assertIn("# layout root", text)
        self.assertIn("# coder", text)
        self.assertIn("Writes code.", text)
        self.assertIn("Dispatches the fleet.", text)
        self.assertIn("--example-flag", text)
        self.assertIn("seats/implementer", text)
        code, _out, err = self.command("entry", "unset", "Implementer", "args")
        self.assertEqual((code, err), (0, ""))
        self.assertNotIn("--example-flag", self.path.read_text(encoding="utf-8"))
        self.assertIn("# coder", self.path.read_text(encoding="utf-8"))

    def test_cursor_effort_and_a_missing_kind_are_configuration_errors(self) -> None:
        self.write_config()
        code, _out, err = self.command("entry", "set", "Implementer", "kind", "cursor")
        self.assertEqual((code, err), (0, ""))
        before = self.path.read_bytes()
        code, _out, err = self.command("entry", "set", "Implementer", "effort", "high")
        self.assertEqual(code, 1)
        self.assertIn("kind cursor has no template for effort", err)
        self.assertEqual(self.path.read_bytes(), before)
        self.write_config("agents:\n  Implementer:\n    purpose: Writes code.\n    kind: no-such\n"
                          "  FleetCaptain:\n    purpose: Dispatches the fleet.\n    kind: pi\n    captain: Nobody\n")
        code, _out, err = self.command("entry", "validate")
        self.assertEqual(code, 1)
        self.assertIn("kind no-such does not exist", err)
        self.assertIn("captain Nobody does not exist", err)

    def test_a_template_lets_a_setting_through_and_the_backend_must_be_registered(self) -> None:
        self.write_config("kinds:\n  pi:\n    setting_args:\n      model: [--model, '{model}']\n"
                          "      backend: [--backend, '{backend}']\n"
                          "agents:\n  FleetCaptain:\n    purpose: Dispatches the fleet.\n    kind: pi\n")
        code, _out, err = self.command(
            "entry", "add", "Implementer", "--purpose", "Writes code.", "--kind", "pi",
            "--model", "example-model", "--backend", "example-backend", "--captain", "FleetCaptain")
        self.assertEqual(code, 1)
        self.assertIn("backend registry", err)
        self.assertIn("is missing", err)
        self.assertNotIn("Implementer", self.path.read_text(encoding="utf-8"))
        directory = self.config_home / "agent-fleet"
        directory.mkdir(parents=True)
        registry = {"backends": [{"name": "other-backend", "type": "local", "endpoint": "http://gpu.example:8080",
                                  "models": ["example-model"], "lanes": 1, "status": "available"}]}
        (directory / "backends.yaml").write_text(yamlio.dump_yaml(registry), encoding="utf-8")
        code, _out, err = self.command(
            "entry", "add", "Implementer", "--purpose", "Writes code.", "--kind", "pi",
            "--model", "example-model", "--backend", "example-backend", "--captain", "FleetCaptain")
        self.assertEqual(code, 1)
        self.assertIn("example-backend", err)
        self.assertIn("is not in the registry", err)
        registry["backends"][0]["name"] = "example-backend"
        (directory / "backends.yaml").write_text(yamlio.dump_yaml(registry), encoding="utf-8")
        code, _out, err = self.command(
            "entry", "add", "Implementer", "--purpose", "Writes code.", "--kind", "pi",
            "--model", "example-model", "--backend", "example-backend", "--captain", "FleetCaptain")
        self.assertEqual((code, err), (0, ""))
        text = self.path.read_text(encoding="utf-8")
        self.assertIn("example-model", text)
        self.assertIn("example-backend", text)
        code, out, err = self.command("entry", "validate")
        self.assertEqual((code, err), (0, ""))
        self.assertIs(self.shown(out)["valid"], True)

    def test_arg_replaces_the_list_and_seat_dir_can_be_added(self) -> None:
        code, _out, err = self.command(
            "entry", "add", "Implementer", "--purpose", "Writes code.", "--kind", "pi",
            "--seat-dir", "seats/implementer", "--arg", "--model", "--arg", "two words")
        self.assertEqual((code, err), (0, ""))
        text = self.path.read_text(encoding="utf-8")
        self.assertIn("seats/implementer", text)
        self.assertIn("--model", text)
        self.assertIn("two words", text)
        self.assertNotIn("model:", text)
        code, _out, err = self.command("entry", "set", "Implementer", "args", "--arg=--example-flag")
        self.assertEqual((code, err), (0, ""))
        text = self.path.read_text(encoding="utf-8")
        self.assertIn("--example-flag", text)
        self.assertNotIn("--model", text)
        self.assertNotIn("two words", text)
        code, _out, err = self.command(
            "entry", "set", "Implementer", "args", "--arg", "--example-flag", "--arg", "two words")
        self.assertEqual((code, err), (0, ""))
        text = self.path.read_text(encoding="utf-8")
        self.assertLess(text.index("--example-flag"), text.index("two words"))
        self.assertIn("seats/implementer", text)
        written = [line for line in self.log_lines() if " args " in line]
        self.assertIn('old=["--example-flag"] new=["--example-flag", "two words"]', written[-1])

    def test_args_usage_errors_leave_the_file_untouched(self) -> None:
        self.write_config()
        before = self.path.read_bytes()
        cases = (
            (("entry", "set", "Implementer", "args"), ("--arg", "entry unset Implementer args")),
            (("entry", "set", "Implementer", "args", "--foo bar"), ("--arg", "entry set Implementer args --arg")),
            (("entry", "set", "Implementer", "args", "example-flag"), ("--arg",)),
            (("entry", "set", "Implementer", "purpose", "Writes more.", "--arg", "--model"), ("--arg",)),
        )
        for argv, fragments in cases:
            with self.subTest(argv=argv):
                code, _out, err = self.command(*argv)
                self.assertEqual(code, 2)
                for fragment in fragments:
                    self.assertIn(fragment, err)
                self.assertEqual(self.path.read_bytes(), before)
                self.assertEqual(self.log_lines(), [])

    def test_validate_accepts_the_shipped_shape_and_a_missing_fleet_is_an_error(self) -> None:
        self.write_config()
        code, out, err = self.command("entry", "validate")
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(Path(self.shown(out)["path"]), self.path.resolve())
        env = {key: value for key, value in self.env.items() if key != "FLEET_MONITOR_FLEET"}
        code, _out, err = self.command("entry", "list", env=env)
        self.assertEqual(code, 1)
        self.assertIn("no fleet name", err)
        code, _out, err = self.command("entry", "list", "--fleet-name", FLEET, env=env)
        self.assertEqual(code, 0)


class InterleavedWriteTests(EntryCase):
    def test_two_interleaved_writers_both_keep_their_change(self) -> None:
        self.write_config()
        loaded = fleet_agents._loaded
        first = threading.Event()
        second = threading.Event()
        release = threading.Event()
        state = {"n": 0}

        def slow(io):
            result = loaded(io)
            state["n"] += 1
            if state["n"] == 1:
                first.set()
                self.assertTrue(release.wait(5))
            else:
                second.set()
            return result

        failures: list[str] = []

        def write(key: str, value: str) -> None:
            out, err = io.StringIO(), io.StringIO()
            code = fleet_agents.main(["entry", "set", "Implementer", key, value],
                                     fleet_agents.Io(env=self.env, cwd=self.work, home=self.home,
                                                     now=lambda: NOW, out=out, err=err))
            if code != 0 or err.getvalue():
                failures.append(err.getvalue() or f"exit {code}")

        with mock.patch.object(fleet_agents, "_loaded", slow):
            left = threading.Thread(target=write, args=("model", "one"))
            right = threading.Thread(target=write, args=("effort", "low"))
            left.start()
            self.assertTrue(first.wait(5))
            right.start()
            try:
                self.assertFalse(second.wait(0.5))
            finally:
                release.set()
            left.join(5)
            right.join(5)
        self.assertEqual(failures, [])
        self.assertFalse(left.is_alive() or right.is_alive())
        text = self.path.read_text(encoding="utf-8")
        self.assertIn("one", text)
        self.assertIn("low", text)


class EntryRoleFieldsTests(EntryCase):
    def test_add_on_call_agent_with_informational_specializations(self) -> None:
        self.write_config()
        code, _out, err = self.command("entry", "add", "Scout", "--purpose", "Watches events.", "--kind", "pi",
                                       "--role", "watcher", "--lifetime", "on-call",
                                       "--specializations", "[launchd, notifications]")
        self.assertEqual(code, 0, err)
        entry = yamlio.load_mapping(self.path)["agents"]["Scout"]
        self.assertEqual(entry["lifetime"], "on-call")
        self.assertEqual(entry["role"], "watcher")
        self.assertEqual(list(entry["specializations"]), ["launchd", "notifications"])
        self.assertEqual(entry["kind"], "pi")

    def test_set_and_unset_lifetime_and_specializations(self) -> None:
        self.write_config()
        for key, value in (("lifetime", "on-call"), ("specializations", "go")):
            code, _out, err = self.command("entry", "set", "Implementer", key, value)
            self.assertEqual(code, 0, err)
            self.assertEqual(yamlio.load_mapping(self.path)["agents"]["Implementer"][key], value)
            code, _out, err = self.command("entry", "unset", "Implementer", key)
            self.assertEqual(code, 0, err)
            self.assertNotIn(key, yamlio.load_mapping(self.path)["agents"]["Implementer"])

    def test_ephemeral_lifetime_and_nontext_specializations_leave_the_file_unchanged(self) -> None:
        self.write_config()
        before = self.path.read_bytes()
        for key, value in (("lifetime", "ephemeral"), ("specializations", "[go, 3]"),
                           ("specializations", "[go")):
            code, _out, _err = self.command("entry", "set", "Implementer", key, value)
            self.assertNotEqual(code, 0)
            self.assertEqual(self.path.read_bytes(), before)

    def test_per_user_entry_writer_uses_project_agent_definitions(self) -> None:
        definitions = self.work / ".claude" / "agents"
        definitions.mkdir(parents=True)
        (definitions / "auditor.md").write_text("Project auditor.", encoding="utf-8")
        self.path = self.config_home / "agent-fleet" / "fleet-config.yaml"
        self.path.parent.mkdir(parents=True)
        text = MAP.replace("  Implementer:  # coder", "  Implementer:  # coder\n    role: auditor")
        self.write_config(text + "roles:\n  auditor:\n    purpose: Audits.\n"
                          "    subagent: auditor\n    dispatched: true\n")
        code, _out, err = self.command("entry", "set", "Implementer", "purpose", "Audits changes.")
        self.assertEqual(code, 0, err)


if __name__ == "__main__":
    unittest.main()
