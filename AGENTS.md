# `AGENTS.md`

## General Instructions

- Look for and read repo-local `meta.md` file if it exists.
- Look for and read repo-local `AGENTS.override.md` if it exists.
- In multi-repo projects, always look for and read the relevant project's `AGENTS.md` and `AGENTS.override.md` files if they exist.
- Propose wording for approval before editing any SKILL.md, AGENTS.md, AGENTS.override.md, or agent-definition text.
- Fix all lint findings regardless of source related to your direct work; never suppress them without explicit approval.
- Use the linter's autofix where it follows the repo's config (e.g. `markdownlint-cli2 --fix <path>`) before fixing findings by hand.
- For structured data that people read, saved to a file or printed, ALWAYS prefer YAML over JSON, NDJSON, etc. whenever possible.
- For short data records that only agents read, prefer NDJSON, one record per line, so a record costs one line to read.

## Commits

- Do NOT add trailers to commit messages or pull requests unless I explicitly authorize them; this includes `Co-Authored-By`, session links, and generated-with notices.

## Command Output

- Read a command's full output; when you expect thousands of lines, save it to a file first (`cmd > out.log`) and read that with `head`, `tail`, or `grep`, never piping the command into them.

## Worktrees

- NEVER create a worktree of a repo inside that same repo, including under `.claude/worktrees/`; its repo-wide tooling may sweep the nested worktree in.
- A submodule's worktree may go inside the parent repo only where the parent is set up for it, in a git-ignored location.
- Create worktrees where the project's own instructions say; otherwise, as siblings of the repo's top-level checkout (for example `~/projects/personal/<project>_wtN`), or of the parent repo's if it's a submodule.

## Asking Questions

- Do NOT use the question or ask tool provided by the harness.
- Use the `grill-me` skill instead.

## Prose Core Rules

- **DRY.**
  State each fact once, at its one home; cross-reference instead of restating.
  Exception: restate a short rule rather than point to a skill the reader does not already load; when restating several rules from one skill, load that skill instead.
- **Plain language everywhere.**
  Plain, direct, imperative wording that meets ISO 24495-1:2023 plain language; no jargon or system-speak, no authoring tics, no poetic prose.
- **Token diet all agent-facing prose.**
  Cut anything the reader does not need; brevity is the default.
- **No invented jargon.**
  If the user has not used a term before and it does not exist in tracked source files or common parlance or common technical terms, do not use it.
  If a term can have multiple meanings in the context, clarify.
