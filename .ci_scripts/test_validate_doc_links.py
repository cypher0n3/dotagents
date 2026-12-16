#!/usr/bin/env python3
"""Offline unit tests for validate_doc_links.py."""

from __future__ import annotations

import contextlib
import io
import tempfile
import unittest
from pathlib import Path

from git_test_support import write_strays
import validate_doc_links


class SlugifyTest(unittest.TestCase):
    """Heading text to anchor slug conversion."""

    def test_lowercases_and_hyphenates(self) -> None:
        self.assertEqual(validate_doc_links.slugify("Quick Start"), "quick-start")

    def test_strips_code_spans_and_punctuation(self) -> None:
        self.assertEqual(validate_doc_links.slugify("`just ci` Must Pass!"), "just-ci-must-pass")

    def test_each_space_becomes_a_hyphen(self) -> None:
        self.assertEqual(validate_doc_links.slugify("Repo Validation Targets (Make / Just)"),
                         "repo-validation-targets-make--just")
        self.assertEqual(validate_doc_links.slugify("`dotagents` - Project Meta"), "dotagents---project-meta")

    def test_underscores_inside_words_and_code_spans_are_kept(self) -> None:
        self.assertEqual(validate_doc_links.slugify("`decision_log.py`"), "decision_logpy")
        self.assertEqual(validate_doc_links.slugify("The `_lib` Package"), "the-_lib-package")
        self.assertEqual(validate_doc_links.slugify("An _emphasized_ and **bold** Word"), "an-emphasized-and-bold-word")

    def test_keeps_link_text_only(self) -> None:
        self.assertEqual(validate_doc_links.slugify("[Skills](skills/README.md)"), "skills")


class LinkValidationTest(unittest.TestCase):
    """Link and anchor resolution against a temporary document tree."""

    def setUp(self) -> None:
        self._tempdir = tempfile.TemporaryDirectory()
        self.root = Path(self._tempdir.name).resolve()
        self.addCleanup(self._tempdir.cleanup)

    def write(self, relative: str, text: str) -> Path:
        """Write a document into the temporary tree and return its path."""
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def check(self, source: Path, target: str) -> str | None:
        """Validate a single link from the given source document."""
        return validate_doc_links.validate_link(source, self.root, target, {})

    def test_existing_file_link_passes(self) -> None:
        source = self.write("README.md", "# Root\n")
        self.write("docs/README.md", "# Docs\n")
        self.assertIsNone(self.check(source, "docs/README.md"))

    def test_missing_file_link_fails(self) -> None:
        source = self.write("README.md", "# Root\n")
        self.assertIn("does not exist", self.check(source, "docs/missing.md") or "")

    def test_synced_skill_cache_is_not_checked(self) -> None:
        self.write("README.md", "# Root\n")
        self.write("skills/alpha/SKILL.md", "# Alpha\n")
        self.write("skills/synced/vendor/SKILL.md", "# Vendor\n\n[gone](missing.md)\n")
        self.write("docs/synced/README.md", "# Kept\n")
        found = validate_doc_links.discover_markdown(self.root)
        self.assertEqual([p.relative_to(self.root).as_posix() for p in found],
                         ["README.md", "docs/synced/README.md", "skills/alpha/SKILL.md"])
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(validate_doc_links.main([str(self.root)]), 0)

    def test_generated_copies_in_the_cache_are_not_checked(self) -> None:
        self.write("README.md", "# Title\n")
        self.write(".cache/private-skills/x/SKILL.md", "# X\n\n[missing](missing.md)\n")
        names = [path.name for path in validate_doc_links.discover_markdown(self.root)]
        self.assertEqual(names, ["README.md"])

    def test_files_that_systems_drop_are_not_documents(self) -> None:
        self.write("README.md", "# Title\n")
        write_strays(self.root)
        self.assertEqual(validate_doc_links.discover_markdown(self.root), [self.root / "README.md"])

    def test_known_anchor_passes(self) -> None:
        source = self.write("README.md", "# Root\n\n## Quick Start\n\nText.\n")
        self.assertIsNone(self.check(source, "#quick-start"))

    def test_unknown_anchor_fails(self) -> None:
        source = self.write("README.md", "# Root\n\n## Quick Start\n\nText.\n")
        self.assertIn("not found", self.check(source, "#slow-start") or "")

    def test_html_anchor_is_recognized(self) -> None:
        source = self.write("README.md", '# Root\n\n<a id="custom-anchor"></a>\n\nText.\n')
        self.assertIsNone(self.check(source, "#custom-anchor"))

    def test_anchor_inside_code_fence_is_ignored(self) -> None:
        source = self.write("README.md", "# Root\n\n```markdown\n## Fenced Heading\n```\n")
        self.assertIn("not found", self.check(source, "#fenced-heading") or "")

    def test_duplicate_headings_get_numbered_anchors(self) -> None:
        source = self.write("README.md", "# Root\n\n## Notes\n\na\n\n## Notes\n\nb\n")
        self.assertIsNone(self.check(source, "#notes"))
        self.assertIsNone(self.check(source, "#notes-1"))

    def test_missing_anchor_outside_the_root_is_reported(self) -> None:
        outside = self.root.parent / f"{self.root.name}-outside.md"
        outside.write_text("# Outside\n", encoding="utf-8")
        self.addCleanup(outside.unlink)
        source = self.write("README.md", "# Root\n")
        problem = self.check(source, f"../{outside.name}#missing")
        self.assertEqual(problem, f"anchor '#missing' not found in {outside}")

    def test_directory_link_with_anchor_fails(self) -> None:
        source = self.write("README.md", "# Root\n")
        (self.root / "skills").mkdir()
        self.assertIn("directory link", self.check(source, "skills#anchor") or "")

    def test_external_links_are_not_extracted(self) -> None:
        source = self.write("README.md", "# Root\n\n[site](https://example.com/missing)\n")
        self.assertEqual(validate_doc_links.extract_links(source), [])

    def test_links_inside_code_fences_are_not_extracted(self) -> None:
        source = self.write("README.md", "# Root\n\n```text\n[broken](nope.md)\n```\n")
        self.assertEqual(validate_doc_links.extract_links(source), [])


if __name__ == "__main__":
    unittest.main()
