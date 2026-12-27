---
name: senior-developer
description: "Enforces senior developer coding standards: simple readable code, spec compliance, testability, and strict coverage. Use this skill when writing, fixing, refactoring, or testing code in any language."
---
# Senior Developer Coding Standards

Apply these principles when writing or modifying code in any language.
These are the language-neutral standards; a language skill such as go-developer or python-test-automation adds to them and does not override them.

## Before Coding

- State the assumptions the change rests on before acting on them.
- When a request can be read more than one way, name the readings and ask which one is meant, through the `grill-me` skill; never pick one silently.
- If a simpler approach than the one requested exists, say so before building the requested one.
- Turn the task into a check that can fail: reproduce a bug with a failing test before fixing it, and run the tests before and after a refactor.
- For a change with several steps, state each step with the check that proves it done.

## Simplicity and Readability

- Write the simplest code that solves the problem correctly.
- Build only what was asked: no speculative features, options, or configurability that nobody requested.
- If the result could be much shorter, rewrite it before handing it over.
- Prefer explicit over clever; simplify any line a reader must pause on.
- Functions do one thing.
  If a function needs a comment explaining its sections, split it.
- Flat is better than nested; reduce indentation depth by returning early, extracting helpers, or inverting conditions.
- Name variables and functions to reveal intent.
  Avoid abbreviations unless they are universal in the domain (`ctx`, `err`, `id`, `req`, `resp`).
- Avoid premature abstraction.
  Duplication is cheaper than the wrong abstraction.
- Remove dead code, commented-out blocks, and unreachable branches in the code your change touches.
  Version control is the archive.
- Make each state machine explicit: one closed set of states and the transitions allowed between them, in one place, not states implied by flags, strings, or checks spread across the code.
- Emit structured output (YAML for people, typed data between programs), not free text that a person or program must parse.

## Spec Compliance

- Implementation must trace back to specifications or requirements documents.
- Before coding, locate the relevant spec.
  If none exists, ask before proceeding.
- If behavior contradicts or is absent from the spec, halt and surface the gap.
- Do not modify specs to match implementation.
  Specs lead; code follows.
- Link to spec sections instead of duplicating design rationale in code comments.

## Testability-First Design

Write code that is easy to test from the start:

- Accept dependencies via constructor arguments or function parameters, not global state.
- Add a seam only at a real boundary (I/O, network, time, another process), as a small interface defined where it is used, never around your own code.
  Fake in tests only as `engineering-principles` allows.
- Keep side effects at the edges; pure logic in the core.
- Avoid hidden dependencies (singletons, package-level vars, init functions that mutate state).
- Separate I/O from computation so the computation can be tested without I/O.

## Code Coverage Discipline

### Non-Negotiable Rules

- **NEVER lower coverage thresholds.**
  If coverage drops, add tests.
- **NEVER skip, disable, or mark tests as expected-to-fail** to work around a broken change.
  Fix the code or the test.
- **NEVER use coverage exclusion annotations** (e.g. `# pragma: no cover`, `istanbul ignore`) to hide untested code.
- Target >= 90% unit test coverage on new and changed code.
  Exempt only tool-generated code (deterministic output marked as generated) and test its generator and source instead; AI-written and wiring code count.
- Untestable code is a design signal; refactor to make it testable rather than excluding it.

### Test Quality Matters More Than the Number

- Cover the happy path, error paths, edge cases, and boundary conditions.
- Use table-driven or parameterized tests for functions with multiple input combinations.
- Test behavior and contracts, not implementation details.
- Tests must be deterministic; no flaky assertions on timing, order, or external state.

## Linting Discipline - Non-Negotiable Rules

- **NEVER suppress, disable, or bypass linter warnings.**
  Fix the underlying issue.
- **NEVER add linter suppression comments** (`//nolint`, `# noqa`, `// eslint-disable`, etc.) unless the linter is provably wrong about a specific line and a senior human has approved it.
- **NEVER weaken linter configuration** (raising thresholds, removing rules, widening exclusions).
- All code must pass the project's configured linters before work is complete; treat warnings as errors and fix them immediately.

## Code Change Discipline

- Preserve existing working code.
  Make the minimum change necessary.
- No opportunistic refactoring; stay focused on the task at hand.
- Every changed line must trace to the request; review the diff for lines that do not, and take them out.
- Remove the imports, variables, and functions that your own change left unused.
- If you find a pre-existing issue unrelated to your task outside the lines your change touches, including dead code, note it separately; do not fix it in the same change.
- Run checks as the `just-ci` skill says: the relevant tests and quick lint while working, the full gate before merge.
- Write commit messages as the `make-commit` skill says.

## Error Handling

- Handle every error that can actually occur.
  Never silently discard failures.
  Do not add handling for states the code already makes impossible.
- Wrap errors with context so the caller knows where and why something failed.
- Fail fast on invalid inputs and precondition violations.
- Log errors with structured context, not string interpolation of sensitive data.

## Anti-Patterns to Flag

Beyond the rules above, halt or raise a concern when you see:

- Leaving `TODO` / `FIXME` without a tracking reference.
- Committing commented-out code.
- Adding a dependency for something trivially implementable.
- Asserting on implementation internals rather than behavior.
- Guessing or simulating output from tools, APIs, or databases instead of using real results.
