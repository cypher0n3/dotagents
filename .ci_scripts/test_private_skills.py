#!/usr/bin/env python3
"""Offline tests for scripts/private_skills.py and the private-skills lines of the external-skills plan."""

from __future__ import annotations

import importlib.util
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from git_test_support import write_strays
from repo_copy import isolated_environ, xorc_cases

REPO = Path(__file__).resolve().parents[1]


def load_script(name: str):
    """Import a module from scripts/, which is not a package."""
    spec = importlib.util.spec_from_file_location(name, REPO / "scripts" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


private_skills = load_script("private_skills")
external_skills = load_script("external_skills")

TRACKED = "---\nname: review\ndescription: Review things. Use this skill when reviewing.\n---\n# Review\n\nBody.\n"
ADDENDUM = "# Review Addendum\n\nExtra rule.\n\n## Notes\n\n```md\n# not a heading\n## nor this\n```\n"


def write(path: Path, text: str = "") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


class AddendumTest(unittest.TestCase):
    """The addendum rules: no front matter, exactly one leading H1, other headings demoted outside fences."""

    def test_merged_text(self) -> None:
        merged = private_skills.merged_skill_text(TRACKED, ADDENDUM, "a")
        self.assertEqual(merged, TRACKED + "\n## Private Addendum\n\nExtra rule.\n\n### Notes\n\n"
                         "```md\n# not a heading\n## nor this\n```\n")

    def test_invalid_addenda(self) -> None:
        cases = {"---\nname: x\n---\n# T\n": "front matter", "Intro\n# T\n": "one H1", "": "one H1",
                 "## Only H2\n": "one H1", "# T\n\n# Again\n": "second H1"}
        for text, message in cases.items():
            with self.subTest(text=text), self.assertRaisesRegex(private_skills.BuildError, message):
                private_skills.addendum_body(text, "where")

    def test_tilde_fence_is_not_closed_by_backticks(self) -> None:
        body = private_skills.addendum_body("# T\n~~~\n```\n# inside\n~~~\n## After\n", "w")
        self.assertEqual(body, ["~~~", "```", "# inside", "~~~", "### After"])


class RepoTestCase(unittest.TestCase):
    """A throwaway clone with one tracked skill, review."""

    def setUp(self) -> None:
        home = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, home, ignore_errors=True)
        patcher = isolated_environ(home)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.repo = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.repo, ignore_errors=True)
        subprocess.run(["git", "init", "-q", str(self.repo)], check=True)
        write(self.repo / "skills/review/SKILL.md", TRACKED)
        write(self.repo / "skills/review/references/guide.md", "public guide\n")
        write(self.repo / "skills/review/references/keep.md", "public keep\n")
        subprocess.run(["git", "-C", str(self.repo), "add", "skills"], check=True)
        self.private = self.repo / "private-skills"
        self.xorc = self.repo.parent / f"{self.repo.name}-xorc"
        self.addCleanup(shutil.rmtree, self.xorc, ignore_errors=True)

    def plan(self, xorc: Path | None = None) -> list[list[str]]:
        lines, status = external_skills.build_plan(self.repo, xorc)
        self.assertEqual(status, 0, lines)
        return [line.split("\t") for line in lines]

    def configure(self, text: str) -> None:
        write(self.repo / "external-skills.yaml", "schema: 1\nsources:\n" + text)


@unittest.skipUnless(shutil.which("git"), "requires git")
class ModeTest(RepoTestCase):
    """The closed mode rule and the plan lines each mode produces."""

    def test_modes(self) -> None:
        write(self.private / "review/SKILL.addendum.md", ADDENDUM)
        write(self.private / "own/SKILL.md", "---\nname: own\n---\n# Own\n")
        write(self.private / "orphan/SKILL.addendum.md", ADDENDUM)
        plan = self.plan()
        self.assertIn(["extend", "review", str(self.repo / ".cache/private-skills/review")], plan)
        self.assertIn(["link", "own", str(self.private / "own")], plan)
        self.assertIn(["problem", "private-skills/orphan/SKILL.addendum.md extends no tracked skill; skipped"], plan)

    def test_files_that_systems_drop_are_ignored(self) -> None:
        folders = (self.private, self.private / "review", self.repo / "skills/review")
        (self.private / "review").mkdir(parents=True)
        write_strays(*folders)
        self.assertEqual(self.plan(), [])
        write(self.private / "review/SKILL.addendum.md", ADDENDUM)
        write(self.repo / "skills/review/notes.tmp/kept.md")
        write(self.private / "review/notes.tmp/own.md")
        copy = private_skills.build_merged(self.repo, "review")
        self.assertEqual(sorted(path.name for path in copy.iterdir()),
                         [private_skills.COPY_MARKER, "SKILL.md", "notes.tmp", "references"])
        self.assertEqual(len(list((copy / "notes.tmp").iterdir())), 2)

    def test_stray_files_of_a_merged_copy_stay(self) -> None:
        write(self.private / "review/SKILL.addendum.md", ADDENDUM)
        copy = private_skills.build_merged(self.repo, "review")
        for path in (copy / ".DS_Store", copy / "references/a.swp", copy / "gone/b.bak"):
            write(path, path.name)
        private_skills.build_merged(self.repo, "review")
        self.assertEqual((copy / "gone/b.bak").read_text(encoding="utf-8"), "b.bak")
        private_skills.remove_copy(self.repo, "review")
        self.assertEqual(sorted(path.name for path in copy.rglob("*") if path.is_file()),
                         [".DS_Store", "a.swp", "b.bak"])
        (self.private / "review/SKILL.addendum.md").unlink()
        self.assertEqual(self.plan(), [])
        write(self.private / "review/SKILL.addendum.md", ADDENDUM)
        private_skills.build_merged(self.repo, "review")
        self.assertTrue((copy / "references/a.swp").is_file())

    def test_override_both_and_empty(self) -> None:
        write(self.private / "review/SKILL.md", TRACKED)
        self.assertIn(["override", "review", str(self.private / "review")], self.plan())
        write(self.private / "review/SKILL.addendum.md", ADDENDUM)
        plan = self.plan()
        self.assertIn(["problem", "private-skills/review has both SKILL.md and SKILL.addendum.md; skipped"], plan)
        self.assertFalse([line for line in plan if line[0] in ("override", "extend", "warn")])
        (self.private / "review/SKILL.md").unlink()
        (self.private / "review/SKILL.addendum.md").unlink()
        write(self.private / "review/notes.txt", "x")
        self.assertIn(["warn", "private-skills/review has neither SKILL.md nor SKILL.addendum.md; ignored"],
                      self.plan())

    def test_addendum_errors_are_problems(self) -> None:
        write(self.private / "review/SKILL.addendum.md", "---\na: b\n---\n# T\n")
        plan = self.plan()
        self.assertTrue(any(line[0] == "problem" and "front matter" in line[1] for line in plan))
        self.assertFalse([line for line in plan if line[0] == "extend"])

    def test_tracked_skill_without_front_matter_cannot_be_extended(self) -> None:
        write(self.repo / "skills/review/SKILL.md", "# Review\n")
        write(self.private / "review/SKILL.addendum.md", ADDENDUM)
        plan = self.plan()
        self.assertTrue(any(line[0] == "warn" and "cannot be extended" in line[1] for line in plan))

    def test_absent_folder_changes_nothing(self) -> None:
        self.assertEqual(self.plan(), [])

    def test_configured_entry_replaces_the_implicit_source(self) -> None:
        write(self.private / "review/SKILL.md", TRACKED)
        write(self.private / "own/SKILL.md", "---\nname: own\n---\n# Own\n")
        self.configure(f"  - name: private-skills\n    path: {self.private}\n    exclude: [review, own]\n")
        self.assertEqual(self.plan(), [])
        self.configure(f"  - name: private-skills\n    path: {self.private}\n    prefix: p-\n")
        plan = self.plan()
        self.assertIn(["copy", "p-review", str(self.private / "review")], plan)
        self.assertFalse([line for line in plan if line[0] == "override"])

    def test_a_folder_outside_the_repository_never_overrides(self) -> None:
        outside = self.repo.parent / f"{self.repo.name}-outside"
        self.addCleanup(shutil.rmtree, outside, ignore_errors=True)
        write(outside / "review/SKILL.md", TRACKED)
        self.configure(f"  - name: private-skills\n    path: {outside}\n")
        plan = self.plan()
        self.assertEqual([line[0] for line in plan], ["warn"])
        self.assertIn("the name review is taken", plan[0][1])

    def test_configured_source_clash_keeps_the_tracked_skill(self) -> None:
        team = self.repo.parent / f"{self.repo.name}-team"
        self.addCleanup(shutil.rmtree, team, ignore_errors=True)
        write(team / "review/SKILL.md", TRACKED)
        write(team / "own/SKILL.md", TRACKED)
        write(self.private / "own/SKILL.md", TRACKED)
        self.configure(f"  - name: team\n    path: {team}\n")
        plan = self.plan()
        self.assertTrue(any(line[0] == "warn" and "the name review is taken" in line[1] for line in plan))
        self.assertTrue(any(line[0] == "warn" and "the name own is taken by " + str(self.private / "own") in line[1]
                            for line in plan), plan)
        self.assertFalse([line for line in plan if line[0] == "override"])

    def test_one_unreadable_addendum_does_not_stop_the_others(self) -> None:
        write(self.repo / "skills/second/SKILL.md", TRACKED)
        subprocess.run(["git", "-C", str(self.repo), "add", "skills"], check=True)
        write(self.private / "second/SKILL.md", TRACKED)
        write(self.private / "review/SKILL.addendum.md")
        (self.private / "review/SKILL.addendum.md").write_bytes(b"# H\xff\n")
        write(self.repo / ".cache/private-skills/review" / private_skills.COPY_MARKER)
        plan = self.plan()
        self.assertIn(["override", "second", str(self.private / "second")], plan)
        self.assertTrue(any(line[0] == "problem" and "private-skills/review" in line[1] for line in plan))
        # What is linked for the broken one stays, so its merged copy does too.
        self.assertIn(["hold", "review"], plan)
        self.assertFalse([line for line in plan if line[0] == "cache-remove"])

    def test_private_skills_are_planned_with_an_invalid_configuration(self) -> None:
        team = self.repo.parent / f"{self.repo.name}-team"
        self.addCleanup(shutil.rmtree, team, ignore_errors=True)
        write(team / "theirs/SKILL.md", TRACKED)
        (self.repo / "skills/theirs").symlink_to(team / "theirs")
        external_skills.main(["--repo", str(self.repo), "write-block", "theirs"])
        write(self.private / "review/SKILL.md", TRACKED)
        write(self.private / "own/SKILL.md", TRACKED)
        self.configure(f"  - name: team\n    path: {team}\n    typo: x\n")
        lines, status = external_skills.build_plan(self.repo)
        self.assertEqual(status, 2)
        self.assertIn(f"override\treview\t{self.private / 'review'}", lines)
        self.assertIn(f"link\town\t{self.private / 'own'}", lines)
        self.assertFalse([line for line in lines if line.startswith("remove")])
        # A valid private-skills entry keeps its excludes when another entry is wrong.
        self.configure(f"  - name: private-skills\n    path: {self.private}\n    exclude: [review]\n"
                       f"  - name: team\n    path: {team}\n    typo: x\n")
        self.assertFalse([line for line in external_skills.build_plan(self.repo)[0] if line.startswith("override")])

    def test_library_links_beside_private_folders_and_merged_copies(self) -> None:
        write(self.repo / "skills/_lib/tool/__init__.py")
        library = str(self.repo / "skills/_lib")
        write(self.private / "review/SKILL.addendum.md", ADDENDUM)
        cache_entry = self.repo / ".cache/private-skills/_lib"
        self.assertEqual([line for line in self.plan() if line[0] == "lib-link"],
                         [["lib-link", str(cache_entry), library]])
        cache_entry.parent.mkdir(parents=True)
        cache_entry.symlink_to(library)
        write(self.private / "own/SKILL.md", TRACKED)
        plan = self.plan()
        self.assertEqual([line for line in plan if line[0] == "lib-link"],
                         [["lib-link", str(self.private / "_lib"), library]])
        self.assertFalse([line for line in plan if line[0] in ("warn", "cache-remove", "problem")])
        write(self.private / "_lib/mine.py")
        self.assertFalse([line for line in self.plan() if line[0] == "lib-link"])


@unittest.skipUnless(shutil.which("git"), "requires git")
class BuildTest(RepoTestCase):
    """Merged copies: built atomically, rebuilt each time, and removed only with the marker."""

    def setUp(self) -> None:
        super().setUp()
        write(self.private / "review/SKILL.addendum.md", ADDENDUM)
        write(self.private / "review/references/guide.md", "private guide\n")
        write(self.private / "review/references/added.md", "added\n")

    def test_build_overlays_private_files(self) -> None:
        copy = private_skills.build_merged(self.repo, "review")
        self.assertEqual(copy, self.repo / ".cache/private-skills/review")
        self.assertIn("## Private Addendum\n\nExtra rule.", (copy / "SKILL.md").read_text(encoding="utf-8"))
        self.assertEqual((copy / "references/guide.md").read_text(encoding="utf-8"), "private guide\n")
        self.assertEqual((copy / "references/keep.md").read_text(encoding="utf-8"), "public keep\n")
        self.assertTrue((copy / "references/added.md").is_file())
        self.assertFalse((copy / "SKILL.addendum.md").exists())
        self.assertEqual((copy / private_skills.COPY_MARKER).read_text(encoding="utf-8"),
                         f"{self.repo / 'skills/review'}\n{self.private / 'review'}\n")
        self.assertEqual((self.repo / "skills/review/references/guide.md").read_text(encoding="utf-8"),
                         "public guide\n")
        unchanged = subprocess.run(["git", "-C", str(self.repo), "diff", "--quiet", "--", "skills"], check=False)
        self.assertEqual(unchanged.returncode, 0)

    def test_rebuild_shows_upstream_change_and_failure_keeps_old_copy(self) -> None:
        private_skills.build_merged(self.repo, "review")
        write(self.repo / "skills/review/SKILL.md", TRACKED.replace("Body.", "Updated body."))
        copy = private_skills.build_merged(self.repo, "review")
        self.assertIn("Updated body.", (copy / "SKILL.md").read_text(encoding="utf-8"))
        write(self.private / "review/SKILL.addendum.md", "no heading\n")
        with self.assertRaises(private_skills.BuildError):
            private_skills.build_merged(self.repo, "review")
        self.assertIn("Updated body.", (copy / "SKILL.md").read_text(encoding="utf-8"))
        self.assertEqual([path.name for path in copy.parent.iterdir()], ["review"])

    def test_stale_copies_need_the_marker(self) -> None:
        private_skills.build_merged(self.repo, "review")
        write(self.repo / ".cache/private-skills/mine/file.txt", "user content\n")
        (self.private / "review/SKILL.addendum.md").unlink()
        plan = self.plan()
        cache = self.repo / ".cache/private-skills"
        self.assertIn(["cache-remove", "review", str(cache / "review")], plan)
        self.assertIn(["warn", f"{cache / 'mine'} has no {private_skills.COPY_MARKER} marker; left alone"], plan)
        self.assertEqual(external_skills.main(["--repo", str(self.repo), "remove-cache", "review"]), 0)
        self.assertFalse((cache / "review").exists())
        self.assertEqual(external_skills.main(["--repo", str(self.repo), "remove-cache", "mine"]), 1)
        self.assertTrue((cache / "mine/file.txt").is_file())

    def test_overlay_never_writes_through_a_link_in_the_tracked_skill(self) -> None:
        shared = self.repo / "skills/shared"
        write(shared / "guide.md", "shared guide\n")
        write(shared / "keep.md", "shared keep\n")
        write(shared / "front.md", TRACKED)
        skill = self.repo / "skills/review"
        shutil.rmtree(skill / "references")
        (skill / "references").symlink_to("../shared")
        (skill / "SKILL.md").unlink()
        (skill / "SKILL.md").symlink_to(shared / "front.md")
        (skill / "linked.txt").symlink_to(shared / "keep.md")
        write(self.private / "review/linked.txt", "private\n")
        copy = private_skills.build_merged(self.repo, "review")
        self.assertEqual((shared / "guide.md").read_text(encoding="utf-8"), "shared guide\n")
        self.assertEqual((shared / "keep.md").read_text(encoding="utf-8"), "shared keep\n")
        self.assertEqual((shared / "front.md").read_text(encoding="utf-8"), TRACKED)
        self.assertEqual((copy / "references/guide.md").read_text(encoding="utf-8"), "private guide\n")
        self.assertEqual((copy / "references/keep.md").read_text(encoding="utf-8"), "shared keep\n")
        self.assertEqual((copy / "linked.txt").read_text(encoding="utf-8"), "private\n")
        self.assertIn("## Private Addendum", (copy / "SKILL.md").read_text(encoding="utf-8"))

    def test_a_file_and_a_folder_of_one_name_replace_each_other(self) -> None:
        write(self.repo / "skills/review/thing/old.md", "old\n")
        write(self.repo / "skills/review/other", "file\n")
        write(self.private / "review/thing", "now a file\n")
        write(self.private / "review/other/new.md", "now a folder\n")
        copy = private_skills.build_merged(self.repo, "review")
        self.assertTrue((copy / "thing").is_file())
        self.assertTrue((copy / "other/new.md").is_file())

    def test_a_rebuild_deletes_an_earlier_copy_with_read_only_folders(self) -> None:
        folder = self.repo / "skills/review/fixed"
        write(folder / "a.md", "a\n")
        folder.chmod(0o555)
        self.addCleanup(folder.chmod, 0o755)
        for _ in range(2):
            copy = private_skills.build_merged(self.repo, "review")
        self.assertEqual([path.name for path in copy.parent.iterdir()], ["review"])

    def test_build_command(self) -> None:
        self.assertEqual(external_skills.main(["--repo", str(self.repo), "build", "review"]), 0)
        self.assertEqual(external_skills.main(["--repo", str(self.repo), "build", "missing"]), 1)


@unittest.skipUnless(shutil.which("git"), "requires git")
class XorcTest(RepoTestCase):
    """Links in Xorc's native skills root: made, kept, and removed only when the installer made them."""

    def test_config_dir_resolution(self) -> None:
        home = Path("/home/u")
        for environ, expected in xorc_cases(home):
            with self.subTest(environ=environ):
                self.assertEqual(private_skills.xorc_config_dir({"HOME": str(home), **environ}), expected)

    def test_links_planned_kept_and_removed(self) -> None:
        self.xorc.mkdir()
        write(self.private / "review/SKILL.md", TRACKED)
        root = self.xorc / "skills"
        plan = self.plan(self.xorc)
        self.assertIn(["xorc-dir", str(root)], plan)
        self.assertIn(["xorc-link", "review", str(self.private / "review")], plan)
        root.mkdir()
        (root / "review").symlink_to(self.private / "review")
        self.assertIn(["xorc-ok", "review", str(self.private / "review")], self.plan(self.xorc))

        # An addendum relinks to the merged copy.
        (self.private / "review/SKILL.md").unlink()
        write(self.private / "review/SKILL.addendum.md", ADDENDUM)
        plan = self.plan(self.xorc)
        copy = str(self.repo / ".cache/private-skills/review")
        self.assertEqual([line for line in plan if line[0].startswith("xorc-") and line[0] != "xorc-dir"],
                         [["xorc-remove", "review", str(self.private / "review")], ["xorc-link", "review", copy]])

        # A stale link is removed; an entry the installer did not make is left alone.
        shutil.rmtree(self.private / "review")
        write(self.xorc / "elsewhere/SKILL.md", TRACKED)
        (root / "foreign").symlink_to(self.xorc / "elsewhere")
        plan = self.plan(self.xorc)
        self.assertEqual([line for line in plan if line[0].startswith("xorc-") and line[0] != "xorc-dir"],
                         [["xorc-remove", "review", str(self.private / "review")]])

    def test_links_the_installer_would_not_have_made_are_left_alone(self) -> None:
        write(self.private / "mine/SKILL.md", TRACKED)
        write(self.private / "review/SKILL.md", TRACKED)
        root = self.xorc / "skills"
        root.mkdir(parents=True)
        (self.repo / "skills/mine").symlink_to(self.private / "mine")
        (root / "mine").symlink_to(self.repo / "skills/mine")
        (root / "direct").symlink_to(self.private / "mine")
        self.assertEqual([line for line in self.plan(self.xorc) if line[0].startswith("xorc-") and len(line) > 2],
                         [["xorc-link", "review", str(self.private / "review")]])

    def test_foreign_entry_is_never_replaced(self) -> None:
        write(self.private / "review/SKILL.md", TRACKED)
        write(self.xorc / "skills/review/SKILL.md", "theirs\n")
        plan = self.plan(self.xorc)
        self.assertFalse([line for line in plan if line[0] in ("xorc-link", "xorc-remove")])
        self.assertTrue(any(line[0] == "warn" and "Xorc does not honor private-skills/review" in line[1]
                            for line in plan))

    def test_no_xorc_folder_or_flag_means_no_xorc_lines(self) -> None:
        write(self.private / "review/SKILL.md", TRACKED)
        self.assertFalse([line for line in self.plan(self.xorc) if line[0].startswith("xorc-")])
        self.xorc.mkdir()
        self.assertFalse([line for line in self.plan(None) if line[0].startswith("xorc-")])


if __name__ == "__main__":
    unittest.main()
