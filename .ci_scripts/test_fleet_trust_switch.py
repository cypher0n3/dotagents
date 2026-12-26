#!/usr/bin/env python3
"""The --trust switch without herdr: safe file edits, the main-checkout proof, and the grant per kind.

Spec: docs/specs/fleet-config.md, The Trust Switch (R-FLEET-241 through R-FLEET-243). Every file lives in a
temporary folder with a fake user home, and the git repositories are real.
"""

from __future__ import annotations

import json
import os
import stat
import tomllib
import unittest
from pathlib import Path
from types import SimpleNamespace

from agent_fleet_test_support import lib
from git_test_support import git
from scratch_env import make_temp_dir
from trust_switch_test_support import add_worktree, claude_record, codex_record, make_repo, workspaces_record

errors = lib("errors")
kinds = lib("kinds")
trust_file = lib("trust_file")
trust_grant = lib("trust_grant")
trust_records = lib("trust_records")
trust_repo = lib("trust_repo")
Target = lib("agent_target").Target


class SwitchCase(unittest.TestCase):
    """A fake user home, a main checkout, and a linked worktree that is the agent home."""

    def setUp(self) -> None:
        self.base = make_temp_dir(self).resolve()
        self.user = self.base / "user"
        self.user.mkdir()
        self.io = SimpleNamespace(home=self.user, env={"PATH": os.environ["PATH"], "HOME": str(self.user)})
        self.main = make_repo(self.base / "main repo")
        self.home = add_worktree(self.main, self.base / "agents" / "Coder", "coder")

    def target(self, kind: str, home: Path | None = None):
        spec = kinds.load_kinds(None)[kind]
        return Target(None, {}, "Coder", {"kind": kind}, spec, home or self.home)

    def plan(self, kind: str):
        return trust_grant.plan(self.io, SimpleNamespace(trust=True), self.target(kind))

    def refusal(self, kind: str) -> str:
        with self.assertRaises(errors.FleetError) as caught:
            self.plan(kind)
        return str(caught.exception)


class FileEditTests(SwitchCase):
    def write(self, name: str = "settings.json", text: str = '{"a": 1}\n', mode: int = 0o600) -> Path:
        path = self.base / name
        path.write_text(text, encoding="utf-8")
        path.chmod(mode)
        return path

    def leftovers(self) -> list[str]:
        return sorted(item.name for item in self.base.iterdir() if item.name.endswith(".tmp"))

    def test_an_edit_keeps_the_mode_and_leaves_no_temporary_file(self) -> None:
        path = self.write()
        self.assertTrue(trust_file.edit(path, lambda raw: raw + b"x"))
        self.assertEqual(path.read_text(encoding="utf-8"), '{"a": 1}\nx')
        self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
        self.assertEqual(self.leftovers(), [])

    def test_no_change_writes_nothing(self) -> None:
        path = self.write()
        before = path.stat()
        self.assertFalse(trust_file.edit(path, lambda raw: None))
        self.assertFalse(trust_file.edit(path, lambda raw: raw))
        self.assertEqual(path.stat().st_mtime_ns, before.st_mtime_ns)
        self.assertEqual(self.leftovers(), [])

    def test_a_symbolic_link_stays_a_link_and_the_real_file_changes(self) -> None:
        real = self.write("real.json")
        link = self.base / "link.json"
        link.symlink_to(real)
        trust_file.edit(link, lambda raw: raw + b"x")
        self.assertTrue(link.is_symlink())
        self.assertEqual(real.read_bytes(), b'{"a": 1}\nx')

    def test_a_change_made_after_the_read_is_kept_and_the_edit_runs_again(self) -> None:
        path = self.write()
        calls = []

        def change(raw: bytes) -> bytes:
            calls.append(raw)
            if len(calls) == 1:
                path.write_bytes(b"other process\n")
            return raw + b"+mine"

        self.assertTrue(trust_file.edit(path, change))
        self.assertEqual(calls[1], b"other process\n")
        self.assertEqual(path.read_bytes(), b"other process\n+mine")
        self.assertEqual(self.leftovers(), [])

    def test_a_file_that_keeps_changing_is_refused_and_left_as_the_other_process_wrote_it(self) -> None:
        path = self.write()
        count = []

        def change(raw: bytes) -> bytes:
            count.append(raw)
            path.write_bytes(raw + b"!")
            return raw + b"+mine"

        with self.assertRaises(errors.FleetError) as caught:
            trust_file.edit(path, change)
        self.assertIn("kept changing", str(caught.exception))
        self.assertEqual(len(count), trust_file.ATTEMPTS)
        self.assertNotIn(b"+mine", path.read_bytes())
        self.assertEqual(self.leftovers(), [])

    def test_a_missing_file_is_refused(self) -> None:
        with self.assertRaises(errors.FleetError):
            trust_file.edit(self.base / "absent.json", lambda raw: raw)


class MainCheckoutTests(SwitchCase):
    def test_the_main_checkout_its_subfolder_and_a_linked_worktree_all_map_to_the_main_checkout(self) -> None:
        sub = self.home / "deep" / "er"
        sub.mkdir(parents=True)
        for folder in (self.main, self.home, sub, self.main / "not yet" / "made"):
            with self.subTest(folder=folder):
                self.assertEqual(trust_repo.main_checkout(self.io, folder), self.main)

    def test_a_git_file_that_only_claims_another_repository_gains_nothing(self) -> None:
        # The admin folder of a real worktree, claimed by a folder that the repository does not list.
        admin = next((self.main / ".git" / "worktrees").iterdir())
        for claimed in (admin, self.main / ".git"):
            fake = self.base / f"fake {claimed.name}"
            fake.mkdir()
            (fake / ".git").write_text(f"gitdir: {claimed}\n", encoding="utf-8")
            with self.subTest(claimed=claimed), self.assertRaises(errors.FleetError) as caught:
                trust_repo.main_checkout(self.io, fake)
            self.assertIn("not a worktree", str(caught.exception))

    def test_a_folder_in_no_repository_is_refused(self) -> None:
        bare = self.base / "plain"
        bare.mkdir()
        with self.assertRaises(errors.FleetError):
            trust_repo.main_checkout(self.io, bare)

    def test_a_bare_repository_has_no_main_checkout(self) -> None:
        folder = self.base / "bare.git"
        folder.mkdir()
        git(folder, "init", "-q", "--bare")
        with self.assertRaises(errors.FleetError):
            trust_repo.main_checkout(self.io, folder)

    def test_a_missing_git_program_is_refused(self) -> None:
        io = SimpleNamespace(home=self.user, env={"PATH": str(self.base / "nowhere")})
        with self.assertRaises(errors.FleetError) as caught:
            trust_repo.main_checkout(io, self.home)
        self.assertIn("git could not run", str(caught.exception))

    def test_an_inherited_git_dir_variable_does_not_redirect_the_answer(self) -> None:
        other = make_repo(self.base / "other")
        io = SimpleNamespace(home=self.user, env={**self.io.env, "GIT_DIR": str(other / ".git")})
        self.assertEqual(trust_repo.main_checkout(io, self.home), self.main)


class RecordTests(SwitchCase):
    def test_claude_adds_only_the_home_keeps_the_rest_and_the_layout(self) -> None:
        path = claude_record(self.user, [self.main], theme="dark")
        before = json.loads(path.read_text(encoding="utf-8"))
        trust_records.ClaudeJson(path).add(self.home)
        after = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(after["projects"][str(self.home)], {"hasTrustDialogAccepted": True})
        del after["projects"][str(self.home)]
        self.assertEqual(after, before)
        text = path.read_text(encoding="utf-8")
        self.assertTrue(text.endswith("\n"))
        self.assertIn('\n  "numStartups": 7,', text)

    def test_claude_turns_a_default_false_entry_on_and_keeps_its_other_keys(self) -> None:
        path = claude_record(self.user, [self.main])
        data = json.loads(path.read_text(encoding="utf-8"))
        data["projects"][str(self.home)] = {"hasTrustDialogAccepted": False, "allowedTools": ["Bash"]}
        path.write_text(json.dumps(data), encoding="utf-8")
        trust_records.ClaudeJson(path).add(self.home)
        entry = json.loads(path.read_text(encoding="utf-8"))["projects"][str(self.home)]
        self.assertEqual(entry, {"hasTrustDialogAccepted": True, "allowedTools": ["Bash"]})

    def test_claude_keeps_a_lone_surrogate_escape(self) -> None:
        path = self.user / ".claude.json"
        path.write_bytes(b'{"projects": {}, "history": "cut \\ud83d"}')
        trust_records.ClaudeJson(path).add(self.home)
        after = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(after["history"], "cut \ud83d")
        self.assertEqual(after["projects"], {str(self.home): {"hasTrustDialogAccepted": True}})

    def test_claude_refuses_content_it_cannot_parse_and_writes_nothing(self) -> None:
        cases = {"not json": b"{", "a list": b"[]", "repeated key": b'{"projects": {}, "projects": {}}',
                 "a constant": b'{"projects": {}, "x": NaN}', "no projects": b"{}",
                 "entry not an object": json.dumps({"projects": {str(self.home): 1}}).encode()}
        path = self.user / ".claude.json"
        for label, raw in cases.items():
            path.write_bytes(raw)
            with self.subTest(label), self.assertRaises(errors.FleetError) as caught:
                trust_records.ClaudeJson(path).add(self.home)
            self.assertIn("nothing was written", str(caught.exception))
            self.assertEqual(path.read_bytes(), raw)

    def test_claude_proof_reads_only_an_exact_accepted_entry(self) -> None:
        record = trust_records.ClaudeJson(claude_record(self.user, [self.main.parent]))
        self.assertFalse(record.proves(self.main))
        self.assertTrue(trust_records.ClaudeJson(claude_record(self.user, [self.main])).proves(self.main))
        (self.user / ".claude.json").write_bytes(b"{")
        self.assertFalse(record.proves(self.main))

    def test_codex_appends_one_table_and_keeps_every_byte_before_it(self) -> None:
        original = f'model = "x"\n\n[projects."{self.main}"]\ntrust_level = "trusted"\n# kept comment'
        path = codex_record(self.user, original)
        trust_records.CodexToml(path).add(self.home)
        text = path.read_text(encoding="utf-8")
        self.assertTrue(text.startswith(original))
        data = tomllib.loads(text)
        self.assertEqual(data["projects"][str(self.home)], {"trust_level": "trusted"})
        self.assertEqual(data["projects"][str(self.main)], {"trust_level": "trusted"})
        self.assertEqual(data["model"], "x")

    def test_codex_quotes_a_path_with_special_characters(self) -> None:
        odd = self.base / 'we"ird\\ home'
        path = codex_record(self.user, "")
        trust_records.CodexToml(path).add(odd)
        projects = tomllib.loads(path.read_text(encoding="utf-8"))["projects"]
        self.assertEqual(projects, {str(odd): {"trust_level": "trusted"}})

    def test_codex_never_edits_an_existing_entry_for_the_home(self) -> None:
        text = f'[projects."{self.home}"]\ntrust_level = "untrusted"\n'
        path = codex_record(self.user, text)
        record = trust_records.CodexToml(path)
        self.assertTrue(record.blocked(self.home))
        with self.assertRaises(errors.FleetError):
            record.add(self.home)
        self.assertEqual(path.read_text(encoding="utf-8"), text)

    def test_codex_refuses_where_a_new_table_cannot_be_appended(self) -> None:
        cases = {"inline projects": 'projects = { "a" = { trust_level = "trusted" } }\n',
                 "projects not a table": "projects = 3\n", "not parsable": "[projects\n",
                 "not utf-8": "# \udcff\n"}
        path = self.user / ".codex" / "config.toml"
        path.parent.mkdir()
        for label, text in cases.items():
            path.write_bytes(text.encode("utf-8", errors="surrogateescape"))
            before = path.read_bytes()
            with self.subTest(label), self.assertRaises(errors.FleetError):
                trust_records.CodexToml(path).add(self.home)
            self.assertEqual(path.read_bytes(), before)

    def test_codex_proof_reads_only_an_exact_trusted_table(self) -> None:
        path = codex_record(self.user, f'[projects."{self.main}"]\ntrust_level = "untrusted"\n')
        self.assertFalse(trust_records.CodexToml(path).proves(self.main))
        path = codex_record(self.user, f'[projects."{self.main.parent}"]\ntrust_level = "trusted"\n')
        self.assertFalse(trust_records.CodexToml(path).proves(self.main))

    def test_workspaces_append_once_and_keep_other_settings(self) -> None:
        path = workspaces_record(self.user, [self.main])
        record = trust_records.Workspaces(path)
        record.add(self.home)
        record.add(self.home)
        data = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(data["trustedWorkspaces"], [str(self.main), str(self.home)])
        self.assertEqual(data["theme"], "dark")
        (self.user / ".gemini/antigravity-cli/settings.json").write_text('{"trustedWorkspaces": "x"}')
        with self.assertRaises(errors.FleetError):
            record.add(self.home)
        self.assertFalse(record.proves(self.main))

    def test_cursor_and_grok_records_are_read_but_the_tool_writes_neither(self) -> None:
        mark = trust_records.CursorMark(self.user)
        self.assertFalse(mark.proves(self.main))
        target = mark.mark(self.main)
        target.parent.mkdir(parents=True)
        target.touch()
        self.assertTrue(mark.proves(self.main))
        with self.assertRaises(errors.FleetError) as caught:
            mark.add(self.home)
        self.assertIn("no verified content", str(caught.exception))
        self.assertFalse(mark.mark(self.home).exists())
        grok = self.user / ".grok" / "trusted_folders.toml"
        grok.parent.mkdir()
        grok.write_text(f'[folders."{self.main}"]\ntrusted = true\n', encoding="utf-8")
        self.assertTrue(trust_records.GrokToml(grok).proves(self.main))
        with self.assertRaises(errors.FleetError):
            trust_records.GrokToml(grok).add(self.home)


class GrantTests(SwitchCase):
    def test_without_the_switch_nothing_is_decided_and_nothing_is_shown(self) -> None:
        grant = trust_grant.plan(self.io, SimpleNamespace(), self.target("claude"))
        self.assertEqual((grant.action, grant.checks(), grant.writes), ("", {}, False))

    def test_a_kind_with_no_trust_step_needs_nothing_and_no_repository(self) -> None:
        loose = self.base / "no repository"
        loose.mkdir()
        grant = trust_grant.plan(self.io, SimpleNamespace(trust=True), self.target("pi", loose))
        self.assertEqual(grant.checks(), {"trust_grant": {"action": "none needed"}})

    def test_claude_trusts_the_home_alone_when_the_main_checkout_is_trusted(self) -> None:
        path = claude_record(self.user, [self.main])
        grant = self.plan("claude")
        shown = {"action": "write", "home": str(self.home), "main_checkout": str(self.main), "record": str(path)}
        self.assertEqual(grant.checks(), {"trust_grant": shown})
        self.assertEqual(json.loads(path.read_text(encoding="utf-8"))["projects"].keys(), {str(self.main)})
        logged: list[str] = []
        api = SimpleNamespace(append=lambda _io, fleet, text: logged.append(f"{fleet} {text}"))
        grant.apply(self.io, api, "alpha", self.target("claude"))
        self.assertEqual(json.loads(path.read_text(encoding="utf-8"))["projects"].keys(),
                         {str(self.main), str(self.home)})
        self.assertEqual(logged, [f"alpha agents trust Coder home={self.home} record={path}"])
        self.assertEqual(self.plan("claude").action, "already trusted")

    def test_a_proof_that_fails_names_the_main_checkout_and_writes_nothing(self) -> None:
        cases = {"no record": None, "an ancestor only": [self.main.parent], "another folder": [self.base]}
        for label, trusted in cases.items():
            if trusted is not None:
                claude_record(self.user, trusted)
            with self.subTest(label):
                message = self.refusal("claude")
                for part in (f"does not trust {self.main}", f"cd '{self.main}'", "&& claude", "run this command again"):
                    self.assertIn(part, message)
        data = json.loads((self.user / ".claude.json").read_text(encoding="utf-8"))
        self.assertEqual(data["projects"].keys(), {str(self.base)})

    def test_another_kinds_record_is_never_taken_for_the_proof(self) -> None:
        codex_record(self.user, f'[projects."{self.main}"]\ntrust_level = "trusted"\n')
        workspaces_record(self.user, [self.main])
        self.assertIn(f"does not trust {self.main}", self.refusal("claude"))

    def test_a_folder_in_no_repository_is_refused_naming_the_folder(self) -> None:
        claude_record(self.user, [self.main])
        loose = self.base / "loose"
        loose.mkdir()
        with self.assertRaises(errors.FleetError) as caught:
            trust_grant.plan(self.io, SimpleNamespace(trust=True), self.target("claude", loose))
        self.assertIn(f"trust {loose} in claude yourself", str(caught.exception))

    def test_a_home_that_claims_the_trusted_repository_gains_nothing(self) -> None:
        claude_record(self.user, [self.main])
        admin = next((self.main / ".git" / "worktrees").iterdir())
        fake = self.base / "fake"
        fake.mkdir()
        (fake / ".git").write_text(f"gitdir: {admin}\n", encoding="utf-8")
        with self.assertRaises(errors.FleetError):
            trust_grant.plan(self.io, SimpleNamespace(trust=True), self.target("claude", fake))

    def test_a_home_already_covered_adds_nothing(self) -> None:
        claude_record(self.user, [self.main])
        inside = self.main / "agents" / "Coder"
        inside.mkdir(parents=True)
        grant = trust_grant.plan(self.io, SimpleNamespace(trust=True), self.target("claude", inside))
        self.assertEqual((grant.action, grant.writes), ("already trusted", False))

    def test_codex_appends_and_an_untrusted_home_entry_is_a_refusal(self) -> None:
        path = codex_record(self.user, f'[projects."{self.main}"]\ntrust_level = "trusted"\n')
        self.assertEqual(self.plan("codex").action, "write")
        self.plan("codex").apply(self.io, SimpleNamespace(append=lambda *_: None), "alpha", self.target("codex"))
        self.assertEqual(self.plan("codex").action, "already trusted")
        path = codex_record(self.user, f'[projects."{self.main}"]\ntrust_level = "trusted"\n'
                                       f'[projects."{self.home}"]\ntrust_level = "untrusted"\n')
        before = path.read_bytes()
        self.assertIn("not trusted", self.refusal("codex"))
        self.assertEqual(path.read_bytes(), before)

    def test_agy_lists_the_home(self) -> None:
        path = workspaces_record(self.user, [self.main])
        grant = self.plan("agy")
        self.assertEqual(grant.action, "write")
        grant.apply(self.io, SimpleNamespace(append=lambda *_: None), "alpha", self.target("agy"))
        self.assertIn(str(self.home), json.loads(path.read_text(encoding="utf-8"))["trustedWorkspaces"])

    def test_cursor_is_refused_after_the_proof_and_a_marked_home_is_already_trusted(self) -> None:
        mark = trust_records.CursorMark(self.user)
        mark.mark(self.main).parent.mkdir(parents=True)
        mark.mark(self.main).touch()
        self.assertIn("no verified content", self.refusal("cursor"))
        self.assertFalse(mark.mark(self.home).exists())
        mark.mark(self.home).parent.mkdir(parents=True)
        mark.mark(self.home).touch()
        self.assertEqual(self.plan("cursor").action, "already trusted")

    def test_grok_needs_the_proof_and_adds_nothing_to_its_start(self) -> None:
        self.assertIn("does not trust", self.refusal("grok"))
        record = self.user / ".grok" / "trusted_folders.toml"
        record.parent.mkdir()
        record.write_text(f'[folders."{self.main}"]\ntrusted = true\n', encoding="utf-8")
        grant = self.plan("grok")
        self.assertEqual((grant.action, grant.writes), ("flag", False))
        self.assertEqual(self.target("grok").spec["start_args"], ["--trust"])

    def test_the_switch_is_named_in_a_refusal_only_when_it_would_apply(self) -> None:
        io, target = self.io, self.target("claude")
        message = "agent home is not trusted"
        self.assertEqual(trust_grant.with_switch(io, target, "relaunch", message), message)
        claude_record(self.user, [self.main])
        shown = trust_grant.with_switch(io, target, "relaunch", message + ".")
        self.assertTrue(shown.startswith(message + ". With --trust, agent relaunch Coder would trust this home"))
        self.assertIn(str(self.main), shown)
        cursor = self.target("cursor")
        self.assertEqual(trust_grant.with_switch(io, cursor, "relaunch", message), message)
        self.assertEqual(trust_grant.stop_fields(io, SimpleNamespace(), "launch", lambda: target)["trust_switch"][:16],
                         "With --trust, ag")
        self.assertEqual(trust_grant.stop_fields(io, SimpleNamespace(trust=True), "launch", lambda: target), {})
        self.assertEqual(trust_grant.stop_fields(io, SimpleNamespace(), "launch", lambda: cursor), {})


if __name__ == "__main__":
    unittest.main()
