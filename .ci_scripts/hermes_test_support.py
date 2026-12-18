"""The real Hermes CLI for the installer tests, with a throwaway HERMES_HOME.

Each test process resolves Hermes once: a hermes on PATH, else the Hermes image in
podman or docker, else none, and the Hermes tests skip with the reason. The
tests of faked failures use an offline double instead, so they always run. A test
puts a launcher named hermes on the installer's PATH. The launcher records each
call and forwards it to the real Hermes, except for the few failures real Hermes
cannot produce on demand, which a test asks for through environment variables.
"""

from __future__ import annotations

import atexit
import functools
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

# The release powershell.Containerfile copies, so both sides test the same Hermes.
IMAGE = "docker.io/nousresearch/hermes-agent:latest"
# The image's own /opt/hermes/bin/hermes drops root to a user the host does not
# know, so the tests run the program it wraps.
CONTAINER_HERMES = "/opt/hermes/.venv/bin/hermes"
# Everything Hermes reads from its environment in these tests: its home, the
# user's home, and the variables tests reference in config values.
FORWARDED_PREFIX = "DOTAGENTS_"
FORWARDED_NAMES = ("HERMES_HOME", "HOME")
# The engine's own client finds its machine or socket through these, so it runs
# with the values the test run started with, never a test's throwaway HOME.
ENGINE_ENV = {name: value for name, value in os.environ.items()
              if name in ("HOME", "PATH", "TMPDIR", "XDG_RUNTIME_DIR", "XDG_CONFIG_HOME", "XDG_DATA_HOME")
              or name.startswith(("CONTAINER_", "DOCKER_"))}

# On any call Hermes may install its default plugins in the background, fetching
# them, and record them in config.yaml calls later. A test home turns that off,
# so the config changes only when the installer sets a value.
NO_PLUGIN_INSTALLS = {"security": {"allow_lazy_installs": False}}

TEST_MODE = "DOTAGENTS_HERMES_TEST_MODE"
TEST_PATH = "DOTAGENTS_HERMES_TEST_PATH"
TEST_JSON = "DOTAGENTS_HERMES_TEST_JSON"
CALLS = "hermes-calls.jsonl"


class RealHermes:
    """Runs the real hermes, either on this host or in one container shared by the test process."""

    def __init__(self, program: str, engine: str | None = None, container: str | None = None,
                 engine_env: dict[str, str] | None = None) -> None:
        self.program = program
        self.engine = engine
        self.container = container
        self.engine_env = engine_env

    def spec(self) -> list:
        """Return what a launcher script needs to rebuild this object."""
        return [self.program, self.engine, self.container, self.engine_env]

    def argv(self, args: list[str], env: dict[str, str]) -> list[str]:
        """Return the command that runs hermes ARGS with ENV's Hermes variables."""
        if self.engine is None:
            return [self.program, *args]
        names = [name for name in env if name in FORWARDED_NAMES or name.startswith(FORWARDED_PREFIX)]
        flags = [f"--env={name}={env[name]}" for name in names]
        if self.engine == "docker":
            # Docker runs as root unless told otherwise; files in the host's temporary folder stay the user's.
            flags.append(f"--user={os.getuid()}:{os.getgid()}")
        return [self.engine, "exec", *flags, self.container, self.program, *args]

    def run(self, args: list[str], env: dict[str, str], **options) -> subprocess.CompletedProcess:
        """Run hermes ARGS, with ENV for a host hermes and its Hermes variables for a container."""
        client_env = env if self.engine is None else self.engine_env
        return subprocess.run(self.argv(args, env), env=client_env, check=False, timeout=600, **options)

    def get(self, home: Path, key: str) -> object:
        """Return the value Hermes reads for KEY in HOME, or None when the key is not set."""
        env = dict(os.environ, HERMES_HOME=str(home), HOME=str(home))
        result = self.run(["config", "get", key, "--json"], env, capture_output=True, text=True)
        if result.returncode == 1 and f"Config key not set: {key}" in result.stderr.splitlines():
            return None
        if result.returncode:
            raise AssertionError(f"hermes config get {key} failed: {result.stderr}")
        return json.loads(result.stdout)

    def set(self, home: Path, key: str, value: object) -> None:
        """Set KEY in HOME through Hermes, as a user editing the config would."""
        env = dict(os.environ, HERMES_HOME=str(home), HOME=str(home))
        result = self.run(["config", "set", key, json.dumps(value)], env, capture_output=True, text=True)
        if result.returncode:
            raise AssertionError(f"hermes config set {key} failed: {result.stderr}")


def config_text(data: dict) -> str:
    """Return DATA as a test home's config.yaml: JSON, which is also YAML, with plugin installs off."""
    return json.dumps({**data, **NO_PLUGIN_INSTALLS}) + "\n"


def mount_root() -> Path:
    """Return the folder that holds every test's temporary files, shared with the container at the same path."""
    return Path(tempfile.gettempdir()).resolve()


def check(hermes: RealHermes) -> str | None:
    """Return why HERMES cannot serve the tests, or None when it reads a throwaway home."""
    home = Path(tempfile.mkdtemp(prefix="dotagents-hermes-check-", dir=mount_root()))
    try:
        (home / "config.yaml").write_text(config_text({}), encoding="utf-8")
        env = dict(os.environ, HERMES_HOME=str(home), HOME=str(home))
        result = hermes.run(["config", "path"], env, capture_output=True, text=True)
        if result.returncode or Path(result.stdout.strip()) != home / "config.yaml":
            return f"hermes config path did not read a temporary home: {result.stdout}{result.stderr}".strip()
        return None
    except (OSError, subprocess.TimeoutExpired) as error:
        return f"hermes did not run: {error}"
    finally:
        shutil.rmtree(home, ignore_errors=True)


def start_container(engine: str) -> RealHermes | str:
    """Start one idle Hermes container for the run, or return why it would not start."""
    root = mount_root()
    # Hermes keeps its bytecode under HOME, which is a fresh temporary folder in
    # every test; one cache for the run saves recompiling Hermes on each call.
    cache = tempfile.mkdtemp(prefix="dotagents-hermes-pycache-", dir=root)
    atexit.register(shutil.rmtree, cache, True)
    command = [engine, "run", "--detach", "--rm", "--security-opt=label=disable", "--entrypoint=sleep",
               f"--volume={root}:{root}", "--env=PYTHONDONTWRITEBYTECODE=", f"--env=PYTHONPYCACHEPREFIX={cache}",
               IMAGE, "infinity"]
    try:
        # The first run pulls the image, which can take minutes.
        result = subprocess.run(command, env=ENGINE_ENV, check=False, capture_output=True, text=True, timeout=1800)
    except subprocess.TimeoutExpired:
        return f"{engine} did not start {IMAGE} within 30 minutes"
    if result.returncode:
        return f"{engine} could not start {IMAGE}: {result.stderr.strip()}"
    container = result.stdout.strip()
    atexit.register(subprocess.run, [engine, "kill", container], env=ENGINE_ENV, check=False, capture_output=True)
    return RealHermes(CONTAINER_HERMES, engine, container, ENGINE_ENV)


@functools.lru_cache(maxsize=None)
def resolve() -> RealHermes | str:
    """Return the real Hermes for this run, or the reason the Hermes tests skip."""
    if os.name == "nt":
        return "the hermes launcher the tests put on PATH is a Unix script"
    native = shutil.which("hermes")
    if native:
        hermes: RealHermes | str = RealHermes(native)
    else:
        engine = shutil.which("podman") or shutil.which("docker")
        if not engine:
            return "Hermes needs a hermes on PATH, or podman or docker to run " + IMAGE
        hermes = start_container(Path(engine).stem)
    if isinstance(hermes, str):
        return hermes
    return check(hermes) or hermes


OFFLINE = r"""#!{python}
# An offline Hermes double for the tests of failures the launcher fakes: it reads
# and writes the JSON test config the way `hermes config` does, and nothing else.
import json, os, sys
from pathlib import Path
config = Path(os.environ["HERMES_HOME"]) / "config.yaml"
args = sys.argv[1:]
if args == ["config", "path"]:
    print(config)
    sys.exit(0)
if len(args) < 3 or args[0] != "config":
    sys.exit("offline hermes double: unsupported call " + " ".join(args))
data = json.loads(config.read_text(encoding="utf-8-sig"))
*parents, last = args[2].split(".")
node = data
for part in parents:
    node = node.setdefault(part, {{}}) if args[1] == "set" else node.get(part) if isinstance(node, dict) else None
if args[1] == "get":
    if not isinstance(node, dict) or last not in node:
        sys.exit("Config key not set: " + args[2])
    print(json.dumps(node[last]))
    sys.exit(0)
if args[1] == "set":
    node[last] = json.loads(args[3])
elif isinstance(node, dict):
    node.pop(last, None)
config.write_text(json.dumps(data) + "\n", encoding="utf-8")
"""


@functools.lru_cache(maxsize=None)
def offline() -> RealHermes | str:
    """Return the offline Hermes double, written once per test process, or why it cannot run."""
    if os.name == "nt":
        return "the hermes launcher the tests put on PATH is a Unix script"
    folder = Path(tempfile.mkdtemp(prefix="dotagents-hermes-offline-"))
    atexit.register(shutil.rmtree, folder, True)
    program = folder / "hermes"
    program.write_text(OFFLINE.format(python=sys.executable), encoding="utf-8")
    program.chmod(0o755)
    return RealHermes(str(program))


def require(test: unittest.TestCase, use_offline: bool = False) -> RealHermes:
    """Return the real Hermes, or with USE_OFFLINE the offline double, or skip TEST naming what was missing."""
    hermes = offline() if use_offline else resolve()
    if isinstance(hermes, str):
        test.skipTest(hermes)
    return hermes


LAUNCHER = r"""#!{python}
# Forwards each call to the real Hermes, so it is not a fake; only the failures
# hermes_test_support.stand_in lists are faked, and only when a test asks.
import sys
sys.path.insert(0, {support!r})
from hermes_test_support import launch
sys.exit(launch({spec!r}, sys.argv[1:]))
"""


def write_launcher(hermes: RealHermes, folder: Path) -> Path:
    """Write a hermes launcher into FOLDER, for the installer's PATH, and return FOLDER."""
    folder.mkdir(parents=True, exist_ok=True)
    launcher = folder / "hermes"
    launcher.write_text(LAUNCHER.format(python=sys.executable, support=str(Path(__file__).parent),
                                        spec=hermes.spec()), encoding="utf-8")
    launcher.chmod(0o755)
    return folder


def stand_in(args: list[str], env: dict[str, str]) -> int | None:
    """Produce a failure the test asked for, or return None to run the real Hermes.

    Real Hermes cannot be made to fail a read or a write, report another config
    path, print invalid JSON, or accept a write without storing it on demand.
    """
    mode = env.get(TEST_MODE, "")
    key = args[2] if len(args) > 2 else ""
    if args == ["config", "path"] and TEST_PATH in env:
        print(env[TEST_PATH])
        return 0
    if args[:2] == ["config", "get"] and key == "skills.external_dirs":
        if mode == "read-fail":
            return 5
        if TEST_JSON in env:
            print(env[TEST_JSON])
            return 0
    if args[:2] == ["config", "set"]:
        if mode == "write-fail" and key == "skills.external_dirs":
            return 6
        if mode == "no-write" and key == "skills.external_dirs":
            return 0
        if mode == "personality-no-write" and key.startswith("personalities."):
            return 0
    return None


def launch(spec: list, args: list[str]) -> int:
    """Record one hermes call in HOME, then answer it as the test asked or by running the real Hermes."""
    env = dict(os.environ)
    with (Path(env["HOME"]) / CALLS).open("a", encoding="utf-8") as log:
        log.write(json.dumps({"args": args, "home": env.get("HERMES_HOME")}) + "\n")
    code = stand_in(args, env)
    if code is not None:
        return code
    return RealHermes(*spec).run(args, env).returncode
