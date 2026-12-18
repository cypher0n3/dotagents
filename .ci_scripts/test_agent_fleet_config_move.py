#!/usr/bin/env python3
"""A fleet's folder moves from ~/.config/fleet-monitor/<fleet>/ to ~/.config/agent-fleet/fleets/<fleet>/
(docs/specs/config-paths.md, Old Paths and A Running Daemon)."""

from __future__ import annotations

import contextlib
import io
import os
import shutil
import unittest
from pathlib import Path
from unittest import mock

from agent_fleet_test_support import lib
from fleet_daemon_test_support import DaemonCase
from yaml_lite_test_support import import_lib

paths = lib("paths")
config_paths = import_lib("config_paths")


class FolderMoveTests(DaemonCase):
    """The daemon base writes its policy under the new folder; these tests put it back under the old one."""

    def setUp(self) -> None:
        super().setUp()
        self.cfg = self.config.parent.parent.parent
        self.old = self.cfg / "fleet-monitor" / "alpha"

    def to_old_path(self) -> None:
        self.old.parent.mkdir(parents=True, exist_ok=True)
        os.rename(self.config, self.old)

    def config_dir(self) -> tuple[Path, str]:
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            directory = paths.config_dir(self.world.env, self.world.home, "alpha", adopt=True)
        return directory, err.getvalue()

    def test_a_folder_only_at_the_old_path_moves_with_a_note(self) -> None:
        self.to_old_path()
        directory, note = self.config_dir()
        self.assertEqual(directory, self.config)
        self.assertTrue((self.config / "policy.yaml").is_file())
        self.assertFalse(self.old.exists())
        self.assertEqual(note, f"Note: moved {self.old} to {self.config}\n")
        self.assertEqual(self.config_dir(), (self.config, ""))

    def test_with_both_folders_the_new_one_is_read_and_the_old_one_left(self) -> None:
        shutil.copytree(self.config, self.old)
        directory, note = self.config_dir()
        self.assertEqual((directory, self.old.is_dir()), (self.config, True))
        self.assertEqual(note, f"Note: {self.old} is no longer read; {self.config} is used\n")

    def test_a_failed_move_reads_the_old_folder(self) -> None:
        self.to_old_path()
        with mock.patch.object(config_paths.os, "rename", side_effect=PermissionError(13, "Permission denied")):
            directory, note = self.config_dir()
        self.assertEqual(directory, self.old)
        self.assertIn(f"could not move {self.old} to {self.config}", note)

    def test_listing_the_fleets_finds_and_moves_an_old_one(self) -> None:
        beta = self.cfg / "fleet-monitor" / "beta"
        beta.mkdir(parents=True)
        (beta / "policy.yaml").write_text((self.config / "policy.yaml").read_text(encoding="utf-8"), encoding="utf-8")
        with contextlib.redirect_stderr(io.StringIO()):
            fleets = paths.configured_fleets(self.world.env, self.world.home, adopt=True)
        self.assertEqual(fleets, [("alpha", self.config), ("beta", self.config.parent / "beta")])
        self.assertFalse(beta.exists())

    def test_a_tool_moves_the_folder_and_reads_it(self) -> None:
        self.to_old_path()
        notes = io.StringIO()
        with contextlib.redirect_stderr(notes):
            code, err = self.run_ticks()
        self.assertEqual(code, 0, err)
        self.assertTrue((self.config / "policy.yaml").is_file())
        self.assertEqual(notes.getvalue(), f"Note: moved {self.old} to {self.config}\n")

    def test_a_running_daemon_follows_a_folder_another_tool_moved(self) -> None:
        self.to_old_path()
        with mock.patch.object(config_paths.os, "rename", side_effect=PermissionError(13, "Permission denied")), \
                contextlib.redirect_stderr(io.StringIO()):
            daemon = self.live_daemon()
        self.assertEqual(daemon.store.directory, self.old)
        os.rename(self.old, self.config)
        daemon.reload()
        self.assertEqual((daemon.store.directory, daemon.reload_error), (self.config, ""))


if __name__ == "__main__":
    unittest.main()
