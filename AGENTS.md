# `AGENTS.md`

## General Instructions

- Look for and read repo-local `meta.md` file if it exists.
- Look for and read repo-local `AGENTS.override.md` if it exists.
- In multi-repo projects, always look for and read the relevant project's `AGENTS.md` and `AGENTS.override.md` files if they exist.
- For structured data outputs that are saved to a file or meant to be read/interpreted by humans (even in stdout for example), ALWAYS prefer YAML over JSON, NDJSON, etc. whenever possible.
- When updating any `AGENTS.md` or `SKILL.md` file, keep it DRY and on a token diet: state each rule once, link to details instead of copying them, and include only what changes how an agent acts.

## Commits

- Do NOT add trailers to commit messages or pull requests unless I explicitly authorize them; this includes `Co-Authored-By`, session links, and generated-with notices.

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
- **Plain language everywhere.**
  Plain, direct, imperative wording; no jargon or system-speak, no authoring tics, no poetic prose.
- **Token diet all agent-facing prose.**
  Cut anything the reader does not need; brevity is the default.
- **No invented jargon.**
  If the user has not used a term before and it does not exist in tracked source files or common parlance or common technical terms, do not use it.
  If a term can have multiple meanings in the context, clarify.
