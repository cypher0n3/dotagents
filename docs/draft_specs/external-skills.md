# External Skills

## Status and Scope

Draft.
The first step, `path:` sources, is implemented; the second step, `url:` sources, is not, and the installer rejects a `url:` entry as an error until it is.
This specification describes how a user adds skills from other repositories to an install of `dotagents`, through an untracked configuration file.
The tracked [`skills/`](../../skills/README.md) packages are unchanged; external skills are installed beside them and never committed.

It ships in two steps.
The first step supports `path:` entries, which name a local folder the user manages.
The second step adds `url:` entries, which the installer clones and updates.

## Goals and Non-Goals

- Let a user pull in skills from any number of other repositories without forking this one or committing anything.
- Make external skills visible to every tool this repository supports, Xorc included.
- Keep one rule set for both installers, so `install.sh` and `install.ps1` behave the same.
- Never let an external skill silently replace a skill this repository ships.

External skills are not linted, validated, or tested by this repository's checks.
The installer does not edit, build, or vet an external skill's content.

## Configuration File

The installer reads the first of these that exists:

1. `${XDG_CONFIG_HOME:-~/.config}/dotagents/external-skills.yaml`
2. `external-skills.yaml` at the repository root, which `.gitignore` excludes

When both exist, the first is used and the installer warns that the repository-root file is ignored.
When neither exists, the installer installs no external skills and removes any it installed before; see [Stale External Skills](#stale-external-skills).
The tracked [`external-skills.example.yaml`](../../external-skills.example.yaml) documents the format.

```yaml
schema: 1
sources:
  - name: team
    path: ~/src/team-skills/skills
    prefix: team-
    exclude: [scratch]
  - name: vendor
    url: https://example.com/vendor/skills.git   # second step
    ref: main
    subdir: skills
```

Each source has:

- `name` (required): a unique label, used in warnings and as the clone folder name for `url:` sources.
- Exactly one of `path:` or `url:`.
  - `path`: a folder whose immediate subfolders are skills; `~` and environment variables expand, and a relative path resolves against the configuration file's folder.
  - `url`: a git repository; the second step clones it into `.cache/external-skills/<name>` and updates it on each install.
- `ref` and `subdir` (`url:` only, optional): the branch, tag, or commit to check out, and the folder inside the clone that holds the skills.
- `prefix` (optional): the name prefix for this source's skills when their names clash; see [Name Clashes](#name-clashes).
- `exclude` (optional): skill names from this source not to install.

A skill is a subfolder that contains `SKILL.md`; other subfolders are ignored.
An unknown key, a missing `name`, both or neither of `path:` and `url:`, or a duplicate `name` is an error, and the installer installs no external skills until it is fixed.
A `path:` folder that does not exist is a warning, and that source is skipped.

The file uses the YAML subset that [`agent_front_matter.py`](../../.ci_scripts/agent_front_matter.py) parses, so no YAML library is needed.

## Name Clashes

Each tool installs skills by folder name, so two skills cannot share one.
Names resolve in this order:

1. This repository's tracked skills always win.
2. Sources then claim names in the order the configuration file lists them.

A skill whose name is already taken is skipped with a warning naming both paths, unless its source has a `prefix`.
With a `prefix`, the clashing skill is installed as `<prefix><name>` instead.
A prefixed name that is also taken is skipped with a warning.

## Installation

External skills are installed into `skills/`, so every tool that reads this repository's skills sees them, including Xorc, which reads only `~/.agents/skills/`.

- A skill installed under its own name is a symbolic link to its source folder; on Windows, a symbolic link where allowed and a directory junction otherwise.
- A renamed skill is a copy of its source folder, with the `name:` field in its `SKILL.md` front matter rewritten to the new name, because a skill's folder name and `name:` must match.
  A copy reflects its source as of the last install.
  A source skill whose `SKILL.md` has no front matter cannot be renamed; it is not a valid skill, so it is skipped with a warning.
  A copy is built in a temporary folder beside its destination and moved into place only once complete, marker included, so a failed copy or refresh leaves any earlier copy in place.

A failed link, copy, or removal is a warning, not an abort: the installer carries on with the remaining external skills and the tool links, and records in the managed block exactly the external entries present afterwards.

The installer then links `skills/` entries into each tool exactly as it does today, so external skills reach Claude Code, Cursor, Codex, Gemini, Copilot, Grok, and Pi without further work, and Hermes through the `skills/` directory it already registers.

`--dry-run` lists every external skill it would add, rename, skip, or remove, and changes nothing.

## Git Hygiene

The installer records each external entry it creates in `skills/` in a marked block of `.git/info/exclude`:

```text
# >>> dotagents external skills (managed by the installer; do not edit)
/skills/team-review
/skills/vendor-lint
# <<< dotagents external skills
```

Entries carry no trailing slash, because git treats a symbolic link as a file and a pattern ending in `/` matches only directories.
`.git/info/exclude` is git's local, untracked ignore file, so `git status` stays clean and nothing about the user's sources reaches a commit.
The installer rewrites only the text between its markers.
When the end marker is missing, the block is the start marker and the run of `/skills/...` lines right after it; the installer warns, and the lines after that run are left alone.
Every worktree of a clone shares one `.git/info/exclude`, so run the installer from one checkout only, normally `~/.agents`; installing from two worktrees of the same clone makes each rewrite the other's block.

The repository's checks examine only skills that git tracks: `validate-skills`, `validate-skills-spec`, `docs-check`, and the Python quality gate skip any `skills/` entry that `git ls-files` does not list.

## Stale External Skills

On each install, the installer removes every entry in its marked block that the current configuration no longer produces, then rewrites the block.
It never removes a `skills/` entry that is not in the block, so tracked skills and anything the user placed there by hand are safe.
A renamed copy holds a `.dotagents-external-copy` file naming its source, which is how a later install knows it made the copy.
A block entry that is no longer an installer-made link or copy, for example a folder the user replaced by hand, is left in place with a warning and dropped from the block.
A block entry that git now tracks, for example a skill this repository later ships under the same name, is likewise left in place with a warning and dropped from the block, even when it still holds a stale `.dotagents-external-copy` file.
The helper removes copies itself, refusing any folder without the marker, and deletes links inside a copy without following them; the installers remove links themselves.

## Shared Logic

One standard-library Python helper, `scripts/external_skills.py`, reads the configuration, applies exclusions and clash rules, and prints the plan: each skill's source, installed name, and whether it is a link or a renamed copy, plus the stale entries to remove.
Both installers run it and carry out the plan, so the rules live in one place.
Without Python, the installers skip external skills and print a notice; everything else installs as before.
The helper needs git to tell tracked skills apart.
When git cannot list them, it plans nothing: a configuration file or a non-empty managed block is then an error, and otherwise there is nothing to do.

## Second Step: Git Sources

`url:` sources add:

- A clone into `.cache/external-skills/<name>`, which `.gitignore` already excludes, updated with a fast-forward fetch on each install.
- `ref` checkout, and `subdir` as the skills folder inside the clone.
- A failed clone or update is a warning; the previous clone, if any, stays in use.

`--dry-run` never clones or fetches.

## Future Work

Xorc may gain an option to read extra skills folders; the request is filed with Xorc's owner as "Extra Skills Directories", and those folders would rank below Xorc's own global skills folder and `~/.agents/skills`.
If it does, external skills could move out of `skills/` into a generated folder, and the `.git/info/exclude` block would no longer be needed.
