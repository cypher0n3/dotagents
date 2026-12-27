# External Skills

## Status and Scope

Implemented for `path:` and `url:` sources.
[Open Questions](#open-questions) lists the security-relevant choices of `url:` sources that the owner has not yet confirmed.
The requirements are in [External Skills Requirements](external-skills-requirements.md).

Traces To: R-EXTSKILL-001

This specification describes how a user adds skills from other repositories to an install of `dotagents`, through an untracked configuration file.
The tracked [`skills/`](../../skills/README.md) packages are unchanged; external skills are installed beside them and never committed.

`path:` entries name a local folder the user manages.
`url:` entries name a git repository that the installer clones and updates itself; see [Git Sources](#git-sources).

## Goals and Non-Goals

Traces To: R-EXTSKILL-002 through R-EXTSKILL-006

- Let a user pull in skills from any number of other repositories without forking this one or committing anything.
- Make external skills visible to every tool this repository supports, Xorc included.
- Keep one rule set for both installers, so `install.sh` and `install.ps1` behave the same.
- Never let an external skill silently replace a skill this repository ships.

External skills are not linted, validated, or tested by this repository's checks.
The installer does not edit, build, or vet an external skill's content.

## Configuration File

Traces To: R-EXTSKILL-007 through R-EXTSKILL-020, R-EXTSKILL-069

The installer reads the first of these that exists:

1. `${XDG_CONFIG_HOME:-~/.config}/dotagents/external-skills.yaml`
2. `external-skills.yaml` at the repository root, which `.gitignore` excludes

When both exist, the first is used and the installer warns that the repository-root file is ignored.
When neither exists, the installer installs no external skills and removes any it installed before; see [Stale External Skills](#stale-external-skills).
The tracked [`external-skills.example.yaml`](../../external-skills.example.yaml) documents the format.

```yaml
schema: 1
clone_dir: ~/.local/share/dotagents/external   # optional
sources:
  - name: team
    path: ~/src/team-skills/skills
    prefix: team-
    exclude: [scratch]
  - name: vendor
    url: https://example.com/vendor/skills.git
    ref: main
    subdir: skills
```

Each source has:

- `name` (required): a unique label, used in warnings and as the clone folder name for `url:` sources.
  For a `url:` source it must start with a letter or digit and have only letters, digits, `.`, `_`, and `-`.
- Exactly one of `path:` or `url:`.
  - `path`: a folder whose immediate subfolders are skills; `~` and environment variables expand, and a relative path resolves against the configuration file's folder.
  - `url`: a git repository that the installer clones and updates on each install; see [Git Sources](#git-sources).
- `ref` and `subdir` (`url:` only, optional): the branch, tag, or commit to check out, and the folder inside the clone that holds the skills.
- `prefix` (optional): the name prefix for this source's skills when their names clash; see [Name Clashes](#name-clashes).
- `exclude` (optional): skill names from this source not to install.

A skill is a subfolder that contains `SKILL.md`; other subfolders are ignored.
An unknown key, a missing `name`, both or neither of `path:` and `url:`, or a duplicate `name` is an error, and the installer installs no external skills until it is fixed.
A `path:` folder that does not exist is a warning, and that source is skipped.
The top-level `clone_dir` key (optional) names the folder for the clones of `url:` sources; see [Git Sources](#git-sources).

The file uses the YAML subset that [`agent_front_matter.py`](../../.ci_scripts/agent_front_matter.py) parses, so no YAML library is needed.

## Git Sources

Traces To: R-EXTSKILL-018, R-EXTSKILL-069 through R-EXTSKILL-088

A `url:` source is a git repository that the installer clones and keeps up to date, so a user adds a skill repository by naming its URL.
Its skills are the subfolders of `subdir`, or of the repository root without one, that hold a `SKILL.md`, and every rule for `path:` sources applies to them, including exclusions, clashes, prefixes, links, and stale cleanup.

### Where Clones Live

The clone of a source is the folder `<name>` inside the clone folder.
The clone folder is the first of these that is set:

1. The environment variable `DOTAGENTS_EXTERNAL_DIR`.
2. The `clone_dir` key of the configuration file.
3. `${XDG_DATA_HOME:-~/.local/share}/dotagents/external`.

`~` and environment variables expand in the first two, and a relative `clone_dir` resolves against the configuration file's folder.
A blank `XDG_DATA_HOME` counts as unset.
The clone folder is outside the repository, so git never sees a clone.
Skills link into the clone, so a user who deletes a clone breaks those links until the next install clones it again.
An earlier proposal put clones in `.cache/external-skills/<name>`; clones moved to the data folder because they are downloaded content that survives a cleaned cache and may be shared by several checkouts.

### Cloning and Updating

On each install that is not a dry run, the installer does this for each `url:` source, before it plans anything:

1. When there is no clone, it clones the repository.
   When the folder exists, it must be a clone whose `origin` is the configured URL; a folder that is not a clone, or one of another repository, is a warning and is left alone.
2. Otherwise it fetches every branch and tag from `origin`, forcing tags that moved and pruning branches and tags that the remote no longer has.
3. It resolves what to check out and checks out that commit detached, so a clone never has a branch of its own.
   - Without a `ref`, the commit is the tip of the remote's default branch.
   - With a `ref`, the first match of a branch of that name on `origin`, a tag of that name, or a commit whose hash starts with `ref` of at least seven hexadecimal characters.
     No match is a warning.
4. A branch, or the default branch, only moves forward: when the checked-out commit is not an ancestor of the new tip, for example after a force-push, the clone stays as it is with a warning that says to delete it to clone again.
   A tag or a commit is checked out as it is.

A failed clone or update is a warning, and the previous clone, if any, stays in use.
A failed first clone leaves no folder behind, and that source installs nothing.
Local edits in a clone are kept unless the checkout would overwrite them, which is a failed update.
Every git call has a ten-minute limit, never prompts for credentials, and uses only the https, ssh, and file protocols.
The installer never deletes a clone, including one whose source the configuration no longer lists.

`--dry-run` never clones or fetches.
It plans from the clones that exist, and says which clones it would make.

### What a Clone Cannot Do

The installer runs no code that comes from a clone.
It does not run its hooks, build steps, or scripts, and it does not initialize submodules.
No message it prints shows the user name of a URL.
Git runs with hooks and the file monitor off, and with submodules off, whatever the user's git configuration says.
A skill, or a `subdir`, that is a link leading outside its clone is skipped with a warning, so a repository cannot link a skill to files elsewhere on the machine.
A URL, `ref`, and `subdir` are checked when the configuration is read: a URL must be `https://`, `ssh://`, `file://`, or `user@host:path`, must not hold a password, must not start with a hyphen, and must not name a user unless it is `ssh://` or the `user@host:path` form, because a token can sit in a user name; a `ref` is a plain branch, tag, or commit name; and a `subdir` is a relative folder with no `..`.
A violation is a configuration error.

External skills are content that agents read and may act on, whatever their source.
A source without a `ref` follows the repository's default branch, which is the intended default; a `ref` that names a tag or a commit pins a source.

### Update Reports

Whenever an install moves the checkout of a source to another commit, the installer reports it as information, not as a warning.
The report is one line with the source name, the old and new short commits, the number of commits the new checkout has that the old one lacked, and the subject of the newest commit.
The subject has its URL user names removed first and is then cut at 100 characters, so a cut never leaves part of a token.
When the old commit is not an ancestor of the new one, as when a tag was moved back or a `ref` names an older commit, the line says "not a fast-forward: rewound" and how many commits the new checkout dropped, and gives no subject.
When git fails after the checkout moved, the line gives the two commits only, and the failure is not a warning.
A dry run makes no report, because it checks nothing out.
The helper prints it as a `note` line of the plan, and both installers show it as a normal informational line.
A first clone is not a move and has no report.
The report never shows the user name of a URL.

## Open Questions

These choices are security-relevant.
The owner has answered question 4, and the others are not yet confirmed.
The installer implements the narrowest reading of each, so confirming it changes nothing, and widening it is a later change.

1. Allowed URL forms.
   Built: `https://`, `ssh://`, `file://`, and `user@host:path`.
   Refused: `http://`, `git://`, `ftp://`, transport helpers such as `ext::`, plain local paths (use `path:`), and a password in any URL or a user name in an `https://` or `file://` URL.
2. Allowed refs.
   Built: a plain branch, tag, or commit name; a branch ranks above a tag of the same name; branches only fast-forward; tags and commits may move or pin freely.
3. Running code from a clone.
   Built: never.
   A source that needs a build step, a hook, or submodules is not supported.
4. Trust in a moving branch.
   Answered by the owner: a source without a `ref` follows the default branch, and that is the intended default; pinning stays an option and nothing recommends it.
   Built: no signature or hash check, and each move of a checkout is reported under [Update Reports](#update-reports).
5. Credentials.
   Built: git's own credential helpers and ssh keys, with no prompts; ssh runs with `BatchMode=yes` unless `GIT_SSH_COMMAND` is set.
6. Clone cleanup.
   Built: clones are never deleted, so a removed source leaves its clone behind.

## Name Clashes

Traces To: R-EXTSKILL-021 through R-EXTSKILL-024

Each tool installs skills by folder name, so two skills cannot share one.
Names resolve in this order:

1. This repository's tracked skills always win, except that a private fork's `private-skills/` folder overrides or extends them; see [Private Forks](private-forks.md).
2. Sources then claim names in the order the configuration file lists them.

A skill whose name is already taken is skipped with a warning naming both paths, unless its source has a `prefix`.
With a `prefix`, the clashing skill is installed as `<prefix><name>` instead.
A prefixed name that is also taken is skipped with a warning.

Only valid skill names are installed: lowercase letters, digits, and single hyphens between them.
The check applies to the final name, prefix included, so a prefix cannot lead out of `skills/`; any other name is skipped with a warning.

## Installation

Traces To: R-EXTSKILL-025 through R-EXTSKILL-035

External skills are installed into `skills/`, so every tool that reads this repository's skills sees them, including Xorc, which reads only `~/.agents/skills/`.

- A skill installed under its own name is a symbolic link to its source folder; on Windows, a symbolic link where allowed and a directory junction otherwise.
- A renamed skill is a copy of its source folder, with the `name:` field in its `SKILL.md` front matter rewritten to the new name, because a skill's folder name and `name:` must match.
  A copy reflects its source as of the last install.
  A source skill whose `SKILL.md` has no front matter cannot be renamed; it is not a valid skill, so it is skipped with a warning.
  A copy is built in a temporary folder under the git-ignored `.cache/external-skills/` and moved into place only once complete, marker included, so a failed copy or refresh leaves any earlier copy in place.

A failed link, copy, or removal is a warning, not an abort: the installer carries on with the remaining external skills and the tool links, and records in the managed block exactly the external entries present afterwards.
It records the planned entries before it makes them, so an interrupted install leaves no entry that a later one does not know.
An install that is killed while it replaces or removes a copy can leave the earlier one as a `*.old` folder under `.cache/`; each later install says where it is and never deletes it.
A block that cannot be written is a warning as well.

The installer then links `skills/` entries into each tool exactly as it does today, so external skills reach Claude Code, Cursor, Codex, Gemini, Copilot, Grok, and Pi without further work, and Hermes through the `skills/` directory it already registers.

`--dry-run` lists every external skill it would add, rename, skip, or remove, and changes nothing.

## Git Hygiene

Traces To: R-EXTSKILL-036 through R-EXTSKILL-041

The installer records each external entry it creates in `skills/` in one marked block of `.git/info/exclude`, together with the [links other tools manage](#links-other-tools-manage):

```text
# >>> dotagents external skills (managed by the installer; do not edit)
# installed in checkout: /home/me/.agents
/skills/team-review
#   link target: /home/me/team-skills/team-review
/skills/vendor-lint
# managed by other tools in checkout: /home/me/.agents
/skills/omarchy-tool
# <<< dotagents external skills
```

Entries carry no trailing slash, because git treats a symbolic link as a file and a pattern ending in `/` matches only directories.
`.git/info/exclude` is git's local, untracked ignore file, so `git status` stays clean and nothing about the user's sources reaches a commit.
The file is replaced in one step, so an interrupted write never leaves half of it.
A character in a name that git reads as a pattern is escaped.
The installer rewrites only the text between its markers, keeps every other line as it is, and removes the block when it has no entries.
When the end marker is missing, the installer warns, drops the start marker and its own comment lines, keeps every other line, and treats none of them as a record of what it installed.

Every worktree of a clone shares one `.git/info/exclude`, so the block has a section per checkout, named by the checkout's real path.
An install rewrites its own checkout's section, leaves those of other checkouts alone, and drops those of checkouts that no longer exist.
Git applies every entry in the file to every worktree.

An earlier installer wrote a separate block per checkout, marked `# >>> dotagents external skill links`.
Each install removes such a block when it belongs to this checkout, to no checkout, or to one that no longer exists; a block of another existing checkout stays until that checkout installs.
A block of that kind without its end marker loses only its start marker.

### Links Other Tools Manage

Traces To: R-EXTSKILL-042 through R-EXTSKILL-048

A `skills/` link that dangles, loops, or resolves outside the repository's real path, and that the installer did not create, belongs to another tool, such as the `omarchy-*` links Omarchy manages.

- Both installers skip it with one warning naming its target, and link it into no tool.
- It is listed in the block, so it does not show in `git status`.
- It is never removed, also not by stale cleanup.
- When it already points at a skill that a configured source provides, that skill is linked into the tools without a warning, but the link still belongs to whoever made it.

The block records the target of every link the installer makes.
A link counts as the installer's only while its target is the recorded one, so a link that another tool later puts under the same name is not removed.
Three kinds of entry are the installer's without a record for this checkout:

- a renamed copy that still has the name and contents it was installed with;
- a link whose direct target is this repository's private folder or merged copy of the same name; and
- when the block has no section for this checkout, as after the clone is moved, a link that a checkout which no longer exists recorded with that name and target.

When it is not certain that an entry is the installer's, the installer leaves it alone.

Without Python the installers cannot tell whose a link is, so they skip every link in `skills/` with a warning and leave the block alone.
A configuration error still skips these links and updates their part of the block.

The repository's checks examine only skills that git tracks: `validate-skills`, `validate-skills-spec`, `docs-check`, and the Python quality gate skip any `skills/` entry that `git ls-files` does not list.

## Stale External Skills

Traces To: R-EXTSKILL-049 through R-EXTSKILL-058

On each install, the installer removes every entry in its marked block that the current configuration no longer produces, then rewrites the block.
It never removes a `skills/` entry that is neither in the block nor one of the three kinds in [Links Other Tools Manage](#links-other-tools-manage), so tracked skills and anything the user placed there by hand are safe.
A renamed copy holds a `.dotagents-external-copy` file with its source, its installed name, and a digest of its contents.
A copy is refreshed or removed only while it still has that name and those contents; `.pyc` files in `__pycache__` folders do not count.
Removal moves the copy out of `skills/` before deleting it, so a deletion that fails halfway leaves no partial copy there.
A recorded copy that was changed is left in place with a warning and dropped from the block; delete it to get a fresh copy.
An unrecorded copy whose name and contents still match is the installer's again, for example once an added note is gone.
Any other folder with the marker that is not recorded, for example one the user copied or renamed from an installed copy, is left in place with a warning too.
A block entry that is no longer an installer-made link or copy, for example a folder the user replaced by hand, is left in place with a warning and dropped from the block.
A block entry that git now tracks, for example a skill this repository later ships under the same name, is likewise left in place with a warning and dropped from the block, even when it still holds a stale `.dotagents-external-copy` file.
The helper removes copies itself, refusing any folder without the marker or with other contents, and deletes links inside a copy without following them; the installers remove links themselves.

## Stray Files

Traces To: R-EXTSKILL-059 through R-EXTSKILL-064

Systems and editors drop files into folders they show or edit in.
Regular files with these names, in any letter case, are stray files: `.DS_Store`, `._*`, `.localized`, `.directory`, `.nfs*`, `.fuse_hidden*`, `Thumbs.db`, `ehthumbs.db`, `desktop.ini`, `*.tmp`, `*.bak`, `*.backup*`, `*~`, and `*.swp`.
A folder or a link with such a name is not one.
The list is `STRAY_FILES` in `.ci_scripts/tracked_skills.py`, and `.gitignore` has the same patterns, which git matches with letter case on Linux.

- They never count: not as an edit of a copy, and not as an entry of a folder that the installers and checks list, so a folder with nothing else counts as empty.
- They are never copied from a skill; when a skill has any, one line names them.
- They are never deleted.
  Updating a renamed copy, or rebuilding a merged copy, carries them over to the same place, with their contents and timestamps, before the earlier copy is dropped.
  When the new version has something else at that place, they are kept in a new folder under `.cache/kept-files/`, and the installer says which.
  An empty folder that the user added to a copy is not kept.
- Removing a copy leaves its stray files and the folders that hold them.
  What is left is no skill, causes no warning, and is no obstacle: a later copy of that name goes over it, and for a later link the files move to `.cache/kept-files/`.

## Shared Logic

Traces To: R-EXTSKILL-065 through R-EXTSKILL-068

One standard-library Python helper, `scripts/external_skills.py`, with `scripts/git_sources.py` for the git calls, reads the configuration, clones or updates `url:` sources when the installer runs `plan --fetch`, applies exclusions and clash rules, and prints the plan: each skill's source, installed name, and whether it is a link or a renamed copy, plus the links to skip and the stale entries to remove.
Every line of the plan is escaped, so no name, path, or message can add a field or a line to it, and a path that would need escaping is skipped.
Both installers run it and carry out the plan, so the rules live in one place.
Without Python, the installers skip external skills and print a notice; everything else installs as before.
The helper needs git to tell tracked skills apart.
When git cannot list them, it plans nothing beyond skipping the links other tools manage: a configuration file or a non-empty managed block is then an error, and otherwise there is nothing to do.

## Private Forks

A private fork installs its own skill folders through `path:` sources, so no tracked file changes.
[Private Forks](private-forks.md) specifies that pattern, and this document remains the only source for the `path:` source, the tracked-skill filter, and the `.git/info/exclude` block it relies on.

## Future Work

Xorc may gain an option to read extra skills folders; the request is filed with Xorc's owner as "Extra Skills Directories", and those folders would rank below Xorc's own global skills folder and `~/.agents/skills`.
If it does, external skills could move out of `skills/` into a generated folder, and the `.git/info/exclude` block would no longer be needed.
