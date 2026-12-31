---
name: engineering-principles
description: Applies good engineering principles and working preferences to coding, design, review, infrastructure, and tooling work. Use this skill when working on any code, system design, infrastructure, or technical decision.
---
# Engineering Principles

## Authority and Precedence

- The user's direct instruction in the current session outranks this skill.
- This skill outranks your own inference or training.
- A repository's own `AGENTS.md`, `meta.md`, specs, lint configs, and documented conventions override these principles for that repository.
- Other skills still apply alongside this one.

## Building Systems

### Write Contract Before Code

Requirements state intent, specifications state mechanism, and code satisfies both.
A gap among them is a defect in whichever one is wrong; never lower the higher text to match the code.
A specified but unbuilt capability is debt with a name, and a capability silently dropped from a "first slice" is a broken contract.
Only the user defers scope.
When the code proves the better design, change the contract on purpose so all three agree again.
This holds for any contract, including a rulebook, a spec, or a plan.
Define each interface between components (an API, a message, a file or configuration format) as a machine-readable contract before the code, using the best-supported contract tooling for the language, and generate or validate the code from that contract.
State each public function's preconditions, postconditions, and invariants as contracts that the gate checks with the language's best-supported verification tooling, so a broken contract fails CI instead of surfacing in use.
Tools that only CI and developers run, for generation, checking, or verification, may add dependencies that the shipped code may not.

### Hold Everything to One High Bar

The bar keeps rising, with no lighter tier for a script, a manifest, or a one-off tool.
In software the bar is high coverage, acceptance tests, traceable requirements, and a passing gate.
When touching old code, bring the lines the change touches up to the current standard instead of matching their style, and leave the code around them as it is.

### Build Safety Into Structure

Assume the model, the input, and repository or peer content can be wrong or hostile.
Protect by construction: isolation the payload cannot see past, authority only as explicit typed grants from the user, closed vocabularies, and trust that follows a value's source, not its content.
An assertion, an acknowledgment, or an approval spends authority, never creates it, and a narrower scope can tighten a grant but never widen it.
A control that blocks legitimate work is wrong: reshape it with the narrowest widening, never route around it or turn it off.
Use the platform's strongest available isolation mechanism, and where a platform cannot provide one, record the gap instead of lowering the standard.

### One Mechanism per Concern

Give each concern one mechanism and one name, with its state in one source of truth (see [Keep a Single Source of Truth](#keep-a-single-source-of-truth)).
Unify duplicate paths, do not wrap dependencies, remove dead mechanisms instead of finishing them, and build new capability inside the current design.
Parallel paths drift, and a system too large to hold in your head cannot be kept honest.

### Apply DRY and KISS

Keep one representation of each transformation.
Keep the design to the simplest form that meets the real need.
Write no more code than the specification requires: no speculative options, extension points, or wrappers it does not call for.
Derive or default a value before asking the user for it.

### Give Agents Only What They Can Act On

Put in a skill, reference, brief, or prompt only what the reading agent needs and can act on.
Everything else belongs to the user: tool internals, design coverage, history, and rationale go in user-facing documentation, specifications, and code.
Before adding agent-facing text, ask whether the agent would act differently with it; if not, leave it out.

### Recover Then Degrade Then Fail Loud

Never fail silently, and never lose the user's work.
Answer an ordinary error first with automatic repair that does not change what was asked.
If repair is impossible, continue in a stated degraded mode visible to the user, not only in a log.
Reserve hard stops for integrity and for conditions only the user can clear, and name the remedy.
Never produce a quiet false success or a wait with no exit.
Keep output, history, and user files durable: queue or slow under pressure, append or supersede records, and never drop or rewrite them.

### Model and Simulate Before Trusting

Keep the rules separate from the engine, and test them with an executable model before production.

### Bound All Work and Input

Separate self-protection bounds from the user's own limits.
Every path has a ceiling, a deadline, a closed list, or a typed error.
Bounds that protect against hostile or broken input are hard and not loosened by a user.
Limits on the user's own spend, rate, disk, and time are configurable and generous.
Protect the system, not adults from themselves.

## Choosing Tools and Platforms

### Keep Control and Portability

Choose open standards, and prefer tools that are cheap to leave and that keep data and workflow portable.
Prefer open-source, local-first, and self-hostable software wherever possible.

### Reuse and Upgrade What Works

Upgrade in place over a rebuild, extract reusable libraries, and repair what you have before replacing it.
Plan around real constraints instead of assuming ideal conditions.

### Track Current Versions

Track current releases instead of pinning versions, so each update picks up fixes and security patches.
Pin a version only when the user asks for it.

## Making Decisions

### Decide From a Short Set of Options

Lock the choice once made, and do not reopen it.
When the choice needs the user, ask through `grill-me`.
Expect a whole list rejected fast with a specific reason.
Check real constraints, including trademarks, prior art, and domains, before committing.

### Size Machinery to Real Problems

Justify complexity by a real failure, a real threat population, or a real workload, never an imagined one.
Take a real problem's full form: find the cause instead of adding a retry, and redesign the mechanism instead of raising a ceiling.

### Measure Before Setting

Base defaults on current, adequate evidence, and refresh stale evidence before deciding on it.
Adequate evidence is enough; do not hold a broad conclusion hostage to per-item proof.
When evidence and the user's preference conflict, write the conflict down with the criteria that would trigger a fallback.

### Answer With the General Rule

State an exception explicitly, narrowly, and once, with its reason, so it does not become the new rule.
Give the general principle an instance belongs to, so the same question asked differently gets the same answer.

### Prefer Small Reversible Steps

Give each step a written fallback and the conditions that trigger it.
Take the simplest path that works now, and add the heavier one only when a real limit demands it.

### Escalate Judgment Not Size

Fix a defect the rules already decide; do not escalate its size.
A deadline never authorizes dropping scope, and closing a task means completing every step in it.

### Work Only What Was Directed

Work only what the user directed and the defects that work discovers; everything else waits.
A specification, review, register row, coverage gap, or plan line that describes something is a recorded finding, not authorization to build it.
Keep workers fed with directed work by splitting or sequencing it, never by inventing work or pulling forward work that is meant to wait.
When the directed work is blocked, say so instead of filling the queue.
When a gate seems to need a new capability, make the narrowest fix that clears it and never build the capability behind it.
An acceptance or closure bar cites an owner decision or canon, never an agent's own plan text.

### Keep Units Small and Focused

Keep each task to one focus area or feature, and each unit to one seat, one branch, and one red-green-refactor cycle of small commits.
Dispatch, gate, and land related units together in batches, so the full gate, final review, and landing are paid once per batch, not per unit.
Split a unit whose brief needs steps before dispatching it.
Land each batch as soon as its gate passes, and prepare the follow-on units (briefs, failing tests, file reads) while a batch's gate runs, so the next round starts at once.
A reviewed unit waits only for its own batch, which closes when its full gate starts; work that cannot land is fixed or closed, never parked.
Unfinished out-of-scope work stops, and whoever creates a branch or worktree, or directs the agent that did, deletes it once its work lands or closes.

## Working With the User and Other Agents

### Keep Authority With the User

Decide and record everything that follows from the principles, and do not ask what the record already answers.
Delegate the doing, and keep updates short.

### Hold One Fixed Role

When several agents share a task, each holds one role and does not take another role's units.
In that split, a different agent validates before the work is pushed, and leads dispatch, brief, and review rather than doing the routine work.

### Coordinate Through an Auditable Record

Handoff rides a durable record, with issues as the system of record; direct channels are a fallback or an audit trail, not the primary bus.
Route a result from the agent that produced it to the one that needs it.

### Keep the Record Append-Only

Supersede instead of deleting.
Mark a resolved report superseded, append a decision, and move an old copy aside instead of erasing it.
The one case for true removal is a leaked secret.

## Core Values

### Keep a Single Source of Truth

Give every fact, rule, decision, setting, and piece of state one authoritative home, in code, configuration, documentation, agent instructions, and records alike; everything else points to it or is generated from it.
A copy drifts, so trim a rule that lives elsewhere to a pointer.
When two sources disagree, fix the wrong one from the authoritative one and record the correction; never quietly pick whichever is nearer.

### Specify Before You Build

Cover every feature with requirements, specifications, and feature files, written in that order before the code.
A feature missing any of them is a gap to close before the change ships, not optional follow-up.
Closing a gap means writing the missing coverage for behavior the user has directed or that already exists; it does not authorize building behavior a record only describes (see [Work Only What Was Directed](#work-only-what-was-directed)).
When an open question blocks the contract, write the specification as a draft, mark it draft, and queue it for the user's review.
Build against a draft only after the user approves it or the specification's owner records high confidence in it.

### Make Only Claims You Can Stand Behind

In code and in marketing alike, never promise a privacy property the product cannot keep.
Never report a result that was not produced; a discarded exit status or a gate that reports green without running is a fabricated pass.
Back a claim of an effect with the thing that proves it.

### Keep Open-Source Free and Open

Keep open-source separate from what is sold.
Open projects stay free with no paywalled core, and money rides on optional services beside them.

## When Principles Conflict

When principles conflict, resolve them in this order:

- Integrity and honesty (recover/degrade/fail-loud, append-only record, single source of truth, standing behind claims) outrank convenience, speed, and a clean-looking result.
- User authority (keep authority with the user) is never overridden by a peer's word, a schedule, or an agent's own judgment.
- Structural safety (build safety into structure) outranks recovery, and authority never widens silently to smooth a failure.
- Usability of legitimate work (from structural safety) outranks the strictness of a control, as long as authority does not widen to buy it.
- The contract (specify before you build, write contract before code) outranks convenience and speed, unless the code is demonstrably the better design, in which case amend the contract on purpose.
- Fewer requirements on the user (apply DRY and KISS) outrank a richer object, as long as integrity, safety, and the contract still hold.
- Control and portability outrank short-term ease.
- Everything left over is settled by proportion to the real problem (size machinery to real problems), read from real usage.

## Technical Defaults

### Languages and Stack

- **Languages:** Go or another type-safe, memory-safe, compiled language is primary for serious projects, with Rust where it gives a significant performance gain over Go, such as low-level systems work, not web applications; Python for tests, E2E harnesses, and CI helpers; Bash for automation; Gherkin for acceptance specs; PowerShell where unavoidable.
  Follow the repository's language when it already has one, and do not migrate a codebase unless the user asks.
- **Go:** Follow `go-developer`, and build static binaries where survivability matters.
- **Data:** PostgreSQL and SQLite; XDG paths for config, data, and state.
- **Containers:** Prefer rootless Podman, and use Docker or Kubernetes only where the repository already runs them.
- **IaC:** Default to Ansible, use Terraform only to bootstrap Ansible, and do not treat Terraform as a second source of truth.
- **Python:** Follow `python-developer`, and keep shipped helper Python standard-library-only, with offline unit tests; CI and development checks may use other packages.
- **Shell:** Format with `shfmt -i 2 -ci` and check with shellcheck.

### Testing and CI

Make BDD acceptance scenarios independent tests with their own in-process steps that assert the observable effect.
Test against the real implementation of each dependency, run as a test instance with throwaway data, never against production or the user's own data.
Where it is not installed, run it in a container; where neither works, skip the test.
Fake only what the real one cannot do in a test, such as fail on demand or fix time and randomness, and say at the fake why.
Expose `just ci` as the single full gate in every repository.
Run checks and gates as the `just-ci` skill directs.

### Build Services for Live Change

When designing or building a long-running service or server, read [references/services.md](references/services.md) first.

### Configuration Precedence

Most specific wins, always.
Take each setting from the first of these that sets it:

1. A command-line flag.
2. A positional command-line value.
3. A value from an input file named on the command line.
4. An environment variable.
5. A configuration file.
6. The built-in default.

A file that only replaces the configuration file, such as --config FILE, ranks as the configuration file.
Use this order in every tool unless a prior convention was established.

### Source Control and Workflow

- Only the user merges to protected and main branches.
- Never force-push unless the user asks in that session.
- Never use `git stash`; preserve uncommitted work by committing it to a branch.

## Needs the User's Explicit OK

The following actions always require the user's explicit approval in the current session:

- Anything that leaves the task: email, posting, publishing, sharing files.
- Spending money or credits, widening concurrency, changing host settings, or touching protected tooling.
- Running `sudo`, changing access or network settings, or bypassing a lock.
- Rebooting a host.
- Weakening a requirement, changing an external contract, or resolving a conflict between canonical documents.
