"""Shared fixtures for the Bash installer tests, isolated from the real home."""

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

# The agent generator and the modules it imports, which a fake repository needs.
GENERATOR_MODULES = ("generate_agents.py", "agent_front_matter.py", "agent_source.py", "agent_render.py")

REQUIRES_BASH = unittest.skipUnless(shutil.which("bash") and os.name != "nt", "requires Unix Bash")

# The external commands install.sh runs, other than python3 and the tools it configures.
INSTALLER_COMMANDS = ("bash", "dirname", "basename", "readlink", "mkdir", "ln", "rm")


def make_temp_dir(test: unittest.TestCase, prefix: str | None = None) -> Path:
    """Create a temporary directory that is removed when the test ends."""
    path = Path(tempfile.mkdtemp(prefix=prefix)).resolve()
    test.addCleanup(shutil.rmtree, path, ignore_errors=True)
    return path


def tools_without_python(home: Path, *extra: str) -> Path:
    """Return a folder, for use as PATH, with links to the commands install.sh needs and no python3."""
    tools = home / "no-python-bin"
    tools.mkdir(exist_ok=True)
    for command in (*INSTALLER_COMMANDS, *extra):
        executable = shutil.which(command)
        if executable and not (tools / command).exists():
            (tools / command).symlink_to(executable)
    return tools


@REQUIRES_BASH
class InstallerTestCase(unittest.TestCase):
    """Runs the installer of a copy of this checkout against a throwaway home seeded with settings files."""

    def setUp(self) -> None:
        self.home = make_temp_dir(self)
        self.hermes = None
        self.env = dict(os.environ, HOME=str(self.home), TZ="EST5",
                        HERMES_HOME=str(self.home / ".hermes"))
        for key in USER_LOCATIONS:
            self.env.pop(key, None)
        self.paths = [
            self.home / ".claude/settings.json",
            self.home / ".cursor/cli-config.json",
            self.home / ".codex/config.toml",
        ]
        self.originals = [
            b'{"keep": "claude", "statusLine": {"command": "old"}}\n',
            b'{"keep": "cursor", "statusLine": {"command": "old"}}\n',
            b'commit_attribution = "old"\nmodel = "keep"\n',
        ]
        for path, content in zip(self.paths, self.originals):
            path.parent.mkdir()
            path.write_bytes(content)

    def install(self, *args: str, extra_env=None, check=True, personalities=False) -> subprocess.CompletedProcess:
        env = dict(self.env, **(extra_env or {}))
        # Settings and skill-registration tests leave personalities to the tests below.
        flags = [] if personalities else ["--no-hermes-personalities"]
        result = subprocess.run(
            ["bash", str(REPO / "scripts/install.sh"), *flags, *args],
            check=False,
            env=env,
            cwd=REPO,
            text=True,
            capture_output=True,
            # Each real Hermes call takes seconds, and setting personalities makes about twenty.
            timeout=900,
        )
        if check:
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return result

    def backups(self, path: Path) -> list[Path]:
        return sorted(path.parent.glob(path.name + "*.bak"))

    def seed_hermes(self, external_dirs=None, config_home=None, cli=True, offline=False):
        """Write a Hermes home and, unless CLI is false, put the real Hermes, or with OFFLINE its double, on PATH."""
        root = config_home or self.home / ".hermes"
        root.mkdir(parents=True)
        config = root / "config.yaml"
        config.write_text(hermes_test_support.config_text({"model": {"default": "keep"}, "skills": {
            "external_dirs": external_dirs if external_dirs is not None else [],
            "config": {"keep": True}}}), encoding="utf-8")
        (root / "SOUL.md").write_text("User identity\n", encoding="utf-8")
        (root / "skills/local-skill").mkdir(parents=True)
        (root / "skills/local-skill/SKILL.md").write_text("Local skill\n", encoding="utf-8")
        if cli:
            self.hermes = hermes_test_support.require(self, offline)
            tools = hermes_test_support.write_launcher(self.hermes, self.home / "hermes-bin")
            self.env["PATH"] = str(tools) + os.pathsep + self.env["PATH"]
        self.env["HERMES_HOME"] = str(root)
        return config

    def hermes_value(self, config, key):
        """Return KEY as the real Hermes reads it from CONFIG's home."""
        return self.hermes.get(config.parent, key)

    def personalities(self, config):
        return self.hermes_value(config, "personalities") or {}

    def legacy_personalities(self, config):
        """Return agent.personalities, where installs before the move to the top level wrote."""
        return self.hermes_value(config, "agent.personalities") or {}

    def hermes_calls(self):
        path = self.home / hermes_test_support.CALLS
        return path.read_text().splitlines() if path.exists() else []

    def generated_personality(self, name):
        path = REPO / "generated/hermes/personalities" / (name + ".yaml")
        lines = path.read_text(encoding="utf-8").splitlines()
        pairs = (line.split(": ", 1) for line in lines if not line.startswith("#"))
        return {key: json.loads(value) for key, value in pairs}

    def state(self):
        path = self.home / ".local/state/dotagents/install-state.json"
        return json.loads(path.read_text()) if path.exists() else None


HELPER_SOURCE = """---
schema: 1
name: helper
description: Helps with sample work.
model: standard
color: blue
skills:
  - alpha
---
# Helper

## Role

You help.
"""

SKILL_TARGETS = (".claude/skills", ".cursor/skills", ".gemini/config/skills",
                 ".copilot/skills", ".codex/skills", ".grok/skills")


@REQUIRES_BASH
class LinkTestCase(unittest.TestCase):
    """Runs a copy of the installer in a fake repository, so the real skills/ stays untouched."""

    def setUp(self) -> None:
        root = make_temp_dir(self)
        self.home = root / "home"
        self.home.mkdir()
        # A fake repository keeps the real skills/ untouched.
        self.repo = root / "repo"
        (self.repo / "scripts").mkdir(parents=True)
        for script in ("install.sh", "install_settings.py", "external_skills.py", "private_skills.py",
                       "exclude_block.py", "skill_copies.py"):
            shutil.copy(REPO / "scripts" / script, self.repo / "scripts" / script)
        (self.repo / ".ci_scripts").mkdir()
        # external_skills.py also imports tracked_skills.py.
        for module in (*GENERATOR_MODULES, "tracked_skills.py"):
            shutil.copy(REPO / ".ci_scripts" / module, self.repo / ".ci_scripts" / module)
        (self.repo / "agent_sources").mkdir()
        (self.repo / "agent_sources/README.md").write_text("# Agent Index\n", encoding="utf-8")
        (self.repo / "agent_sources/helper.md").write_text(HELPER_SOURCE, encoding="utf-8")
        (self.repo / "AGENTS.md").write_text("Global\n", encoding="utf-8")
        for name in ("alpha", "beta"):
            (self.repo / "skills" / name).mkdir(parents=True)
            (self.repo / "skills" / name / "SKILL.md").write_text("Skill\n", encoding="utf-8")
        self.skills = self.repo / "skills"
        self.env = dict(os.environ, HOME=str(self.home))
        for key in USER_LOCATIONS:
            self.env.pop(key, None)

    def install(self, *args: str, check=True) -> subprocess.CompletedProcess:
        result = subprocess.run(
            ["bash", str(self.repo / "scripts/install.sh"), "--no-statusline",
             "--no-attribution", "--no-hermes", *args],
            check=False,
            env=self.env, cwd=self.repo, text=True, capture_output=True, timeout=30,
        )
        if check:
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return result
