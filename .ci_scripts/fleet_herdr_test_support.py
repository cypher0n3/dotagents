"""Run fleet lifecycle tests against an isolated real herdr server."""

from __future__ import annotations

import contextlib
import functools
import json
import os
import shutil
import subprocess
import sys
import shlex
import tempfile
import time
import uuid
from pathlib import Path

from run_tests import MAIN, SUBSET_ENV

IMAGE = "localhost/dotagents-herdr-tests:local"
CONTAINER_MARKER = "DOTAGENTS_HERDR_CONTAINER"
CONTAINER_PYTHON = "/usr/bin/python3"
_REPORTED_SKIPS: set[type] = set()
ENGINE_NAMES = frozenset({"HOME", "PATH", "TMPDIR", "XDG_RUNTIME_DIR", "XDG_CONFIG_HOME", "XDG_DATA_HOME",
                          "XDG_STATE_HOME", "DOCKER_HOST", "DOCKER_CONTEXT", "DOCKER_CONFIG", "CONTAINER_HOST",
                          "CONTAINER_CONNECTION", "CONTAINERS_CONF", "CONTAINERS_STORAGE_CONF", "SSH_AUTH_SOCK"})
ENGINE_ENV = {name: value for name, value in os.environ.items() if name in ENGINE_NAMES}
PROGRAM_NAMES = frozenset({"LANG", "LC_ALL", "LC_CTYPE", "TERM", "COLORTERM", "TZ", "TMPDIR", "TEMP", "TMP",
                           "SYSTEMROOT", "WINDIR", "PATHEXT", "COMSPEC", "PYTHONUTF8", "PYTHONIOENCODING",
                           "PYTHONDONTWRITEBYTECODE"})


def _run(argv: list[str], **options) -> subprocess.CompletedProcess:
    return subprocess.run(argv, check=False, text=True, capture_output=True, timeout=60, **options)


@functools.lru_cache(maxsize=1)
def dependency() -> tuple[str, str | None]:
    """Return the host binary or container engine, and an unavailable reason."""
    binary = shutil.which("herdr")
    if binary:
        return binary, None
    engine = shutil.which("podman") or shutil.which("docker")
    if not engine:
        return "", "herdr is not installed and neither podman nor docker is available"
    try:
        present = _run([engine, "image", "inspect", IMAGE], env=ENGINE_ENV)
    except (OSError, subprocess.TimeoutExpired):
        present = None
    if present is not None and not present.returncode:
        return engine, None
    context = Path(__file__).resolve().parent
    try:
        built = subprocess.run(
            [engine, "build", "--file", str(context / "herdr.Containerfile"), "--tag", IMAGE, str(context)],
            env=ENGINE_ENV, check=False, capture_output=True, text=True, timeout=900,
        )
        if built.returncode:
            return "", f"local herdr image build failed: {built.stderr[-2000:]}"
        return engine, None
    except (OSError, subprocess.TimeoutExpired) as error:
        return "", f"local herdr image build failed: {error}"


def _unavailable(test, reason: str) -> None:
    """Fail required runs, or show each skipped class and its reason once per process."""
    if os.environ.get("FLEET_REQUIRE_REAL_HERDR") == "1":
        raise AssertionError(f"FLEET_REQUIRE_REAL_HERDR=1 requires real herdr: {reason}")
    kind = type(test)
    if kind not in _REPORTED_SKIPS:
        label = f"{kind.__module__}.{kind.__qualname__}"
        print(f"\nSKIP real-herdr {label}: {' '.join(reason.split())}", file=sys.stderr, flush=True)
        _REPORTED_SKIPS.add(kind)
    test.skipTest(reason)


def isolated_env(root: Path, *, session_name: str = "") -> dict[str, str]:
    """Discard inherited session routing and pin all user paths to ROOT."""
    env = {key: value for key, value in os.environ.items() if key in PROGRAM_NAMES}
    env.setdefault("TERM", "xterm-256color")
    for key, suffix in (("HOME", "home"), ("XDG_CONFIG_HOME", "config"), ("XDG_DATA_HOME", "data"),
                        ("XDG_STATE_HOME", "state"), ("XDG_CACHE_HOME", "cache"), ("XDG_RUNTIME_DIR", "runtime")):
        path = root / suffix
        path.mkdir(parents=True, exist_ok=True)
        env[key] = str(path)
    binary = root / "bin"
    binary.mkdir(exist_ok=True)
    for name in ("bash", "sh", "sleep"):
        utility = shutil.which(name, path=os.defpath)
        if not utility:
            raise AssertionError(f"required test utility is missing: {name}")
        target = binary / name
        if not target.exists():
            target.symlink_to(utility)
    _python_launcher(binary, session_name)
    env["SHELL"] = "/bin/bash"
    env["HERDR_CONFIG_PATH"] = str(root / "config" / "herdr" / "config.toml")
    # Never let a missing agent alias resolve to a real paid agent on the host.
    env["PATH"] = str(binary)
    initialization = "export PATH=" + shlex.quote(str(binary)) + "\n"
    for filename in (".bashrc", ".bash_profile", ".profile"):
        (root / "home" / filename).write_text(initialization, encoding="utf-8")
    return env


def _python_launcher(binary: Path, session_name: str) -> None:
    """Select the current trusted host interpreter or the image's explicit interpreter."""
    source = "#!/bin/sh\n"
    if session_name:
        source += ("if [ \"${" + CONTAINER_MARKER + "-}\" = " + shlex.quote(session_name) + " ]; then\n"
                   "  exec " + shlex.quote(CONTAINER_PYTHON) + ' "$@"\nfi\n')
    source += "exec " + shlex.quote(sys.executable) + ' "$@"\n'
    target = binary / "python3"
    if target.is_symlink():
        target.unlink()
    target.write_text(source, encoding="utf-8")
    target.chmod(0o755)


def _fast_launcher_source(routing: dict, prefix: list[str], name: str, container: bool, audit: Path) -> str:
    """Forward real CLI calls with Bash builtins, preserving the complete JSONL argument audit."""
    source = "#!/bin/bash\n"
    source += "".join("export " + key + "=" + shlex.quote(value) + "\n" for key, value in routing.items())
    source += r'''
encode_argument() {
  local value=$1 encoded='"' character number escaped index
  for ((index = 0; index < ${#value}; index++)); do
    character=${value:index:1}
    case "$character" in
      '"') encoded+='\"' ;;
      '\') encoded+='\\' ;;
      *)
        printf -v number '%d' "'$character"
        if ((number < 32)); then
          printf -v escaped '\\u%04x' "$number"
          encoded+=$escaped
        else
          encoded+=$character
        fi ;;
    esac
  done
  encoded+='"'
  REPLY=$encoded
}
record='['
separator=''
for argument in "$@"; do
  encode_argument "$argument"
  record+=$separator$REPLY
  separator=','
done
record+=']'
'''
    source += "printf '%s\\n' \"$record\" >> " + shlex.quote(str(audit)) + "\n"
    if container:
        source += ("if [ \"${" + CONTAINER_MARKER + "-}\" = " + shlex.quote(name) + " ]; then\n"
                   "  exec /usr/local/bin/herdr --session " + shlex.quote(name) + ' "$@"\nfi\n')
        prefix = ["/usr/bin/env", "-i", *[key + "=" + value for key, value in ENGINE_ENV.items()], *prefix]
    return source + "exec " + shlex.join(prefix) + ' "$@"\n'


class Session:
    """Own one unique server, its launcher, workspace, and bounded cleanup."""

    def __init__(self, test, root: Path, *, tree: Path | None = None) -> None:
        self.root = root.resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self.tree = (tree or self.root).resolve()
        if not self.root.is_relative_to(self.tree):
            raise AssertionError("herdr routing root must be inside the private test tree")
        self.name = "q9-" + uuid.uuid4().hex[:16]
        if os.environ.get(SUBSET_ENV) == MAIN:
            # The main CI job has no herdr, so an unlisted module would skip there and run nowhere.
            raise AssertionError(f"{type(test).__module__} starts real herdr: add it to run_tests.REAL_HERDR_MODULES")
        self.program, reason = dependency()
        if reason:
            _unavailable(test, reason)
        self.env = isolated_env(self.root, session_name=self.name)
        socket_parent = Path(os.path.sep) / "tmp" if os.name != "nt" else Path(tempfile.gettempdir())
        self.control = Path(tempfile.mkdtemp(prefix="q9-", dir=socket_parent))
        test.addCleanup(shutil.rmtree, self.control, True)
        self.env["XDG_CONFIG_HOME"] = str(self.control)
        configuration = self.control / "herdr" / "config.toml"
        configuration.parent.mkdir()
        configuration.write_text("onboarding = false\n[update]\nversion_check = false\nmanifest_check = false\n",
                                 encoding="utf-8")
        self.env["HERDR_CONFIG_PATH"] = str(configuration)
        self.env["DOTAGENTS_STUB_ROOT"] = str(self.root)
        self.container = ""
        self.process = None
        self.resources = contextlib.ExitStack()
        self.log = None
        test.addCleanup(self.close)
        self.prefix = self._prefix()
        self.launcher = self._launcher()
        self.log = self.resources.enter_context((self.root / "server-output.log").open("w", encoding="utf-8"))
        self.process = self.resources.enter_context(subprocess.Popen(
            [*self.prefix, "server"], env=self.env if not self.container else ENGINE_ENV,
            stdout=self.log, stderr=subprocess.STDOUT,
        ))
        self._wait()
        result = json.loads(self.command(["workspace", "create", "--cwd", str(self.root), "--label", "Q9 tests",
                                          "--env", "PATH=" + self.env["PATH"],
                                          "--env", "DOTAGENTS_STUB_ROOT=" + str(self.root)]))
        self.workspace = result["result"]["workspace"]["workspace_id"]

    def _prefix(self) -> list[str]:
        if Path(self.program).name not in {"podman", "docker"}:
            return [self.program, "--session", self.name]
        command = [self.program, "run", "--detach", "--rm", "--network=none", "--security-opt=label=disable",
                   f"--volume={self.tree}:{self.tree}", f"--volume={self.control}:{self.control}", "--entrypoint=sleep"]
        if Path(self.program).name == "podman":
            command.append("--userns=keep-id")
        else:
            command.append(f"--user={os.getuid()}:{os.getgid()}")
        result = _run([*command, IMAGE, "infinity"], env=ENGINE_ENV)
        if result.returncode:
            raise AssertionError(f"herdr test container failed: {result.stderr}")
        self.container = result.stdout.strip()
        names = ("HOME", "PATH", "XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_STATE_HOME", "XDG_CACHE_HOME",
                 "XDG_RUNTIME_DIR", "HERDR_CONFIG_PATH", "DOTAGENTS_STUB_ROOT", "SHELL")
        flags = [f"--env={key}={self.env[key]}" for key in names]
        flags.append(f"--env={CONTAINER_MARKER}={self.name}")
        return [self.program, "exec", *flags, self.container, "/usr/local/bin/herdr", "--session", self.name]

    def _launcher(self) -> Path:
        folder = self.root / "bin"
        folder.mkdir(exist_ok=True)
        launcher = folder / "herdr"
        # The launcher is also used by stub agents, so its routing is immutable.
        routing = {name: value for name, value in self.env.items()
                   if name in {"HOME", "PATH", "DOTAGENTS_STUB_ROOT"} or name.startswith(("XDG_", "HERDR_"))}
        source = (
            "#!/usr/bin/env python3\nimport json, os, subprocess, sys\n"
            + "os.environ.update(" + repr(routing) + ")\n"
            + "args = sys.argv[1:]\n"
            + "inside = " + repr(bool(self.container)) + " and os.environ.get(" + repr(CONTAINER_MARKER)
            + ") == " + repr(self.name) + "\n"
            + "command = " + repr(["/usr/local/bin/herdr", "--session", self.name])
            + " if inside else " + repr(self.prefix) + "\n"
            + "environment = None if inside else " + repr(ENGINE_ENV if self.container else None) + "\n"
            + "with open(" + repr(str(self.root / "herdr-calls.jsonl")) + ", 'a', encoding='utf-8') as stream:\n"
            + "    stream.write(json.dumps(args) + '\\n')\n"
            + "sys.exit(subprocess.run(command + args, check=False, env=environment).returncode)\n"
        )
        if os.environ.get("FLEET_HERDR_FAST_CLI") == "1":
            source = _fast_launcher_source(routing, self.prefix, self.name, bool(self.container),
                                           self.root / "herdr-calls.jsonl")
        launcher.write_text(source, encoding="utf-8")
        launcher.chmod(0o755)
        return launcher

    def raw(self, args: list[str]) -> subprocess.CompletedProcess:
        """Invoke only this test's named session."""
        return _run([str(self.launcher), *args], env=self.env if not self.container else ENGINE_ENV)

    def command(self, args: list[str]) -> str:
        """Return CLI output, failing the test on a real dependency error."""
        result = self.raw(args)
        if result.returncode:
            raise AssertionError(f"herdr {args} failed: {result.stderr or result.stdout}")
        return result.stdout

    def _wait(self) -> None:
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            if self.process.poll() is not None:
                raise AssertionError("herdr test server exited: " + (self.root / "server-output.log").read_text())
            if not self.raw(["workspace", "list"]).returncode:
                return
            time.sleep(0.05)
        raise AssertionError("herdr test server did not become ready within 20 seconds")

    def close(self) -> None:
        """Stop only this unique session, then remove its throwaway container."""
        try:
            if self.process is not None:
                self._stop_server()
        finally:
            try:
                if self.container:
                    result = _run([self.program, "rm", "--force", self.container], env=ENGINE_ENV)
                    if result.returncode:
                        raise AssertionError(f"could not remove test container {self.container}: {result.stderr}")
                    self.container = ""
            finally:
                self.resources.close()
                self.log = None

    def _stop_server(self) -> None:
        try:
            self.raw(["server", "stop"])
        except (OSError, subprocess.TimeoutExpired):
            self.process.terminate()
        finally:
            try:
                self.process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait(timeout=10)
            self.process = None
