"""Shared fixture for the fleet_config reader tests: a private XDG config, a work root, and the reader."""

from __future__ import annotations

import unittest
from pathlib import Path

from scratch_env import make_temp_dir
from yaml_lite_test_support import import_lib

fleet_config = import_lib("fleet_config")
FleetConfigError = fleet_config.FleetConfigError


class ReaderCase(unittest.TestCase):
    def setUp(self) -> None:
        self.base = make_temp_dir(self)
        self.xdg = self.base / "xdg"
        self.work = self.base / "work"
        self.work.mkdir()
        self.env = {"XDG_CONFIG_HOME": str(self.xdg), "HOME": str(self.base / "home")}

    def write(self, path: Path, text: str) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def user(self, text: str) -> Path:
        return self.write(self.xdg / "agent-fleet" / "fleet-config.yaml", text)

    def load(self, cwd: Path | None = None, flag: str | None = None, **env: str):
        return fleet_config.load({**self.env, **env}, cwd or self.work, flag)

    def assert_error(self, *fragments: str, **kwargs) -> None:
        with self.assertRaises(FleetConfigError) as caught:
            self.load(**kwargs)
        for fragment in fragments:
            self.assertIn(fragment, str(caught.exception))
