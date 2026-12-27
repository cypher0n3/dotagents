#!/usr/bin/env python3
"""Offline tests for scripts/external_skills.py."""

from __future__ import annotations

import contextlib
import io
import os
import shutil
import subprocess
import unittest
from pathlib import Path
from unittest import mock

from git_test_support import git
from external_skills_test_support import (END, REPO, START, CommandTestCase, TempTestCase, external_skills,
                                          make_skill, skill_copies)


class ConfigDiscoveryTest(TempTestCase):
    """The XDG file wins over the repository-root file, with a warning."""

    def write(self, path: Path) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("schema: 1\nsources: []\n", encoding="utf-8")
        return path

    def test_without_either_file_there_is_no_configuration(self) -> None:
        warnings: list[str] = []
        self.assertIsNone(external_skills.find_config(self.repo, warnings))
        self.assertEqual(warnings, [])

    def test_repository_root_file_is_used_alone(self) -> None:
        local = self.write(self.repo / "external-skills.yaml")
        self.assertEqual(external_skills.find_config(self.repo, []), local)

    def test_xdg_file_wins_and_warns(self) -> None:
        local = self.write(self.repo / "external-skills.yaml")
        xdg = self.write(self.home / ".config/dotagents/external-skills.yaml")
        warnings: list[str] = []
        self.assertEqual(external_skills.find_config(self.repo, warnings), xdg)
        self.assertEqual(warnings, [f"{local} is ignored because {xdg} exists"])

    def test_xdg_config_home_is_honored_and_blank_is_ignored(self) -> None:
        custom = self.write(self.root / "xdg/dotagents/external-skills.yaml")
        with mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": str(self.root / "xdg")}):
            self.assertEqual(external_skills.find_config(self.repo, []), custom)
        default = self.write(self.home / ".config/dotagents/external-skills.yaml")
        with mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": "  "}):
            self.assertEqual(external_skills.find_config(self.repo, []), default)


class ValidationTest(TempTestCase):
    """Every configuration error is reported, and any error stops the install."""

    def load(self, text: str) -> list:
        path = self.root / "external-skills.yaml"
        path.write_text(text, encoding="utf-8")
        return external_skills.load_sources(path)

    def assert_error(self, text: str, *expected: str) -> None:
        with self.assertRaises(external_skills.ConfigError) as caught:
            self.load(text)
        for message in expected:
            self.assertIn(message, str(caught.exception))

    def test_documented_path_source(self) -> None:
        sources = self.load("schema: 1\nsources:\n  - name: team\n    path: /src/team\n"
                            "    prefix: team-\n    exclude: [scratch]\n")
        self.assertEqual(sources, [external_skills.Source("team", Path("/src/team"), "team-",
                                                          frozenset({"scratch"}))])

    def test_tracked_example_is_valid(self) -> None:
        sources = external_skills.load_sources(REPO / "external-skills.example.yaml")
        self.assertEqual(sources[0], external_skills.Source("team", self.home / "src/team-skills/skills", "team-",
                                                            frozenset({"scratch"})))
        self.assertEqual([source.name for source in sources], ["team", "vendor"])

    def test_paths_expand_home_variables_and_relative(self) -> None:
        with mock.patch.dict(os.environ, {"SKILLS_ROOT": "/opt/skills"}):
            sources = self.load("schema: 1\nsources:\n  - name: a\n    path: ~/x\n"
                                "  - name: b\n    path: $SKILLS_ROOT/y\n  - name: c\n    path: rel/z\n")
        self.assertEqual([source.path for source in sources],
                         [self.home / "x", Path("/opt/skills/y"), self.root / "rel/z"])

    def test_top_level_errors(self) -> None:
        cases = (
            ("schema: 1\nsources: []\nextra: 1\n", "unknown key 'extra'"),
            ("schema: 2\nsources: []\n", "'schema' must be 1"),
            ("schema: 1\n", "'sources' must be a list"),
            ("schema: 1\nsources: [a]\n", "source 1: must be a mapping"),
            ("schema: 1\nsources: &x\n", "unsupported YAML syntax"),
        )
        for text, message in cases:
            with self.subTest(message=message):
                self.assert_error(text, message)

    def test_source_errors(self) -> None:
        cases = (
            ("  - name: a\n    path: p\n    colour: red\n", "unknown key 'colour'"),
            ("  - path: p\n", "'name' is required"),
            ("  - name: a\n    path: p\n    url: https://x/y.git\n", "exactly one of 'path' or 'url'"),
            ("  - name: a\n", "exactly one of 'path' or 'url'"),
            ("  - name: a\n    url: ftp://x/y.git\n", "'url' must start with https://, ssh://, file://"),
            ("  - name: a\n    path: p\n    subdir: s\n", "'subdir' applies to 'url' sources only"),
            ("  - name: a\n    path: 3\n", "'path' must be a string"),
            ("  - name: a\n    path: p\n    prefix: 4\n", "'prefix' must be a string"),
            ("  - name: a\n    path: p\n    exclude: x\n", "'exclude' must be a list"),
            ("  - name: a\n    path: p\n  - name: a\n    path: q\n", "source 2: duplicate name 'a'"),
        )
        for sources, message in cases:
            with self.subTest(message=message):
                self.assert_error("schema: 1\nsources:\n" + sources, message)

    def test_all_errors_are_reported_together(self) -> None:
        self.assert_error("schema: 1\nsources:\n  - path: p\n  - name: b\n", "source 1:", "source 2:")


class PlanTest(TempTestCase):
    """Names resolve tracked first, then in configuration order, with prefixes on clashes."""

    def setUp(self) -> None:
        super().setUp()
        self.skills = self.repo / "skills"
        make_skill(self.skills, "tracked")
        self.team = self.root / "team"
        self.vendor = self.root / "vendor"

    def plan(self, *sources, managed=(), tracked=("tracked",)):
        warnings: list[str] = []
        actions = external_skills.plan_actions(self.skills, list(sources), list(managed), set(tracked), warnings)
        return actions, warnings

    def source(self, name: str, folder: Path, prefix: str = "", exclude=()) -> external_skills.Source:
        return external_skills.Source(name, folder, prefix, frozenset(exclude))

    def test_links_skills_and_ignores_non_skill_folders(self) -> None:
        make_skill(self.team, "review")
        (self.team / "notes").mkdir()
        (self.team / "README.md").write_text("x", encoding="utf-8")
        actions, warnings = self.plan(self.source("team", self.team))
        self.assertEqual(actions, [("link", "review", str(self.team / "review"))])
        self.assertEqual(warnings, [])

    def test_tracked_skills_win_and_clashes_warn(self) -> None:
        make_skill(self.team, "tracked")
        actions, warnings = self.plan(self.source("team", self.team))
        self.assertEqual(actions, [])
        self.assertEqual(warnings, [f"source team: skipped {self.team / 'tracked'}; the name tracked is taken by "
                                    f"{self.skills / 'tracked'}"])

    def test_tracked_name_wins_even_without_a_folder_and_untracked_entries_count(self) -> None:
        make_skill(self.team, "gone")
        make_skill(self.team, "handmade")
        (self.skills / "handmade").mkdir()
        actions, warnings = self.plan(self.source("team", self.team), tracked=("tracked", "gone"))
        self.assertEqual(actions, [])
        self.assertEqual(len(warnings), 2)

    def test_configuration_order_then_prefix_copy(self) -> None:
        make_skill(self.team, "lint")
        make_skill(self.vendor, "lint")
        make_skill(self.vendor, "tracked")
        actions, warnings = self.plan(self.source("team", self.team), self.source("vendor", self.vendor, "v-"))
        self.assertEqual(actions, [("link", "lint", str(self.team / "lint")),
                                   ("copy", "v-lint", str(self.vendor / "lint")),
                                   ("copy", "v-tracked", str(self.vendor / "tracked"))])
        self.assertEqual(warnings, [])

    def test_prefixed_name_taken_is_skipped(self) -> None:
        make_skill(self.skills, "v-tracked")
        make_skill(self.vendor, "tracked")
        actions, warnings = self.plan(self.source("vendor", self.vendor, "v-"))
        self.assertEqual(actions, [])
        self.assertIn("and v-tracked by", warnings[0])

    def test_invalid_names_are_skipped_on_the_final_name(self) -> None:
        team = self.root / "odd"
        for name in ("-foo", "*", "My Skill", "under_score", "a--b", "z\nremove\tREADME.md\tlink", "good"):
            make_skill(team, name)
        make_skill(team, "tracked")
        actions, warnings = self.plan(self.source("odd", team, prefix="../"))
        self.assertEqual([action[:2] for action in actions], [("link", "good")])
        self.assertEqual(len([line for line in warnings if "is not a valid skill name" in line
                              or "control character" in line]), 7)

    def test_exclude_and_missing_folder(self) -> None:
        make_skill(self.team, "scratch")
        make_skill(self.team, "keep")
        actions, warnings = self.plan(self.source("team", self.team, exclude=["scratch"]),
                                      self.source("vendor", self.vendor))
        self.assertEqual(actions, [("link", "keep", str(self.team / "keep"))])
        self.assertEqual(warnings, [f"source vendor: {self.vendor} is not a folder; skipped"])

    def test_existing_link_is_ok_and_a_moved_source_is_relinked(self) -> None:
        review = make_skill(self.team, "review")
        (self.skills / "review").symlink_to(review)
        actions, _ = self.plan(self.source("team", self.team), managed=["review"])
        self.assertEqual(actions, [("ok", "review", str(review))])

        moved = make_skill(self.vendor, "review")
        actions, _ = self.plan(self.source("vendor", self.vendor), managed=["review"])
        self.assertEqual(actions, [("remove", "review", "link"), ("link", "review", str(moved))])

    def test_copies_are_refreshed(self) -> None:
        make_skill(self.vendor, "tracked")
        skill_copies.install_copy(self.skills, "v-tracked", self.vendor / "tracked")
        actions, _ = self.plan(self.source("vendor", self.vendor, "v-"), managed=["v-tracked"])
        self.assertEqual(actions, [("copy", "v-tracked", str(self.vendor / "tracked"))])

    def test_a_tracked_skill_in_a_managed_name_is_never_removed(self) -> None:
        # Upstream now ships skills/v-tracked where an installer-made copy used to be;
        # the stale copy marker survives inside the tracked folder.
        make_skill(self.vendor, "tracked")
        skill_copies.install_copy(self.skills, "v-tracked", self.vendor / "tracked")
        for sources in ((), (self.source("vendor", self.vendor, "v-"),)):
            with self.subTest(sources=sources):
                actions, warnings = self.plan(*sources, managed=["v-tracked"], tracked=("tracked", "v-tracked"))
                self.assertEqual([action for action in actions if action[1] == "v-tracked"], [])
                self.assertIn(f"{self.skills / 'v-tracked'} is tracked by git; left in place and dropped from the"
                              " managed block", warnings)

    def test_stale_entries_are_removed_only_when_installer_made(self) -> None:
        old = make_skill(self.team, "old")
        (self.skills / "old-link").symlink_to(old)
        make_skill(self.vendor, "x")
        skill_copies.install_copy(self.skills, "old-copy", self.vendor / "x")
        (self.skills / "replaced").mkdir()
        actions, warnings = self.plan(managed=["old-link", "old-copy", "replaced", "vanished"])
        self.assertEqual(actions, [("remove", "old-link", "link"), ("remove", "old-copy", "copy")])
        self.assertEqual(warnings, [f"{self.skills / 'replaced'} is no longer an installer-made link or copy; "
                                    "left in place and dropped from the managed block"])

    def test_replaced_entry_keeps_its_name(self) -> None:
        make_skill(self.team, "replaced")
        (self.skills / "replaced").mkdir()
        actions, warnings = self.plan(self.source("team", self.team), managed=["replaced"])
        self.assertEqual(actions, [])
        self.assertEqual(len(warnings), 2)


class CommandTest(CommandTestCase):
    """The commands the installers run, against a real git clone."""

    def test_plan_with_prefix_and_block_round_trip(self) -> None:
        self.config.write_text(f"schema: 1\nsources:\n  - name: team\n    path: {self.team}\n    prefix: t-\n",
                               encoding="utf-8")
        status, output = self.run_main("plan")
        self.assertEqual(status, 0)
        self.assertEqual(output.splitlines(), [f"link\treview\t{self.team / 'review'}",
                                               f"copy\tt-tracked\t{self.team / 'tracked'}"])
        self.assertEqual(self.run_main("write-block", "review", "t-tracked")[0], 0)
        exclude = self.repo / ".git/info/exclude"
        self.assertIn(f"{START}\n# installed in checkout: {self.repo}\n/skills/review\n/skills/t-tracked\n{END}\n",
                      exclude.read_text(encoding="utf-8"))

    def test_block_keeps_git_status_clean(self) -> None:
        self.config.write_text(f"schema: 1\nsources:\n  - name: team\n    path: {self.team}\n    prefix: t-\n",
                               encoding="utf-8")
        (self.repo / "skills/review").symlink_to(self.team / "review")
        self.run_main("copy", "t-tracked", str(self.team / "tracked"))
        self.run_main("write-block", "review", "t-tracked")
        status = subprocess.run(["git", "-C", str(self.repo), "status", "--porcelain", "--untracked-files=all"],
                                check=True, capture_output=True, text=True)
        self.assertEqual([line for line in status.stdout.splitlines() if line.startswith("??")],
                         ["?? external-skills.yaml"])

    def test_config_error_exits_two_and_plans_nothing(self) -> None:
        self.config.write_text("schema: 1\nsources:\n  - name: v\n    colour: red\n    path: p\n", encoding="utf-8")
        (self.repo / "skills/old").symlink_to(self.team / "review")
        self.run_main("write-block", "old")
        status, output = self.run_main("plan")
        self.assertEqual(status, 2)
        self.assertEqual(len(output.splitlines()), 1)
        self.assertTrue(output.startswith("error\t"))
        self.assertIn("unknown key 'colour'", output)

    def test_copy_and_remove_commands_report_failures(self) -> None:
        (self.repo / "skills/mine").mkdir()
        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr):
            self.assertEqual(self.run_main("remove", "mine")[0], 1)
            self.assertEqual(self.run_main("copy", "mine", str(self.team / "review"))[0], 1)
        self.assertIn("not an installer-made copy", stderr.getvalue())
        self.assertEqual(self.run_main("copy", "t-review", str(self.team / "review"))[0], 0)
        self.assertEqual(self.run_main("remove", "t-review")[0], 0)
        self.assertFalse((self.repo / "skills/t-review").exists())

    def test_write_block_warns_about_a_missing_end_marker(self) -> None:
        exclude = self.repo / ".git/info/exclude"
        exclude.write_text(f"{START}\n/skills/a\nmine\n", encoding="utf-8")
        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr):
            self.run_main("write-block", "b")
        self.assertIn("no end marker", stderr.getvalue())
        self.assertEqual(exclude.read_text(encoding="utf-8"),
                         f"/skills/a\nmine\n{START}\n# installed in checkout: {self.repo}\n/skills/b\n{END}\n")

    def test_without_config_stale_entries_are_removed(self) -> None:
        (self.repo / "skills/old").symlink_to(self.team / "review")
        self.run_main("write-block", "old")
        self.assertEqual(self.run_main("plan"), (0, "remove\told\tlink\n"))

    def test_a_link_another_tool_put_at_a_recorded_name_is_never_removed(self) -> None:
        link = self.repo / "skills/old"
        link.symlink_to(self.team / "review")
        self.run_main("write-block", "old")
        link.unlink()
        link.symlink_to(self.team)
        self.assertEqual(self.run_main("plan"),
                         (0, f"skip\told\texternal link without SKILL.md -> {self.team}\n"))

    def test_another_tools_link_to_a_configured_skill_is_used_but_never_owned(self) -> None:
        (self.repo / "skills/review").symlink_to(self.team / "review")
        self.config.write_text(f"schema: 1\nsources:\n  - name: team\n    path: {self.team}\n"
                               "    exclude: [tracked]\n", encoding="utf-8")
        self.assertEqual(self.run_main("plan"), (0, f"keep\treview\t{self.repo / 'skills/review'}\n"))
        self.run_main("write-block")
        self.config.unlink()
        self.assertEqual(self.run_main("plan"), (0, f"skip\treview\texternal link -> {self.team / 'review'}\n"))

    def test_config_error_still_lists_links_to_skip_and_refreshes_the_block(self) -> None:
        (self.repo / "skills/mine").symlink_to(self.team / "review")
        self.run_main("write-block", "mine")
        (self.repo / "skills/omarchy-x").symlink_to(self.root / "gone")
        self.config.write_text("schema: 2\n", encoding="utf-8")
        status, output = self.run_main("plan")
        self.assertEqual(status, 2)
        self.assertEqual(output.splitlines()[0], f"skip\tomarchy-x\tdangling link -> {self.root / 'gone'}")
        self.assertIn("updated the managed block", self.run_main("refresh-block")[1])
        text = (self.repo / ".git/info/exclude").read_text(encoding="utf-8")
        self.assertIn("# installed in checkout: " + str(self.repo) + "\n/skills/mine\n", text)
        self.assertIn("/skills/omarchy-x\n", text)


class ForeignLinkTest(CommandTestCase):
    """Links that dangle, loop, or leave the repository by their real path belong to another tool."""

    def skipped(self, repo: Path) -> list[str]:
        return [line for line in external_skills.build_plan(repo)[0] if line.startswith("skip\t")]

    def test_links_are_told_apart_by_their_real_path(self) -> None:
        skills = self.repo / "skills"
        (self.root / "empty").mkdir()
        (self.repo / "inner").symlink_to(self.team / "review")
        targets = {"alias": skills / "tracked", "empty": self.root / "empty", "gone": self.root / "gone",
                   "loop": skills / "loop", "loop-a": skills / "loop-b", "loop-b": skills / "loop-a",
                   "sneaky": self.repo / "inner"}
        for name, target in targets.items():
            (skills / name).symlink_to(target)
        via = self.root / "via"
        via.symlink_to(self.repo)
        reasons = {"empty": "external link without SKILL.md", "sneaky": "external link"}
        expected = [f"skip\t{name}\t{reasons.get(name, 'dangling link')} -> {target}"
                    for name, target in targets.items() if name != "alias"]
        for repo in (self.repo, via):
            with self.subTest(repo=repo):
                self.assertEqual(self.skipped(repo), expected)

    def test_worktrees_have_their_own_sections(self) -> None:
        git(self.repo, "commit", "-qm", "s")
        worktree = self.root / "wt"
        subprocess.run(["git", "-C", str(self.repo), "worktree", "add", "-q", str(worktree)], check=True)
        sections = {}
        for repo, name in ((self.repo, "omarchy-main"), (worktree, "omarchy-wt")):
            (repo / "skills" / name).symlink_to(self.root / "gone")
            self.assertEqual(external_skills.write_block(repo, []), 0)
            sections[str(repo)] = external_skills.exclude_block.Section({}, [name])
        text = (self.repo / ".git/info/exclude").read_text(encoding="utf-8")
        self.assertEqual(external_skills.exclude_block.parse(text, []).sections, sections)

    def test_outside_a_clone_links_are_still_skipped(self) -> None:
        shutil.rmtree(self.repo / ".git")
        (self.repo / "skills/omarchy-x").symlink_to(self.root / "gone")
        self.assertEqual(external_skills.build_plan(self.repo),
                         ([f"skip\tomarchy-x\tdangling link -> {self.root / 'gone'}"], 0))


class NoGitTest(TempTestCase):
    """Outside a git clone there is nowhere to record external skills."""

    def setUp(self) -> None:
        super().setUp()
        for target, name in ((external_skills, "git_output"), (external_skills.tracked_skills, "tracked_names")):
            patcher = mock.patch.object(target, name, return_value=None)
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_config_without_clone_is_an_error(self) -> None:
        (self.repo / "external-skills.yaml").write_text("schema: 1\nsources: []\n", encoding="utf-8")
        lines, status = external_skills.build_plan(self.repo)
        self.assertEqual(status, 2)
        self.assertIn("is not a git clone", lines[0])

    def test_a_block_without_a_readable_clone_is_an_error(self) -> None:
        (self.repo / ".git/info").mkdir(parents=True)
        text = f"{START}\n# installed in checkout: {self.repo}\n/skills/a\n{END}\n"
        (self.repo / ".git/info/exclude").write_text(text, encoding="utf-8")
        lines, status = external_skills.build_plan(self.repo)
        self.assertEqual(status, 2)
        self.assertIn("is not a git clone", lines[0])

    def test_no_config_and_no_clone_is_a_no_op(self) -> None:
        self.assertEqual(external_skills.build_plan(self.repo), ([], 0))
        self.assertEqual(external_skills.write_block(self.repo, []), 0)
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(external_skills.write_block(self.repo, ["a"]), 1)

    def test_plain_git_directory_is_used(self) -> None:
        (self.repo / ".git").mkdir()
        self.assertEqual(external_skills.write_block(self.repo, ["a"]), 0)
        self.assertEqual(external_skills.read_managed(self.repo, self.repo / ".git/info/exclude", []), ["a"])


if __name__ == "__main__":
    unittest.main()
