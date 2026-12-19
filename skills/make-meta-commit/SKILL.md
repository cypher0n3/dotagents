---
name: make-meta-commit
description: Review staged changes in this repo and its submodules and make git commits. Invoke only when explicitly called by user.
user-invocable: true
disable-model-invocation: false
---
# Make Meta Commit

- For each repo, starting with the submodules:
  - Review all uncommitted changes for content and context.
  - Stage all uncommitted changes related to the current work.
    If no additional context on the current work is supplied, assume all unstaged work is to be committed.
    Do not force-add gitignored files.
  - Write each commit as the `make-commit` skill says.
- After all submodules have been committed, stage the changes for the meta repo and commit them the same way.
- Ask the user whether to push all the changes.
