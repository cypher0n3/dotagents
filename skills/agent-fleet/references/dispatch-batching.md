# Dispatch in Batches

Pay each fixed cost (full gate, final review, landing) once per batch, not once per unit.

## Form Batches

- Relate units by the files they touch, not by topic; units that touch the same file go in order to one seat.
- Write the landing order down; stack a dependent unit on the branch it needs.
- One person hands out shared numbers (requirement ids, changelog entries; for the changelog, keep both).
- Queue each seat's next two units; it prepares the next while its current unit's batch runs its gate, so it never waits.

## Per Unit

- One unit per seat, branch, and worktree.
- Order: affected tests, first-pass review on a cheap model, all findings in one repair brief, final review by a different model.
- The coder reproduces each finding first, and says why if one is wrong.
- A unit joins a batch only after another agent has read its green unit gate, lints included.

## Per Batch

- Aim for 3 to 6 reviewed units per batch branch; check each "merges cleanly" claim with `git merge-tree`.
- A batch never waits to fill: when a test machine is free, run what is ready, even one unit.
- Run a short pre-check at the tip (build, lint, touched tests), then the full gate once.
- Run every stage to the end and list every failure; only one run that is green in every stage at the tip counts.
- Freeze the batch when the full run starts; late units go to the next batch.
- A test that passes alone but fails in the suite is a fault until the exact suite recipe shows otherwise.
- Land by fast-forward to the tested commit; cancel runs of superseded commits; delete landed branches and worktrees.
- In a meta repo, land each child's batch first, and pin once after every child has landed (`fleet_meta.py landing`, then `pin`).

## Briefs

- Name the goal, base commit, branch, files, steps, out of scope, exact gate commands with time limits, budget and model, report path, and a fixed last line (`READY FOR REVIEW <commit>`).
- Keep common rules in one file every brief names, so repair briefs stay short.
- Proof: a test that fails without the fix, run on the exact commit.
- Say when to stop and ask; state settled decisions with their source.
- Ask for the options the coder rejected.
- Name each seat's model and its concurrent-request cap on shared servers.

## Seats

- At most two long jobs per seat or test machine.
- Read result files, not terminals; watch all seats with one script.
- Prepare the next batch while an owner decision blocks this one.
