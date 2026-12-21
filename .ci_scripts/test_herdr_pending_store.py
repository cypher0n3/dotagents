#!/usr/bin/env python3
"""Tests for where and how the herdr_send saved-message store writes its files."""

from __future__ import annotations

import os
import unittest
from pathlib import Path
from unittest import mock

from herdr_test_support import TYPED_SCREEN, FakeHerdr, HerdrSendTestCase

from herdr_lib import pending


class PendingStoreWriteTest(HerdrSendTestCase):
    """Saved messages are synced to disk under the XDG state folder."""

    def test_saved_files_are_synced_to_disk(self) -> None:
        with mock.patch("os.fsync", wraps=os.fsync) as fsync:
            self.run_cmd(FakeHerdr(screens=[TYPED_SCREEN]), "prompt", "coder", "--text", "x", "--wait", "0",
                         "--from", "lead")
        self.assertTrue(fsync.called)

    def test_state_root_treats_a_blank_xdg_state_home_as_unset(self) -> None:
        with mock.patch.dict(os.environ, {"XDG_STATE_HOME": " ", "HOME": "/h"}, clear=True):
            self.assertEqual(pending.state_root(), Path("/h/.local/state/herdr-send"))


if __name__ == "__main__":
    unittest.main()
