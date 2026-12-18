# CI Scripts

## Overview

These are the validation helpers that [`justfile`](../justfile) recipes and CI call.
They are Python 3 standard library only, so they run without a virtual environment or any installed package.
Only [Python Lint](#python-lint) needs third-party tools, and those check the code rather than run it.

## Scripts

- [`generate_agents.py`](generate_agents.py) - generates every tool's agent files from the sources in `agent_sources/` into `generated/`, rebuilding the whole tree on each run and leaving it untouched when any source is invalid.
  It is the same code `just ci` and both installers run, and it imports three modules beside it:
  [`agent_front_matter.py`](agent_front_matter.py) parses the documented YAML subset sources use, so no YAML library is needed; [`agent_source.py`](agent_source.py) validates each source into an agent; and [`agent_render.py`](agent_render.py) writes an agent in each tool's format.
  See [Shared Agent Templates](../docs/specs/shared-agent-templates.md) for the source format and each tool's output.
- [`validate_skills.py`](validate_skills.py) - checks that every skill directory has a `SKILL.md` with well-formed frontmatter, a `name` matching its directory, valid boolean flags, an H1 body opening, no HTML comments outside fenced code blocks, and a complete `agents/openai.yaml` when one is present.
  It also checks, beside `skills/`, every skill in a `private-skills/` folder and the merged copy of each private addendum, which it builds first, as [Private Forks](../docs/specs/private-forks.md) specifies, and `validate_skills_spec.py` checks the same set.
  Field names and length limits follow the [Agent Skills specification](https://agentskills.io/specification), and the specification's advisory size guidance of 500 lines and roughly 5000 tokens is reported as a warning rather than an error.
  Unrecognized frontmatter keys are warnings, because agent tools add fields over time.
- [`validate_agents.py`](validate_agents.py) - checks that every generated Claude Code agent under `generated/claude/agents/` has well-formed frontmatter, a `name` matching its filename, a `model`, `color`, `permissionMode`, `memory`, `isolation`, `maxTurns`, `effort`, and `background` that Claude Code accepts, tool lists without empty entries, preloaded `skills` that exist under `skills/`, an H1 body opening with instructions beneath it, no HTML comments, and an entry in the agent index.
  The index is `agent_sources/README.md`, passed with `--index`.
  Field names and allowed values follow the [Claude Code subagent documentation](https://code.claude.com/docs/en/sub-agents), and unrecognized keys are warnings for the same reason as above.
  It imports its frontmatter, name, and comment helpers from `validate_skills.py`, so the two stay in step.
- [`validate_skills_spec.py`](validate_skills_spec.py) - runs the Agent Skills reference validator from the `skills-ref` package on every skill, as an independent check of the specification.
  The PyPI release installs the validator as `agentskills` and the source tree as `skills-ref`; either works, and `agentskills` is preferred.
  The validator rejects every frontmatter field the specification does not define, so the client fields in `validate_skills.py`'s `CLIENT_KEYS` are accepted silently; every other problem it reports is an error, and so is output the script cannot parse.
  The script itself is dependency-free and calls the validator as a command.
  Install the validator with `uv tool install skills-ref==0.1.1` or `pipx install skills-ref==0.1.1`; 0.1.1 is the version CI pins.
  Without it, the check is skipped with a notice locally and is an error when the `CI` environment variable is set.
- [`validate_doc_links.py`](validate_doc_links.py) - checks that every relative Markdown link resolves on disk and that every heading anchor it carries exists in the target document, slugged as GitHub slugs it.
  External links are not fetched.
- [`python_lint_roots.py`](python_lint_roots.py) - prints the paths `just lint-python` and `just test-python` walk, expanding `skills/` to the subdirectories [`tracked_skills.py`](tracked_skills.py) reports as tracked, without `skills/synced/`.
  It appends the roots listed in the optional `extra_python_roots` file in this directory: one path per line, relative to the repository root, with blank lines and `#` comments ignored.
  A missing file adds no roots, and a listed path that does not exist is an error naming it.
- [`python_quality_gate.py`](python_quality_gate.py) - fails when Git tracks a Python file outside the Python roots, so no Python file escapes the lint gates.
  The roots are the justfile's `python_roots` plus the `extra_python_roots` entries, read through `python_lint_roots.py`, so the gate and the lint recipes always agree.
- [`tracked_skills.py`](tracked_skills.py) - tells the `skills/` entries git tracks from those it does not, such as [external skills](../docs/specs/external-skills.md), so `validate_skills.py`, `validate_skills_spec.py`, `validate_doc_links.py`, `just lint-md`, and `python_lint_roots.py` check only tracked skills.
  Outside a git clone every entry counts as tracked.

## Tests

Each script and module has an offline unit test beside it, named `test_<script>.py`, using only `unittest`.
Run them with `just test-python`, which first runs the Python quality gate and compiles every Python file, then runs every `test_*.py` in this directory except the PowerShell installer tests.
[`run_tests.py`](run_tests.py) runs the modules in parallel, each in its own `python3 -m unittest` process, with as many workers as `DOTAGENTS_TEST_JOBS` sets, by default the CPU count.
It prints one line per module as it ends, the whole output of each module that failed or skipped tests, and a summary, and exits non-zero when any module failed.
Each module keeps its files in its own temporary directories, and each real herdr session has a unique name and socket directory, so modules do not collide when they run at the same time.

The installer tests are split by topic, with shared fixtures in a support module:
`test_install_hermes.py`, `test_install_hermes_personalities.py`, `test_install_settings.py`, `test_install_links.py`, `test_install_xorc.py`, and `test_install_external.py` use [`install_test_support.py`](install_test_support.py), and the `test_install_powershell_*.py` files use [`powershell_test_support.py`](powershell_test_support.py).
The generator tests share [`agent_test_support.py`](agent_test_support.py).
The installer tests run the installers against a disposable copy of the checkout from [`repo_copy.py`](repo_copy.py), so they never touch the checkout's own `skills/` or `.git/info/exclude`, and `test_installer_isolation.py` checks that.
[`git_test_support.py`](git_test_support.py) gives every test that runs git an environment without inherited `GIT_*` variables or the user's git configuration, which `test_git_isolation.py` checks, and writes the stray files systems drop into folders.
[`test_external_skills.py`](test_external_skills.py) tests [`scripts/external_skills.py`](../scripts/external_skills.py), the helper both installers run for external skills, and [`scripts/skill_copies.py`](../scripts/skill_copies.py), its renamed copies, which [`test_skill_copies.py`](test_skill_copies.py) tests.
[`test_external_skills_recovery.py`](test_external_skills_recovery.py) tests which entries the helper treats as its own.
`test_install_external.py` and `test_install_powershell_external.py` test each installer carrying out its plan in a fake clone.
`test_exclude_block.py` tests [`scripts/exclude_block.py`](../scripts/exclude_block.py), the one managed block of `.git/info/exclude`, and `test_install_external_skills.py` and `test_install_powershell_external_skills.py` test that each installer skips links other tools manage.
[`test_private_skills.py`](test_private_skills.py) tests [`scripts/private_skills.py`](../scripts/private_skills.py), the [private skills](../docs/specs/private-forks.md) part of that plan: overrides, addenda and their merged copies, and Xorc links; `test_install_private_skills.py` and `test_install_powershell_private_skills.py` test each installer carrying them out, and `test_private_skill_new.py` tests the `just private-skill-new` scaffold.
The `test_private_fork_*.py` files test the [private-fork templates](../templates/private-fork/README.md), `scripts/private_fork_setup.sh`, and `scripts/private_fork_sync.sh` against throwaway repositories and local bare remotes, sharing [`private_fork_test_support.py`](private_fork_test_support.py); `test_private_fork_sync.py` runs every sync case under both runners, and `test_private_fork_sync_local.py` covers the local runner's work clone, lock, requests, scheduling, and notifications.
The `test_herdr_*.py` files test the herdr skill's tools and use [`herdr_test_support.py`](herdr_test_support.py), which some agent-fleet tests use as well.
The `test_agent_fleet_*.py` and `test_fleet_monitor_*.py` files test the agent-fleet skill and use [`agent_fleet_test_support.py`](agent_fleet_test_support.py).
The lifecycle tests use [`fleet_agent_real_support.py`](fleet_agent_real_support.py) and [`fleet_herdr_test_support.py`](fleet_herdr_test_support.py) to run a unique real herdr session with [`fleet_agent_stub.py`](fleet_agent_stub.py) as each agent program.
Each real CLI call goes through a Bash exec launcher, which keeps the decoded argument audit and private session routing without the startup cost of Python; set `FLEET_HERDR_FAST_CLI=0` to use the Python launcher instead.
Their executable search path contains only the inert agents and explicit test utilities, so a missing alias cannot start a host agent.
Without a host herdr, the tests use a local image built from [`herdr.Containerfile`](herdr.Containerfile) through Podman or Docker.
The herdr and agent-fleet tests replay real herdr screens from `fixtures/herdr_screens/`, and `test_fleet_monitor_launchd.py` replays `launchctl` output from `launchctl-fixtures/`.
The `test_decision_log*.py` files test the decision-log skill and use [`decision_log_test_support.py`](decision_log_test_support.py), the `test_work_log*.py` files test the work-log skill and use [`work_log_test_support.py`](work_log_test_support.py), and the `test_todos*.py` files test the task-management skill.
[`external_skills_test_support.py`](external_skills_test_support.py) holds the fixtures `test_external_skills.py`, `test_external_skills_recovery.py`, and `test_skill_copies.py` share.
`test_cursor_statusline.py` renders [`cursor/statusline-command.sh`](../cursor/statusline-command.sh) offline against a cached usage file.
The tests for the shared `skills/_lib` packages (`test_yaml_lite.py`, `test_yaml_lite_edges.py`, `test_schema_lite.py`, `test_locked_file.py`, `test_fleet_config.py`, `test_cli_tolerance.py`, `test_cli_tolerance_input.py`, `test_config_paths.py`) import them through [`yaml_lite_test_support.py`](yaml_lite_test_support.py).
Every test support module, and the todos tests, call [`scratch_env.py`](scratch_env.py), which points `XDG_STATE_HOME` and `TMPDIR` at one scratch directory, so no last good copy or repair copy lands in the user's real directories; `test_scratch_env.py` tests it, and `test_file_repair.py` tests the shared `file_repair` package.
The tolerant command-line tables of each skill tool are tested in `test_cli_tolerance_tools.py`, for `decision_log.py`, `herdr_send.py`, and `todos.py`, and in `test_cli_tolerance_fleet.py`, for the agent-fleet tools.
[`test_cli_help_examples.py`](test_cli_help_examples.py) discovers every input CLI and replays its printed YAML example with [`cli_help_example_support.py`](cli_help_example_support.py), using actual dry runs or batch preflight without effects.

[`smoke_todos.sh`](smoke_todos.sh) runs every task-management CLI command and flag end to end against a temporary file, then validates the result against the schema.
Run it with `just smoke-todos`; `just ci` runs it too.
[`smoke_herdr_send.sh`](smoke_herdr_send.sh) exercises every herdr_send command, flag, and exit code end to end using a fake herdr stub on PATH, including waiting, saved messages, and `pending`, with saved messages kept in its temporary directory.
Run it with `just smoke-herdr-send`; `just ci` runs it too.
`just lint-sh` shellchecks both smoke test scripts with the other shell scripts.

Installer regression tests cover original settings preservation, timestamped backups, repeated runs, and dry runs using temporary homes rather than the real user configuration.
Hermes tests run the real Hermes CLI against a throwaway `HERMES_HOME`, to cover profile selection, external-directory registration, read/write failures, and preservation of local skills and identity.
[`hermes_test_support.py`](hermes_test_support.py) picks the Hermes once per run: a `hermes` on `PATH`, else the `nousresearch/hermes-agent` image in `podman` or `docker`, else the Hermes tests skip and name what was missing.
The image is not pinned: both the bash tests and [`powershell.Containerfile`](powershell.Containerfile) use the `latest` Hermes release.
The tests of faked failures, such as a failed read or write, invalid JSON, or another config path, run against an offline double of `hermes config` instead, so they run on every Unix machine.
It puts a launcher named `hermes` on the installer's `PATH` that records each call and forwards it to that Hermes; it fakes only the failures Hermes cannot produce on demand, such as a failed read or a write that does not take.
Each Hermes call takes seconds, so these tests take minutes, and the first container run pulls the image.
They also cover personality ownership: adding, updating an owned personality, refusing a foreign or edited one without `--force`, and reporting one whose role was removed.
Generated-agent tests cover generation at install time, per-file links for Claude Code, Codex, and Cursor, their skip switches, dry runs, installs without Python, relinking the older `agents/` layout, whole-directory migration, and on PowerShell, symbolic links first and the refresh of a stale installed file.
The Bash tests require Unix Bash; the PowerShell tests require PowerShell 7 (`pwsh`) and report a skip when that runtime is unavailable.
`just test-powershell` runs them with a local `pwsh` and is part of `just ci`; without `pwsh` it runs `just test-powershell-container` when `podman` or `docker` is present, and otherwise prints a notice and skips.
`just test-powershell-container` runs them in the pinned PowerShell image from [`powershell.Containerfile`](powershell.Containerfile), using `podman` or `docker`, so a Linux or macOS machine without `pwsh` can still run them; that image adds the latest release of the real Hermes for the Hermes tests.
`just test-powershell-readonly` is what CI runs: it requires `pwsh`, copies a read-only source to a writable tree, runs the tests there, and fails when `pwsh` is missing or the tests do not execute.
GitHub CI runs that recipe in the Linux PowerShell image and still runs `just test-powershell` on a Windows runner, which is what covers the junction-migration test.
GitLab CI runs the same read-only recipe in that Linux PowerShell image, and fails the job when `pwsh` is not available.
The junction-migration test only runs on Windows, since junctions do not exist elsewhere; it warns and skips itself on every other system, including inside the container.

Real-herdr lifecycle tests print the unavailable dependency reason to standard error once per skipped class, which `just test-python` shows with the skipping module's output.
Set `FLEET_REQUIRE_REAL_HERDR=1` to fail instead of skipping when neither a host herdr nor its local container fallback is available:

```bash
FLEET_REQUIRE_REAL_HERDR=1 just test-python
```

CI splits the modules between two jobs, so each runs in exactly one.
The real-herdr job installs herdr and runs `just test-python-real-herdr` with `FLEET_REQUIRE_REAL_HERDR=1`: only the modules `REAL_HERDR_MODULES` in `run_tests.py` lists.
The main job runs `just test-python-main`: every other module.
A module that starts a real herdr session in the main subset fails, naming the list to add it to, so it cannot skip in a job without herdr and run nowhere; `test_run_tests.py` fails when a module is in neither subset or both.
`just test-python` and `just ci` still run every module.

## Python Lint

`just lint-python` checks every Python file under `.ci_scripts/` and `scripts/`, and fails if any of these fails:

- `flake8`, configured by [`.flake8`](../.flake8), for style, with lines up to 120 characters.
- `pylint`, configured by [`.pylintrc`](../.pylintrc), with every check enabled except the few listed there; test files are exempt, since `flake8` covers them.
- `xenon`, which fails any function or method whose cyclomatic complexity ranks worse than C.
- `radon`, which fails any file whose maintainability index ranks C, below 10; a long, dense file fails even when each function is simple, so split it.
- `vulture`, which fails on dead code it is at least 80 percent sure of.
- `bandit`, configured by [`bandit.yaml`](../bandit.yaml), for security issues.

`just venv` installs the tools from [`requirements-lint.txt`](requirements-lint.txt) into `.venv`, which the recipe uses when present; `just setup` runs it.
The skills' Python tools and their tests need only the standard library and the shared packages in `skills/_lib`.
The thresholds and tools follow Xorc's Python gates.

## Conventions

Keep these scripts standard library only, so that the generator and validators run anywhere Python 3 does, including inside the installers.
Third-party packages belong only in `requirements-lint.txt`, and a check that needs one belongs in a separate recipe that states its own prerequisite.
Do not modify `.flake8`, `.pylintrc`, or `bandit.yaml`, and do not add lint suppressions, to make a check pass.
