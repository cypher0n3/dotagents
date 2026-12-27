# External Skills Requirements

## Overview

This document defines the requirements for external skills: skills that a user adds from other repositories to an install of `dotagents` through an untracked configuration file.
Sources are local folders (`path:`) or git repositories that the installer clones and updates (`url:`).
The [External Skills](external-skills.md) specification describes how these requirements are met.

## Scope and Goals Requirements

These requirements define what external skills are for and what they leave alone.

### R-EXTSKILL-001: Untracked External Skills

The installer SHALL let a user add skills from other repositories to an install through an untracked configuration file.
The tracked `skills/` packages SHALL be unchanged by external skills.
External skills SHALL be installed beside the tracked skills and SHALL never be committed.

### R-EXTSKILL-002: Any Number of Sources Without Forking

A user SHALL be able to pull in skills from any number of other repositories without forking this repository and without committing anything.

### R-EXTSKILL-003: Visible to Every Supported Tool

External skills SHALL be visible to every tool this repository supports, Xorc included.

### R-EXTSKILL-004: One Rule Set for Both Installers

`install.sh` and `install.ps1` SHALL behave the same for external skills, following one rule set.

### R-EXTSKILL-005: Tracked Skills Never Silently Replaced

An external skill SHALL NOT silently replace a skill this repository ships.

### R-EXTSKILL-006: External Skill Content Left Alone

This repository's checks SHALL NOT lint, validate, or test external skills.
The installer SHALL NOT edit, build, or vet the content of an external skill, other than the front matter rewrite that a rename needs under R-EXTSKILL-027.

Rationale: External skills are user content that this repository does not vet.

## Configuration File Requirements

These requirements define where the installer reads its configuration and what a valid configuration is.

### R-EXTSKILL-007: Configuration File Lookup

The installer SHALL read the first of these that exists: `${XDG_CONFIG_HOME:-~/.config}/dotagents/external-skills.yaml`, then `external-skills.yaml` at the repository root.
The repository-root file SHALL be excluded by `.gitignore`.

### R-EXTSKILL-008: Both Configuration Files Present

When both configuration files exist, the installer SHALL use the first and SHALL warn that the repository-root file is ignored.

### R-EXTSKILL-009: No Configuration File

When neither configuration file exists, the installer SHALL install no external skills and SHALL remove any it installed before, as R-EXTSKILL-049 requires.

### R-EXTSKILL-010: Documented Format

The repository SHALL track an example configuration file, `external-skills.example.yaml`, that documents the format.

### R-EXTSKILL-011: Source Identity

Each source SHALL have a required `name`, a unique label used in warnings and, for a `url:` source, as the name of its clone folder.

### R-EXTSKILL-012: Source Kind

Each source SHALL have exactly one of `path:` or `url:`.

### R-EXTSKILL-013: Path Sources

A `path:` source SHALL name a folder whose immediate subfolders are skills.
`~` and environment variables in the path SHALL expand.
A relative path SHALL resolve against the configuration file's folder.

### R-EXTSKILL-014: Optional Prefix

A source MAY set a `prefix`, the name prefix for its skills when their names clash, as R-EXTSKILL-022 and R-EXTSKILL-023 require.

### R-EXTSKILL-015: Optional Exclusion

A source MAY set `exclude`, a list of skill names from that source that the installer SHALL NOT install.

### R-EXTSKILL-016: What Counts as a Skill

A skill SHALL be a subfolder that contains `SKILL.md`.
Other subfolders SHALL be ignored.

### R-EXTSKILL-017: Invalid Configuration is an Error

An unknown key, a missing `name`, both or neither of `path:` and `url:`, or a duplicate `name` SHALL be an error.
After such an error the installer SHALL install no external skills until it is fixed.

### R-EXTSKILL-018: Invalid Git Source is an Error

A `url:` entry whose `name`, `url`, `ref`, or `subdir` breaks the rules of R-EXTSKILL-070, R-EXTSKILL-077, and R-EXTSKILL-078 SHALL be an error, with the consequence of R-EXTSKILL-017.

Rationale: The installer must refuse an entry it cannot make safe rather than ignore it silently.

### R-EXTSKILL-019: Missing Path Folder

A `path:` folder that does not exist SHALL be a warning, and that source SHALL be skipped.

### R-EXTSKILL-020: No YAML Library

The configuration file SHALL be readable without a YAML library, by using the YAML subset that `agent_front_matter.py` parses.

## Name Clash Requirements

These requirements define how skills that share a name are resolved.

Each tool installs skills by folder name, so two skills cannot share one.

### R-EXTSKILL-021: Name Precedence

This repository's tracked skills SHALL always win a name, except that a private fork's `private-skills/` folder overrides or extends them as the Private Forks requirements say.
Sources SHALL then claim names in the order the configuration file lists them.

### R-EXTSKILL-022: Clash Without a Prefix

A skill whose name is already taken SHALL be skipped with a warning naming both paths, unless its source has a `prefix`.

### R-EXTSKILL-023: Clash With a Prefix

With a `prefix`, a clashing skill SHALL be installed as `<prefix><name>` instead.
A prefixed name that is also taken SHALL be skipped with a warning.

### R-EXTSKILL-024: Valid Skill Names Only

Only valid skill names SHALL be installed: lowercase letters, digits, and single hyphens between them.
The check SHALL apply to the final name, prefix included, so that a prefix cannot lead out of `skills/`.
Any other name SHALL be skipped with a warning.

## Installation Requirements

These requirements define how external skills are installed and how installation failures are handled.

### R-EXTSKILL-025: Installed Into the Skills Folder

External skills SHALL be installed into `skills/`, so that every tool that reads this repository's skills sees them, including Xorc, which reads only `~/.agents/skills/`.

### R-EXTSKILL-026: Skill Under its Own Name

A skill installed under its own name SHALL be a symbolic link to its source folder.
On Windows it SHALL be a symbolic link where allowed and a directory junction otherwise.

### R-EXTSKILL-027: Renamed Skill

A renamed skill SHALL be a copy of its source folder with the `name:` field in its `SKILL.md` front matter rewritten to the new name.
A copy SHALL reflect its source as of the last install.

Rationale: A skill's folder name and `name:` must match.

### R-EXTSKILL-028: Rename Needs Front Matter

A source skill whose `SKILL.md` has no front matter SHALL NOT be renamed.
It SHALL be skipped with a warning, because it is not a valid skill.

### R-EXTSKILL-029: Atomic Copy

A copy SHALL be built in a temporary folder under the git-ignored `.cache/external-skills/` and moved into place only once complete, marker included.
A failed copy or refresh SHALL leave any earlier copy in place.

### R-EXTSKILL-030: Failures Warn and Carry On

A failed link, copy, or removal SHALL be a warning and SHALL NOT abort the install.
The installer SHALL carry on with the remaining external skills and the tool links.
It SHALL record in the managed block exactly the external entries present afterwards.

### R-EXTSKILL-031: Interrupted Install

The installer SHALL record the planned entries before it makes them, so that an interrupted install leaves no entry that a later install does not know.

### R-EXTSKILL-032: Leftover Old Copies

When an install killed while it replaces or removes a copy leaves the earlier copy as a `*.old` folder under `.cache/`, each later install SHALL say where it is.
No install SHALL delete it.

### R-EXTSKILL-033: Unwritable Block

A managed block that cannot be written SHALL be a warning.

### R-EXTSKILL-034: Tool Links

The installer SHALL link `skills/` entries into each tool exactly as it does without external skills, so that external skills reach Claude Code, Cursor, Codex, Gemini, Copilot, Grok, and Pi without further work, and Hermes through the `skills/` directory it already registers.

### R-EXTSKILL-035: Dry Run

`--dry-run` SHALL list every external skill the installer would add, rename, skip, or remove, and SHALL change nothing.

## Git Hygiene Requirements

These requirements keep external skills out of git's view without touching tracked files.

### R-EXTSKILL-036: Managed Exclude Block

The installer SHALL record each external entry it creates in `skills/`, together with the links of R-EXTSKILL-043, in one marked block of `.git/info/exclude`.
Each entry SHALL match a symbolic link, which git treats as a file.
A character in a name that git reads as a pattern SHALL be escaped.

Rationale: `.git/info/exclude` is git's local, untracked ignore file, so `git status` stays clean and nothing about the user's sources reaches a commit.

### R-EXTSKILL-037: Exclude File Integrity

The installer SHALL replace `.git/info/exclude` in one step, so that an interrupted write never leaves half of it.
It SHALL rewrite only the text between its markers, SHALL keep every other line as it is, and SHALL remove the block when it has no entries.

### R-EXTSKILL-038: Missing End Marker

When the end marker is missing, the installer SHALL warn, drop the start marker and its own comment lines, and keep every other line.
It SHALL treat none of those lines as a record of what it installed.

### R-EXTSKILL-039: Sections per Checkout

The block SHALL have a section per checkout, named by the checkout's real path, because every worktree of a clone shares one `.git/info/exclude` and git applies every entry to every worktree.
An install SHALL rewrite its own checkout's section, SHALL leave the sections of other checkouts alone, and SHALL drop the sections of checkouts that no longer exist.

### R-EXTSKILL-040: Earlier Per-Checkout Blocks

An install SHALL remove a block of the earlier per-checkout kind, marked `# >>> dotagents external skill links`, when it belongs to this checkout, to no checkout, or to a checkout that no longer exists.
A block of another existing checkout SHALL stay until that checkout installs.
A block of that kind without its end marker SHALL lose only its start marker.

### R-EXTSKILL-041: Checks Skip Untracked Skills

The repository's checks, `validate-skills`, `validate-skills-spec`, `docs-check`, and the Python quality gate, SHALL examine only skills that git tracks, and SHALL skip any `skills/` entry that `git ls-files` does not list.

## Links Other Tools Manage Requirements

These requirements protect `skills/` links that another tool made.

### R-EXTSKILL-042: Foreign Link Definition

A `skills/` link that dangles, loops, or resolves outside the repository's real path, and that the installer did not create, SHALL belong to another tool, such as the `omarchy-*` links Omarchy manages.

### R-EXTSKILL-043: Foreign Link Handling

Both installers SHALL skip such a link with one warning naming its target, and SHALL link it into no tool.
The installer SHALL list it in the managed block so it does not show in `git status`.
The installer SHALL never remove it, including during stale cleanup.

### R-EXTSKILL-044: Foreign Link to a Provided Skill

When a foreign link already points at a skill that a configured source provides, the installer SHALL link that skill into the tools without a warning.
The link SHALL still belong to whoever made it.

### R-EXTSKILL-045: Recorded Link Targets

The block SHALL record the target of every link the installer makes.
A link SHALL count as the installer's only while its target is the recorded one, so that a link another tool later puts under the same name is not removed.

### R-EXTSKILL-046: Entries Without a Record

Without a record for this checkout, three kinds of entry SHALL still be the installer's: a renamed copy that still has the name and contents it was installed with; a link whose direct target is this repository's private folder or merged copy of the same name; and, when the block has no section for this checkout, as after the clone is moved, a link that a checkout which no longer exists recorded with that name and target.

### R-EXTSKILL-047: Uncertain Ownership

When it is not certain that an entry is the installer's, the installer SHALL leave it alone.

### R-EXTSKILL-048: Ownership Without Python

Without Python, the installers SHALL skip every link in `skills/` with a warning and SHALL leave the block alone.
A configuration error SHALL still skip these links and SHALL update their part of the block.

Rationale: Without Python the installers cannot tell whose a link is.

## Stale External Skill Requirements

These requirements define how entries the configuration no longer produces are removed.

### R-EXTSKILL-049: Stale Entry Removal

On each install, the installer SHALL remove every entry in its marked block that the current configuration no longer produces, and then rewrite the block.

### R-EXTSKILL-050: Unowned Entries Are Safe

The installer SHALL NOT remove a `skills/` entry that is neither in the block nor one of the three kinds of R-EXTSKILL-046, so that tracked skills and anything the user placed there by hand are safe.

### R-EXTSKILL-051: Copy Marker

A renamed copy SHALL hold a `.dotagents-external-copy` file with its source, its installed name, and a digest of its contents.
A copy SHALL be refreshed or removed only while it still has that name and those contents.
`.pyc` files in `__pycache__` folders SHALL NOT count toward its contents.

### R-EXTSKILL-052: Safe Copy Removal

Removal of a copy SHALL move it out of `skills/` before deleting it, so that a deletion that fails halfway leaves no partial copy there.

### R-EXTSKILL-053: Changed Recorded Copy

A recorded copy that was changed SHALL be left in place with a warning and dropped from the block.

### R-EXTSKILL-054: Unrecorded Matching Copy

An unrecorded copy whose name and contents still match SHALL be the installer's again.

### R-EXTSKILL-055: Unrecorded Marked Folder

Any other folder with the marker that is not recorded SHALL be left in place with a warning.

### R-EXTSKILL-056: Entry No Longer Installer-Made

A block entry that is no longer an installer-made link or copy, such as a folder the user replaced by hand, SHALL be left in place with a warning and dropped from the block.

### R-EXTSKILL-057: Entry Now Tracked by Git

A block entry that git now tracks, such as a skill this repository later ships under the same name, SHALL be left in place with a warning and dropped from the block, even when it still holds a stale `.dotagents-external-copy` file.

### R-EXTSKILL-058: Removal Safeguards

The helper SHALL remove copies itself, and SHALL refuse any folder without the marker or with other contents.
It SHALL delete links inside a copy without following them.
The installers SHALL remove links themselves.

## Stray File Requirements

These requirements keep editor and system litter from affecting copies and from being lost.

### R-EXTSKILL-059: Stray File Definition

Regular files whose names match the stray-file list of the specification, in any letter case, SHALL be stray files.
A folder or a link with such a name SHALL NOT be one.
The list SHALL be the same for the installers and the repository checks, and `.gitignore` SHALL carry the same patterns.

### R-EXTSKILL-060: Stray Files Never Count

Stray files SHALL NOT count as an edit of a copy, and SHALL NOT count as an entry of a folder that the installers and checks list, so that a folder with nothing else counts as empty.

### R-EXTSKILL-061: Stray Files Never Copied

Stray files SHALL NOT be copied from a skill.
When a skill has any, the installer SHALL name them in one line.

### R-EXTSKILL-062: Stray Files Never Deleted

The installer SHALL NOT delete stray files.
Updating a renamed copy, or rebuilding a merged copy, SHALL carry them over to the same place, with their contents and timestamps, before the earlier copy is dropped.

### R-EXTSKILL-063: Stray Files in a Taken Place

When the new version has something else at the place where a stray file was, the installer SHALL keep the stray file in a new folder under `.cache/kept-files/` and SHALL say which.
An empty folder that the user added to a copy SHALL NOT be kept.

### R-EXTSKILL-064: Stray Files After Removal

Removing a copy SHALL leave its stray files and the folders that hold them.
What is left SHALL be no skill, SHALL cause no warning, and SHALL be no obstacle: a later copy of that name goes over it, and for a later link the files move to `.cache/kept-files/`.

## Shared Logic Requirements

These requirements keep the rules in one place and define behavior when the helper cannot run.

### R-EXTSKILL-065: One Helper Plans

One standard-library Python helper, `scripts/external_skills.py`, with `scripts/git_sources.py` for the git calls, SHALL read the configuration, apply exclusions and clash rules, and print the plan.
The plan SHALL state each skill's source, installed name, and whether it is a link or a renamed copy, plus the links to skip and the stale entries to remove.
Both installers SHALL run the helper and carry out the plan, so that the rules live in one place.

### R-EXTSKILL-066: Plan Output is Escaped

Every line of the plan SHALL be escaped, so that no name, path, or message can add a field or a line to it.
A path that would need escaping SHALL be skipped.

### R-EXTSKILL-067: No Python

Without Python, the installers SHALL skip external skills and print a notice.
Everything else SHALL install as before.

### R-EXTSKILL-068: Git Cannot List Tracked Skills

The helper SHALL need git to tell tracked skills apart.
When git cannot list them, the helper SHALL plan nothing beyond skipping the links other tools manage.
A configuration file or a non-empty managed block SHALL then be an error, and otherwise there SHALL be nothing to do.

## Git Source Requirements

These requirements define `url:` sources: git repositories that the installer clones and updates.

### R-EXTSKILL-069: Clone Folder Setting

The folder for clones SHALL be the first of these that is set: the environment variable `DOTAGENTS_EXTERNAL_DIR`, the `clone_dir` key of the configuration file, and `${XDG_DATA_HOME:-~/.local/share}/dotagents/external`.
`~` and environment variables SHALL expand in the first two, a relative `clone_dir` SHALL resolve against the configuration file's folder, and a blank `XDG_DATA_HOME` SHALL count as unset.
A `clone_dir` that is not a nonempty string SHALL be an error.

### R-EXTSKILL-070: Git Source Keys

A `url:` source SHALL have a `url` and MAY have `ref` and `subdir`, all strings.
Its `name` SHALL start with a letter or digit and have only letters, digits, `.`, `_`, and `-`, because it names the clone folder.

### R-EXTSKILL-071: Clone Location

The clone of a `url:` source SHALL be the folder `<name>` inside the clone folder of R-EXTSKILL-069, outside the repository.
Its skills SHALL be the subfolders of `subdir`, or of the clone's root without one, that R-EXTSKILL-016 counts as skills, and every rule for `path:` sources SHALL apply to them.

### R-EXTSKILL-072: Clone and Update Each Install

Each install that is not a dry run SHALL clone the repository of each `url:` source when there is no clone, and otherwise fetch from `origin`, before it plans.
The fetch SHALL force moved tags and prune branches and tags that the remote no longer has, and a failed git call SHALL put git's own error text in the warning.

### R-EXTSKILL-073: Checkout of the Wanted Commit

The installer SHALL check out the wanted commit detached.
Without a `ref` it SHALL be the tip of the remote's default branch.
With a `ref` it SHALL be the first match of a branch on `origin` of that name, a tag of that name, and a commit whose abbreviated hash is the `ref`, of at least seven hexadecimal characters.
A `ref` with no match SHALL be a warning.

### R-EXTSKILL-074: Branches Only Move Forward

When the wanted commit comes from a branch, the installer SHALL check it out only when the checked-out commit is its ancestor.
Otherwise the clone SHALL stay as it is, with a warning that says to delete it to clone again.
A tag or a commit SHALL be checked out as it is.

### R-EXTSKILL-075: Failed Clone or Update Warns

A failed clone or update SHALL be a warning, and the previous clone, if any, SHALL stay in use.
A failed first clone SHALL leave no folder behind, and that source SHALL install nothing.

### R-EXTSKILL-076: Clone Identity and Local Edits

A clone folder that is not a git clone, or whose `origin` is not the configured `url`, SHALL be left as it is with a warning.
A checkout that would overwrite a local edit SHALL fail as an update under R-EXTSKILL-075.

### R-EXTSKILL-077: Allowed URLs

A `url` SHALL be `https://`, `ssh://`, `file://`, or `user@host:path`.
It SHALL NOT hold a password, contain whitespace or a control character, or start with a hyphen.
It SHALL NOT name a user unless it is `ssh://` or the `user@host:path` form, because a token can sit in a user name.
No message of the installer SHALL show the user name of a URL.

### R-EXTSKILL-078: Plain Ref and Subdir

A `ref` SHALL be a plain branch, tag, or commit name of letters, digits, `.`, `_`, `-`, and `/`, that does not start with `-` or `.`, and has no `..`, `//`, trailing `/` or `.`, or `.lock` ending.
A `subdir` SHALL be a relative folder with no `..` and no backslash.

### R-EXTSKILL-079: No Code From a Clone

The installer SHALL NOT run any code that comes from a clone.
Git SHALL run with hooks, the file monitor, and submodule recursion off, whatever the user's git configuration says, and the installer SHALL NOT initialize submodules.

### R-EXTSKILL-080: Bounded Git Calls

Every git call SHALL end after a fixed time limit, SHALL NOT prompt for credentials, and SHALL use only the https, ssh, and file protocols.

### R-EXTSKILL-081: Links out of a Clone

A skill, or a `subdir`, that leads outside its clone through a link SHALL be skipped with a warning.

### R-EXTSKILL-082: Git Dry Run

`--dry-run` SHALL NOT clone or fetch.
It SHALL plan from the clones that exist and SHALL say which clones it would make.

### R-EXTSKILL-083: Clones Are Never Deleted

The installer SHALL NOT delete a clone, including one whose source the configuration no longer lists.

### R-EXTSKILL-084: Configuration Errors Fetch Nothing

With a configuration error under R-EXTSKILL-017, the installer SHALL NOT clone or fetch.

### R-EXTSKILL-085: Fetch Flag

The helper SHALL clone and update only when asked with `plan --fetch`, and both installers SHALL ask for it on every install that is not a dry run.

### R-EXTSKILL-086: Open Security Choices Recorded

The specification SHALL list the security-relevant choices of `url:` sources, with what is built for each and which the owner has answered.

### R-EXTSKILL-087: Git Needed

A `url:` source needs git.
When git cannot run, a clone or update SHALL fail as R-EXTSKILL-075 says, and the install SHALL go on.

### R-EXTSKILL-088: Default Branch and Update Reports

A `url:` source without a `ref` SHALL follow the default branch of the repository, and no document SHALL recommend a `ref` to pin it.
Whenever an install moves the checkout of a source to another commit, the helper SHALL print a `note` line of the plan, and both installers SHALL show it as an informational line, not a warning.
The line SHALL give the source name, the old and new short commits, the number of commits the new checkout has that the old one lacked, and the subject of the newest commit.
The subject SHALL have the user name of any URL removed before it is cut at 100 characters.
When the old commit is not an ancestor of the new one, the line SHALL say "not a fast-forward: rewound" and the number of commits the new checkout dropped, and SHALL give no subject.
When git fails after the checkout moved, the line SHALL give the two commits only, and SHALL NOT be a warning.
A first clone and a dry run SHALL NOT be reported.
