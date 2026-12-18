"""A real meta repository with two child submodules in a temporary work root, for the fleet_meta.py tests."""

from __future__ import annotations

import io
import shutil
import subprocess
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from agent_fleet_test_support import FakeHerdrRun, agent, agent_list_json, lib
from git_test_support import clean_git_env

meta_cli = lib("meta_cli")
bounded = lib("bounded")
yamlio = lib("yamlio")

IDENTITY = {"GIT_AUTHOR_NAME": "Test", "GIT_AUTHOR_EMAIL": "test@example.com", "GIT_COMMITTER_NAME": "Test",
            "GIT_COMMITTER_EMAIL": "test@example.com"}
JUSTFILE = """set shell := ["bash", "-c"]

setup:
    just sync
sync:
    git submodule update --init --recursive
status:
    git submodule status
wt-add child name branch:
    fleet_meta.py wt-add {{ child }} {{ name }} {{ branch }}
commit message:
    git commit -m "{{ message }}"
lint:
    fleet_meta.py check
"""
CONFIG = """meta:
  path: repos/example-meta
{extra}  owner_questions: docs/owner/open_questions
  gates:
    app: just ci
    lib: just ci
agents:
  Captain:
    role: captain
    purpose: Dispatches.
    kind: claude
  Builder:
    purpose: Builds.
    kind: codex
    captain: Captain
"""


def git_env() -> dict[str, str]:
    """Return the environment every git call of the tests uses: no inherited GIT_* variable, a fixed identity."""
    return {**clean_git_env(), **IDENTITY}


def git_run(argv: list[str]) -> tuple[int, str, str]:
    """The tool's git runner for tests: the real git with the test environment."""
    return bounded.run_bounded([shutil.which(argv[0]) or argv[0], *argv[1:]], git_env(), 60.0)


def git(cwd: Path, *argv: str) -> str:
    """Run git for test setup and return its output; a failure fails the test."""
    done = subprocess.run(["git", "-c", "protocol.file.allow=always", "-C", str(cwd), *argv], env=git_env(),
                          check=True, capture_output=True, text=True)
    return done.stdout.strip()


class MetaWorld:
    """Bare upstreams app and lib, a meta checkout with them as submodules, and a fleet configuration."""

    def __init__(self, base: Path, *, layout: str | None = None) -> None:
        self.base = base
        self.root = base / "work"
        self.agents = self.root / "agents"
        for name in ("captain", "builder"):
            (self.agents / name / "_inbox" / "read").mkdir(parents=True)
            (self.agents / name / "_inbox" / ".gitignore").write_text("*\n", encoding="utf-8")
        (self.agents / "_data").mkdir()
        self.board = self.agents / "_data" / "todos.yaml"
        self.board.write_text("todos:\n  - id: u12\n    title: Add the widget\n    repos: [example-meta, lib, app]\n"
                              "    lands_together: true\n", encoding="utf-8")
        extra = f"  worktree_layout: {layout}\n" if layout else ""
        self.write_config(CONFIG.replace("{extra}", extra))
        self.upstream = {name: self._upstream(name) for name in ("app", "lib")}
        self.meta = self.root / "repos" / "example-meta"
        self._meta()
        self.herdr = FakeHerdrRun({("agent", "list"): agent_list_json(agent("w:1", "Captain", "claude"),
                                                                      agent("w:2", "Builder", "codex"))})
        self.env = {"HOME": str(base / "home"), "XDG_CONFIG_HOME": str(base / "cfg")}

    def write_config(self, text: str) -> None:
        (self.agents / "fleet-config.yaml").write_text(text, encoding="utf-8")

    def _upstream(self, name: str) -> Path:
        bare = self.base / "upstream" / f"{name}.git"
        git(self.base, "init", "-q", "--bare", "-b", "main", str(bare))
        seed = self.base / "seed" / name
        git(self.base, "clone", "-q", str(bare), str(seed))
        (seed / "README.md").write_text(f"{name}\n", encoding="utf-8")
        git(seed, "add", "README.md")
        git(seed, "commit", "-q", "-m", f"{name}: first")
        git(seed, "push", "-q", "origin", "HEAD:main")
        return bare

    def _meta(self) -> None:
        self.meta.mkdir(parents=True)
        git(self.meta, "init", "-q", "-b", "main")
        for name, bare in self.upstream.items():
            git(self.meta, "submodule", "add", "-q", str(bare), name)
        files = {".gitignore": "app_worktrees/\nlib_worktrees/\nlocal/\n", "justfile": JUSTFILE,
                 "meta.md": "# Meta\n", "AGENTS.md": "# Agents\n", "AGENTS.override.md": "# Override\n",
                 "docs/owner/open_questions/README.md": "Questions.\n"}
        for relative, text in files.items():
            (self.meta / relative).parent.mkdir(parents=True, exist_ok=True)
            (self.meta / relative).write_text(text, encoding="utf-8")
        git(self.meta, "add", ".")
        git(self.meta, "commit", "-q", "-m", "meta: first")

    def child_commit(self, worktree: Path, text: str) -> str:
        """Commit one file change in a child worktree and return the commit."""
        (worktree / "change.txt").write_text(text, encoding="utf-8")
        git(worktree, "add", "change.txt")
        git(worktree, "commit", "-q", "-m", f"change {text}")
        return git(worktree, "rev-parse", "HEAD")

    def land(self, worktree: Path) -> None:
        """Land the worktree's branch on the upstream main."""
        git(worktree, "push", "-q", "origin", "HEAD:main")

    def run(self, *argv: str, env: dict | None = None, runner=git_run) -> tuple[int, dict, str, str]:
        out, err = io.StringIO(), io.StringIO()
        system_io = meta_cli.Io(env={**self.env, **(env or {})}, cwd=self.root, git_run=runner,
                                herdr_run=self.herdr, now=lambda: datetime(2026, 12, 18, 12, 0, tzinfo=timezone.utc),
                                out=out, err=err)
        code = meta_cli.main(list(argv), system_io)
        text = out.getvalue()
        document_text = text.split("\nwarning:", 1)[0].split("\nerror:", 1)[0].split("\nSummary:", 1)[0]
        document = yamlio.plain(yamlio.yaml_lite.loads(document_text)) if document_text.strip() else {}
        return code, document or {}, text, err.getvalue()


class MetaCase(unittest.TestCase):
    layout: str | None = None

    def setUp(self) -> None:
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, True)
        self.world = MetaWorld(Path(tmp).resolve(), layout=self.layout)

    def wt_add(self, child: str, name: str, branch: str) -> Path:
        code, document, _, err = self.world.run("wt-add", child, name, branch)
        self.assertEqual(code, 0, err)
        return Path(document["path"])
