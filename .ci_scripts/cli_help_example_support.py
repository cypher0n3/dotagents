"""Run printed input examples with dry-run fixtures or the actual no-effect batch preflight."""

import contextlib
import dataclasses
import importlib
import io
import json
import os
import runpy
import shutil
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
def _budget_fixture(stack, *, dry_run=False):
    """Run the budget example in an isolated home; only dry-run METER writes are allowed."""
    support = importlib.import_module("fleet_budget_test_support")
    records = importlib.import_module("agent_fleet_lib.budget_records")
    eventlog = importlib.import_module("agent_fleet_lib.eventlog")
    base = Path(stack.enter_context(tempfile.TemporaryDirectory()))
    env = {"HOME": str(base), "XDG_CONFIG_HOME": str(base / "cfg"), "XDG_STATE_HOME": str(base / "state")}
    path = base / "cfg" / "agent-fleet" / "fleets" / "example" / "policy.yaml"
    data = support.base_policy()
    data["captains"][0]["work_area"] = str(base / "work")
    data["quartermaster"] = {"name": "boss", "inbox": str(base / "q"), "operator_inbox": str(base / "o"),
                             "hygiene": {"branch_cap": 3, "worktree_cap": 3}}
    path.parent.mkdir(parents=True)
    path.write_text(support.yamlio.dump_yaml(data), encoding="utf-8")
    stack.enter_context(mock.patch.dict(os.environ, env, clear=True))
    stack.enter_context(mock.patch.object(records.Store, "add", _forbidden))
    cli = importlib.import_module("agent_fleet_lib.budget_cli")
    original_main = cli.main

    def budget_main(argv, edges):
        return original_main(argv, dataclasses.replace(edges, env=env, home=base,
                             now=lambda: support.NOW, herdr_run=_fleet_reads))

    stack.enter_context(mock.patch.object(cli, "main", budget_main))
    if dry_run:
        meter = importlib.import_module("agent_fleet_lib.meter")
        sender = importlib.import_module("agent_fleet_lib.sender")
        state = importlib.import_module("agent_fleet_lib.budget_watch_state")
        delivery = importlib.import_module("agent_fleet_lib.budget_watch_delivery")
        reading = meter.Reading(support.NOW, 0, support.NOW, support.NOW + support.timedelta(days=7))
        stack.enter_context(mock.patch.object(meter, "read", return_value=reading))
        stack.enter_context(mock.patch.object(sender, "proc_runner", _forbidden))
        stack.enter_context(mock.patch.object(state, "save", _forbidden))
        stack.enter_context(mock.patch.object(delivery.Delivery, "send", _forbidden))
    else:
        stack.enter_context(mock.patch.object(eventlog, "append", _forbidden))
    yield


# git subcommands, with the argument that keeps each one a read, that fleet_meta.py may run in its example.
_GIT_READS = {"config": "--get-regexp", "remote": "get-url", "worktree": "list", "branch": "--show-current",
              "merge-base": "--is-ancestor", "rev-parse": "", "ls-tree": "", "log": "", "status": "", "diff": "",
              "for-each-ref": "", "check-ignore": "", "check-ref-format": "--branch"}


@contextlib.contextmanager
def _meta_fixture(stack):
    """Run fleet_meta.py against a real temporary meta repository whose pin is ready, with every write forbidden."""
    # The example test empties PATH; the fixture's real git comes from the system default path.
    git = shutil.which("git", path=os.defpath)
    if git is None:
        raise AssertionError("the fleet_meta.py example needs git on the default path")
    stack.enter_context(mock.patch.dict(os.environ, {"PATH": os.path.dirname(git)}))
    support = importlib.import_module("meta_test_support")
    cli = importlib.import_module("agent_fleet_lib.meta_cli")
    world = support.MetaWorld(Path(stack.enter_context(tempfile.TemporaryDirectory())).resolve())
    for child in ("lib", "app"):
        checkout = world.meta / child
        commit = world.child_commit(checkout, child)
        support.git(checkout, "remote", "remove", "origin")
        world.run("evidence", "--unit", "u12", "--child", child, "--commit", commit, "--gate-command", "just ci",
                  "--exit-status", "0")

    def git_reads(argv):
        command = argv[3]
        if command not in _GIT_READS or _GIT_READS[command] not in argv[4:] + [""]:
            _forbidden()
        return support.git_run(argv)

    io_type = cli.Io

    def meta_io(**edges):
        return io_type(env=world.env, cwd=world.root, git_run=git_reads, herdr_run=world.herdr, now=edges["now"],
                       out=edges["out"], err=edges["err"])

    stack.enter_context(mock.patch.object(cli, "Io", meta_io))
    stack.enter_context(mock.patch.object(importlib.import_module("agent_fleet_lib.meta_board"), "write_checked",
                                          _forbidden))
    stack.enter_context(mock.patch.object(importlib.import_module("locked_file"), "locked", _forbidden))
    yield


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
        elif name == "agent_mail.py":
            pass  # --dry-run creates, writes, and moves nothing; the parent checks the files are unchanged.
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
        elif name == "fleet_budget.py":
            stack.enter_context(_budget_fixture(stack, dry_run=True))
        elif name == "fleet_meta.py":
            stack.enter_context(_meta_fixture(stack))
        elif name == "skills_sync.py":
            cli = importlib.import_module("agent_fleet_lib.skills_sync_cli")
            base = Path(stack.enter_context(tempfile.TemporaryDirectory()))
            io_type = cli.Io

            def sync_io(**edges):
                return io_type(env={"HOME": str(base), "XDG_CONFIG_HOME": str(base / "cfg"), "PATH": ""},
                               checkout=base / "checkout", git=_forbidden, scheduler_run=_forbidden,
                               system="Linux", python=sys.executable, uid=0, out=edges["out"], err=edges["err"],
                               installer=_forbidden, now=lambda: 0.0)

            stack.enter_context(mock.patch.object(cli, "Io", sync_io))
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
        with (contextlib.ExitStack() as stack, mock.patch.object(batch, "_run_all", checked),
              contextlib.redirect_stdout(output)):
            if script.name == "fleet_budget.py":
                stack.enter_context(_budget_fixture(stack))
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
