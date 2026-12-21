#!/usr/bin/env python3
"""Offline tests for the shared config_paths package (docs/specs/config-paths.md)."""

from __future__ import annotations

import contextlib
import os
import unittest
from unittest import mock
from pathlib import Path

from yaml_lite_test_support import import_lib
from scratch_env import make_temp_dir

config_paths = import_lib("config_paths")
locked_file = import_lib("locked_file")


class FolderTests(unittest.TestCase):
    def test_the_folder_follows_xdg_config_home_then_home(self) -> None:
        self.assertEqual(config_paths.folder({"XDG_CONFIG_HOME": "/x"}), Path("/x/agent-fleet"))
        self.assertEqual(config_paths.folder({"XDG_CONFIG_HOME": " ", "HOME": "/h"}), Path("/h/.config/agent-fleet"))
        self.assertEqual(config_paths.folder({}, Path("/given")), Path("/given/.config/agent-fleet"))


class XdgHomeTests(unittest.TestCase):
    def test_each_base_follows_its_variable_then_home_and_a_blank_value_counts_as_unset(self) -> None:
        cases = (("CONFIG", ".config"), ("STATE", ".local/state"), ("DATA", ".local/share"))
        for kind, default in cases:
            with self.subTest(kind=kind):
                variable = f"XDG_{kind}_HOME"
                self.assertEqual(config_paths.xdg_home({variable: "/x"}, kind), Path("/x"))
                self.assertEqual(config_paths.xdg_home({variable: "  ", "HOME": "/h"}, kind), Path("/h") / default)
                self.assertEqual(config_paths.xdg_home({"HOME": " "}, kind, Path("/given")), Path("/given") / default)
                with mock.patch.object(Path, "home", return_value=Path("/real")):
                    self.assertEqual(config_paths.xdg_home({"HOME": " "}, kind), Path("/real") / default)


class AdoptTests(unittest.TestCase):
    def setUp(self) -> None:
        self.root = make_temp_dir(self)
        self.old = self.root / "fleet-monitor" / "alpha"
        self.new = self.root / "agent-fleet" / "fleets" / "alpha"

    def seed(self, path: Path, text: str) -> None:
        path.mkdir(parents=True)
        (path / "policy.yaml").write_text(text, encoding="utf-8")

    def adopt(self, **kwargs: object) -> tuple[Path, str]:
        notes: list[str] = []
        path = config_paths.adopt(self.old, self.new, notes.append, **kwargs)
        return path, "".join(f"Note: {note}\n" for note in notes)

    def test_a_path_found_only_at_the_old_place_moves_with_a_note(self) -> None:
        self.seed(self.old, "old\n")
        path, note = self.adopt()
        self.assertEqual(path, self.new)
        self.assertEqual((self.new / "policy.yaml").read_text(encoding="utf-8"), "old\n")
        self.assertFalse(self.old.exists())
        self.assertEqual(note, f"Note: moved {self.old} to {self.new}\n")

    def test_a_second_run_finds_the_new_path_and_says_nothing(self) -> None:
        self.seed(self.old, "old\n")
        self.adopt()
        self.assertEqual(self.adopt(), (self.new, ""))

    def test_both_paths_read_the_new_one_and_leave_the_old_one(self) -> None:
        self.seed(self.old, "old\n")
        self.seed(self.new, "new\n")
        path, note = self.adopt()
        self.assertEqual(path, self.new)
        self.assertTrue((self.old / "policy.yaml").is_file())
        self.assertEqual(note, f"Note: {self.old} is no longer read; {self.new} is used\n")

    def test_neither_path_is_the_new_one_without_a_note(self) -> None:
        self.assertEqual(self.adopt(), (self.new, ""))

    def test_a_failed_move_reads_the_old_path_and_says_why(self) -> None:
        self.seed(self.old, "old\n")

        def refuse(old: Path, new: Path) -> None:
            raise PermissionError(13, "Permission denied", str(new))
        path, note = self.adopt(move=refuse)
        self.assertEqual(path, self.old)
        self.assertTrue((self.old / "policy.yaml").is_file())
        self.assertTrue(note.startswith(f"Note: could not move {self.old} to {self.new}: [Errno 13] Permission denied"))
        self.assertTrue(note.endswith(f"; reading {self.old}\n"))

    def test_another_process_moving_leaves_the_old_path_read_and_untouched(self) -> None:
        self.seed(self.old, "old\n")
        moves: list[Path] = []
        self.new.parent.mkdir(parents=True)
        with locked_file.locked(config_paths.move_lock(self.new), timeout=1):
            path, note = self.adopt(move=lambda old, new: moves.append(old))
        self.assertEqual((path, note, moves), (self.old, "", []))
        self.assertTrue((self.old / "policy.yaml").is_file())

    def test_a_move_of_another_fleet_does_not_hold_this_one_back(self) -> None:
        self.seed(self.old, "old\n")
        self.new.parent.mkdir(parents=True)
        with locked_file.locked(config_paths.move_lock(self.new.parent / "beta"), timeout=1):
            self.assertEqual(self.adopt()[0], self.new)

    def test_a_move_lost_to_another_process_reads_the_new_path(self) -> None:
        self.seed(self.old, "old\n")

        def lose(old: Path, new: Path) -> None:
            self.seed(new, "theirs\n")
            raise FileExistsError(17, "File exists", str(new))
        self.assertEqual(self.adopt(move=lose), (self.new, ""))

    def test_a_move_whose_undo_left_the_new_path_reads_it_with_a_note(self) -> None:
        self.seed(self.old, "old\n")

        def moved_then_failed(old: Path, new: Path) -> None:
            os.rename(old, new)
            raise OSError("launchctl bootstrap failed; putting it back also failed: rename refused")
        path, note = self.adopt(move=moved_then_failed)
        self.assertEqual(path, self.new)
        self.assertEqual(note, f"Note: could not move {self.old} to {self.new}: launchctl bootstrap failed; putting it "
                               f"back also failed: rename refused; reading {self.new}\n")

    def test_a_move_finished_while_waiting_for_the_lock_is_not_repeated(self) -> None:
        self.seed(self.old, "old\n")
        moves: list[Path] = []

        def finished_first(old: Path, new: Path) -> None:
            moves.append(old)
        real_locked = config_paths.locked_file.locked

        @contextlib.contextmanager
        def other_finishes(path: Path, timeout: float = 30.0):
            os.rename(self.old, self.new)
            with real_locked(path, timeout=timeout) as held:
                yield held
        with mock.patch.object(config_paths.locked_file, "locked", other_finishes):
            self.assertEqual(self.adopt(move=finished_first), (self.new, ""))
        self.assertEqual(moves, [])

    def test_a_relative_symlinked_folder_moves_as_a_link_to_the_same_place(self) -> None:
        real = self.root / "real" / "alpha"
        self.seed(real, "real\n")
        self.old.parent.mkdir(parents=True)
        self.old.symlink_to(Path("..") / "real" / "alpha", target_is_directory=True)
        path, note = self.adopt()
        self.assertEqual(path, self.new)
        self.assertTrue(self.new.is_symlink())
        self.assertEqual(Path(os.readlink(self.new)), real.resolve())
        self.assertEqual((self.new / "policy.yaml").read_text(encoding="utf-8"), "real\n")
        self.assertFalse(self.old.is_symlink() or self.old.exists())
        self.assertTrue((real / "policy.yaml").is_file())
        self.assertEqual(note, f"Note: moved {self.old} to {self.new}\n")

    def test_locate_never_moves(self) -> None:
        self.seed(self.old, "old\n")
        self.assertEqual(config_paths.locate(self.old, self.new), self.old)
        self.seed(self.new, "new\n")
        self.assertEqual(config_paths.locate(self.old, self.new), self.new)


if __name__ == "__main__":
    unittest.main()
