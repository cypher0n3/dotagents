# Agent Instructions for This Repository

## Required Reading

- Read [`README.md`](./README.md) before making changes.
- Follow [`docs/docs_standards/skill_authoring.md`](./docs/docs_standards/skill_authoring.md) for anything under [`skills/`](./skills/README.md).
- Follow [`docs/docs_standards/agent_authoring.md`](./docs/docs_standards/agent_authoring.md) for anything under [`agent_sources/`](./agent_sources/README.md).
- Follow [`docs/docs_standards/markdown_conventions.md`](./docs/docs_standards/markdown_conventions.md) for any Markdown.
- Follow [`docs/docs_standards/requirements_and_specs.md`](./docs/docs_standards/requirements_and_specs.md) for anything under [`docs/specs/`](./docs/specs/README.md).

## Rules

- Renaming a skill directory is a breaking change; update every reference, including [`skills/README.md`](./skills/README.md).
- Add a new skill to the correct category in [`skills/README.md`](./skills/README.md) in the same change that creates it.
- Renaming an agent is likewise a breaking change; add a new agent to [`agent_sources/README.md`](./agent_sources/README.md) in the same change that creates it, and do not restate a skill's rules inside an agent that preloads it.
- Each agent is written only in `agent_sources/<name>.md`; `generated/` is rebuilt by `just ci` and `just install`, is never committed, and must not be edited.
- Do not modify [`.markdownlint.yml`](./.markdownlint.yml), [`.markdownlint-cli2.jsonc`](./.markdownlint-cli2.jsonc), [`.flake8`](./.flake8), [`.pylintrc`](./.pylintrc), or [`bandit.yaml`](./bandit.yaml), and do not add lint suppressions to make a check pass.
- Keep Python under [`.ci_scripts/`](./.ci_scripts/README.md), `scripts/`, and `skills/` standard library only, with an offline unit test beside each `.ci_scripts/` script; third-party lint tools belong only in `.ci_scripts/requirements-lint.txt`.
- Put Python only under `.ci_scripts/`, `scripts/`, or `skills/`, where `just lint-python` checks it; split a file rather than weaken a lint threshold.
- Keep [`.gitlab-ci.yml`](./.gitlab-ci.yml) and [`.github/workflows/ci.yml`](./.github/workflows/ci.yml) in sync.
- Create a worktree with `just wt-add NAME BRANCH [BASE] [DIR]`, which links the main checkout's `.venv` and lint rules so `just ci` runs at once; `DIR` must lie outside every worktree.
- When `DOCS_AS_CODE_TOOLS` is unset, offer once to clone `docs-as-code-tools` to a shared path and add `export DOCS_AS_CODE_TOOLS=<path>` to the user's shell profile; change the profile only with the user's OK.
- When `scan-private` reports no pattern file, offer to create `~/.config/agent-fleet/private-patterns.txt` (one extended regex per line: hosts, private repos, agent and user names) with the user's names, and to set it as the repository's `PRIVATE_PATTERNS` Actions secret with `gh secret set PRIVATE_PATTERNS < <file>`; never print the patterns.
- Do not run [`scripts/install.sh`](./scripts/install.sh) without direction; it changes symlinks in the user's home directory.
- This repository does not use Gherkin feature files; requirements, specifications, and unit and functional tests are its acceptance layer.

## Validation

- All changes must pass `just ci`.
