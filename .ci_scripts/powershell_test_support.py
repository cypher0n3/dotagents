"""Shared fixtures for the PowerShell installer tests, using isolated temporary homes."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

import hermes_test_support
from repo_copy import USER_LOCATIONS, repo_copy

# A copy: the installer changes the checkout it runs from.
REPO = repo_copy()
INSTALLER = REPO / "scripts" / "install.ps1"
PWSH = shutil.which("pwsh")
STAMP = r"\d{8}T\d{6}\.\d{6}[+-]\d{4}"


def make_temp_dir(test: unittest.TestCase, prefix: str | None = None) -> Path:
    """Create a temporary directory that is removed when the test ends."""
    path = Path(tempfile.mkdtemp(prefix=prefix)).resolve()
    test.addCleanup(shutil.rmtree, path, ignore_errors=True)
    return path


@unittest.skipUnless(PWSH, "PowerShell 7 (pwsh) is not installed")
class PowerShellTestCase(unittest.TestCase):
    """Runs install.ps1 in pwsh against a throwaway home."""

    def setUp(self):
        temp = make_temp_dir(self, prefix="dotagents-pwsh-")
        # Resolve so expected paths match what the installer reports; Windows
        # runners hand out 8.3 short temp paths such as RUNNER~1.
        self.home = temp.resolve() / "home with spaces"
        self.home.mkdir()
        # Junction creation is Windows-only. Existing real directories are
        # deliberately skipped, so the full installer also runs safely on Unix.
        for tool in (".claude", ".cursor", ".gemini/config", ".copilot", ".codex", ".grok"):
            for skill in (REPO / "skills").iterdir():
                if (skill / "SKILL.md").is_file():
                    (self.home / tool / "skills" / skill.name).mkdir(parents=True)
        self.hermes = None
        self.hermes_bin = None
        self.paths = [self.home / ".claude/settings.json",
                      self.home / ".cursor/cli-config.json",
                      self.home / ".codex/config.toml"]

    def run_installer(self, *flags, setup="", check=True, extra_env=None, personalities=False, copy=True):
        # Settings and skill-registration tests leave personalities to their own tests.
        if not personalities:
            flags = ("-NoHermesPersonalities", *flags)
        env = os.environ.copy()
        for key in USER_LOCATIONS:
            env.pop(key, None)
        # The install record lives under LOCALAPPDATA on Windows; keep it in the temporary home.
        env.update(LOCALAPPDATA=str(self.home / "AppData/Local"))
        env.update(HOME=str(self.home), USERPROFILE=str(self.home),
                   HERMES_HOME=str(self.home / ".hermes"),
                   DOTAGENTS_TEST_HOME=str(self.home),
                   DOTAGENTS_TEST_INSTALLER=str(INSTALLER),
                   POWERSHELL_TELEMETRY_OPTOUT="1")
        if self.hermes_bin:
            env["PATH"] = str(self.hermes_bin) + os.pathsep + env["PATH"]
        if extra_env:
            env.update(extra_env)
        # PowerShell's automatic HOME does not necessarily follow env:HOME.
        command = (
            "$ErrorActionPreference = 'Stop'; "
            "Set-Variable -Name HOME -Value $env:DOTAGENTS_TEST_HOME -Force; "
            + setup + "; $originalHermesHome = $env:HERMES_HOME; "
            "try { & $env:DOTAGENTS_TEST_INSTALLER " + ("-Copy " if copy else "") + " ".join(flags)
            + " } finally { if ($env:HERMES_HOME -cne $originalHermesHome) { throw 'home not restored' } }"
        )
        result = subprocess.run(
            [str(PWSH), "-NoLogo", "-NoProfile", "-NonInteractive", "-Command", command],
            # Each real Hermes call takes seconds, and setting personalities makes about twenty.
            cwd=self.home, env=env, text=True, capture_output=True, timeout=900, check=False,
        )
        if check:
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return result

    def seed_settings(self):
        originals = [b'\xef\xbb\xbf{\r\n "keep": "claude", "attribution": {"commit":"old"}\r\n}\r\n',
                     b'{ "keep": "cursor", "attribution": {"attributeCommitsToAgent":true} }\n',
                     b'# retain this comment\r\nmodel = "example"\r\ncommit_attribution = "old"\r\n']
        for path, content in zip(self.paths, originals):
            path.write_bytes(content)
        return originals

    def backups(self, path):
        return sorted(path.parent.glob(path.name + "*.bak"))

    def use_hermes(self, offline=False):
        """Put the real Hermes, or with OFFLINE its double, on the installer's PATH, or skip the test."""
        self.hermes = hermes_test_support.require(self, offline)
        self.hermes_bin = hermes_test_support.write_launcher(self.hermes, self.home / "hermes-bin")

    def seed_hermes(self, directories, home=None, offline=False):
        """Write a Hermes config, JSON that is also YAML, and put the real Hermes, or its double, on PATH."""
        self.use_hermes(offline)
        path = (home or self.home / ".hermes") / "config.yaml"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b'\xef\xbb\xbf' + json.dumps({
            "skills": {"external_dirs": directories, "keep": "skills option"},
            "keep": {"model": "untouched"}, **hermes_test_support.NO_PLUGIN_INSTALLS,
        }, indent=2).replace("\n", "\r\n").encode() + b"\r\n")
        return path

    def hermes_calls(self):
        path = self.home / hermes_test_support.CALLS
        return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []

    def hermes_value(self, path, key):
        """Return KEY as the real Hermes reads it from the config at PATH."""
        return self.hermes.get(path.parent, key)

    def personalities(self, path):
        return self.hermes_value(path, "personalities") or {}

    def legacy_personalities(self, path):
        """Return agent.personalities, where installs before the move to the top level wrote."""
        return self.hermes_value(path, "agent.personalities") or {}

    def generated_personality(self, name):
        text = (REPO / "generated/hermes/personalities" / (name + ".yaml")).read_text(encoding="utf-8")
        pairs = (line.split(": ", 1) for line in text.splitlines() if not line.startswith("#"))
        return {key: json.loads(value) for key, value in pairs}

    def state_path(self):
        base = self.home / ("AppData/Local" if os.name == "nt" else ".local/state")
        return base / "dotagents/install-state.json"

    def state(self):
        path = self.state_path()
        return json.loads(path.read_text()) if path.exists() else None
