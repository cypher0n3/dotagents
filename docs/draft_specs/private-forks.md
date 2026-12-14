# Private Forks

## Status and Scope

Draft; implemented, on top of the external-skill `path:` sources, which [External Skills](external-skills.md) specifies.

This specification describes a supported way to keep a private copy of `dotagents`: a fork that follows public `main`, adds private skills, agents, and notes, and never publishes them.
The repository ships generic templates and one setup command for it; it ships no private content, and it names no particular private project, host, or person.
Placeholders in this document are `<private-remote>`, `<private-branch>`, `<public-remote>`, and `<mirror-branch>`.

External skills and private forks share one mechanism for installing skill folders that live outside the tracked `skills/` tree.
[External Skills](external-skills.md) owns that mechanism: the `path:` source, the tracked-skill filter, and the `.git/info/exclude` block.
This document refers to it and does not restate it.

## Goals and Non-Goals

- Let a user keep private content next to the public repository and install both with one `just install`.
- Make following upstream conflict-free by construction, so a sync needs no human in the normal case.
- Make it structurally hard to push private commits to the public repository, locally and in CI.
- Ship the tooling generically, so any user can adopt the pattern with their own remotes.

The pattern does not cover a fork that edits shared files.
It never rebases or force-pushes the private branch.
The mirror branch follows upstream exactly, so the sync job may reset it to upstream with a lease, and a rewritten upstream `main` is then merged into the private branch like any other change, with no special handling.

## Terms

- Public remote: the remote for the public repository.
- Private remote: the user's own repository for the private copy, on any host; `<private-remote>` names it in a clone.
- Mirror branch: `<mirror-branch>` (default `main`) on the private remote, an exact copy of public `main`; it moves by fast-forward, or by a leased reset when upstream rewrites `main`.
- Private branch: `<private-branch>` (default `priv`), the mirror plus the private commits; machines install from it.
- Private-only path: a file or folder that public `main` never contains and the private branch may add.
- Shared file: any file that public `main` contains.

## Branch Model

- The mirror branch follows public `main` exactly; nobody commits to it or merges into it, and only the sync job's CI identity may force it.
- The private branch follows the mirror by fast-forward when it can, and otherwise by a normal merge of the mirror into it.
- Every update to the private branch is a plain push; its history is never rewritten.
  The mirror is the only branch the pattern ever force-pushes, and only through a lease.
- A clone updates the private branch with `git pull --ff-only`.
  A merge commit made by the sync arrives as a fast-forward for every host, so a host never needs a merging or rebasing pull.
- The private branch is the default branch of the private remote.
- Public work happens on public `main` or a feature branch from it, never on the private branch or on top of it.

## Conflict-Free by Construction

The private branch only adds files under private-only paths and never edits a shared file.
A merge of public `main` into it then cannot conflict, because the two sides never change the same file.
The sections that follow give the extension points that make this possible without editing shared files.

### Private Content Locations

- Private-only files: `PRIVATE.md`, `.private-fork/` (templates copied by setup), and the private CI file.
- Private skills live in `private-skills/<name>/SKILL.md` and are installed by the implicit external-skills source; see [Private Skills](#private-skills).
- Private agents go in new files under `agent_sources/`.
  The agent index and the repository checks that require an agent to be linked are shared files, so a private agent is not part of this pattern until an extension point exists for it; see [Scope and Follow-Ups](#scope-and-follow-ups).

### Extra Python Roots

An optional file, `.ci_scripts/extra_python_roots`, lists one repository-relative path per line.
Blank lines and lines starting with `#` are ignored.
Each listed path is added to the roots that `just lint-python` and the Python quality gate check, so a private Python tool is checked without editing the shared `justfile` or quality-gate list.
The file is a private-only path in a fork and absent upstream.

`.ci_scripts/python_lint_roots.py` is the single reader of the Python roots.

### Private CI Alongside Upstream CI

The private branch carries its own pipeline file that includes the upstream pipeline file unchanged and adds the private jobs.
The provider setting that selects the pipeline file points at the private file, so the upstream file is never edited.
The private file also keeps the upstream check jobs out of scheduled pipelines, so a scheduled run only syncs.
An upstream job added later still works; it also runs on schedules until the private file lists it.

### Private Skills

`private-skills/` at the repository root is the first-class home for private skills.
It is a private-only path: public `main` never contains it, so adding it never conflicts with a merge.
Each immediate subfolder that contains `SKILL.md` is one skill, and the user adds a skill by creating a folder there, with no configuration.

Decision: a built-in convention that reuses the external-skills mechanism, not a separate installer path and not a configuration entry.
When `private-skills/` exists in the checkout, the external-skills helper adds an implicit `path:` source named `private-skills` for it, listed before every configured source and without a `prefix`.
The helper, the plan, the links and renamed copies, the `.git/info/exclude` block, stale-entry removal, and `--dry-run` are the ones in [External Skills](external-skills.md); nothing is duplicated, and the user's configuration file is not needed and not edited.
The implicit source can be excluded through a configured source named `private-skills`: when the configuration file defines that name, its entry replaces the implicit one, so `exclude` and `prefix` still work.
Without `private-skills/` the helper behaves exactly as before.

- Every tool sees the skills through `skills/`, like tracked skills, because the installer links them there.
- Name clashes follow the external-skills rules, with one exception: a private skill of the same name as a tracked skill overrides or extends it; see [Overriding a Tracked Skill](#overriding-a-tracked-skill) and [Extending a Tracked Skill](#extending-a-tracked-skill).
  Clashes with other external sources and between sources keep the external-skills rules.
- The links in `skills/` are untracked and hidden by the exclude block, while the folders under `private-skills/` are tracked on the private branch.

Status: implemented, as the implicit source in `scripts/external_skills.py` that both installers inherit.

### Overriding a Tracked Skill

A folder in `private-skills/` with the same name as a tracked skill and a full `SKILL.md` overrides it: the private version is the one installed for every tool.
The mode is chosen by the folder's contents; see [Extending a Tracked Skill](#extending-a-tracked-skill).
The installer prints one line per override, naming both paths, such as `override: skills/<name> replaced by private-skills/<name>`.
The tracked skill is neither edited, deleted, replaced by a link, nor hidden from git, so the working tree stays clean and a merge from upstream never conflicts on it.

How it is applied:

- The helper's plan carries an override map from skill name to the private folder.
  For a name in the map, the installer's step that links `skills/` entries into each tool links the private folder instead of `skills/<name>`.
  The link target is the private folder for an override and the generated copy for an addendum.
  The link into the tool is a symbolic link (a junction where Windows requires it), as for any other skill.
- No entry is created in `skills/` for an override, because the tracked folder already occupies that name.
  The exclude block therefore lists nothing for it, and stale-entry removal has nothing to remove.
- When the override is removed (the private folder is deleted or the user excludes it), the next install links the tracked skill again.
- `--dry-run` lists each override and changes nothing.
- A private skill under a configured prefix or exclude is treated by those settings first, so an excluded private skill overrides nothing.

#### Scope

- Only skills under the implicit `private-skills` source can override.
  External sources from other folders, whether configured `path:` entries or later `url:` entries, keep the current rule that tracked skills win and a clash is a warning.
  This keeps the power to replace a shipped skill with the fork's own checked-in content and not with files outside the repository.
- Two private skills cannot share a name, because the folder names are unique.

#### Limits

- A tool that reads `skills/` directly, not through the links the installer makes, still sees the tracked skill unless it has a higher-ranked skills root.
  Overriding for it would require editing a tracked path, which this pattern forbids; see [Tool Support](#tool-support) for the notice and per-tool status.
- The override map is plan output that both installers carry out, so `install.sh` and `install.ps1` behave the same.

Status: implemented; the helper's plan carries `override` lines, and both installers' tool-link step follows them.
It extends the helper's plan and the installers' tool-link step; the `path:` mechanism is unchanged.

### Extending a Tracked Skill

A private folder that carries an addendum instead of a full copy extends the tracked skill, so the tracked skill's upstream updates flow through on every install.
It is one mechanism with an override: the same name match, the same override map, the same tool-link step, and the same notices; only the link target differs.

Mode detection is a closed rule, applied to each immediate subfolder of `private-skills/` whose name matches a tracked skill:

- `SKILL.md` present and `SKILL.addendum.md` absent: full override.
- `SKILL.addendum.md` present and `SKILL.md` absent: addendum mode.
- Both present: an error naming the folder; the installer skips that skill with the error and carries on.
- Neither present: not a skill; ignored, with a warning when the folder is not empty.

A folder whose name matches no tracked skill is an ordinary private skill and needs `SKILL.md`.
An addendum folder whose name matches no tracked skill is an error, because there is nothing to extend, and the installer skips it.
An excluded skill is not built.

Mode detection looks only at the folder, so it needs no configuration and no key in the skill's front matter.

#### Building the Merged Copy

The helper builds the merged copy in `.cache/private-skills/<name>`, which `.gitignore` already excludes.
The tracked folder is read and never written.
In order:

1. Build in a temporary folder beside the destination, and move it into place only once complete, so a failed build leaves any earlier copy in place.
2. Copy the tracked skill's folder, not following links inside it.
3. Overlay every file in the private folder except `SKILL.addendum.md`, keeping relative paths; a private file with the same path as a public file replaces it, and an added path is added.
   Private files always win, with the one exception that `SKILL.md` is never overlaid, because the private folder has none in this mode.
4. Write `SKILL.md` as the tracked `SKILL.md` unchanged, followed by a blank line, the fixed heading `## Private Addendum`, a blank line, and the addendum body.
5. Write a `.dotagents-generated-copy` marker naming the tracked skill folder and the private folder.

The tracked front matter is kept as is.
The addendum must have no front matter; an addendum that opens with front matter is an error, so a private file can never change the skill's name or description.
The addendum must begin with one H1 line, which is its own document title for the lint rules and is dropped from the merged result.
Every other heading in the addendum must be H2 or deeper and is demoted one level in the merged result, so it sits under the fixed `## Private Addendum` heading; headings inside code fences are not touched.
An addendum with no H1, or with a second H1, is an error.

The copy is rebuilt on every install, so it always reflects the tracked skill's current content.
A tracked skill that has no `SKILL.md`, or no front matter, cannot be extended; the installer skips it with a warning.

[Stray files](external-skills.md#stray-files), such as `.DS_Store`, are never copied from either folder, and those already in the merged copy stay.
An overlaid path never writes through a link: where the tracked skill has a link, the copy gets a plain file or folder first, a linked folder with the content it links to.

#### Shared Library

Some tracked skills import the shared library `skills/_lib`, which their scripts look for beside the skill's real folder.
The installer therefore links `_lib` to `skills/_lib` in `.cache/private-skills/` when a skill is extended, and in `private-skills/` when that folder has a full skill.
An entry already there is left alone, unless it is a link whose target is gone.
The managed block of `.git/info/exclude` lists `/private-skills/_lib` while it is that link, so a `_lib` folder of the user's own stays visible to git; no tool gets a link to it, and stale cleanup skips it.

#### Validation, Cleanup, and Notices

- The skill-validation gates build the merged copies first, through the helper's build step, and validate each merged copy exactly as a tracked skill, along with the tracked skill and every full private skill.
  A merge that fails validation fails the gate.
- `just lint-md` lints the addendum and every overlaid Markdown file in the private folder in place, and the merged copy lives under `.cache/`, which is not linted.
- Stale cleanup: the helper removes a folder under `.cache/private-skills/` that the current plan does not produce, and only when it carries the generated marker; a folder without the marker is left alone with a warning.
  A copy that is no longer in the plan because the addendum was removed or the skill excluded is removed, and the tool link returns to the tracked skill.
  Nothing is added to the `.git/info/exclude` block, because nothing is written under `skills/`.
- Notices, one line each: `override: skills/<name> replaced by private-skills/<name>` for a full override, `extend: skills/<name> extended by private-skills/<name>/SKILL.addendum.md` for an addendum, and a plain error line for an ambiguous or orphan folder.
  `--dry-run` prints the notices and builds nothing.
- The same Xorc and Hermes limit as an override applies, and the same notice is printed.

#### When the Plan Fails

A private version never turns into the tracked one because of an error.

- An invalid external-skills configuration does not stop private skills; they are planned without it, or with its `private-skills` entry when that one is valid.
- A private folder that cannot be read, or whose addendum is invalid, is an error line for that folder only.
  Links that already point at its private folder or merged copy stay, in every tool and in Xorc, and so does the copy.
- A failed build keeps the earlier copy and those links too; without an earlier private link, the tracked skill is linked.
- Without Python, or when the helper cannot plan at all, every existing link to a private folder or merged copy stays.

A patch mode that applies a unified diff to the tracked `SKILL.md` is not specified.
A diff fails whenever upstream changes the lines around the patched hunk, which turns an upstream update into a broken install, while an addendum plus file overlay always applies; a patch mode should be reconsidered only if a real need appears for editing the middle of a public skill.

Status: implemented, in `scripts/private_skills.py`, through the same plan as overrides.

### Validation of Private Skills

Private skills pass the same gates as tracked skills.
The gates must read the private folder directly, because the installed links in `skills/` are skipped by the tracked-skill filter.

- `validate-skills` and `validate-skills-spec` check every skill under `skills/` and, when it exists, under `private-skills/`, so an overridden tracked skill and its private replacement are both validated and linted.
- `just lint-md` lints every Markdown file in the checkout, so `private-skills/**/*.md` is linted.
  The three skill-file exemptions (`no-h1-content`, `no-empty-heading`, `no-heading-like-lines`) listed in [Markdown Conventions](../docs_standards/markdown_conventions.md) apply to `private-skills/` as to `skills/`, so private and public skills follow one standard.
- `just lint-python` and the Python quality gate check Python under `private-skills/`, through `.ci_scripts/extra_python_roots`; the scaffold command creates that file with `private-skills` listed when it is absent, and appends the line when the file exists without it.
- Skill validation reads the roots from one place, so a fork edits no shared file.

Status: implemented.

### Scaffold Command

`just private-skill-new <name>` creates `private-skills/<name>/SKILL.md` with valid front matter and a minimal body that follows [Skill Authoring Standards](../docs_standards/skill_authoring.md).
Behavior, in order:

1. Reject a name that is not a valid skill name (lowercase letters, digits, and single hyphens, matching the folder-name rule of the skill standard), with a message; create nothing.
2. Fail when `private-skills/<name>` already exists; never overwrite.
3. Print a notice when `<name>` is a tracked skill under `skills/`, since the private skill will override it.
4. Create the folder and `SKILL.md` with `name` equal to the folder name, a placeholder `description` the user must replace, and a body skeleton.
5. Ensure `.ci_scripts/extra_python_roots` lists `private-skills`, as above.
6. Print the path and the reminder to run `just install` and `just ci`.

The skeleton comes from `templates/private-fork/SKILL.md.tmpl`.
The skeleton, as created, passes `validate-skills`, `validate-skills-spec`, and `lint-md` once its placeholder description is replaced; a test asserts that the shipped skeleton with a sample description passes them.
The command works in any checkout, not only a fork, and writes only under `private-skills/` and `.ci_scripts/extra_python_roots`.
Status: implemented, as `scripts/private_skill_new.py`.

## Tool Support

The override and addendum modes reach a tool when the installer links that tool's skills from the plan, or places links in a root that the tool ranks above `skills/`.
A tool that reads `skills/` directly and has no such root sees the tracked skill instead of the private version; that is an accepted limit, with no tracked-path edit as a workaround.

- The installer prints one notice per override or addendum for each such tool, naming the skill and the tool, such as `notice: <tool> reads skills/ directly and will see the tracked <name>, not the private version`.
- A pending tool option for extra skill directories is the fix path for such a tool.
  Its shape is not specified here.

### Xorc

Xorc has two global skill roots, and its native skills root under its configuration directory takes precedence over `~/.agents/skills/` when a name clashes.
No change in Xorc is needed.

- The configuration directory is found by Xorc's own rule, in both installers and also without Python: `config/` in a nonempty `XORC_ROOT`, else `xorc/` in `XDG_CONFIG_HOME`, else `~/.config/xorc`.
  Values are taken literally, and a relative or empty `XDG_CONFIG_HOME` is ignored.
  With a relative `XORC_ROOT`, Xorc does not start, so the installers say so and leave everything of Xorc's alone.
  Xorc's fallback to `~/.xorc/config`, for when it cannot write the XDG folders, is not followed.
- Xorc follows a symbolic link for a skill's folder or its `SKILL.md`, and watches both roots, so a link is picked up without a restart.
- Skill definitions never merge across the two roots, so the link target must be a complete skill; an override folder is complete, and a merged copy is complete by construction.
- For each override or addendum, the installer links `<config-dir>/skills/<name>` to `private-skills/<name>` (override) or to `.cache/private-skills/<name>` (addendum).
- The installer creates and removes only the links it made, recognized by a link whose direct target is the private folder or the generated copy of that very name in this repository; it never replaces, edits, or removes any other entry in that folder.
  A name already occupied there by an entry the installer did not make is left alone, with a warning naming the path, and the skill is reported as not honored.
- Stale links are removed on the next install when the plan no longer produces them, and the tracked skill from `~/.agents/skills/` shows through again.
- `--dry-run` lists each link it would create or remove, and changes nothing.
- A failed link is a warning, as for other links.

Status: implemented; the helper plans the links and both installers make them.

### Per-Tool Status

- Claude Code, Cursor, Codex, Gemini, Copilot, Grok, Pi: honored, because the installer links their skills from the plan.
- Xorc: honored through its native skills root, as above.
- Hermes: not honored; it registers the `skills/` directory directly, and no fix path is decided.

Status: implemented; the per-tool list is provisional.

## Shipped Templates

The repository ships generic, parameterized templates under `templates/private-fork/`.
They carry placeholders instead of hosts, names, and URLs, and setup fills them in.

- `PRIVATE.md.tmpl`: the guide a fork keeps, explaining the branch model, where private content goes, how the sync works, and what to do when it fails.
- `gitlab/private-ci.yml.tmpl`: the private pipeline file for GitLab, the first provider.
- `gitlab/sync-upstream.sh`: the sync script.
- `guard-public-push.sh`: the CI push guard, provider-neutral.
- `hooks/pre-push`: the local push hook.
- `SKILL.md.tmpl`: the skeleton that `just private-skill-new` copies.
- `README.md`: how to add a provider template, such as GitHub Actions, later.

Status: implemented.
Templates are copied into the private branch at the paths in [File Layout](#file-layout); the copy is a private commit and never touches a shared file.

A template contains no private content and no value specific to one user.
A test fails when a template contains a hard-coded host, a user name, or an email address.

## File Layout

In a private fork, after setup and commit:

- `PRIVATE.md`
- `.private-fork/private-ci.yml` (GitLab pipeline file; the provider setting points here)
- `.private-fork/sync-upstream.sh`
- `.private-fork/guard-public-push.sh`
- `.ci_scripts/extra_python_roots` (optional)
- `private-skills/<name>/SKILL.md` (optional; created by `just private-skill-new`), or `private-skills/<name>/SKILL.addendum.md` to extend a tracked skill

In the public repository:

- `templates/private-fork/` (the templates above)
- `scripts/private_fork_setup.sh` (the setup command's implementation)
- `.ci_scripts/test_private_fork_*.py` (tests, see [Test Expectations](#test-expectations))
- `scripts/private_skill_new.py` (the scaffold command's implementation)
- `just private-fork-setup` and `just private-skill-new` recipes in the `justfile`

## Configuration

Per-clone configuration is local git config, never tracked:

- `dotagents.privateFork.remote`: `<private-remote>`, the private remote's name.
- `dotagents.privateFork.branch`: `<private-branch>`, default `priv`.
- `dotagents.privateFork.publicUrl`: the public repository's HTTPS URL without credentials, recorded by setup; no default.
- `dotagents.privateFork.privateUrl`: the private remote's push URL as git gives it to the hook, after every rewriting rule, recorded by setup; no default.

The pre-push hook reads these keys.
It also keeps the public `main` it fetched in the ref `refs/dotagents/public-main`, which setup drops when the public URL changes.
Setup also sets `branch.<private-branch>.pushRemote` to `<private-remote>` and `branch.<private-branch>.rebase` to `false`, and leaves `pull.ff` unset so that `git pull --ff-only` is the documented command.

CI configuration is provider variables:

- `UPSTREAM_URL`: the public repository's HTTPS fetch URL; the sync job has no ssh key for its host.
- `SYNC_MIRROR_BRANCH`: default `main`.
- `SYNC_GIT_NAME` and `SYNC_GIT_EMAIL`: the committer of a sync merge commit; no default is shipped.
- `SYNC_SIMULATE_CI_FAILURE`: `true` on a manual run makes the job treat `just ci` as failed, to test the failure path.

## Sync Algorithm

The sync runs as a scheduled job on the private branch (GitLab first; other providers add a template).
Each run, in order:

1. Refuse to run when the pipeline's branch, which is the private branch, is the mirror branch.
2. Add the public repository as a fetch-only remote with its push URL disabled, and run the push guard.
3. Fetch the public branch, the mirror branch, and the private branch, and record the fetched private-branch commit as the lease for the final push.
4. Update the mirror so that it equals public `main`: when it already does, do nothing; when it is an ancestor, fast-forward it with a plain push that skips CI; otherwise reset it to public `main` with a push that is leased on the fetched mirror commit.
   The reset is the only force in the pattern, is allowed for the sync job's CI identity only, and covers a mirror that has commits of its own and an upstream `main` that was rewritten.
   A rewritten upstream `main` gets no special handling beyond that: step 5 merges the new public commit into the private branch like any other.
5. Update the private branch from the public commit:
   1. When the private branch already contains the public commit, nothing to do.
   2. When the public commit contains the private branch (no private commits), fast-forward.
   3. Otherwise merge the public commit into the private branch with a merge commit.
      A merge that conflicts is aborted and handled as in [Failure Modes](#failure-modes).
6. Run `just ci` on the result, after installing the same tools the upstream jobs install.
   A failure is handled as in [Failure Modes](#failure-modes).
7. When step 5 changed the branch, run the push guard and push the private branch with a plain push.
   The push is non-forced.
   When the remote private branch moved since step 3, the push is rejected, the job fails, and the next run retries; nothing is overwritten.

Only one sync runs at a time, through the provider's mutual-exclusion setting.
A run is idempotent: a second run with nothing new from upstream pushes nothing.
GitLab starts no pipeline for a push made with the job token ([CI/CD job token](https://docs.gitlab.com/ci/jobs/ci_job_token/)), so the `just ci` run in step 6 is the only check a synced commit gets.
Both branches must exist on the private remote before the first run; the next steps that setup prints include the two pushes that create them.
Pushes authenticate with the job's own token through a credential helper, so the token never appears in a URL, the git config, or the log, and the script never enables shell tracing.

## Failure Modes

- A merge conflict, which means a private commit edited a shared file and broke the construction rule: the job aborts the merge, pushes the public commit to `upstream-sync/<date>-<short-sha>`, and opens a merge request from it into the private branch.
- A failed `just ci` after a clean merge: the job pushes the merged result to the same kind of branch and opens a merge request into the private branch.
- In both cases the private branch is unchanged, the job fails so that the schedule owner is notified, and the merge request description links the job log.
- A later run that hits the same upstream commit finds the existing branch and opens no second merge request.
- The branch pushed for either failure is a plain new branch; no force is involved.
- A failed `just ci` with nothing new from upstream fails the job and opens no merge request.
- A mirror reset whose lease fails, because the mirror moved since the fetch, fails the job before the private branch is touched.
- A rejected final push fails the job and changes nothing; the next run retries.
- A missing or mis-set provider variable fails the job before any push.

Resolving a conflict is done locally by merging the mirror into the private branch, fixing the shared-file edit by moving it to a private-only path, running `just ci`, and pushing plainly.
The merge request that the job opened is then closed without merging.

## Push Guards

No private commit may reach the public repository.

### Local Guard

A `pre-push` hook is installed into the clone's hooks directory by setup.
It knows one private destination, the private remote's push URL as setup recorded it, and treats every other destination as public.
Git gives the hook the final URL, after `insteadOf` and `pushInsteadOf` rules, and runs it once for each push URL.
So the hook recognizes no hosts, aliases, or remote names: a renamed public remote, an ssh alias, or a redirected push is simply not the recorded URL, and a private fork can be on the same host as the public repository.

A push to exactly the recorded URL passes.
A push to any other URL is refused when it would:

- push or update a branch named `<private-branch>` or `upstream-sync/*`, or push a remote-tracking ref of the private remote; or
- carry a commit that is on the private branch, local or remote-tracking, and not known to be public.

Only two things count as known to be public: the commit that git reports the remote branch to be at, which the destination already has, and public `main`.
A remote-tracking ref proves nothing, because its remote may have pointed at the private repository when it was fetched, or may push to both.
So the hook reads public `main` from a ref of its own, fetched only from the recorded public URL.

It uses the network for that only when a push would otherwise be refused, because the private branch may have merged public commits that are newer than its copy.
When the fetch fails, the last known public `main` is used, so newer public commits count as private; a failed fetch never allows a push.

The hook fails closed: when a setting is missing or a git command fails, it refuses the push, whatever its destination, and says to rerun setup.
To any URL but the recorded one, it also refuses every push, clean branches included, when the clone has no copy of the private branch or is shallow, because it then cannot tell what is private.
A private remote reached through a URL other than the recorded one counts as public as well, so rerun setup after changing its URL.

A feature branch merged into the private branch before its first public push is refused; push it to the public repository first.

The hook names the private commits it found, and prints URLs without credentials.
A deletion publishes nothing and passes.
The hook is a copy installed by setup, because a hooks path inside the work tree would vanish when a public branch is checked out.
An existing `pre-push` hook that setup did not install is left alone unless `--force` is given, which saves the old hook first; see [Saved Originals](#saved-originals).
The hook carries a marker line that setup uses to recognize its own copy.

Setup installs the hook only inside the clone's own git folder.
When git runs the clone's hooks from anywhere else, usually through `core.hooksPath`, setup stops before any change and explains how to give the clone its own hooks and chain the shared ones.
A shared hooks folder would otherwise apply the hook to every repository that uses it.

### CI Guard

A CI job named `guard:no-public-push` runs in every pipeline and fails when a remote in the job's clone has a push URL, after git's rewriting rules, other than the project's own.
That URL is `<CI_SERVER_URL>/<CI_PROJECT_PATH>.git`, compared exactly except for credentials; a push URL of `DISABLED` passes as well.
It also fails on any `url.<base>.pushInsteadOf` rule, which could redirect a push made to a plain URL.
The sync job runs the same guard before every push.
A runner that clones from another address, through its `clone_url` setting, fails the guard.

## Setup Command

`just private-fork-setup <private-remote-url>` runs `scripts/private_fork_setup.sh`.
Status: implemented.

Input and options:

- `<private-remote-url>` (required): the private remote's URL.
- `--remote <name>` (default `priv`), `--branch <name>` (default `priv`), `--public-remote <name>` (default `origin`), `--mirror <name>` (default `main`).
- `--public-url <url>`: the public repository's HTTPS URL, for a public remote from whose URL it cannot be derived.
- `--force`: replace an existing `pre-push` hook that setup did not install, and copied files that differ from their template, saving each original.
- `--dry-run`: print each action and change nothing.

Behavior, in order, and idempotent:

1. Verify that the clone's `<public-remote>` exists and print an error if not.
   Take the public HTTPS URL from `--public-url`, or else from the public remote, without credentials.
   `git@host:path` and `ssh://host/path` map to `https://host/path`, with a note.
   An ssh alias, a port other than 22, a path from the root or a home directory, and any other scheme have no clear mapping, so they are an error that asks for `--public-url`, before anything changes.
   A hooks folder outside the clone's git folder is an error here too; see [Local Guard](#local-guard).
   So is a private remote with more than one push URL, or one that pushes to the public repository.
   For that comparison, setup maps each URL to its HTTPS form as above and ignores letter case, `http` against `https`, port 443, a slash at the start of a `git@host:/path`, trailing slashes, and a trailing `.git`; a `file://` URL equals its path.
   It cannot see through an ssh alias or a redirect, so it also prints the recorded private push URL and asks the user to check it.
2. Add `<private-remote>`, or repoint it when its URL differs, and fetch it.
3. Create the local private branch tracking `<private-remote>/<private-branch>`, or set its tracking.
4. Write the git config keys in [Configuration](#configuration) and the branch settings.
5. Install the pre-push hook as in [Local Guard](#local-guard).
6. Copy the templates into the working tree at the paths in [File Layout](#file-layout), without overwriting a file that differs unless `--force` is given.
   Print the next steps without performing them: review and commit the copied files on the private branch, push the mirror and the private branch to the private remote for the first time, create private skills with `just private-skill-new <name>`, set the provider's pipeline-file setting and schedule, turn on the job-token push permission, and protect the branches as in [Branch Protection](#branch-protection).

Setup never commits, never pushes, never writes to a tracked shared file, and never contacts the public repository.
It exits non-zero with a message on a failed step, and prints every URL without credentials.

### Saved Originals

Setup never leaves a backup in a repository.
Before `--force` replaces a hook or a copied file, the original is copied to `${TMPDIR:-/tmp}/dotagents-private-fork-<timestamp>-<random>/`, and its path is printed.
A temporary folder can be cleared at a reboot, so an original worth keeping must be moved from there.

### Branch Protection

The printed guidance asks for:

- the mirror branch: pushes by maintainers only, no merges, and force push allowed for the sync job's CI identity only;
- the private branch: pushes and merges by maintainers, no force push for anyone;
- `upstream-sync/*`: unprotected, so the job can create them and a closed request can delete them.

## Day-To-Day Use

- Private work happens on the private branch and pushes with a plain `git push`, which goes to `<private-remote>`.
- Hosts update with `git pull --ff-only` on the private branch.
- Public work happens on a feature branch from `<public-remote>/main` and pushes to `<public-remote>`; the hook checks it.
- Checking out public `main` changes the files that installed links point at, so private skills disappear until the private branch is checked out again; a machine that only consumes private content can keep a separate clone of the private branch.

## Security Notes

- A private commit that reaches the public repository cannot be recalled; the guards check what a push carries as well as where it goes.
- The local hook compares commits, not contents: private content that was cherry-picked, rebased, or copied into a new commit passes.
- Neither guard is a complete defense on its own: the local hook can be bypassed with `--no-verify`, and the CI guard sees only the job's clone.
  Keeping the public remote fetch-only (push URL disabled) in any clone that does private work is the recommended base layer.
- The public repository, its templates, and its tests contain no private project name, URL, host, person, or private content; this is enforced by the template test.
- Sync tokens are scoped to the private remote and are never placed in URLs, config, or logs.
- External skill sources are user content that this repository does not vet; see [External Skills](external-skills.md).

## Test Expectations

Status: implemented; tests are offline, standard library only, use throwaway repositories and local bare remotes, and push nowhere else.

- Hook, with real pushes between local repositories after a real setup: a clean branch from public `main`, an update of public `main`, a deletion, and every push to the private remote pass.
  A branch or tag cut from the private branch is refused with the commit named, and so are the private branch and `upstream-sync/*` names under any remote ref name.
  The same holds for a renamed or removed public remote, a second push URL, a `pushInsteadOf` redirect, and tracking refs from before a remote was repointed.
  A missing private branch and a shallow clone refuse every push except to the private URL.
  Missing settings and any failing git command refuse the push, a failed fetch never allows one, and no credentials are printed.
- Guard script: passes for the project's own URL; fails for any other, for a second push URL, and for a rewriting rule; needs the project variables; prints no credentials.
- Sync script, run against local bare repositories in place of the hosts:
  - no change.
  - mirror fast-forward.
  - private-branch fast-forward.
  - clean merge.
  - conflicting merge pushes an `upstream-sync/*` branch and leaves the private branch unchanged.
  - failed `just ci` after a merge does the same.
  - a repeated failure opens no second branch.
  - a mirror that cannot fast-forward is reset with a lease, and a moved mirror fails the lease before the private branch is touched.
  - a rewritten upstream `main` is merged into the private branch with no special handling.
  - a moved remote private branch rejects the plain push.
  - no push to the private branch or an `upstream-sync/*` branch uses force.
- Setup: a first run configures remote, branch, config keys, and hook; a second run changes nothing; a foreign hook is refused without `--force` and replaced files are saved outside the repository with it; `--dry-run` changes nothing; a missing public remote is an error; an ssh remote is mapped to HTTPS with a note, and an unclear one is an error.
  A hooks folder outside the clone, a second push URL on the private remote, or a private remote that is the public repository stops setup before any change; the private push URL is recorded after rewriting rules; the printed first pushes create both branches; and no credentials are printed.
- Templates: no template contains a hard-coded host, user name, or email address, and rendering with sample values produces valid shell and YAML.
- Addenda:
  - A folder with only `SKILL.addendum.md` builds a merged copy under `.cache/private-skills/`: the public `SKILL.md`, the fixed heading, the demoted addendum, and the private files overlaid and winning.
  - Both files present is an error, and so is an orphan addendum, front matter in the addendum, and a missing or doubled H1.
  - The copy is rebuilt on each install, so an upstream change shows, and the merged copy passes the validation gates.
  - Stale copies are removed only with the marker, the tracked folder is never written, and the notices match.
- Xorc: with `XORC_ROOT`, `XDG_CONFIG_HOME` and `HOME` set, empty, or relative, the helper and both installers, also without Python, find the same configuration directory, and the links land in its `skills/`; an override links to the private folder and an addendum to the generated copy; an entry the installer did not make is never replaced or removed; a stale link is removed; `--dry-run` lists the links and writes nothing; Hermes gets the not-honored notice.
- Overrides: a private skill named like a tracked skill is the one linked into each tool, with the one-line notice naming both paths; the tracked folder is unchanged and git status stays clean; removing the private skill restores the tracked link; a clash with a configured source skill still lets the tracked skill win; `--dry-run` lists the override; an excluded private skill overrides nothing.
- Private skills: an implicit source installs `private-skills/<name>` as a link and applies clash, exclude, prefix-override, stale-removal, and `--dry-run` rules; an absent folder changes nothing; the gates validate a skill that exists only under `private-skills/`; the scaffold rejects a bad or existing name, warns on a tracked name, writes a skeleton that passes the gates, and keeps `extra_python_roots` correct on repeat runs.
- Extra Python roots: a listed path is linted; comments and blank lines are ignored; an absent file changes nothing.

## Scope and Follow-Ups

These decisions bound what the repository ships:

- The shipped provider template is GitLab; the hook, the push guard, and the setup command are provider-neutral.
  Other providers add a template later.
- Setup copies the templates, installs the hook, prints next steps, and never commits.
- The implicit `private-skills` source has no off switch: an absent folder means nothing is installed, and a configured source of the same name replaces it.
- Addendum front matter is a hard error.

These parts are left for later:

- Private agents: the agent index is a shared file, so a conflict-free private agent needs an extension point, such as an optional private index file.
- Support for a tool that reads `skills/` directly and has no higher-ranked skills root, through a tool option for extra skill directories; see [Tool Support](#tool-support).
