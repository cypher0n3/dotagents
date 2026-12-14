#!/usr/bin/env python3
"""Offline tests for scripts/exclude_block.py, the one managed block of .git/info/exclude."""

from __future__ import annotations

import importlib.util
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("exclude_block", REPO / "scripts" / "exclude_block.py")
exclude_block = importlib.util.module_from_spec(SPEC)
sys.modules["exclude_block"] = exclude_block
SPEC.loader.exec_module(exclude_block)

START, END = exclude_block.BLOCK_START, exclude_block.BLOCK_END
OLD_START, OLD_END = exclude_block.LEGACY_START, exclude_block.LEGACY_END
Section = exclude_block.Section


class ExcludeBlockTest(unittest.TestCase):
    """Only this checkout's section of the block changes; lines outside the block never do."""

    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.here, self.other = str(self.root), str(self.root / "other")
        Path(self.other).mkdir()
        self.gone = str(self.root / "gone")
        self.warnings: list[str] = []

    def update(self, text: str, installed: dict[str, str] | None = None, others: list[str] | None = None,
               checkout: str | None = None) -> str:
        return exclude_block.updated_text(text, checkout or self.here, Section(installed or {}, others or []),
                                          self.warnings)

    def test_round_trip_and_removal(self) -> None:
        text = self.update("*.log\n", {"b": "/src/b", "a": ""}, ["omarchy-x"])
        self.assertEqual(text, f"*.log\n{START}\n# installed in checkout: {self.here}\n/skills/a\n/skills/b\n"
                               f"#   link target: /src/b\n# managed by other tools in checkout: {self.here}\n"
                               f"/skills/omarchy-x\n{END}\n")
        parsed = exclude_block.parse(text, self.warnings)
        self.assertEqual(parsed.sections, {self.here: Section({"a": "", "b": "/src/b"}, ["omarchy-x"])})
        self.assertEqual(self.update(text, {"b": "/src/b", "a": ""}, ["omarchy-x"]), text)
        self.assertEqual(self.update(text + "after\n", others=["y"]),
                         f"*.log\n{START}\n# managed by other tools in checkout: {self.here}\n/skills/y\n"
                         f"{END}\nafter\n")
        self.assertEqual(self.update(text + "after\n"), "*.log\nafter\n")
        self.assertEqual(self.warnings, [])

    def test_outside_lines_are_kept_byte_for_byte(self) -> None:
        path = self.root / "exclude"
        original = b"caf\xe9\r\nform\x0cfeed\nno newline"
        path.write_bytes(original)
        text = exclude_block.read_text(path)
        self.assertEqual(self.update(text), text)
        exclude_block.write_text(path, self.update(text, others=["x"]))
        self.assertTrue(path.read_bytes().startswith(original + b"\n"))
        exclude_block.write_text(path, self.update(exclude_block.read_text(path)))
        self.assertEqual(path.read_bytes(), original + b"\n")

    def test_checkouts_have_their_own_sections_in_one_block(self) -> None:
        text = self.update("", {"a": "/s/a"})
        text = self.update(text, others=["b"], checkout=self.other)
        self.assertEqual(text.count(START), 1)
        self.assertEqual(set(exclude_block.parse(text, []).sections), {self.here, self.other})
        text = self.update(text)
        self.assertEqual(exclude_block.parse(text, []).sections, {self.other: Section({}, ["b"])})

    def test_sections_of_missing_checkouts_are_dropped(self) -> None:
        text = self.update("", {"a": ""}, checkout=self.gone)
        self.assertEqual(self.update(text), "")

    def test_missing_end_marker_keeps_every_line_and_claims_nothing(self) -> None:
        text = f"keep\n{START}\n# installed in checkout: {self.here}\n/skills/a\n/skills/mine\n*.log\n"
        self.assertEqual(exclude_block.parse(text, []).sections, {})
        self.assertEqual(self.update(text), "keep\n/skills/a\n/skills/mine\n*.log\n")
        self.assertEqual(len(self.warnings), 1)
        self.assertIn("no end marker", self.warnings[0])

    def test_names_are_escaped_as_git_patterns(self) -> None:
        names = ["*", "a[b]", "tail ", "q?", "back\\slash"]
        text = self.update("", others=names)
        self.assertNotIn("\n/skills/*\n", text)
        self.assertEqual(sorted(exclude_block.parse(text, []).sections[self.here].others), sorted(names))

    def test_an_entry_can_have_two_targets_while_it_is_replaced(self) -> None:
        text = self.update("", {"a": "/old/a\n/new/a"})
        self.assertIn("/skills/a\n#   link target: /old/a\n#   link target: /new/a\n", text)
        self.assertEqual(exclude_block.parse(text, []).sections[self.here].installed, {"a": "/old/a\n/new/a"})

    def test_write_replaces_the_file_only_once_complete(self) -> None:
        path = self.root / "exclude"
        path.write_text("user\n", encoding="utf-8")
        path.chmod(0o640)
        with mock.patch.object(exclude_block.os, "replace", side_effect=OSError("disk")), self.assertRaises(OSError):
            exclude_block.write_text(path, "new\n")
        self.assertEqual(path.read_text(encoding="utf-8"), "user\n")
        self.assertEqual([entry.name for entry in self.root.iterdir() if entry.is_file()], ["exclude"])
        link = self.root / "link"
        link.symlink_to(path)
        exclude_block.write_text(link, "new\n")
        self.assertTrue(link.is_symlink())
        self.assertEqual(path.read_text(encoding="utf-8"), "new\n")
        self.assertEqual(path.stat().st_mode & 0o777, 0o640)

    def test_earlier_blocks_are_removed_unless_another_live_checkout_owns_them(self) -> None:
        def old(suffix: str, name: str) -> str:
            return f"{OLD_START}{suffix}\n/skills/{name}\n{OLD_END}{suffix}\n"
        live = old(f": {self.other}", "live")
        text = f"top\n{old('', 'x')}mid\n{old(f': {self.here}', 'y')}{old(f': {self.gone}', 'z')}{live}bottom\n"
        self.assertEqual(self.update(text), f"top\nmid\n{live}bottom\n")
        before_block = old("", "x") + self.update("a\n", others=["n"]) + "b\n"
        self.assertEqual(self.update(before_block, others=["n"]), self.update("a\n", others=["n"]) + "b\n")
        self.assertEqual(self.warnings, [])

    def test_earlier_block_without_an_end_marker_loses_nothing(self) -> None:
        for suffix in ("", f": {self.here}"):
            with self.subTest(suffix=suffix):
                self.assertEqual(self.update(f"before\n{OLD_START}{suffix}\n/skills/old\nuser\n"),
                                 "before\n/skills/old\nuser\n")
        self.assertEqual(len(self.warnings), 2)

    def test_a_longer_marker_is_not_an_earlier_block(self) -> None:
        text = f"{OLD_START} of mine\nx\n"
        self.assertEqual(self.update(text), text)


if __name__ == "__main__":
    unittest.main()
