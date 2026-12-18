# Private Forks Requirements

## Overview

This document defines the requirements for private forks: a supported way to keep a private copy of `dotagents` that follows public `main`, adds private skills, agents, and notes, and never publishes them.
The repository ships generic templates and one setup command for the pattern, ships no private content, and names no particular private project, host, or person.
The [Private Forks](private-forks.md) specification describes how these requirements are met.
The mechanism for installing skill folders that live outside the tracked `skills/` tree is owned by the [External Skills Requirements](external-skills-requirements.md).
Parts the specification leaves for later are out of scope here: private agents, support for a tool that reads `skills/` directly and has no higher-ranked skills root, and local-runner scheduling on Windows.

## Scope and Goals Requirements

These requirements define what the private fork pattern provides and what it does not cover.

### R-PFORK-001: One Install for Public and Private Content

A user SHALL be able to keep private content next to the public repository and install both with one `just install`.

### R-PFORK-002: Conflict-Free Following

Following upstream SHALL be conflict-free by construction, so that a sync needs no human in the normal case.

### R-PFORK-003: Structural Protection Against Public Pushes

The pattern SHALL make it structurally hard to push private commits to the public repository, locally and in CI.

### R-PFORK-004: Generic Tooling

The repository SHALL ship the tooling generically, so that any user can adopt the pattern with their own remotes.

### R-PFORK-005: Shared-File Edits out of Scope

The pattern SHALL NOT cover a fork that edits shared files.

## Branch Model Requirements

These requirements define the branches of a private fork and who may change them.

### R-PFORK-006: Mirror Follows Public Main

The mirror branch SHALL follow public `main` exactly.
Nobody SHALL commit to it or merge into it.

### R-PFORK-007: Only the Sync Identity May Force the Mirror

Only the sync identity SHALL be able to force the mirror branch: the CI job's identity, or the user who runs the local runner.

### R-PFORK-008: Private Branch Follows the Mirror

The private branch SHALL follow the mirror by fast-forward when it can, and otherwise by a normal merge of the mirror into it.

### R-PFORK-009: Plain Pushes Only

Every update to the private branch SHALL be a plain push, and its history SHALL never be rewritten, including by rebase or force push.
The mirror SHALL be the only branch the pattern ever force-pushes, and only through a lease.

### R-PFORK-010: Hosts Update by Fast-Forward

A clone SHALL update the private branch with `git pull --ff-only`.
A merge commit made by the sync SHALL arrive as a fast-forward for every host, so that a host never needs a merging or rebasing pull.

### R-PFORK-011: Private Branch is the Default

The private branch SHALL be the default branch of the private remote.

### R-PFORK-012: Public Work Stays off the Private Branch

Public work SHALL happen on public `main` or a feature branch from it, never on the private branch or on top of it.

### R-PFORK-013: Rewritten Upstream Main

When upstream rewrites `main`, the mirror SHALL be reset to it through a lease, and the rewritten `main` SHALL then be merged into the private branch like any other change, with no special handling.

## Conflict-Free Construction Requirements

These requirements keep the private branch from ever editing a shared file, so that a merge of public `main` cannot conflict.

### R-PFORK-014: Private Branch Adds Only Private-Only Paths

The private branch SHALL only add files under private-only paths and SHALL NOT edit a shared file.

Rationale: A merge of public `main` into the private branch then cannot conflict, because the two sides never change the same file.

### R-PFORK-015: Private-Only Files

The private-only files SHALL be `PRIVATE.md`, `.private-fork/` (templates copied by setup), and the private CI file.

### R-PFORK-016: Extra Python Roots

An optional file, `.ci_scripts/extra_python_roots`, SHALL list one repository-relative path per line, ignoring blank lines and lines starting with `#`.
Each listed path SHALL be added to the roots that `just lint-python` and the Python quality gate check, so that a private Python tool is checked without editing the shared `justfile` or quality-gate list.
The file SHALL be a private-only path in a fork and SHALL be absent upstream.

### R-PFORK-017: Private CI Includes Upstream CI

The private branch SHALL carry its own pipeline file that includes the upstream pipeline file unchanged and adds the private jobs.
The provider setting that selects the pipeline file SHALL point at the private file, so that the upstream file is never edited.

### R-PFORK-018: Scheduled Pipelines Only Sync

The private pipeline file SHALL keep the upstream check jobs out of scheduled pipelines, so that a scheduled run only syncs.

### R-PFORK-019: Later Upstream Jobs Still Work

An upstream job added later SHALL still work, and SHALL also run on schedules until the private file lists it.

## Private Skill Requirements

These requirements define the first-class home for private skills.

### R-PFORK-020: Private Skills Folder

`private-skills/` at the repository root SHALL be the first-class home for private skills.
It SHALL be a private-only path, so that adding it never conflicts with a merge.
Each immediate subfolder that contains `SKILL.md` SHALL be one skill, and the user SHALL add a skill by creating a folder there, with no configuration.

### R-PFORK-021: Implicit Source

When `private-skills/` exists in the checkout, the external-skills helper SHALL add an implicit `path:` source named `private-skills` for it, listed before every configured source and without a `prefix`.
Private skills SHALL reuse the external-skills mechanism, with its helper, plan, links and renamed copies, `.git/info/exclude` block, stale-entry removal, and `--dry-run`, and not a separate installer path or a configuration entry.
The user's configuration file SHALL NOT be needed or edited.

### R-PFORK-022: Configured Source Replaces the Implicit One

When the configuration file defines a source named `private-skills`, its entry SHALL replace the implicit one, so that `exclude` and `prefix` still work.

### R-PFORK-023: Absent Folder Changes Nothing

Without `private-skills/`, the helper SHALL behave exactly as it does without private skills, and the implicit source SHALL have no off switch.

### R-PFORK-024: Visible to Every Tool

Every tool SHALL see private skills through `skills/`, like tracked skills, because the installer links them there.

### R-PFORK-025: Links Untracked, Folders Tracked

The links in `skills/` SHALL be untracked and hidden by the exclude block, while the folders under `private-skills/` SHALL be tracked on the private branch.

### R-PFORK-026: Name Clashes

Name clashes SHALL follow the external-skills rules, except that a private skill of the same name as a tracked skill overrides or extends it.
Clashes with other external sources and between sources SHALL keep the external-skills rules.

## Override Requirements

These requirements define how a private skill replaces a tracked skill.

### R-PFORK-027: Full Override

A folder in `private-skills/` with the same name as a tracked skill and a full `SKILL.md` SHALL override that tracked skill, so that the private version is the one installed for every tool.

### R-PFORK-028: Override Notice

The installer SHALL print one line per override, naming both paths, such as `override: skills/<name> replaced by private-skills/<name>`.

### R-PFORK-029: Tracked Skill Untouched

The installer SHALL NOT edit, delete, replace by a link, or hide from git the tracked skill, so that the working tree stays clean and a merge from upstream never conflicts on it.

### R-PFORK-030: Tool Links Follow the Override

For an overridden name, the installer's step that links `skills/` entries into each tool SHALL link the private folder instead of `skills/<name>`, and for an addendum SHALL link the generated copy.
The link into the tool SHALL be a symbolic link, or a junction where Windows requires it, as for any other skill.

### R-PFORK-031: No Entry in the Skills Folder

The installer SHALL NOT create an entry in `skills/` for an override, because the tracked folder already occupies that name.
The exclude block SHALL therefore list nothing for it, and stale-entry removal SHALL have nothing to remove.

### R-PFORK-032: Removing an Override

When an override is removed, because the private folder is deleted or the user excludes it, the next install SHALL link the tracked skill again.

### R-PFORK-033: Override Dry Run

`--dry-run` SHALL list each override and change nothing.

### R-PFORK-034: Prefix and Exclude Apply First

A private skill under a configured prefix or exclude SHALL be treated by those settings first, so that an excluded private skill overrides nothing.

### R-PFORK-035: Only Private Skills Override

Only skills under the implicit `private-skills` source SHALL override.
External sources from other folders, whether configured `path:` entries or later `url:` entries, SHALL keep the rule that tracked skills win and a clash is a warning.

Rationale: This keeps the power to replace a shipped skill with the fork's own checked-in content and not with files outside the repository.

### R-PFORK-036: Unique Private Names

Two private skills SHALL NOT share a name.

### R-PFORK-037: Tools That Read Skills Directly

A tool that reads `skills/` directly, and not through the links the installer makes, SHALL still see the tracked skill unless it has a higher-ranked skills root, as the Tool Support requirements say.
The pattern SHALL NOT edit a tracked path to work around this.

### R-PFORK-038: Same Behavior in Both Installers

The override map SHALL be plan output that both installers carry out, so that `install.sh` and `install.ps1` behave the same.

## Addendum Requirements

These requirements define how a private skill extends a tracked skill instead of replacing it.

### R-PFORK-039: Addendum Extends a Tracked Skill

A private folder that carries an addendum instead of a full copy SHALL extend the tracked skill, so that the tracked skill's upstream updates flow through on every install.
An addendum SHALL use the same name match, override map, tool-link step, and notices as an override, and only the link target SHALL differ.

### R-PFORK-040: Mode Detection

The mode SHALL be chosen from the contents of each immediate subfolder of `private-skills/` whose name matches a tracked skill: `SKILL.md` present and `SKILL.addendum.md` absent is a full override, and `SKILL.addendum.md` present and `SKILL.md` absent is addendum mode.
Mode detection SHALL look only at the folder, so that it needs no configuration and no key in the skill's front matter.

### R-PFORK-041: Both Files Present

When both `SKILL.md` and `SKILL.addendum.md` are present, the installer SHALL report an error naming the folder, skip that skill, and carry on.

### R-PFORK-042: Neither File Present

When neither file is present, the folder SHALL NOT be a skill and SHALL be ignored, with a warning when the folder is not empty.

### R-PFORK-043: Names That Match No Tracked Skill

A folder whose name matches no tracked skill SHALL be an ordinary private skill and SHALL need `SKILL.md`.
An addendum folder whose name matches no tracked skill SHALL be an error, because there is nothing to extend, and the installer SHALL skip it.

### R-PFORK-044: Excluded Skill Not Built

An excluded skill SHALL NOT be built.

### R-PFORK-045: Merged Copy Location

The helper SHALL build the merged copy in `.cache/private-skills/<name>`, which `.gitignore` already excludes.
The tracked folder SHALL be read and never written.

### R-PFORK-046: Atomic Build

The helper SHALL build the merged copy in a temporary folder beside the destination and move it into place only once complete, so that a failed build leaves any earlier copy in place.

### R-PFORK-047: Copy of the Tracked Skill

The merged copy SHALL start as a copy of the tracked skill's folder, not following links inside it.

### R-PFORK-048: Private Files Overlaid

The helper SHALL overlay every file in the private folder except `SKILL.addendum.md` onto the copy, keeping relative paths.
A private file with the same path as a public file SHALL replace it, and an added path SHALL be added.
Private files SHALL always win, with the one exception that `SKILL.md` is never overlaid, because the private folder has none in this mode.

### R-PFORK-049: Merged `SKILL.md`

The merged `SKILL.md` SHALL be the tracked `SKILL.md` unchanged, followed by a blank line, the fixed heading `## Private Addendum`, a blank line, and the addendum body.

### R-PFORK-050: Generated Copy Marker

The helper SHALL write a `.dotagents-generated-copy` marker naming the tracked skill folder and the private folder.

### R-PFORK-051: Front Matter is Tracked Only

The tracked front matter SHALL be kept as is.
An addendum SHALL have no front matter, and an addendum that opens with front matter SHALL be an error, so that a private file can never change the skill's name or description.

### R-PFORK-052: Addendum Headings

An addendum SHALL begin with one H1 line, which is its own document title for the lint rules and SHALL be dropped from the merged result.
Every other heading in the addendum SHALL be H2 or deeper and SHALL be demoted one level in the merged result, so that it sits under the fixed `## Private Addendum` heading, and headings inside code fences SHALL NOT be touched.
An addendum with no H1, or with a second H1, SHALL be an error.

### R-PFORK-053: Rebuilt on Every Install

The copy SHALL be rebuilt on every install, so that it always reflects the tracked skill's current content.

### R-PFORK-054: Tracked Skill Cannot Be Extended

A tracked skill that has no `SKILL.md`, or no front matter, SHALL NOT be extended, and the installer SHALL skip it with a warning.

### R-PFORK-055: Stray Files in Merged Copies

Stray files, as the External Skills requirements define them, SHALL NOT be copied from either folder, and those already in the merged copy SHALL stay.

### R-PFORK-056: Overlay Never Writes Through a Link

An overlaid path SHALL NOT write through a link.
Where the tracked skill has a link, the copy SHALL get a plain file or folder first, and a linked folder SHALL get the content it links to.

### R-PFORK-057: Shared Library Link

Because some tracked skills import the shared library `skills/_lib`, which their scripts look for beside the skill's real folder, the installer SHALL link `_lib` to `skills/_lib` in `.cache/private-skills/` when a skill is extended, and in `private-skills/` when that folder has a full skill.
An entry already there SHALL be left alone, unless it is a link whose target is gone.

### R-PFORK-058: Shared Library in the Exclude Block

The managed block of `.git/info/exclude` SHALL list `/private-skills/_lib` while it is that link, so that a `_lib` folder of the user's own stays visible to git.
No tool SHALL get a link to it, and stale cleanup SHALL skip it.

### R-PFORK-059: Gates Validate Merged Copies

The skill-validation gates SHALL build the merged copies first, through the helper's build step, and SHALL validate each merged copy exactly as a tracked skill, along with the tracked skill and every full private skill.
A merge that fails validation SHALL fail the gate.

### R-PFORK-060: Addendum Linting

`just lint-md` SHALL lint the addendum and every overlaid Markdown file in the private folder in place.
The merged copy lives under `.cache/`, which is not linted.

### R-PFORK-061: Stale Merged Copies

The helper SHALL remove a folder under `.cache/private-skills/` that the current plan does not produce, and only when it carries the generated marker.
A folder without the marker SHALL be left alone with a warning.

### R-PFORK-062: Removed Addendum Restores the Tracked Skill

When a copy is no longer in the plan because the addendum was removed or the skill excluded, the helper SHALL remove it and the tool link SHALL return to the tracked skill.

### R-PFORK-063: Merged Copies Not in the Exclude Block

Nothing SHALL be added to the `.git/info/exclude` block for a merged copy, because nothing is written under `skills/`.

### R-PFORK-064: Addendum Notices

The installer SHALL print one line per addendum, `extend: skills/<name> extended by private-skills/<name>/SKILL.addendum.md`, and a plain error line for an ambiguous or orphan folder.
`--dry-run` SHALL print the notices and build nothing.

### R-PFORK-065: Same Tool Limit as an Override

The same limit as for an override SHALL apply to Xorc and Hermes, and the same notice SHALL be printed.

## Plan Failure Requirements

These requirements keep an error from turning a private skill into the tracked one.

### R-PFORK-066: Private Never Turns Into Tracked

A private version SHALL NOT turn into the tracked one because of an error.

### R-PFORK-067: Invalid Configuration Does Not Stop Private Skills

An invalid external-skills configuration SHALL NOT stop private skills.
They SHALL be planned without it, or with its `private-skills` entry when that one is valid.

### R-PFORK-068: Unreadable Folder or Invalid Addendum

A private folder that cannot be read, or whose addendum is invalid, SHALL be an error line for that folder only.
Links that already point at its private folder or merged copy SHALL stay, in every tool and in Xorc, and so SHALL the copy.

### R-PFORK-069: Failed Build

A failed build SHALL keep the earlier copy and the links that point at it.
Without an earlier private link, the tracked skill SHALL be linked.

### R-PFORK-070: No Python or No Plan

Without Python, or when the helper cannot plan at all, every existing link to a private folder or merged copy SHALL stay.

## Private Skill Validation Requirements

These requirements put private skills through the same gates as tracked skills.

### R-PFORK-071: Same Gates as Tracked Skills

Private skills SHALL pass the same gates as tracked skills.
The gates SHALL read the private folder directly, because the installed links in `skills/` are skipped by the tracked-skill filter.

### R-PFORK-072: Skill Validation Covers Private Skills

`validate-skills` and `validate-skills-spec` SHALL check every skill under `skills/` and, when it exists, under `private-skills/`, so that an overridden tracked skill and its private replacement are both validated and linted.

### R-PFORK-073: Markdown Linting Covers Private Skills

`just lint-md` SHALL lint every Markdown file in the checkout, so that `private-skills/**/*.md` is linted.
The three skill-file exemptions, `no-h1-content`, `no-empty-heading`, and `no-heading-like-lines`, SHALL apply to `private-skills/` as to `skills/`, so that private and public skills follow one standard.

### R-PFORK-074: Python Linting Covers Private Skills

`just lint-python` and the Python quality gate SHALL check Python under `private-skills/`, through `.ci_scripts/extra_python_roots`.
The scaffold command SHALL create that file with `private-skills` listed when it is absent, and SHALL append the line when the file exists without it.

### R-PFORK-075: Roots Read From One Place

Skill validation SHALL read the roots from one place, so that a fork edits no shared file.

## Scaffold Command Requirements

These requirements define the command that creates a new private skill.

### R-PFORK-076: Create a Private Skill

`just private-skill-new <name>` SHALL create `private-skills/<name>/SKILL.md` with valid front matter and a minimal body that follows the Skill Authoring Standards.

### R-PFORK-077: Reject an Invalid Name

The command SHALL reject a name that is not a valid skill name, meaning lowercase letters, digits, and single hyphens, with a message, and SHALL create nothing.

### R-PFORK-078: Never Overwrite

The command SHALL fail when `private-skills/<name>` already exists, and SHALL never overwrite.

### R-PFORK-079: Tracked Name Notice

The command SHALL print a notice when `<name>` is a tracked skill under `skills/`, since the private skill will override it.

### R-PFORK-080: Created Content

The command SHALL create the folder and `SKILL.md` with `name` equal to the folder name, a placeholder `description` the user must replace, and a body skeleton.
The skeleton SHALL come from `templates/private-fork/SKILL.md.tmpl`.

### R-PFORK-081: Python Roots Kept Correct

The command SHALL ensure `.ci_scripts/extra_python_roots` lists `private-skills`, and SHALL keep it correct on repeat runs.

### R-PFORK-082: Path and Reminder

The command SHALL print the path and the reminder to run `just install` and `just ci`.

### R-PFORK-083: Skeleton Passes the Gates

The skeleton as created SHALL pass `validate-skills`, `validate-skills-spec`, and `lint-md` once its placeholder description is replaced.
A test SHALL assert that the shipped skeleton with a sample description passes them.

### R-PFORK-084: Works in Any Checkout

The command SHALL work in any checkout, not only a fork, and SHALL write only under `private-skills/` and `.ci_scripts/extra_python_roots`.

## Tool Support Requirements

These requirements define which tools see an override or addendum and how the rest are told.

### R-PFORK-085: Reach of Overrides and Addenda

An override or addendum SHALL reach a tool when the installer links that tool's skills from the plan, or places links in a root that the tool ranks above `skills/`.
A tool that reads `skills/` directly and has no such root SHALL see the tracked skill instead of the private version, which is an accepted limit with no tracked-path edit as a workaround.

### R-PFORK-086: Notice for Tools That Cannot Honor

The installer SHALL print one notice per override or addendum for each such tool, naming the skill and the tool, such as `notice: <tool> reads skills/ directly and will see the tracked <name>, not the private version`.

### R-PFORK-087: Per-Tool Status

Claude Code, Cursor, Codex, Gemini, Copilot, Grok, and Pi SHALL honor overrides and addenda, because the installer links their skills from the plan.
Xorc SHALL honor them through its native skills root.
Hermes SHALL NOT honor them, because it registers the `skills/` directory directly, and no fix path is decided.

### R-PFORK-088: Xorc Needs No Change

Overrides and addenda SHALL reach Xorc through its native skills root, which takes precedence over `~/.agents/skills/` when a name clashes, with no change in Xorc.

### R-PFORK-089: Xorc Configuration Directory

Both installers, also without Python, and the helper SHALL find Xorc's configuration directory by Xorc's own rule: `config/` in a nonempty `XORC_ROOT`, else `xorc/` in `XDG_CONFIG_HOME`, else `~/.config/xorc`.
Values SHALL be taken literally, a relative or empty `XDG_CONFIG_HOME` SHALL be ignored, and Xorc's fallback to `~/.xorc/config` SHALL NOT be followed.

### R-PFORK-090: Relative `XORC_ROOT`

With a relative `XORC_ROOT`, Xorc does not start, so the installers SHALL say so and SHALL leave everything of Xorc's alone.

### R-PFORK-091: Complete Skills Only

Because Xorc follows a symbolic link for a skill's folder or its `SKILL.md`, watches both roots, and never merges skill definitions across them, the link target SHALL be a complete skill: an override folder, or a merged copy.

### R-PFORK-092: Xorc Links

For each override or addendum, the installer SHALL link `<config-dir>/skills/<name>` to `private-skills/<name>` for an override, or to `.cache/private-skills/<name>` for an addendum.

### R-PFORK-093: Only the Installer's Own Links

The installer SHALL create and remove only the links it made, recognized by a link whose direct target is the private folder or the generated copy of that very name in this repository.
It SHALL NOT replace, edit, or remove any other entry in that folder.

### R-PFORK-094: Occupied Name

A name already occupied there by an entry the installer did not make SHALL be left alone, with a warning naming the path, and the skill SHALL be reported as not honored.

### R-PFORK-095: Stale Xorc Links

The installer SHALL remove stale links on the next install when the plan no longer produces them, and the tracked skill from `~/.agents/skills/` SHALL show through again.

### R-PFORK-096: Xorc Dry Run

`--dry-run` SHALL list each Xorc link it would create or remove, and change nothing.

### R-PFORK-097: Failed Xorc Link

A failed link SHALL be a warning, as for other links.

## Shipped Template Requirements

These requirements define the generic templates the repository ships.

### R-PFORK-098: Generic Parameterized Templates

The repository SHALL ship generic, parameterized templates under `templates/private-fork/`.
They SHALL carry placeholders instead of hosts, names, and URLs, and setup SHALL fill them in.

### R-PFORK-099: Private Fork Guide

`PRIVATE.md.tmpl` SHALL be the guide a fork keeps, explaining the branch model, where private content goes, how the sync works, and what to do when it fails.

### R-PFORK-100: GitLab Pipeline Template

`gitlab/private-ci.yml.tmpl` SHALL be the private pipeline file for GitLab, the first provider, and its sync job SHALL run the shared sync script, `scripts/private_fork_sync.sh`.

### R-PFORK-252: GitHub Workflow Template

`github/private-fork-sync.yml.tmpl` SHALL be the sync workflow for GitHub Actions, and its sync job SHALL run the shared sync script, `scripts/private_fork_sync.sh`.

### R-PFORK-101: Scheduler Templates

`schedule/launchd.plist.tmpl`, `schedule/systemd.service.tmpl`, and `schedule/systemd.timer.tmpl` SHALL be the scheduler files that the local runner renders on install.

### R-PFORK-102: Guard Templates

`guard-public-push.sh`, the provider-neutral CI push guard, and `hooks/pre-push`, the local push hook, SHALL be shipped.

### R-PFORK-103: Skill Skeleton Template

`SKILL.md.tmpl` SHALL be the skeleton that `just private-skill-new` copies.

### R-PFORK-104: Provider Template Guide

`README.md` SHALL explain how to add a template for another provider.

### R-PFORK-105: Templates Are Copied as Private Commits

Templates SHALL be copied into the private branch at the paths of the file layout, and the copy SHALL be a private commit that never touches a shared file.

### R-PFORK-106: No Private Content in Templates

A template SHALL contain no private content and no value specific to one user.
A test SHALL fail when a template contains a hard-coded host, a user name, or an email address.

## File Layout Requirements

These requirements define where the pattern's files live.

### R-PFORK-107: Private Fork Layout

After setup and commit, a private fork SHALL contain `PRIVATE.md`, `.private-fork/private-ci.yml`, `.private-fork/guard-public-push.sh`, and optionally `.ci_scripts/extra_python_roots` and `private-skills/<name>/SKILL.md`, or `private-skills/<name>/SKILL.addendum.md` to extend a tracked skill.
`.private-fork/private-ci.yml` is the GitLab pipeline file that the provider setting points at, and SHALL be absent when only the local runner syncs.
A fork whose provider is `github` SHALL also contain the sync workflow, `.github/workflows/private-fork-sync.yml`, which SHALL be absent when only the local runner syncs.

### R-PFORK-108: Public Repository Layout

The public repository SHALL contain `templates/private-fork/`, `scripts/private_fork_setup.sh`, `scripts/private_fork_sync.sh`, `.ci_scripts/test_private_fork_*.py`, `scripts/private_skill_new.py`, and the `just private-fork-setup`, `just private-fork-sync`, and `just private-skill-new` recipes in the `justfile`.
The shared sync script SHALL be a public file that a private branch carries, so that it is never copied.

## Configuration Requirements

These requirements define the per-clone and CI configuration the pattern reads.

### R-PFORK-109: Per-Clone Local Git Configuration

Per-clone configuration SHALL be local git config and SHALL never be tracked.

### R-PFORK-110: Recorded Keys

The configuration SHALL consist of these keys:

- `dotagents.privateFork.remote`: the private remote's name.
- `dotagents.privateFork.branch`: the private branch, default `priv`.
- `dotagents.privateFork.publicUrl`: the public repository's HTTPS URL without credentials, recorded by setup, with no default.
- `dotagents.privateFork.privateUrl`: the private remote's push URL as git gives it to the hook, after every rewriting rule, recorded by setup, with no default.
- `dotagents.privateFork.mirror`: the mirror branch, default `main`, recorded by setup.
- `dotagents.privateFork.provider`: the host kind of the Provider Detection requirement.

### R-PFORK-111: Provider Detection

`dotagents.privateFork.provider` SHALL be `github`, `gitlab`, or `none`, the host kind the local runner opens a request on.
When the key is unset, setup SHALL record `github` for a private URL on `github.com`, `gitlab` for one on a host whose name contains `gitlab`, and otherwise `none`, with a note that the key can be set by hand; setup SHALL keep a value already set.

### R-PFORK-112: Readers of the Keys

The pre-push hook and the local runner SHALL read these keys.

### R-PFORK-113: Public Main Ref

The public `main` the hook fetched SHALL be kept in the ref `refs/dotagents/public-main`, which setup SHALL drop when the public URL changes.

### R-PFORK-114: Branch Settings

Setup SHALL set `branch.<private-branch>.pushRemote` to the private remote and `branch.<private-branch>.rebase` to `false`, and SHALL leave `pull.ff` unset so that `git pull --ff-only` is the documented command.

### R-PFORK-115: CI Configuration Variables

CI configuration SHALL be provider variables read only by the CI runner: `UPSTREAM_URL`, the public repository's HTTPS fetch URL, because the sync job has no ssh key for its host; `SYNC_MIRROR_BRANCH`, default `main`; and `SYNC_GIT_NAME` and `SYNC_GIT_EMAIL`, the committer of a sync merge commit, with no default shipped.

## Sync Algorithm Requirements

These requirements define what each run of the shared sync script does.

### R-PFORK-116: One Script for Both Runners

One script, `scripts/private_fork_sync.sh`, SHALL implement the sync, and either sync runner SHALL run it on a schedule: a CI job on the private branch, or the user's own machine.
The runners SHALL differ only in how pushes authenticate and how a request is opened.

### R-PFORK-117: Refuse When Private is Mirror

A run SHALL refuse to run when the private branch is the mirror branch.

### R-PFORK-118: Fetch-Only Public Remote

A run SHALL add the public repository as a fetch-only remote with its push URL disabled, and SHALL run the push guard.

### R-PFORK-119: Fetch the Three Branches

A run SHALL fetch the public branch, the mirror branch, and the private branch, and SHALL build the private-branch update on the fetched private-branch commit, so that the plain final push is rejected when the remote branch moved since the fetch.

### R-PFORK-120: Mirror Equals Public Main

A run SHALL update the mirror so that it equals public `main`.
When it already does, the run SHALL do nothing.
When the mirror is an ancestor, the run SHALL fast-forward it with a plain push that skips CI.

### R-PFORK-121: Leased Mirror Reset

When the mirror is neither equal nor an ancestor, the run SHALL reset it to public `main` with a push that is leased on the fetched mirror commit.
The reset SHALL be the only force in the pattern, SHALL be allowed for the sync identity only, and SHALL cover a mirror that has commits of its own and an upstream `main` that was rewritten.

### R-PFORK-122: Update the Private Branch

A run SHALL update the private branch from the public commit.
When the private branch already contains the public commit, the run SHALL do nothing.
When the public commit contains the private branch, the run SHALL fast-forward.
Otherwise the run SHALL merge the public commit into the private branch with a merge commit.

### R-PFORK-123: Conflicting Merge

A merge that conflicts SHALL be aborted and handled as the Failure Mode requirements say.

### R-PFORK-124: Plain Push of the Private Branch

When the private branch changed, a run SHALL run the push guard and push the private branch with a plain, non-forced push.
When the remote private branch moved since the fetch, the push SHALL be rejected, the run SHALL fail, and the next run SHALL retry, with nothing overwritten.

### R-PFORK-125: No Checks of its Own

The sync SHALL run no checks, such as `just ci`, of its own.
The private branch's pipeline SHALL check a synced commit after the push lands, as it checks any other push, and a failing check SHALL be fixed on the private branch like any other failure.

### R-PFORK-126: Idempotent Runs

A run SHALL be idempotent: a second run with nothing new from upstream SHALL push nothing.

### R-PFORK-127: Both Branches Exist First

Both branches SHALL exist on the private remote before the first run, and the next steps that setup prints SHALL include the two pushes that create them.

### R-PFORK-128: No Shell Tracing

The script SHALL never enable shell tracing.

## Sync Runner Requirements

These requirements define the two runners that run the sync script.

### R-PFORK-129: Choosing Runners

A fork SHALL choose one runner, or run both while moving from one to the other.
The plain push and the mirror lease SHALL keep two runs from overwriting each other, and the existing-branch check of the Failure Mode requirements SHALL keep them from opening a second request.

## CI Runner Requirements

These requirements define the runner that syncs from a CI job.

### R-PFORK-130: Sync Job

The GitLab template's `sync-upstream` job SHALL run `bash scripts/private_fork_sync.sh --runner gitlab` on a schedule.

### R-PFORK-253: GitHub Sync Job

The GitHub template's `sync-upstream` job SHALL run `bash scripts/private_fork_sync.sh --runner github` on a schedule and when started by hand, with read-only permissions for the workflow's own token.

### R-PFORK-131: One Sync at a Time

Only one sync SHALL run at a time, through the provider's mutual-exclusion setting.

### R-PFORK-132: Provider Variables

The upstream URL, the mirror branch, and the committer SHALL come from the provider variables of the CI configuration.

### R-PFORK-133: Job Token Authentication

Pushes SHALL authenticate with the job's own token through a credential helper, so that the token never appears in a URL, the git config, or the log.

### R-PFORK-254: Personal Access Token on GitHub

On GitHub, pushes and the pull request for a conflict SHALL authenticate with a user's fine-grained personal access token stored in the repository secret `SYNC_TOKEN`, through a credential helper, so that the token never appears in a URL, a git config file, or the log.
A run without that secret SHALL fail before any push with a message that names the secret.

Rationale: Neither `GITHUB_TOKEN` nor a deploy key may push a commit that changes a file under `.github/workflows/`.

### R-PFORK-134: CI Skip and Request Options

Mirror pushes and the failure branch SHALL carry the `ci.skip` push option, and the failure branch SHALL open its merge request through push options.

### R-PFORK-135: Pipeline After a Job-Token Push

Because GitLab starts no pipeline for a push made with the job token, after the sync moved the private branch the template's job SHALL start a pipeline for that branch through the pipeline trigger endpoint, outside the sync script.
The started pipeline SHALL run the check jobs and SHALL NOT run the sync job.

### R-PFORK-136: Failed Pipeline Start is Reported

A failed pipeline start SHALL fail the job after the push, leaving the pushed commit in place, so the schedule owner learns that the synced commit is unchecked.

Rationale: The push already landed; failing loudly is the only way to say the check did not start.

### R-PFORK-255: No Pipeline Start on GitHub

The GitHub template SHALL NOT start a workflow after the sync moved the private branch, because GitHub starts workflows for a push made with a personal access token.

### R-PFORK-137: Providers Whose CI Identity Cannot Push

For a provider whose built-in CI identity cannot push every upstream change, the CI runner SHALL need a user token stored as a secret, or the fork SHALL use the local runner.
GitHub Actions is such a provider, and its CI runner uses a token as the Personal Access Token on GitHub requirement says.

## Local Runner Requirements

These requirements define the runner that syncs from the user's machine.

### R-PFORK-138: Local Sync With the User's Credentials

The local runner SHALL run the sync on the user's machine, with the user's own git credentials, and SHALL need no CI and no stored secret.
It suits a provider with no template here, a fork whose CI identity cannot push every upstream change, and a fork whose owner does not want a long-lived token in CI.

### R-PFORK-139: Missed Runs

A scheduled run missed while the machine was off or asleep SHALL start at the next wake.

### R-PFORK-140: Sync Command

`just private-fork-sync [run|install|uninstall|status] [options]` SHALL run `scripts/private_fork_sync.sh --runner local`.

### R-PFORK-141: Keys From the Clone

The command SHALL read the configuration keys from the clone it is run in, and SHALL fail with a message to run `just private-fork-setup` when `branch`, `privateUrl`, or `publicUrl` is missing.
An unset `mirror` SHALL mean `main`, and an unset `provider` SHALL mean `none`.

### R-PFORK-142: Works Whichever Branch is Checked Out

The command SHALL work in the clone's own copy of `scripts/`, which exists on public `main` and on the private branch alike, so that the scheduled job keeps working whichever branch that clone has checked out.

### R-PFORK-143: Install Time Precedence

The `--at <HH:MM>` option SHALL give the daily local time for `install`.
The flag SHALL win, then the environment variable `DOTAGENTS_PRIVATE_FORK_SYNC_AT`, then the default, `07:30`.

### R-PFORK-144: Time Read Once

`install` SHALL read the time once and write it into the scheduler file, so that a later change takes effect at the next `install`.

### R-PFORK-145: Invalid Time

A value that is not a 24-hour `HH:MM` SHALL fail `install` before anything is written, naming where the value came from.

### R-PFORK-146: Local Runner Dry Run

`--dry-run` SHALL print what `run`, `install`, or `uninstall` would do, and change nothing.

### R-PFORK-147: Sync Never Runs in the User's Clone

The sync SHALL NOT run in the user's clone, so that it cannot touch a checked-out branch, staged changes, or untracked files there.

### R-PFORK-148: Work Clone per Fork

The sync SHALL use its own clone at `${XDG_CACHE_HOME:-~/.cache}/dotagents/private-fork-sync/<id>`, where `<id>` is the first 12 hex digits of the SHA-1 of the recorded private URL, so that two forks on one machine never share a clone.

### R-PFORK-149: Work Clone Lifecycle

The first run SHALL clone the private URL without a checkout, and later runs SHALL reuse the clone.
A clone that git reports as broken SHALL be removed and cloned again.

### R-PFORK-150: Forced Checkout

Each run SHALL check out the fetched private branch with `--force`, which discards whatever an interrupted run left behind.

### R-PFORK-151: Work Clone Remotes

The work clone's `origin` SHALL be the recorded private URL, and the public repository SHALL be a fetch-only remote whose push URL is `DISABLED`.

### R-PFORK-152: User's Git Identity

Commits SHALL be made with the user's own git identity, and no committer variables SHALL be read.

### R-PFORK-153: One Run per Work Clone

Only one local run per work clone SHALL run at a time.
A run SHALL take the lock by creating `<work clone>.lock/` and writing its process ID there, and SHALL remove it on exit.

### R-PFORK-154: Stale Lock

A lock whose process no longer runs SHALL be stale, and the run SHALL remove it with a warning and continue.

### R-PFORK-155: Held Lock

A lock held by a running process SHALL make the new run exit 0 with a message, since that run will finish the work.

### R-PFORK-156: Guard Before Every Push

The local runner SHALL apply the CI guard's checks before every push, with the recorded private URL as the only allowed push URL.

### R-PFORK-157: Existing Credentials Only

The local runner SHALL use whatever credentials git already has for that URL, such as an ssh agent or a credential helper, and SHALL never store, print, or ask for a token.

### R-PFORK-158: Request on GitLab

For provider `gitlab`, a failure branch SHALL open its request through the same push options as the CI runner, so that no other tool is needed.

### R-PFORK-159: Request on GitHub

For provider `github`, a failure branch SHALL open its request with `gh pr create --base <private-branch> --head <branch>`, when `gh` is installed and signed in.

### R-PFORK-160: Request by Hand

For provider `none`, or when `gh` is missing or failing, the branch SHALL still be pushed, and the run SHALL print its name and ask the user to open the request by hand.

### R-PFORK-161: Request Description

The request description SHALL name the machine and the log path instead of a job log URL.

### R-PFORK-162: CI Skip for GitLab Only

Mirror pushes SHALL carry `ci.skip` only for `gitlab`.

### R-PFORK-163: Install the Scheduler

`install` SHALL render the scheduler file for the operating system from `templates/private-fork/schedule/` and start it.

### R-PFORK-164: Launchd Scheduler

On macOS, `install` SHALL write a launchd agent, `~/Library/LaunchAgents/com.dotagents.private-fork-sync.<id>.plist`, with a daily `StartCalendarInterval` at the install time, and load it with `launchctl bootstrap gui/<uid>`.
launchd SHALL start a run missed during sleep at the next wake.

### R-PFORK-165: Linux Scheduler

On Linux, `install` SHALL write a systemd user service and timer, `dotagents-private-fork-sync-<id>.service` and `.timer` under `${XDG_CONFIG_HOME:-~/.config}/systemd/user/`, with `OnCalendar` at the install time and `Persistent=true`, and enable them with `systemctl --user enable --now`.

### R-PFORK-166: Any Other System

On any other system, `install` SHALL fail with a message to schedule `just private-fork-sync run` by hand, and SHALL write nothing.

### R-PFORK-167: Rendered File Contents

The rendered file SHALL run the absolute path of the script in the clone where `install` ran, as `--runner local run`; the options given to `install` apply to `install` only, and the time is written into the schedule.
It SHALL record the `PATH` of that shell, so that `git`, `just`, and `gh` resolve as they did when it was installed.

### R-PFORK-168: Idempotent Install

`install` SHALL be idempotent: it SHALL replace its own file and restart the job.

### R-PFORK-169: Uninstall

`uninstall` SHALL stop the job and remove only the files that `install` writes, and SHALL succeed when nothing is installed.

### R-PFORK-170: Status

`status` SHALL print whether the job is installed, its schedule, and the last lines of the log.

### R-PFORK-171: Logs

Output SHALL go to `~/Library/Logs/dotagents-private-fork-sync.<id>.log` on macOS, which each run SHALL trim to its last 1000 lines, and to the user journal on Linux.

### R-PFORK-172: Failure Notification

A failed scheduled run SHALL tell the user on the desktop, naming the failure and the log: on macOS through a detached `osascript` alert that closes itself after an hour and outlives the run, and on Linux through `notify-send --urgency critical` when installed, so the notification stays on screen until dismissed; a run from a terminal SHALL report there instead.
A failed notification SHALL NOT change the run's exit status.

Rationale: macOS 26 drops notifications posted through `osascript`, even with Script Editor allowed, while an alert is shown as a window.

## Failure Mode Requirements

These requirements define what a sync run does when something goes wrong.

### R-PFORK-173: Merge Conflict

On a merge conflict, which means a private commit edited a shared file and broke the construction rule, the run SHALL abort the merge, push the public commit to `upstream-sync/<date>-<short-sha>`, and open a request from it into the private branch.

### R-PFORK-174: Conflict Leaves the Private Branch Unchanged

The private branch SHALL be unchanged by a conflict, and the run SHALL fail so that the schedule owner is notified.
The request description SHALL link the job log, or name the machine and log path for the local runner.

### R-PFORK-175: Repeated Conflict

A later run that hits the same upstream commit SHALL find the existing branch and SHALL open no second request.

### R-PFORK-176: Conflict Branch is Plain

The branch pushed for a conflict SHALL be a plain new branch, with no force involved.

### R-PFORK-177: Failed Mirror Lease

A mirror reset whose lease fails, because the mirror moved since the fetch, SHALL fail the run before the private branch is touched.

### R-PFORK-178: Rejected Final Push

A rejected final push SHALL fail the run and change nothing, and the next run SHALL retry.

### R-PFORK-179: Missing Configuration

A missing or mis-set provider variable SHALL fail the job before any push, and so SHALL a missing configuration key for the local runner.

### R-PFORK-180: Authentication Failure

A fetch or push that git cannot authenticate, such as an ssh key whose passphrase is not in an agent when a scheduled local run starts, SHALL fail the run with git's message, and the next run SHALL retry.

### R-PFORK-181: Conflict Resolution

A conflict SHALL be resolvable locally by merging the mirror into the private branch, fixing the shared-file edit by moving it to a private-only path, running `just ci`, and pushing plainly.
The request that the run opened SHALL then be closed without merging.

## Local Push Guard Requirements

These requirements keep a private commit from reaching the public repository from a developer clone.

### R-PFORK-182: No Private Commit Reaches the Public Repository

No private commit SHALL reach the public repository.
The guards SHALL check what a push carries as well as where it goes.

Rationale: A private commit that reaches the public repository cannot be recalled.

### R-PFORK-183: Pre-Push Hook Installed by Setup

Setup SHALL install a `pre-push` hook into the clone's hooks directory.

### R-PFORK-184: One Private Destination

The hook SHALL know one private destination, the private remote's push URL as setup recorded it, and SHALL treat every other destination as public.
Git gives the hook the final URL, after `insteadOf` and `pushInsteadOf` rules, once for each push URL, so the hook SHALL recognize no hosts, aliases, or remote names.
A renamed public remote, an ssh alias, or a redirected push SHALL simply not be the recorded URL, and a private fork SHALL be allowed on the same host as the public repository.

### R-PFORK-185: Push to the Recorded URL

A push to exactly the recorded URL SHALL pass.

### R-PFORK-186: Refused Refs

A push to any other URL SHALL be refused when it would push or update a branch named `<private-branch>` or `upstream-sync/*`, or push a remote-tracking ref of the private remote.

### R-PFORK-187: Refused Commits

A push to any other URL SHALL be refused when it would carry a commit that is on the private branch, local or remote-tracking, and not known to be public.

### R-PFORK-188: What Counts as Public

Only two things SHALL count as known to be public: the commit that git reports the remote branch to be at, which the destination already has, and public `main`.
A remote-tracking ref SHALL prove nothing, because its remote may have pointed at the private repository when it was fetched, or may push to both.

### R-PFORK-189: Public Main From its Own Ref

The hook SHALL read public `main` from a ref of its own, fetched only from the recorded public URL.

### R-PFORK-190: Fetch Only When Needed

The hook SHALL use the network for that only when a push would otherwise be refused, because the private branch may have merged public commits that are newer than its copy.
When the fetch fails, the hook SHALL use the last known public `main`, so that newer public commits count as private, and a failed fetch SHALL never allow a push.

### R-PFORK-191: Fail Closed

The hook SHALL fail closed: when a setting is missing or a git command fails, it SHALL refuse the push, whatever its destination, and say to rerun setup.

### R-PFORK-192: No Private Branch or Shallow Clone

To any URL but the recorded one, the hook SHALL also refuse every push, clean branches included, when the clone has no copy of the private branch or is shallow, because it then cannot tell what is private.

### R-PFORK-193: Private Remote Through Another URL

A private remote reached through a URL other than the recorded one SHALL count as public as well, so the user reruns setup after changing its URL.

### R-PFORK-194: Feature Branch Merged Into the Private Branch

A feature branch merged into the private branch before its first public push SHALL be refused, and the user pushes it to the public repository first.

### R-PFORK-195: Hook Output

The hook SHALL name the private commits it found, and SHALL print URLs without credentials.

### R-PFORK-196: Deletions Pass

A deletion publishes nothing and SHALL pass.

### R-PFORK-197: Hook is an Installed Copy

The hook SHALL be a copy installed by setup, because a hooks path inside the work tree would vanish when a public branch is checked out.

### R-PFORK-198: Existing Foreign Hook

An existing `pre-push` hook that setup did not install SHALL be left alone unless `--force` is given, which saves the old hook first.

### R-PFORK-199: Hook Marker

The hook SHALL carry a marker line that setup uses to recognize its own copy.

### R-PFORK-200: Hook Only in the Clone's Git Folder

Setup SHALL install the hook only inside the clone's own git folder.
When git runs the clone's hooks from anywhere else, usually through `core.hooksPath`, setup SHALL stop before any change and explain how to give the clone its own hooks and chain the shared ones.

Rationale: A shared hooks folder would otherwise apply the hook to every repository that uses it.

## CI Guard Requirements

These requirements keep a private commit from reaching the public repository from CI.

### R-PFORK-201: Guard Job in Every Pipeline

A CI job named `guard:no-public-push` SHALL run in every pipeline and SHALL fail when a remote in the job's clone has a push URL, after git's rewriting rules, other than the allowed one.

### R-PFORK-202: Allowed URL

In CI the allowed URL SHALL be `<CI_SERVER_URL>/<CI_PROJECT_PATH>.git`.
For the local runner it SHALL be the recorded private URL, which the guard takes as an argument.

### R-PFORK-203: Exact Comparison

The URL SHALL be compared exactly except for credentials, and a push URL of `DISABLED` SHALL pass as well.

### R-PFORK-204: Push Rewriting Rules

The guard SHALL also fail on any `url.<base>.pushInsteadOf` rule, which could redirect a push made to a plain URL.

### R-PFORK-205: Sync Job Runs the Guard

The sync job SHALL run the same guard before every push.

### R-PFORK-206: Runner Clone Address

A runner that clones from another address, through its `clone_url` setting, SHALL fail the guard.

## Setup Command Requirements

These requirements define the command that configures a clone as a private fork.

### R-PFORK-207: Setup Command

`just private-fork-setup <private-remote-url>` SHALL run `scripts/private_fork_setup.sh`, with the private remote's URL as its required input.

### R-PFORK-208: Setup Options

Setup SHALL accept `--remote <name>` (default `priv`), `--branch <name>` (default `priv`), `--public-remote <name>` (default `origin`), and `--mirror <name>` (default `main`).
Setup SHALL accept `--public-url <url>`, the public repository's HTTPS URL, for a public remote from whose URL it cannot be derived.

### R-PFORK-209: Public Remote Must Exist

Setup SHALL verify that the clone's public remote exists, and SHALL print an error if not.

### R-PFORK-210: Public URL

Setup SHALL take the public HTTPS URL from `--public-url`, or else from the public remote, without credentials.
`git@host:path` and `ssh://host/path` SHALL map to `https://host/path`, with a note.
An ssh alias, a port other than 22, a path from the root or a home directory, and any other scheme have no clear mapping, so setup SHALL treat them as an error that asks for `--public-url`, before anything changes.

### R-PFORK-211: Hooks Folder Outside the Clone

Setup SHALL treat a hooks folder outside the clone's git folder as an error, as the Local Push Guard requirements say.

### R-PFORK-212: Private Remote Must Be Private

Setup SHALL treat a private remote with more than one push URL, or one that pushes to the public repository, as an error.
For that comparison, setup SHALL map each URL to its HTTPS form and ignore letter case, `http` against `https`, port 443, a slash at the start of a `git@host:/path`, trailing slashes, and a trailing `.git`, and a `file://` URL SHALL equal its path.
Because it cannot see through an ssh alias or a redirect, setup SHALL also print the recorded private push URL and ask the user to check it.

### R-PFORK-213: Add or Repoint the Private Remote

Setup SHALL add the private remote, or repoint it when its URL differs, and fetch it.

### R-PFORK-214: Create the Private Branch

Setup SHALL create the local private branch tracking `<private-remote>/<private-branch>`, or set its tracking.

### R-PFORK-215: Write Configuration

Setup SHALL write the git config keys and the branch settings of the Configuration requirements.

### R-PFORK-216: Install the Hook

Setup SHALL install the pre-push hook as the Local Push Guard requirements say.

### R-PFORK-217: Copy Templates

Setup SHALL copy the templates into the working tree at the paths of the file layout, without overwriting a file that differs unless `--force` is given.
It SHALL copy the GitHub workflow template only when the provider is `github`.

### R-PFORK-218: Print Next Steps

Setup SHALL print the next steps without performing them: review and commit the copied files on the private branch, push the mirror and the private branch to the private remote for the first time, create private skills with `just private-skill-new <name>`, choose a runner, and protect the branches.
For the runner, the steps SHALL name both choices: for the CI runner on GitLab, set the provider's pipeline-file setting and schedule and turn on the job-token push permission; for the CI runner on GitHub, add the `SYNC_TOKEN` secret and the committer variables, or delete the workflow to use the local runner; for the local runner, run `just private-fork-sync install`.

### R-PFORK-219: What Setup Never Does

Setup SHALL NOT commit, SHALL NOT push, SHALL NOT write to a tracked shared file, and SHALL NOT contact the public repository.

### R-PFORK-220: Failure and Output

Setup SHALL exit non-zero with a message on a failed step, and SHALL print every URL without credentials.

### R-PFORK-221: Idempotent Setup

Setup SHALL be idempotent.

### R-PFORK-222: Setup Dry Run

`--dry-run` SHALL print each action and change nothing.

### R-PFORK-223: Forced Replacement

`--force` SHALL replace an existing `pre-push` hook that setup did not install, and copied files that differ from their template, saving each original.

### R-PFORK-224: Saved Originals

Setup SHALL never leave a backup in a repository.
Before `--force` replaces a hook or a copied file, the original SHALL be copied to `${TMPDIR:-/tmp}/dotagents-private-fork-<timestamp>-<random>/`, and its path SHALL be printed.
A temporary folder can be cleared at a reboot, so an original worth keeping must be moved from there.

### R-PFORK-225: Branch Protection Guidance

The printed guidance SHALL ask for these protections: the mirror branch with pushes by maintainers only, no merges, and force push allowed for the sync identity only, which for the local runner is the user who runs it; the private branch with pushes and merges by maintainers and no force push for anyone; and `upstream-sync/*` unprotected, so that the job can create them and a closed request can delete them.

## Day-To-Day Use Requirements

These requirements define how a user works in a private fork.

### R-PFORK-226: Private Work

Private work SHALL happen on the private branch and push with a plain `git push`, which goes to the private remote.

### R-PFORK-227: Host Updates

Hosts SHALL update with `git pull --ff-only` on the private branch.

### R-PFORK-228: Public Work

Public work SHALL happen on a feature branch from `<public-remote>/main` and push to the public remote, where the hook checks it.

### R-PFORK-229: Consumer Machines

A machine that only consumes private content SHALL be able to keep a separate clone of the private branch.

Rationale: Checking out public `main` changes the files that installed links point at, so private skills disappear until the private branch is checked out again.

## Security Requirements

These requirements record the security properties and limits of the pattern.

### R-PFORK-230: Guard Limits

The local hook SHALL compare commits, not contents, so that private content that was cherry-picked, rebased, or copied into a new commit passes.
Neither guard is a complete defense on its own: the local hook can be bypassed with `--no-verify`, and the CI guard sees only the job's clone.

### R-PFORK-231: Fetch-Only Public Remote

Keeping the public remote fetch-only, with its push URL disabled, in any clone that does private work SHALL be the recommended base layer.

### R-PFORK-232: No Private Names in the Public Repository

The public repository, its templates, and its tests SHALL contain no private project name, URL, host, person, or private content.
The template test SHALL enforce this.

### R-PFORK-233: Sync Token Scope

Sync tokens SHALL be scoped to the private remote, and SHALL be kept out of URLs, config, and logs as the Job Token Authentication and Personal Access Token on GitHub requirements say.

### R-PFORK-234: Local Runner Holds No Token

The local runner SHALL hold no token of its own, and SHALL push with the credentials git already has for the private URL, so it can do whatever that user can do there, and the guard limits its pushes to that URL.

### R-PFORK-235: External Skill Sources

External skill sources SHALL be treated as user content that this repository does not vet, as the External Skills requirements say.

## Test Requirements

These requirements define what the test suite for the pattern covers.

### R-PFORK-236: Offline Tests

The tests SHALL be offline and standard library only, SHALL use throwaway repositories and local bare remotes, and SHALL push nowhere else.

### R-PFORK-237: Hook Tests

Hook tests SHALL use real pushes between local repositories after a real setup.
A clean branch from public `main`, an update of public `main`, a deletion, and every push to the private remote SHALL pass.
A branch or tag cut from the private branch SHALL be refused with the commit named, and so SHALL the private branch and `upstream-sync/*` names under any remote ref name.
The same SHALL hold for a renamed or removed public remote, a second push URL, a `pushInsteadOf` redirect, and tracking refs from before a remote was repointed.
A missing private branch and a shallow clone SHALL refuse every push except to the private URL.
Missing settings and any failing git command SHALL refuse the push, a failed fetch SHALL never allow one, and no credentials SHALL be printed.

### R-PFORK-238: Guard Script Tests

Guard script tests SHALL show that the guard passes for the project's own URL, fails for any other, for a second push URL, and for a rewriting rule, needs the project variables, and prints no credentials.

### R-PFORK-239: Sync Script Tests

Sync script tests SHALL run against local bare repositories in place of the hosts and SHALL cover:

- no change;
- mirror fast-forward;
- private-branch fast-forward;
- clean merge;
- a conflicting merge that pushes an `upstream-sync/*` branch and leaves the private branch unchanged;
- a repeated conflict that opens no second branch;
- no run invoking `just` or any other check;
- a mirror that cannot fast-forward being reset with a lease, and a moved mirror failing the lease before the private branch is touched;
- a rewritten upstream `main` merged into the private branch with no special handling;
- a moved remote private branch rejecting the plain push; and
- no push to the private branch or an `upstream-sync/*` branch using force.
Every one of those cases SHALL pass under `--runner gitlab`, `--runner github`, and `--runner local`.

### R-PFORK-240: Local Runner Tests

Local runner tests SHALL run against local bare repositories with `XDG_CACHE_HOME`, `HOME`, and `PATH` pointed into the test folder, and SHALL cover:

- the user's clone unchanged by a run, including a dirty working tree and another checked-out branch;
- two forks getting two work clones, and a broken work clone cloned again;
- a held lock making a second run exit 0, and a stale lock removed;
- a missing configuration key failing before any push;
- a conflict opening the request through a stub `gh` for `github`, through push options for `gitlab`, and printing the branch for `none` or a missing `gh`; and
- a failure calling a stub notifier, including a failure before the lock is taken, such as a missing configuration key, with a failing notifier leaving the exit status unchanged.

### R-PFORK-241: Scheduler Tests

Scheduler tests SHALL use stub `launchctl` and `systemctl` and SHALL show that `install` renders the expected file with the absolute script path and the install time, and that a second `install` replaces it.
They SHALL show that the time comes from `--at` over `DOTAGENTS_PRIVATE_FORK_SYNC_AT` over `07:30`, and that a malformed value from either source fails before anything is written.
They SHALL show that `uninstall` removes only those files, that any other system writes nothing, and that `--dry-run` writes nothing.

### R-PFORK-242: Setup Tests

Setup tests SHALL show that a first run configures remote, branch, config keys, and hook, that a second run changes nothing, that a foreign hook is refused without `--force`, that replaced files are saved outside the repository with it, that `--dry-run` changes nothing, that a missing public remote is an error, and that an ssh remote is mapped to HTTPS with a note while an unclear one is an error.
They SHALL also show that a hooks folder outside the clone, a second push URL on the private remote, or a private remote that is the public repository stops setup before any change, that the private push URL is recorded after rewriting rules, that the printed first pushes create both branches, and that no credentials are printed.

### R-PFORK-243: Template Tests

Template tests SHALL show that no template contains a hard-coded host, user name, or email address, and that rendering with sample values produces valid shell and YAML.

### R-PFORK-244: Addendum Tests

Addendum tests SHALL show that a folder with only `SKILL.addendum.md` builds a merged copy under `.cache/private-skills/` holding the public `SKILL.md`, the fixed heading, the demoted addendum, and the private files overlaid and winning.
They SHALL show that both files present is an error, and so are an orphan addendum, front matter in the addendum, and a missing or doubled H1.
They SHALL show that the copy is rebuilt on each install so an upstream change shows, and that the merged copy passes the validation gates.
They SHALL show that stale copies are removed only with the marker, that the tracked folder is never written, and that the notices match.

### R-PFORK-245: Xorc Tests

Xorc tests SHALL show that, with `XORC_ROOT`, `XDG_CONFIG_HOME`, and `HOME` set, empty, or relative, the helper and both installers, also without Python, find the same configuration directory and the links land in its `skills/`.
They SHALL show that an override links to the private folder and an addendum to the generated copy, that an entry the installer did not make is never replaced or removed, that a stale link is removed, that `--dry-run` lists the links and writes nothing, and that Hermes gets the not-honored notice.

### R-PFORK-246: Override Tests

Override tests SHALL show that a private skill named like a tracked skill is the one linked into each tool, with the one-line notice naming both paths, that the tracked folder is unchanged and git status stays clean, that removing the private skill restores the tracked link, that a clash with a configured source skill still lets the tracked skill win, that `--dry-run` lists the override, and that an excluded private skill overrides nothing.

### R-PFORK-247: Private Skill Tests

Private skill tests SHALL show that an implicit source installs `private-skills/<name>` as a link and applies clash, exclude, prefix-override, stale-removal, and `--dry-run` rules, and that an absent folder changes nothing.
They SHALL show that the gates validate a skill that exists only under `private-skills/`.
They SHALL show that the scaffold rejects a bad or existing name, warns on a tracked name, writes a skeleton that passes the gates, and keeps `extra_python_roots` correct on repeat runs.

### R-PFORK-248: Extra Python Roots Tests

Extra Python roots tests SHALL show that a listed path is linted, that comments and blank lines are ignored, and that an absent file changes nothing.

## Scope Decision Requirements

These requirements record the decisions that bound what the repository ships.

### R-PFORK-249: Provider Neutrality

The shipped provider templates SHALL be GitLab and GitHub Actions, and the hook, the push guard, the setup command, and the local runner SHALL be provider-neutral.
Other providers SHALL add a template later, and until then the local runner SHALL sync a fork on any host.

### R-PFORK-250: One Sync Script

The sync SHALL be one script for both runners, not a copy per runner or per fork.
An existing fork that copied `.private-fork/sync-upstream.sh` SHALL keep working until it switches its pipeline file to the shared script, and `just private-fork-setup --force` SHALL replace the pipeline file, after which the old copy can be deleted.

### R-PFORK-251: Setup Never Commits

Setup SHALL be limited to copying the templates, installing the hook, and printing next steps; the What Setup Never Does requirement lists what it leaves to the user.
