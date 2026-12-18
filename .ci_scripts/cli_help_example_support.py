"""Run printed input examples with dry-run fixtures or the actual no-effect batch preflight."""

import contextlib
import importlib
import io
import json
import os
import runpy
import sys
import tempfile
from pathlib import Path
from unittest import mock


def _fleet_reads(argv):
    if argv[:2] == ["agent", "start"] and "--help" in argv:
        return "[possible values: pi, claude, codex]"
    key = {("agent", "list"): "agents", ("pane", "list"): "panes", ("tab", "list"): "tabs"}.get(tuple(argv[:2]))
    if key:
        return json.dumps({"result": {key: []}})
    raise AssertionError(f"unexpected dependency call: {argv}")


def _forbidden(*_args, **_kwargs):
    raise AssertionError("a printed example tried to perform a side effect")


@contextlib.contextmanager
def _dry_run_fixture(name, run):
    with contextlib.ExitStack() as stack:
        if name == "todos.py":
            pass  # The parent initializes a temporary board and checks its unchanged bytes and mtime.
        elif name == "herdr_send.py":
            environment = dict(os.environ)
            support = importlib.import_module("herdr_test_support")
            os.environ.clear()
            os.environ.update(environment)
            fake = support.FakeHerdr()
            fake.send = _forbidden
            stack.enter_context(mock.patch.dict(run.__globals__, {"HerdrRunner": lambda: fake}))
        elif name == "fleet_setup_check.py":
            support = importlib.import_module("test_agent_fleet_setup_check")
            setup = importlib.import_module("agent_fleet_lib.setup_check")
            base = Path(stack.enter_context(tempfile.TemporaryDirectory()))
            world = support.World(base)
            io_type = setup.Io

            def setup_io(**edges):
                return io_type(env=world.env, cwd=world.root, herdr_run=world.herdr,
                               which=lambda tool: f"/bin/{tool}" if tool in world.on_path else None,
                               unit_run=world.unit_run, system="Linux", out=edges["out"], err=edges["err"])

            stack.enter_context(mock.patch.object(setup, "Io", setup_io))
        elif name == "fleet_agents.py":
            herdr = importlib.import_module("agent_fleet_lib.herdr")
            lifecycle = importlib.import_module("agent_fleet_lib.agent_run")
            frontend = importlib.import_module("agent_fleet_lib.fleet_agents")
            stack.enter_context(mock.patch.object(herdr, "subprocess_runner", _fleet_reads))
            stack.enter_context(mock.patch.object(lifecycle, "_attempt", _forbidden))
            config_dir = lifecycle.config_dir

            def read_config(*args, **kwargs):
                if kwargs.get("adopt"):
                    _forbidden()
                return config_dir(*args, **kwargs)

            stack.enter_context(mock.patch.object(lifecycle, "config_dir", read_config))
            stack.enter_context(mock.patch.object(frontend, "_append", _forbidden))
        else:
            raise AssertionError(f"new dry-run tool needs a safe dependency fixture: {name}")
        yield


def main():
    """Invoke the real frontend and --input path, stopping effects only when it has no dry run."""
    script = Path(sys.argv[1])
    sys.path[:0] = [str(script.parent), sys.argv[2]]
    tolerance = importlib.import_module("cli_tolerance")
    batch = importlib.import_module("cli_tolerance.batch")
    parser_module = importlib.import_module("cli_tolerance.parser")
    rewrite = importlib.import_module("cli_tolerance.rewrite")
    original_input = tolerance.run_with_input

    def validated_input(run, argv, **options):
        parser = batch.capture_parser(run)
        levels = parser_module.tree(parser)
        has_dry_run = any(level.declares("--dry-run") for level in levels)
        intercepted = False

        def checked(_run, operations):
            nonlocal intercepted
            intercepted = True
            if not operations:
                raise AssertionError("example produced no operations")
            paths = [rewrite.scan(parser, levels, operation.argv)[0] for operation in operations]
            if has_dry_run and not all(any(level.declares("--dry-run") for level in path) for path in paths):
                raise AssertionError("a dry-run tool's example must demonstrate an operation with --dry-run")
            return ([{"op": operation.label, "status": "checked"} for operation in operations], 0)

        output = io.StringIO()
        with mock.patch.object(batch, "_run_all", checked), contextlib.redirect_stdout(output):
            code = original_input(run, argv, **options)
        if code:
            return code
        if not intercepted:
            raise AssertionError("example did not reach the checked operations boundary")
        if has_dry_run:
            with _dry_run_fixture(script.name, run):
                code = original_input(run, [*argv, "--dry-run"], **options)
            sys.stderr.write("Example validation: actual --input --dry-run\n")
            return code
        print(output.getvalue(), end="")
        sys.stderr.write("Example validation: batch preflight; parser has no --dry-run\n")
        return 0

    tolerance.run_with_input = validated_input
    sys.argv = [str(script), *sys.argv[3:]]
    runpy.run_path(str(script), run_name="__main__")


if __name__ == "__main__":
    main()
