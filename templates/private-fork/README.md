# Private Fork Templates

## Overview

These templates support a private fork of `dotagents`, as specified in [Private Forks](../../docs/draft_specs/private-forks.md).
`just private-fork-setup <private-remote-url>` copies them into a clone and fills in the placeholders.

## Files

- `PRIVATE.md.tmpl` becomes `PRIVATE.md`, the guide the fork keeps.
- `gitlab/private-ci.yml.tmpl` becomes `.private-fork/private-ci.yml`, the GitLab pipeline file.
- `gitlab/sync-upstream.sh` becomes `.private-fork/sync-upstream.sh`, the sync script.
- `guard-public-push.sh` becomes `.private-fork/guard-public-push.sh`, the provider-neutral CI push guard.
- `hooks/pre-push` is installed into the clone's hooks directory.
- `SKILL.md.tmpl` is the skeleton `just private-skill-new` copies.

## Placeholders

A file ending in `.tmpl` has these placeholders replaced when it is copied:

- `{{UPSTREAM_URL}}`: the public repository's HTTPS URL, derived from the public remote or given with `--public-url`.
- `{{PUBLIC_REMOTE}}`: the public remote's name.
- `{{PRIVATE_REMOTE}}`: the private remote's name.
- `{{PRIVATE_BRANCH}}`: the private branch.
- `{{MIRROR_BRANCH}}`: the mirror branch.

A template never holds a host, a user name, an email address, or other private content; `test_private_fork_templates.py` checks this.

## Adding a Provider

GitLab is the first provider.
To add another, such as GitHub Actions:

1. Add a folder named for the provider with its pipeline template and, if its push options differ, its own sync script.
2. Keep the hook and the push guard provider-neutral, and call the guard before every push.
3. Add the new files to the copy list in `scripts/private_fork_setup.sh` and to the template tests.
