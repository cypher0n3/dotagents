#!/usr/bin/env python3
"""Offline tests for scripts/external_skills.py."""

from __future__ import annotations

import contextlib
import importlib.util
import io
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("external_skills", REPO / "scripts" / "external_skills.py")
external_skills = importlib.util.module_from_spec(SPEC)
sys.modules["external_skills"] = external_skills
SPEC.loader.exec_module(external_skills)

START, END = external_skills.BLOCK_START, external_skills.BLOCK_END


def make_skill(folder: Path, name: str, front: str | None = None) -> Path:
    """Create a skill folder whose SKILL.md names it."""
    skill = folder / name
    skill.mkdir(parents=True)
    text = front if front is not None else f"---\nname: {name}\ndescription: d\n---\n# {name}\n"
    (skill / "SKILL.md").write_text(text, encoding="utf-8")
    return skill


class TempTestCase(unittest.TestCase):
    """Gives each test a temporary root, a home, and an environment without XDG_CONFIG_HOME."""

    def setUp(self) -> None:
        self.root = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)
        self.home = self.root / "home"
        self.home.mkdir()
        environment = {key: value for key, value in os.environ.items() if key != "XDG_CONFIG_HOME"}
        environment["HOME"] = str(self.home)
        patcher = mock.patch.dict(os.environ, environment, clear=True)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.repo = self.root / "repo"
        (self.repo / "skills").mkdir(parents=True)


class ConfigDiscoveryTest(TempTestCase):
    """The XDG file wins over the repository-root file, with a warning."""

    def write(self, path: Path) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("schema: 1\nsources: []\n", encoding="utf-8")
        return path

    def test_neither_file(self) -> None:
        warnings: list[str] = []
        self.assertIsNone(external_skills.find_config(self.repo, warnings))
        self.assertEqual(warnings, [])

    def test_repository_root_file(self) -> None:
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
        self.assertEqual(sources, [external_skills.Source("team", self.home / "src/team-skills/skills", "team-",
                                                          frozenset({"scratch"}))])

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
            ("  - name: a\n    url: https://x/y.git\n    ref: main\n", "'url' sources are not supported yet"),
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
        external_skills.install_copy(self.skills, "v-tracked", self.vendor / "tracked")
        actions, _ = self.plan(self.source("vendor", self.vendor, "v-"), managed=["v-tracked"])
        self.assertEqual(actions, [("copy", "v-tracked", str(self.vendor / "tracked"))])

    def test_a_tracked_skill_in_a_managed_name_is_never_removed(self) -> None:
        # Upstream now ships skills/v-tracked where an installer-made copy used to be;
        # the stale copy marker survives inside the tracked folder.
        make_skill(self.vendor, "tracked")
        external_skills.install_copy(self.skills, "v-tracked", self.vendor / "tracked")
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
        external_skills.install_copy(self.skills, "old-copy", self.vendor / "x")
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


class BlockTest(TempTestCase):
    """Only the text between the markers is ever rewritten."""

    def render(self, text: str, names: list[str]) -> str:
        warnings: list[str] = []
        rendered = external_skills.render_block(text, names, warnings)
        self.assertEqual(warnings, [])
        return rendered

    def test_render_appends_replaces_and_clears(self) -> None:
        self.assertEqual(self.render("*.log\n", []), "*.log\n")
        added = self.render("*.log\n", ["b", "a"])
        self.assertEqual(added, f"*.log\n{START}\n/skills/a\n/skills/b\n{END}\n")
        around = added + "after\n"
        self.assertEqual(self.render(around, ["c"]), f"*.log\n{START}\n/skills/c\n{END}\nafter\n")
        self.assertEqual(self.render(around, []), f"*.log\n{START}\n{END}\nafter\n")

    def test_without_an_end_marker_the_users_patterns_survive(self) -> None:
        unterminated = f"keep\n{START}\n/skills/a\n/skills/b\n*.log\n/skills/mine\n"
        warnings: list[str] = []
        self.assertEqual(external_skills.render_block(unterminated, ["z"], warnings),
                         f"keep\n{START}\n/skills/z\n{END}\n*.log\n/skills/mine\n")
        self.assertEqual(len(warnings), 1)
        self.assertIn("no end marker", warnings[0])
        path = self.root / "exclude"
        path.write_text(unterminated, encoding="utf-8")
        warnings = []
        self.assertEqual(external_skills.read_block(path, warnings), ["a", "b"])
        self.assertEqual(len(warnings), 1)

    def test_read_block(self) -> None:
        path = self.root / "exclude"
        self.assertEqual(external_skills.read_block(None, []), [])
        self.assertEqual(external_skills.read_block(path, []), [])
        path.write_text(f"/skills/outside\n{START}\n/skills/a\n/skills/b/\n# note\n/skills/\n{END}\n", encoding="utf-8")
        warnings: list[str] = []
        self.assertEqual(external_skills.read_block(path, warnings), ["a", "b"])
        self.assertEqual(warnings, [])


class CopyTest(TempTestCase):
    """A renamed copy carries its new name and the installer's marker."""

    def test_copy_rewrites_name_and_marks_copy(self) -> None:
        source = make_skill(self.root / "src", "lint", "---\ndescription: d\nname: lint\n---\n# Lint\nname: body\n")
        (source / "notes.txt").write_text("n", encoding="utf-8")
        external_skills.install_copy(self.repo / "skills", "v-lint", source)
        copy = self.repo / "skills/v-lint"
        self.assertEqual((copy / "SKILL.md").read_text(encoding="utf-8"),
                         "---\ndescription: d\nname: v-lint\n---\n# Lint\nname: body\n")
        self.assertEqual((copy / "notes.txt").read_text(encoding="utf-8"), "n")
        self.assertEqual((copy / external_skills.COPY_MARKER).read_text(encoding="utf-8"), f"{source}\n")
        self.assertEqual(external_skills.entry_kind(copy), "copy")
        self.assertEqual((source / "SKILL.md").read_text(encoding="utf-8").count("name: lint"), 1)

    def test_rename_inserts_a_missing_name(self) -> None:
        path = self.root / "SKILL.md"
        path.write_text("---\ndescription: d\n---\n# T\n", encoding="utf-8")
        external_skills.rename_skill(path, "new")
        self.assertEqual(path.read_text(encoding="utf-8"), "---\nname: new\ndescription: d\n---\n# T\n")

    def test_skill_without_front_matter_is_not_copied(self) -> None:
        for text in ("# T\n", ""):
            with self.subTest(text=text):
                source = make_skill(self.root / f"src{len(text)}", "bare", text)
                with self.assertRaisesRegex(external_skills.CopyError, "no front matter"):
                    external_skills.install_copy(self.repo / "skills", "v-bare", source)
                self.assertEqual(sorted(path.name for path in (self.repo / "skills").iterdir()), [])

    def test_failed_refresh_keeps_the_earlier_copy(self) -> None:
        skills = self.repo / "skills"
        source = make_skill(self.root / "src", "lint")
        external_skills.install_copy(skills, "v-lint", source)
        (source / "SKILL.md").write_bytes(b"---\nname: \xff\n---\n")
        with self.assertRaisesRegex(external_skills.CopyError, "failed"):
            external_skills.install_copy(skills, "v-lint", source)
        self.assertEqual(sorted(path.name for path in skills.iterdir()), ["v-lint"])
        self.assertEqual(external_skills.entry_kind(skills / "v-lint"), "copy")
        self.assertIn("name: v-lint", (skills / "v-lint/SKILL.md").read_text(encoding="utf-8"))

    def test_refresh_replaces_the_copy(self) -> None:
        skills = self.repo / "skills"
        source = make_skill(self.root / "src", "lint")
        external_skills.install_copy(skills, "v-lint", source)
        (skills / "v-lint/stale.md").write_text("s", encoding="utf-8")
        (source / "new.md").write_text("n", encoding="utf-8")
        external_skills.install_copy(skills, "v-lint", source)
        self.assertEqual(sorted(path.name for path in skills.iterdir()), ["v-lint"])
        self.assertEqual(sorted(path.name for path in (skills / "v-lint").iterdir()),
                         [external_skills.COPY_MARKER, "SKILL.md", "new.md"])

    def test_copy_refuses_to_replace_what_it_did_not_make(self) -> None:
        source = make_skill(self.root / "src", "lint")
        (self.repo / "skills/v-lint").mkdir()
        with self.assertRaisesRegex(external_skills.CopyError, "not an installer-made copy"):
            external_skills.install_copy(self.repo / "skills", "v-lint", source)

    def test_remove_deletes_a_copy_without_following_links(self) -> None:
        skills = self.repo / "skills"
        outside = make_skill(self.root / "outside", "kept")
        source = make_skill(self.root / "src", "lint")
        (source / "link").symlink_to(outside, target_is_directory=True)
        external_skills.install_copy(skills, "v-lint", source)
        self.assertTrue((skills / "v-lint/link").is_symlink())
        external_skills.remove_copy(skills, "v-lint")
        self.assertFalse(os.path.lexists(skills / "v-lint"))
        self.assertTrue((outside / "SKILL.md").is_file())

    def test_remove_refuses_anything_but_a_copy(self) -> None:
        skills = self.repo / "skills"
        (skills / "mine").mkdir()
        (skills / "link").symlink_to(self.root, target_is_directory=True)
        for name in ("mine", "link", "missing"):
            with self.subTest(name=name), self.assertRaisesRegex(external_skills.CopyError, "not an installer-made"):
                external_skills.remove_copy(skills, name)
        self.assertTrue((skills / "mine").is_dir())

    def test_entry_kinds(self) -> None:
        skills = self.repo / "skills"
        self.assertEqual(external_skills.entry_kind(skills / "none"), "missing")
        (skills / "dangling").symlink_to(self.root / "nowhere")
        self.assertEqual(external_skills.entry_kind(skills / "dangling"), "link")
        (skills / "real").mkdir()
        self.assertEqual(external_skills.entry_kind(skills / "real"), "other")


@unittest.skipUnless(shutil.which("git"), "requires git")
class CommandTest(TempTestCase):
    """The commands the installers run, against a real git clone."""

    def setUp(self) -> None:
        super().setUp()
        subprocess.run(["git", "init", "-q", str(self.repo)], check=True)
        make_skill(self.repo / "skills", "tracked")
        subprocess.run(["git", "-C", str(self.repo), "add", "skills"], check=True)
        self.config = self.repo / "external-skills.yaml"
        self.team = self.root / "team"
        make_skill(self.team, "tracked")
        make_skill(self.team, "review")

    def run_main(self, *args: str) -> tuple[int, str]:
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            status = external_skills.main(["--repo", str(self.repo), *args])
        return status, output.getvalue()

    def test_plan_with_prefix_and_block_round_trip(self) -> None:
        self.config.write_text(f"schema: 1\nsources:\n  - name: team\n    path: {self.team}\n    prefix: t-\n",
                               encoding="utf-8")
        status, output = self.run_main("plan")
        self.assertEqual(status, 0)
        self.assertEqual(output.splitlines(), [f"link\treview\t{self.team / 'review'}",
                                               f"copy\tt-tracked\t{self.team / 'tracked'}"])
        self.assertEqual(self.run_main("write-block", "review", "t-tracked")[0], 0)
        exclude = self.repo / ".git/info/exclude"
        self.assertIn(f"{START}\n/skills/review\n/skills/t-tracked\n{END}\n", exclude.read_text(encoding="utf-8"))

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
        self.config.write_text("schema: 1\nsources:\n  - name: v\n    url: https://x/y.git\n", encoding="utf-8")
        (self.repo / "skills/old").symlink_to(self.team / "review")
        self.run_main("write-block", "old")
        status, output = self.run_main("plan")
        self.assertEqual(status, 2)
        self.assertEqual(len(output.splitlines()), 1)
        self.assertTrue(output.startswith("error\t"))
        self.assertIn("not supported yet", output)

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
        self.assertEqual(exclude.read_text(encoding="utf-8"), f"{START}\n/skills/b\n{END}\nmine\n")

    def test_without_config_stale_entries_are_removed(self) -> None:
        (self.repo / "skills/old").symlink_to(self.team / "review")
        self.run_main("write-block", "old")
        self.assertEqual(self.run_main("plan"), (0, "remove\told\tlink\n"))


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
        (self.repo / ".git/info/exclude").write_text(f"{START}\n/skills/a\n{END}\n", encoding="utf-8")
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
        self.assertEqual(external_skills.read_block(self.repo / ".git/info/exclude", []), ["a"])


if __name__ == "__main__":
    unittest.main()
