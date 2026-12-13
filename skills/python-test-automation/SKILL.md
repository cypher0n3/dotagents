---
name: python-test-automation
description: Guides writing Python functional and end-to-end tests that validate application behavior. Use this skill when writing or refactoring Python test automation.
---
# Python Test Automation (Functional Tests)

Apply this skill when writing or refactoring Python test scripts that validate application behavior (features, APIs, flows).
It covers structure, functional coverage, and reliability; the senior-developer skill owns coverage discipline and linting, and this skill does not relax them.

## Test Scope: Behavior, Not Implementation

- **Functional tests** assert observable behavior: API responses, CLI output, side effects, state changes.
- Do not assert on implementation details (internal variables, private methods, call counts) unless the spec explicitly requires it.
  Refactor tests when the implementation changes but behavior is unchanged.
- Trace tests to requirements or specs when they exist (e.g. "Traces: REQ-X", feature ID).
  One test or scenario per behavior; avoid duplicate coverage of the same requirement.

## Structure: Arrange, Act, Assert

- Use a clear **Arrange / Act / Assert** flow: set up preconditions, perform the action under test, assert outcomes.
  Keep each phase obvious; extract setup into fixtures or helpers when it repeats.
- Prefer one logical assertion target per test (one behavior).
  Multiple assertions are fine when they describe a single outcome (e.g. status code and body fields).
  Split tests when they would test different behaviors.
- Name tests to describe the scenario and expected result (e.g. `test_whoami_returns_admin_after_login`, `test_create_task_returns_201_with_id`).

## Fixtures and Test Data

- Use **fixtures** (pytest `@pytest.fixture`, unittest `setUp`/`setUpClass`) for shared setup: config paths, clients, auth tokens, temporary state.
  Avoid global mutable state; inject or pass dependencies explicitly.
- Prefer **factories or builders** over hardcoded literals when test data varies (e.g. build request payloads from minimal defaults).
  Use constants for values that must be stable across runs (e.g. expected admin handle).
- Isolate tests: each runs in any order and does not depend on another test's side effects.
  Use documented shared state (e.g. "requires e2e_020 login first") only when the framework or suite explicitly supports it.
- Never hardcode secrets or environment; use config, env vars, or fixtures so tests run in CI and locally without edits.

## Assertions and Failure Messages

- Use **specific assertions** (e.g. `assert status == 200`, `assert "user=admin" in out`) with clear failure messages so logs explain what failed and why.
  Give non-obvious conditions a message, and highlight the relevant part of large dumps.
- For APIs: assert status codes, required fields, and error shapes.
  For CLI: assert exit code and relevant stdout/stderr content.
  Prefer structured checks (e.g. JSON path, parsed response) over raw string matching when the contract is structured.

## Determinism and Isolation

- Tests must be **deterministic**: no flaky dependence on timing, order, or external randomness.
  Use fixed inputs, mock time/random when necessary, and use explicit waits or retries only for async/eventual behavior, never sleeps.
- Clean up in teardown or with context managers; do not rely on "run after test X" unless the runner guarantees order and isolation.
- For E2E: document environment assumptions (services up, env vars, auth).
  Prefer runnable scripts that fail fast with a clear message when preconditions are not met.

## Tooling and Frameworks

- Use **pytest** for new Python test suites when possible: fixtures, parametrization (`@pytest.mark.parametrize`), and plugins (e.g. `requests`, `pytest-httpx`) support functional tests well.
  Use **unittest** when the project already standardizes on it.
- For HTTP APIs: use `requests`, `httpx`, or framework-specific test clients.
  For CLI: run the binary via `subprocess` or a small helper; capture stdout/stderr and exit code.
- Follow project conventions: test discovery (e.g. `test_*.py`, `*_test.py`), tags/markers for suites (e.g. `@pytest.mark.e2e`), and the project's runner (e.g. `just e2e`, `pytest -m e2e`).

## BDD and Feature Files

- When the project uses **BDD** (Gherkin/feature files): keep scenarios in feature files; implement step definitions in Python.
  Steps should call into shared helpers or fixtures so behavior is implemented once.
  Avoid duplicating scenario logic in raw scripts.
- Map scenarios to requirements or acceptance criteria when traceability is expected.
