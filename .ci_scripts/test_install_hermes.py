#!/usr/bin/env python3
"""Bash installer tests for registering the skills directory with Hermes."""

from __future__ import annotations

import os
import shutil
import unittest

from hermes_test_support import config_text
from install_test_support import REPO, InstallerTestCase


class HermesSkillsTest(InstallerTestCase):
    """Hermes gains the skills directory through its own CLI, never by a direct write."""

    def test_hermes_appends_skills_preserving_config_and_original_backup(self):
        config = self.seed_hermes(["~/team-skills"])
        original = config.read_bytes()
        self.install()
        self.assertEqual(self.hermes_value(config, "skills.external_dirs"), ["~/team-skills", str(REPO / "skills")])
        self.assertEqual(self.hermes_value(config, "skills.config"), {"keep": True})
        self.assertEqual(self.hermes_value(config, "model.default"), "keep")
        backups = self.backups(config)
        self.assertEqual(len(backups), 1)
        self.assertEqual(backups[0].read_bytes(), original)
        self.assertEqual(backups[0].name[len(config.name):],
                         self.backups(self.paths[0])[0].name[len(self.paths[0].name):])
        self.assertEqual((config.parent / "SOUL.md").read_text(), "User identity\n")
        self.assertEqual((config.parent / "skills/local-skill/SKILL.md").read_text(), "Local skill\n")
        self.assertFalse((config.parent / "AGENTS.md").exists())
        after = config.read_bytes()
        self.install()
        self.assertEqual(config.read_bytes(), after)
        self.assertEqual(self.backups(config), backups)

    def test_hermes_dry_run_does_not_invoke_cli_or_change_config(self):
        config = self.seed_hermes()
        before = {str(p.relative_to(config.parent)): p.read_bytes()
                  for p in config.parent.rglob("*") if p.is_file()}
        result = self.install("--dry-run")
        self.assertIn("would append", result.stdout)
        self.assertIn(str(config), result.stdout)
        after = {str(p.relative_to(config.parent)): p.read_bytes()
                 for p in config.parent.rglob("*") if p.is_file()}
        self.assertEqual(before, after)
        self.assertEqual(self.hermes_calls(), [])

    def test_no_hermes_skips_config_even_when_installed(self):
        config = self.seed_hermes()
        original = config.read_bytes()
        self.install("--no-hermes")
        self.assertEqual(config.read_bytes(), original)
        self.assertEqual(self.backups(config), [])
        self.assertEqual(self.hermes_calls(), [])

    def test_hermes_custom_home_and_independent_settings_step(self):
        config = self.seed_hermes(config_home=self.home / "custom profile")
        default = self.home / ".hermes/config.yaml"
        default.parent.mkdir()
        default.write_text("untouched default\n", encoding="utf-8")
        self.install("--no-statusline", "--no-attribution")
        self.assertEqual(self.hermes_value(config, "skills.external_dirs"), [str(REPO / "skills")])
        self.assertEqual(default.read_text(), "untouched default\n")
        self.assertEqual(self.backups(default), [])
        for path, original in zip(self.paths, self.originals):
            self.assertEqual(path.read_bytes(), original)

    def test_hermes_equivalent_path_is_noop(self):
        config = self.seed_hermes()
        for value in (str(REPO / "skills"), str(REPO / "skills/../skills"),
                      "${DOTAGENTS_TEST_REPO}/skills", "~/shared-skills"):
            with self.subTest(path=value):
                link = self.home / "shared-skills"
                if not link.exists():
                    link.symlink_to(REPO / "skills", target_is_directory=True)
                config.write_text(config_text({"skills": {"external_dirs": [value]}}))
                original = (config.read_bytes(), config.stat().st_mtime_ns)
                self.install(extra_env={"DOTAGENTS_TEST_REPO": str(REPO)})
                self.assertEqual((config.read_bytes(), config.stat().st_mtime_ns), original)
                self.assertEqual(self.backups(config), [])

    def test_hermes_append_preserves_cli_resolved_directories(self):
        # Hermes expands environment variables in the paths config get returns.
        config = self.seed_hermes(["${DOTAGENTS_TEAM}/skills"])
        original = config.read_bytes()
        team = str(self.home / "team")
        env = {"DOTAGENTS_TEAM": team}
        self.install(extra_env=env)
        self.assertEqual(self.hermes_value(config, "skills.external_dirs"), [team + "/skills", str(REPO / "skills")])
        backups = self.backups(config)
        self.assertEqual(len(backups), 1)
        self.assertEqual(backups[0].read_bytes(), original)
        installed = config.read_bytes()
        self.install(extra_env=env)
        self.assertEqual(config.read_bytes(), installed)
        self.assertEqual(self.backups(config), backups)

    def test_hermes_relative_paths_are_based_on_hermes_home(self):
        config = self.seed_hermes(["skills"])
        self.install()
        self.assertEqual(self.hermes_value(config, "skills.external_dirs"), ["skills", str(REPO / "skills")])
        # ".." follows the physical path, so relate to the resolved home
        # (macOS temp dirs sit under the /var -> /private/var symlink).
        relative = os.path.relpath(REPO / "skills", config.parent.resolve())
        config.write_text(config_text({"skills": {"external_dirs": [" " + relative + " "]}}))
        before = config.read_bytes()
        backups = self.backups(config)
        self.install()
        self.assertEqual(config.read_bytes(), before)
        self.assertEqual(self.backups(config), backups)

    def test_hermes_blank_home_uses_default(self):
        config = self.seed_hermes()
        self.install(extra_env={"HERMES_HOME": "  "})
        self.assertEqual(self.hermes_value(config, "skills.external_dirs"), [str(REPO / "skills")])

    def test_hermes_missing_config_does_not_invoke_cli(self):
        config = self.seed_hermes()
        config.unlink()
        self.install()
        self.assertFalse(config.exists())
        self.assertEqual(self.hermes_calls(), [])
        self.assertEqual(self.backups(config), [])

    def test_hermes_missing_cli_preserves_config(self):
        config = self.seed_hermes(cli=False)
        original = config.read_bytes()
        tools = self.home / "without-hermes"
        tools.mkdir()
        for command in ("bash", "dirname", "basename", "readlink", "mkdir", "ln", "python3"):
            executable = shutil.which(command)
            if executable:
                (tools / command).symlink_to(executable)
        result = self.install(extra_env={"PATH": str(tools)})
        self.assertIn("hermes command not found", result.stdout)
        self.assertEqual(config.read_bytes(), original)
        self.assertEqual(self.backups(config), [])

    def assert_one_line_error(self, result) -> None:
        """A Hermes failure ends with one error line, never a Python traceback."""
        self.assertNotIn("Traceback", result.stderr)
        self.assertIn("error: ", result.stderr)

    def test_hermes_bad_reads_fail_before_backup_or_write(self):
        config = self.seed_hermes(offline=True)
        original = config.read_bytes()
        for failure in ({"DOTAGENTS_HERMES_TEST_PATH": str(config.parent / "other/config.yaml")},
                        {"DOTAGENTS_HERMES_TEST_MODE": "read-fail"},
                        {"DOTAGENTS_HERMES_TEST_JSON": "not JSON"}):
            with self.subTest(failure=failure):
                result = self.install(extra_env=failure, check=False)
                self.assertNotEqual(result.returncode, 0)
                self.assert_one_line_error(result)
                self.assertEqual(config.read_bytes(), original)
                self.assertEqual(self.backups(config), [])
        for value in ("not-a-list", {"bad": "mapping"}, [3]):
            with self.subTest(value=value):
                config.write_text(config_text({"skills": {"external_dirs": value}}))
                original = config.read_bytes()
                result = self.install(check=False)
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(config.read_bytes(), original)
                self.assertEqual(self.backups(config), [])

    def test_hermes_failed_or_ineffective_writes_keep_original_backup(self):
        config = self.seed_hermes(offline=True)
        original = config.read_bytes()
        for mode in ("write-fail", "no-write"):
            with self.subTest(mode=mode):
                previous = set(self.backups(config))
                result = self.install(extra_env={"DOTAGENTS_HERMES_TEST_MODE": mode}, check=False)
                self.assertNotEqual(result.returncode, 0)
                self.assert_one_line_error(result)
                self.assertEqual(config.read_bytes(), original)
                new = set(self.backups(config)) - previous
                self.assertEqual(len(new), 1)
                self.assertEqual(new.pop().read_bytes(), original)


if __name__ == "__main__":
    unittest.main()
