---
name: merge-prep
description: Prepare a branch for merge by consolidating its commits, then publish it as a pull or merge request and watch its checks. Use this skill whenever landing code through a pull request or merge request.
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
   A dirty tree is not allowed: `git reset --mixed` would mix the branch's committed work with those changes, and the step 6 diff could no longer tell them apart.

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

4. Record the branch name and its open pull or merge request, if any.

## Steps

The rebuild happens on a new branch, so the original branch stays untouched as the backup and nothing is force-pushed.

1. Check every README file against the branch's changes and update it.
   Commit any changes made on the original branch.
2. Review all commits in the delta between current HEAD and the target branch identified in preflight.
3. Plan a new set of commits, grouping files logically, and include the plan in the final report; do not stop for approval.
4. Create the rebuild branch and reset it:
   - Fetch the remote, so `BASE` is computed against the current target branch.
   - Name the new branch `<branch>-r<N>`, with the lowest `N` from 2 up that names no local or remote branch.
   - Run `git switch -c <new-branch>`, then confirm `git rev-parse HEAD` and `git rev-parse <branch>` print the same hash.
   - Set `BASE=$(git merge-base HEAD <remote>/<target-branch>)` using the values from preflight.
   - Run `git reset --mixed "$BASE"` so all branch changes become unstaged working-tree changes; the original branch keeps every commit.
5. New logical commits:
   - Stage and commit files in separate commits by theme.
   - Write each message as the `make-commit` skill says.
6. Compare the new branch against the original to make sure there is no diff:

   ```bash
   git diff --stat <branch>
   ```

   Empty output means identical content.
   Any output is a rebuild defect; fix it before continuing, and never by editing the original branch.
7. When the rebuilt tree is identical to the original and the original's head already passed the repository's gate, do not rerun the gate; otherwise run it and stop if it fails.
8. Write a suggested PR description as a Markdown file in the repository's `tmp/` directory, named like `PR_DESC_<branch_name_normalized>.md`.
   - Do not include references to the original branch.
   - Do not include a list of the commits.

## Several Open Requests

When more than one request is open for the same repository, combine related ones (same area or shared files) into as few requests as is reasonable before merge-prep, and keep one separate only when its description gives a reason to land alone.
Merge-prep each combined branch on its current target branch, state the merge order, and confirm each merges cleanly onto the one before it.
Close each replaced request with a link to the request that replaces it.

## Publishing the Rebuilt Branch

Running this skill is the request to publish the rebuilt branch.
Push the new branch, and open a pull or merge request from it to the same target branch, using the description file and carrying over the original request's reviewers and labels.
When the original branch has an open request, close it with a link to the new one.
Force-push the original branch instead, with `git push --force-with-lease=<branch>:<old-head>`, only when the user directs it in the session.
Watch the new request's hosted checks until they finish.
Report the new request, its head, the commit plan, and the checks' result.

## After the Merge

Once the user confirms the merge, delete the original branch, locally and on the remote, and remove any worktree created for it.
