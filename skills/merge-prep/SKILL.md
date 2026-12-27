---
name: merge-prep
description: Prepare a branch for merge by consolidating its commits, then publish it and watch its checks. Invoke only when explicitly called by user.
user-invocable: true
disable-model-invocation: false
---
# Merge Preparation

Prepare the current branch for merge into its target branch by resetting its commits and rebuilding them as a logically grouped set, then publish it.
The target branch is the branch the pull or merge request merges into, which is not always the default branch.

This skill rewrites history.
Complete preflight before touching anything, and ask rather than guess at any step that names a branch, a remote, or a base commit.

## Preflight

Do all of these before any change.
Stop and report if a check fails; do not work around it.

1. Confirm the working tree is clean:

   ```bash
   git status --porcelain
   ```

   Any output means uncommitted or untracked changes.
   Stop and ask the user whether to commit them on this branch, which the rebuild folds in; commit them on a `wip/<branch>-<date>` branch to park unrelated work; or discard them.
   A dirty tree is not allowed: `git reset --mixed` would mix the branch's committed work with those changes, and the step 7 diff could no longer tell them apart.

2. Determine the remote and the target branch instead of assuming `origin` and `main`:

   ```bash
   git remote
   gh pr view --json baseRefName --jq .baseRefName
   glab mr view --output json   # read target_branch
   ```

   Take the target branch from the open pull or merge request.
   With no open request, use the default branch from `git symbolic-ref --quiet refs/remotes/<remote>/HEAD`, refreshing it with `git remote set-head <remote> --auto` when it is missing.
   When there are several remotes, or the target branch still cannot be determined, ask the user which remote and target branch to use.

3. Confirm the current branch is neither the target branch nor the default branch:

   ```bash
   git rev-parse --abbrev-ref HEAD
   ```

   Stop if it matches either; never rewrite them.

4. Record whether the branch has an upstream and its current head, because publishing pushes with a lease on that head:

   ```bash
   git rev-parse --abbrev-ref --symbolic-full-name '@{u}'
   git rev-parse HEAD
   ```

## Steps

1. Check every README file against the branch's changes and update it.
   Commit any changes made.
2. Make a backup branch at the current HEAD.
   Use a name that identifies the branch and the date, and report the name to the user.
3. Review all commits in the delta between current HEAD and the target branch identified in preflight.
4. Plan a new set of commits, grouping files logically, and include the plan in the final report; do not stop for approval.
5. Verify the backup, then reset the branch:
   - Confirm the backup branch resolves to the same commit as HEAD:
     `git rev-parse HEAD` and `git rev-parse <backup-branch>` must print the same hash.
     Stop if they differ or if the backup branch does not exist.
   - Fetch the remote, so `BASE` is computed against the current target branch.
   - Set `BASE=$(git merge-base HEAD <remote>/<target-branch>)` using the values from preflight.
   - Run `git reset --mixed "$BASE"` so all branch changes become unstaged working-tree changes (no commits removed from backup).
6. New logical commits:
   - Stage and commit files in separate commits by theme.
   - Write each message as the `make-commit` skill says.
7. Compare the updated branch against the backup to make sure there is no diff:

   ```bash
   git diff --stat <backup-branch>
   ```

   Empty output means identical content.
   Any output is a rebuild defect; fix it before continuing, and never by editing the backup.
8. When the rebuilt tree is identical to the backup and the backup's head already passed the repository's gate, do not rerun the gate; otherwise run it and stop if it fails.
9. Write a suggested PR description as a Markdown file in the repository's `tmp/` directory, named like `PR_DESC_<branch_name_normalized>.md`.
   - Do not include references to the backup branch.
   - Do not include a list of the commits.

## Several Open Requests

When more than one request is open for the same repository, combine related ones (same area or shared files) into as few requests as is reasonable before merge-prep, and keep one separate only when its description gives a reason to land alone.
Merge-prep each combined branch on its current target branch, state the merge order, and confirm each merges cleanly onto the one before it.
Close each replaced request with a link to the request that replaces it.

## Publishing the Rewritten Branch

Running this skill is the request to publish the rewritten branch.
Push with `git push --force-with-lease=<branch>:<old-head>`, where `<old-head>` is the hash recorded in preflight, and never with a bare `--force`.
Apply the PR description file to the pull or merge request (`gh pr edit --body-file`, `glab mr update --description`), and watch its hosted checks until they finish.
Report the new head, the commit plan, the checks' result, and the backup branch, and warn that anyone else on the branch must reset to the rewritten version.

## After the Merge

Keep the backup branch until the user confirms the merge.
Then delete the backup branch and remove any worktree created for the branch.
