#!/usr/bin/env python3
"""Offline tests for `url:` external skill sources; every remote is a local bare git repository."""

from __future__ import annotations

import os
import stat
import subprocess
import unittest
from pathlib import Path
from unittest import mock

from external_skills_test_support import CommandTestCase, TempTestCase, Upstream, external_skills, make_skill
from git_test_support import git

git_sources = external_skills.git_sources


class UrlRulesTest(unittest.TestCase):
    """What a url, ref, and subdir may be."""

    def test_allowed_urls(self) -> None:
        for url in ("https://example.com/a/b.git", "ssh://git@example.com/a/b.git", "file:///srv/a.git",
                    "git@example.com:a/b.git"):
            with self.subTest(url=url):
                self.assertIsNone(git_sources.url_error(url))

    def test_refused_urls(self) -> None:
        for url in ("http://example.com/a.git", "git://example.com/a.git", "ftp://example.com/a.git",
                    "ext::sh -c touch% /tmp/x", "/srv/a.git", "a.git", "-upload-pack=x", "https://u:pw@example.com/a",
                    "https://ghp_SECRET@github.com/o/r.git", "file://user@host/a.git", "ssh://u:pw@example.com/a.git",
                    "https://example.com/a b", "https://example.com/a\n", "fd::3"):
            with self.subTest(url=url):
                self.assertIsNotNone(git_sources.url_error(url))

    def test_refs(self) -> None:
        for ref in ("main", "v1.2.3", "release/2", "0123abc", "feature_x"):
            with self.subTest(ref=ref):
                self.assertIsNone(git_sources.ref_error(ref))
        for ref in ("-x", "--upload-pack=x", "a..b", "a b", "a//b", "a/", "x.lock", "a.", ".hidden", "a~1", "a^",
                    "a:b"):
            with self.subTest(ref=ref):
                self.assertIsNotNone(git_sources.ref_error(ref))

    def test_subdirs(self) -> None:
        for subdir in ("skills", "a/b", "./skills"):
            with self.subTest(subdir=subdir):
                self.assertIsNone(git_sources.subdir_error(subdir))
        for subdir in ("/etc", "../x", "a/../../x", "a\\b", "a\nb"):
            with self.subTest(subdir=subdir):
                self.assertIsNotNone(git_sources.subdir_error(subdir))


class ParseTest(TempTestCase):
    """The configuration of `url:` sources and where their clones go."""

    def load(self, text: str) -> list:
        path = self.root / "external-skills.yaml"
        path.write_text(text, encoding="utf-8")
        return external_skills.load_sources(path)

    def test_a_url_source_gets_a_clone_folder_and_a_skills_path(self) -> None:
        sources = self.load("schema: 1\nsources:\n  - name: vendor\n    url: https://example.com/v.git\n"
                            "    ref: v1\n    subdir: skills\n    prefix: v-\n")
        clone = self.home / ".local/share/dotagents/external/vendor"
        self.assertEqual(sources, [external_skills.Source("vendor", clone / "skills", "v-", frozenset(),
                                                          "https://example.com/v.git", "v1", clone)])

    def test_clone_folder_follows_xdg_data_home_and_a_blank_value_is_unset(self) -> None:
        text = "schema: 1\nsources:\n  - name: v\n    url: https://example.com/v.git\n"
        with mock.patch.dict(os.environ, {"XDG_DATA_HOME": str(self.root / "data")}):
            self.assertEqual(self.load(text)[0].clone, self.root / "data/dotagents/external/v")
        with mock.patch.dict(os.environ, {"XDG_DATA_HOME": " "}):
            self.assertEqual(self.load(text)[0].clone, self.home / ".local/share/dotagents/external/v")

    def test_clone_dir_precedence_is_environment_then_file_then_default(self) -> None:
        text = "schema: 1\nclone_dir: ~/clones\nsources:\n  - name: v\n    url: https://example.com/v.git\n"
        self.assertEqual(self.load(text)[0].clone, self.home / "clones/v")
        with mock.patch.dict(os.environ, {git_sources.CLONE_DIR_ENV: str(self.root / "env")}):
            self.assertEqual(self.load(text)[0].clone, self.root / "env/v")
        relative = text.replace("~/clones", "rel")
        self.assertEqual(self.load(relative)[0].clone, self.root / "rel/v")

    def test_errors(self) -> None:
        cases = (
            ("schema: 1\nclone_dir: 3\nsources: []\n", "'clone_dir' must be a folder name"),
            ("schema: 1\nclone_dir: ''\nsources: []\n", "'clone_dir' must be a folder name"),
            ("schema: 1\nsources:\n  - name: v\n    url: https://example.com/v.git\n    ref: -x\n", "'ref' must be"),
            ("schema: 1\nsources:\n  - name: v\n    url: https://example.com/v.git\n    subdir: ../x\n",
             "'subdir' must be a relative folder"),
            ("schema: 1\nsources:\n  - name: v\n    url: 4\n", "'url' must be a string"),
            ("schema: 1\nsources:\n  - name: ../v\n    url: https://example.com/v.git\n", "names its clone folder"),
            ("schema: 1\nsources:\n  - name: .v\n    url: https://example.com/v.git\n", "names its clone folder"),
            ("schema: 1\nsources:\n  - name: v\n    url: https://u:pw@example.com/v.git\n",
             "must not contain a user name or password"),
            ("schema: 1\nsources:\n  - name: v\n    url: https://ghp_SECRET@github.com/o/r.git\n",
             "must not contain a user name or password"),
        )
        for text, message in cases:
            with self.subTest(message=message), self.assertRaises(external_skills.ConfigError) as caught:
                self.load(text)
            self.assertIn(message, str(caught.exception))

    def test_tracked_example_has_a_valid_url_source(self) -> None:
        sources = external_skills.load_sources(external_skills.REPO_ROOT / "external-skills.example.yaml")
        self.assertEqual([source.name for source in sources if source.url], ["vendor"])


class RunGitTest(unittest.TestCase):
    """The git call is bounded, and its failures say why."""

    def test_a_cut_never_leaves_part_of_a_token(self) -> None:
        subject = "x" * 80 + " https://ghp_SECRETTOKEN@github.com/o/r.git"
        with mock.patch.object(git_sources, "is_ancestor", return_value=True), \
                mock.patch.object(git_sources, "run_git", side_effect=["1", subject]):
            report = git_sources.move_report(Path("/c"), "a" * 40, "b" * 40)
        self.assertNotIn("ghp_", report)
        self.assertIn("https://github.com/o/r.git"[:12], report)

    def test_a_git_failure_after_the_move_gives_a_report_with_hashes_only(self) -> None:
        with mock.patch.object(git_sources, "is_ancestor", return_value=True), \
                mock.patch.object(git_sources, "run_git", side_effect=git_sources.GitError("boom")):
            self.assertEqual(git_sources.move_report(Path("/c"), "a" * 40, "b" * 40), f"{'a' * 9} -> {'b' * 9}")

    def test_a_report_never_shows_a_user_name(self) -> None:
        with mock.patch.object(git_sources, "is_ancestor", return_value=True), \
                mock.patch.object(git_sources, "run_git", side_effect=["2", "see https://tok@host/x now"]):
            report = git_sources.move_report(Path("/c"), "a" * 40, "b" * 40)
        self.assertEqual(report, f"{'a' * 9} -> {'b' * 9}: 2 commits, newest: see https://host/x now")

    def test_a_user_name_in_a_url_is_never_printed(self) -> None:
        self.assertEqual(git_sources.redact("fatal: https://ghp_SECRET@github.com/o/r.git x ssh://git@h/a"),
                         "fatal: https://github.com/o/r.git x ssh://h/a")
        completed = subprocess.CompletedProcess([], 128, stdout="", stderr="fatal: https://tok@host/r failed\n")
        with mock.patch.object(subprocess, "run", return_value=completed):
            with self.assertRaises(git_sources.GitError) as caught:
                git_sources.run_git("fetch")
        self.assertEqual(str(caught.exception), "fatal: https://host/r failed")

    def test_a_failure_with_no_stderr_uses_stdout(self) -> None:
        completed = subprocess.CompletedProcess([], 1, stdout="rejected tag\n", stderr="")
        with mock.patch.object(subprocess, "run", return_value=completed):
            with self.assertRaisesRegex(git_sources.GitError, "rejected tag"):
                git_sources.run_git("fetch")

    def test_a_timeout_is_an_error(self) -> None:
        with mock.patch.object(subprocess, "run", side_effect=subprocess.TimeoutExpired("git", 1)):
            with self.assertRaisesRegex(git_sources.GitError, "took longer than"):
                git_sources.run_git("fetch")

    def test_a_missing_git_is_an_error(self) -> None:
        with mock.patch.object(subprocess, "run", side_effect=FileNotFoundError("no git")):
            with self.assertRaisesRegex(git_sources.GitError, "no git"):
                git_sources.run_git("fetch")

    def test_calls_never_prompt_and_allow_only_listed_protocols(self) -> None:
        completed = subprocess.CompletedProcess([], 0, stdout="ok\n", stderr="")
        with mock.patch.object(subprocess, "run", return_value=completed) as run:
            self.assertEqual(git_sources.run_git("status"), "ok")
        env, command = run.call_args.kwargs["env"], run.call_args.args[0]
        self.assertEqual(env["GIT_TERMINAL_PROMPT"], "0")
        self.assertEqual(env["GIT_ALLOW_PROTOCOL"], "file:https:ssh")
        self.assertIn(f"core.hooksPath={os.devnull}", command)
        self.assertIn("submodule.recurse=false", command)
        self.assertEqual(run.call_args.kwargs["timeout"], git_sources.GIT_TIMEOUT)


@unittest.skipUnless(subprocess.run(["git", "--version"], check=False, capture_output=True).returncode == 0, "no git")
class SyncTest(CommandTestCase):
    """Cloning, updating, and pinning against a local bare repository."""

    def setUp(self) -> None:
        super().setUp()
        self.upstream = Upstream(self.root)
        self.first = self.upstream.commit("first", "alpha", "beta")
        self.clones = self.root / "clones"
        self.last_notes: list[str] = []
        os.environ[git_sources.CLONE_DIR_ENV] = str(self.clones)
        self.addCleanup(os.environ.pop, git_sources.CLONE_DIR_ENV, None)

    def configure(self, extra: str = "") -> None:
        self.config.write_text(f"schema: 1\nsources:\n  - name: vendor\n    url: {self.upstream.url}\n"
                               f"    subdir: skills\n{extra}", encoding="utf-8")

    def plan(self, *args: str) -> tuple[int, list[list[str]]]:
        status, output = self.run_main("plan", "--no-xorc", *args)
        lines = [line.split("\t") for line in output.splitlines()]
        self.last_notes = [line[1] for line in lines if line[0] == "note"]
        return status, [line for line in lines if line[0] != "note"]

    def head(self) -> str:
        return git(self.clones / "vendor", "rev-parse", "HEAD")

    def warnings(self, lines: list[list[str]]) -> str:
        return "\n".join(line[1] for line in lines if line[0] == "warn")

    def test_fetch_clones_and_plans_the_skills(self) -> None:
        self.configure()
        status, lines = self.plan("--fetch")
        self.assertEqual(status, 0)
        self.assertEqual(lines, [["link", "alpha", str(self.clones / "vendor/skills/alpha")],
                                 ["link", "beta", str(self.clones / "vendor/skills/beta")]])
        self.assertEqual(self.head(), self.first)

    def test_without_fetch_nothing_is_cloned(self) -> None:
        self.configure()
        status, lines = self.plan()
        self.assertEqual(status, 0)
        self.assertEqual([line[0] for line in lines], ["warn"])
        self.assertIn("would be cloned", lines[0][1])
        self.assertFalse(self.clones.exists())

    def test_without_fetch_an_existing_clone_is_used_as_it_is(self) -> None:
        self.configure()
        self.plan("--fetch")
        self.upstream.commit("second", "gamma")
        _, lines = self.plan()
        self.assertEqual([line[1] for line in lines], ["alpha", "beta"])
        self.assertEqual(self.head(), self.first)

    def test_a_move_is_reported_as_a_note_and_not_a_warning(self) -> None:
        self.configure()
        _, lines = self.plan("--fetch")
        self.assertEqual(self.last_notes, [], "a first clone is not a move")
        self.upstream.commit("second", "gamma")
        third = self.upstream.commit("Add delta to the vendor skills", "delta")
        _, lines = self.plan("--fetch")
        self.assertEqual(self.last_notes, [f"source vendor: updated {self.first[:9]} -> {third[:9]}: 2 commits,"
                                           " newest: Add delta to the vendor skills"])
        self.assertEqual(self.warnings(lines), "")
        _, lines = self.plan("--fetch")
        self.assertEqual(self.last_notes, [], "no move, no note")

    def test_one_commit_is_singular_and_a_long_subject_is_cut(self) -> None:
        self.configure()
        self.plan("--fetch")
        self.upstream.commit("x" * 150, "gamma")
        _, lines = self.plan("--fetch")
        self.assertIn(": 1 commit, newest: " + "x" * 100, self.last_notes[0])
        self.assertNotIn("x" * 101, self.last_notes[0])

    def test_a_moved_tag_is_reported_too(self) -> None:
        self.upstream.git("tag", "v1")
        self.upstream.git("push", "-q", str(self.upstream.bare), "v1")
        self.configure("    ref: v1\n")
        self.plan("--fetch")
        second = self.upstream.commit("second", "gamma")
        self.upstream.git("tag", "-f", "v1")
        self.upstream.git("push", "-q", "--force", str(self.upstream.bare), "v1")
        _, lines = self.plan("--fetch")
        self.assertEqual(self.last_notes, [f"source vendor: updated {self.first[:9]} -> {second[:9]}: 1 commit,"
                                           " newest: second"])

    def test_a_tag_moved_back_is_reported_as_a_rewind(self) -> None:
        second = self.upstream.commit("second", "gamma")
        self.upstream.git("tag", "v1")
        self.upstream.git("push", "-q", str(self.upstream.bare), "v1")
        self.configure("    ref: v1\n")
        self.plan("--fetch")
        self.upstream.git("tag", "-f", "v1", self.first)
        self.upstream.git("push", "-q", "--force", str(self.upstream.bare), "v1")
        status, lines = self.plan("--fetch")
        self.assertEqual(status, 0)
        self.assertEqual(self.last_notes, [f"source vendor: updated {second[:9]} -> {self.first[:9]}:"
                                           " not a fast-forward: rewound, 1 commit dropped"])
        self.assertEqual(self.warnings(lines), "")
        self.assertEqual(self.head(), self.first)

    def test_a_commit_ref_changed_in_the_configuration_is_reported(self) -> None:
        second = self.upstream.commit("second", "gamma")
        self.configure(f"    ref: {self.first[:12]}\n")
        self.plan("--fetch")
        self.configure(f"    ref: {second[:12]}\n")
        self.plan("--fetch")
        self.assertEqual(self.last_notes, [f"source vendor: updated {self.first[:9]} -> {second[:9]}: 1 commit,"
                                           " newest: second"])
        self.configure(f"    ref: {self.first[:12]}\n")
        self.plan("--fetch")
        self.assertEqual(self.last_notes, [f"source vendor: updated {second[:9]} -> {self.first[:9]}:"
                                           " not a fast-forward: rewound, 1 commit dropped"])

    def test_control_characters_in_a_subject_never_reach_the_plan_raw(self) -> None:
        self.configure()
        self.plan("--fetch")
        self.upstream.commit("tab\there \x1b[31mred", "gamma")
        _, output = self.run_main("plan", "--no-xorc", "--fetch")
        note = next(line for line in output.splitlines() if line.startswith("note\t"))
        self.assertEqual(note.count("\t"), 1)
        self.assertNotIn("\x1b", note)
        self.assertIn("tab\\there \\x1b[31mred", note)

    def test_a_dry_run_reports_no_move(self) -> None:
        self.configure()
        self.plan("--fetch")
        self.upstream.commit("second", "gamma")
        _, lines = self.plan()
        self.assertEqual(self.last_notes, [])

    def test_a_later_fetch_fast_forwards(self) -> None:
        self.configure()
        self.plan("--fetch")
        second = self.upstream.commit("second", "gamma")
        _, lines = self.plan("--fetch")
        self.assertEqual([line[1] for line in lines], ["alpha", "beta", "gamma"])
        self.assertEqual(self.head(), second)

    def test_a_tag_pins_the_clone(self) -> None:
        self.upstream.git("tag", "v1")
        self.upstream.git("push", "-q", str(self.upstream.bare), "v1")
        self.configure("    ref: v1\n")
        self.plan("--fetch")
        self.upstream.commit("second", "gamma")
        _, lines = self.plan("--fetch")
        self.assertEqual([line[1] for line in lines], ["alpha", "beta"])
        self.assertEqual(self.head(), self.first)

    def test_a_commit_pins_the_clone(self) -> None:
        self.upstream.commit("second", "gamma")
        self.configure(f"    ref: {self.first[:12]}\n")
        _, lines = self.plan("--fetch")
        self.assertEqual([line[1] for line in lines], ["alpha", "beta"])
        self.assertEqual(self.head(), self.first)

    def test_a_branch_ref_follows_the_branch(self) -> None:
        self.upstream.git("branch", "stable")
        self.upstream.git("push", "-q", str(self.upstream.bare), "stable")
        self.configure("    ref: stable\n")
        self.plan("--fetch")
        self.upstream.commit("second", "gamma")
        _, lines = self.plan("--fetch")
        self.assertEqual([line[1] for line in lines], ["alpha", "beta"])
        self.upstream.git("push", "-q", str(self.upstream.bare), "main:stable")
        _, lines = self.plan("--fetch")
        self.assertEqual([line[1] for line in lines], ["alpha", "beta", "gamma"])

    def test_an_unknown_ref_is_a_warning_and_leaves_no_clone(self) -> None:
        self.configure("    ref: nope\n")
        status, lines = self.plan("--fetch")
        self.assertEqual(status, 0)
        self.assertIn("no branch, tag, or commit named 'nope'", self.warnings(lines))
        self.assertIn("the source is skipped", self.warnings(lines))
        self.assertFalse((self.clones / "vendor").exists())

    def test_a_failed_update_keeps_the_earlier_clone(self) -> None:
        self.configure()
        self.plan("--fetch")
        self.upstream.bare.rename(self.root / "moved.git")
        status, lines = self.plan("--fetch")
        self.assertEqual(status, 0)
        self.assertIn("the earlier clone stays in use", self.warnings(lines))
        self.assertEqual([line[1] for line in lines if line[0] == "link"], ["alpha", "beta"])

    def test_a_moved_tag_is_followed(self) -> None:
        self.upstream.git("tag", "v1")
        self.upstream.git("push", "-q", str(self.upstream.bare), "v1")
        self.configure("    ref: v1\n")
        self.plan("--fetch")
        second = self.upstream.commit("second", "gamma")
        self.upstream.git("tag", "-f", "v1")
        self.upstream.git("push", "-q", "--force", str(self.upstream.bare), "v1")
        status, lines = self.plan("--fetch")
        self.assertEqual(status, 0)
        self.assertEqual(self.warnings(lines), "")
        self.assertEqual([line[1] for line in lines], ["alpha", "beta", "gamma"])
        self.assertEqual(self.head(), second)

    def test_a_branch_deleted_on_the_remote_stops_resolving(self) -> None:
        self.upstream.git("branch", "stable")
        self.upstream.git("push", "-q", str(self.upstream.bare), "stable")
        self.configure("    ref: stable\n")
        self.plan("--fetch")
        self.upstream.git("push", "-q", str(self.upstream.bare), "--delete", "stable")
        _, lines = self.plan("--fetch")
        self.assertIn("no branch, tag, or commit named 'stable'", self.warnings(lines))
        self.assertIn("the earlier clone stays in use", self.warnings(lines))

    def test_a_renamed_default_branch_is_followed(self) -> None:
        self.configure()
        self.plan("--fetch")
        self.upstream.git("branch", "-m", "trunk")
        self.upstream.git("commit", "-q", "--allow-empty", "-m", "on trunk")
        self.upstream.git("push", "-q", str(self.upstream.bare), "trunk")
        subprocess.run(["git", "-C", str(self.upstream.bare), "symbolic-ref", "HEAD", "refs/heads/trunk"], check=True)
        subprocess.run(["git", "-C", str(self.upstream.bare), "branch", "-D", "main"], check=True,
                       capture_output=True)
        status, _ = self.plan("--fetch")
        self.assertEqual(status, 0)
        self.assertEqual(self.head(), self.upstream.git("rev-parse", "HEAD"))

    def test_a_rewritten_branch_is_not_followed(self) -> None:
        self.upstream.commit("second", "gamma")
        self.configure()
        self.plan("--fetch")
        kept = self.head()
        self.upstream.git("reset", "-q", "--hard", self.first)
        self.upstream.git("commit", "-q", "--allow-empty", "-m", "other history")
        self.upstream.git("push", "-q", "--force", str(self.upstream.bare), "main")
        _, lines = self.plan("--fetch")
        self.assertIn("no longer contains the checked-out commit", self.warnings(lines))
        self.assertEqual(self.head(), kept)

    def test_a_clone_of_another_repository_is_left_alone(self) -> None:
        self.configure()
        self.plan("--fetch")
        other = Upstream(self.root / "other")
        other.commit("x", "alpha")
        self.configure()
        self.config.write_text(self.config.read_text(encoding="utf-8").replace(self.upstream.url, other.url),
                               encoding="utf-8")
        _, lines = self.plan("--fetch")
        self.assertIn(f"is a clone of {self.upstream.url}, not {other.url}", self.warnings(lines))
        self.assertEqual(self.head(), self.first)

    def test_a_folder_that_is_no_clone_is_left_alone(self) -> None:
        (self.clones / "vendor").mkdir(parents=True)
        (self.clones / "vendor/notes.txt").write_text("mine\n", encoding="utf-8")
        self.configure()
        _, lines = self.plan("--fetch")
        self.assertIn("is not a git clone", self.warnings(lines))
        self.assertTrue((self.clones / "vendor/notes.txt").is_file())

    def test_a_missing_subdir_is_a_warning(self) -> None:
        self.config.write_text(f"schema: 1\nsources:\n  - name: vendor\n    url: {self.upstream.url}\n"
                               "    subdir: nowhere\n", encoding="utf-8")
        _, lines = self.plan("--fetch")
        self.assertIn("nowhere is not a folder", self.warnings(lines))

    def test_links_that_lead_outside_the_clone_are_skipped(self) -> None:
        outside = self.root / "outside"
        make_skill(outside, "evil")
        (self.upstream.work / "skills/evil").symlink_to(outside / "evil")
        self.upstream.commit("link out")
        self.configure()
        _, lines = self.plan("--fetch")
        self.assertEqual([line[1] for line in lines if line[0] == "link"], ["alpha", "beta"])
        self.assertIn("evil; it leads outside the clone", self.warnings(lines))

    def test_a_subdir_that_leads_outside_the_clone_is_skipped(self) -> None:
        outside = self.root / "outside"
        make_skill(outside, "evil")
        (self.upstream.work / "jump").symlink_to(outside)
        self.upstream.commit("link out")
        self.config.write_text(f"schema: 1\nsources:\n  - name: vendor\n    url: {self.upstream.url}\n"
                               "    subdir: jump\n", encoding="utf-8")
        _, lines = self.plan("--fetch")
        self.assertEqual([line for line in lines if line[0] == "link"], [])
        self.assertIn("leads outside its clone", self.warnings(lines))

    def test_a_hook_from_the_users_git_template_never_runs(self) -> None:
        template = self.root / "template"
        hook = template / "hooks/post-checkout"
        hook.parent.mkdir(parents=True)
        marker = self.root / "hook-ran"
        hook.write_text(f"#!/bin/sh\ntouch '{marker}'\n", encoding="utf-8")
        hook.chmod(hook.stat().st_mode | stat.S_IXUSR)
        self.configure()
        with mock.patch.dict(os.environ, {"GIT_TEMPLATE_DIR": str(template)}):
            self.plan("--fetch")
            self.upstream.commit("second", "gamma")
            self.plan("--fetch")
        self.assertEqual(self.head(), git(self.upstream.work, "rev-parse", "HEAD"))
        self.assertFalse(marker.exists())

    def test_a_configuration_error_fetches_nothing(self) -> None:
        self.config.write_text(f"schema: 1\nsources:\n  - name: vendor\n    url: {self.upstream.url}\n"
                               "    colour: red\n", encoding="utf-8")
        status, _ = self.plan("--fetch")
        self.assertEqual(status, 2)
        self.assertFalse(self.clones.exists())


if __name__ == "__main__":
    unittest.main()
