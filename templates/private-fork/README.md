# Private Fork Templates

## Overview

These templates support a private fork of `dotagents`, as specified in [Private Forks](../../docs/specs/private-forks.md).
`just private-fork-setup <private-remote-url>` copies them into a clone and fills in the placeholders.

## Files

- `PRIVATE.md.tmpl` becomes `PRIVATE.md`, the guide the fork keeps.
- `gitlab/private-ci.yml.tmpl` becomes `.private-fork/private-ci.yml`, the GitLab pipeline file, whose sync job runs `scripts/private_fork_sync.sh --runner gitlab`.
- `github/private-fork-sync.yml.tmpl` becomes `.github/workflows/private-fork-sync.yml`, the GitHub Actions workflow, whose sync job runs `scripts/private_fork_sync.sh --runner github`; setup copies it only when the provider is `github`.
- `schedule/` holds the launchd and systemd files that `just private-fork-sync install` renders for the local sync runner; they are not copied into a fork.
- `guard-public-push.sh` becomes `.private-fork/guard-public-push.sh`, the provider-neutral CI push guard.
- `hooks/pre-push` is installed into the clone's hooks directory.
- `SKILL.md.tmpl` is the skeleton `just private-skill-new` copies.

## Placeholders

Setup replaces these placeholders in the files it copies into a fork:

- `{{UPSTREAM_URL}}`: the public repository's HTTPS URL, derived from the public remote or given with `--public-url`.
- `{{PUBLIC_REMOTE}}`: the public remote's name.
- `{{PRIVATE_REMOTE}}`: the private remote's name.
- `{{PRIVATE_BRANCH}}`: the private branch.
- `{{MIRROR_BRANCH}}`: the mirror branch.

`just private-fork-sync install` fills the `schedule/` placeholders, and `just private-skill-new` fills those in `SKILL.md.tmpl`.

A template never holds a host, a user name, an email address, or other private content; `test_private_fork_templates.py` checks this.

## Adding a Provider

GitLab and GitHub Actions have templates.
To add another provider:

1. Add a folder named for the provider with its pipeline template, which runs `scripts/private_fork_sync.sh` with a runner for the provider.
2. Keep the hook and the push guard provider-neutral, and call the guard before every push.
3. Add the new files to the copy list in `scripts/private_fork_setup.sh` and to the template tests.
