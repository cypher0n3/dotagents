#!/usr/bin/env bash
# Fail when a git remote in a CI clone could push anywhere but the project itself.
#
# Usage: guard-public-push.sh [REPO_DIR]
#
# The one allowed push URL is the project's own, CI_SERVER_URL/CI_PROJECT_PATH.git.
# GitLab sets both variables; the pipeline of another provider has to. Any
# other remote must have its push URL disabled (git remote set-url --push <remote>
# DISABLED). The sync job runs this before every push, and the
# guard:no-public-push job runs it in every pipeline. Credentials in a URL are
# ignored, and no URL of a remote is printed.

set -euo pipefail

repo_dir=${1:-.}
if [ -z "${CI_SERVER_URL:-}" ] || [ -z "${CI_PROJECT_PATH:-}" ]; then
    echo "Error: CI_SERVER_URL and CI_PROJECT_PATH must name this project." >&2
    exit 2
fi
allowed="${CI_SERVER_URL}/${CI_PROJECT_PATH}.git"

status=0
remotes=$(git -C "$repo_dir" remote)
while IFS= read -r name; do
    [ -n "$name" ] || continue
    urls=$(git -C "$repo_dir" remote get-url --push --all "$name")
    while IFS= read -r url; do
        url=$(printf '%s' "$url" | sed -E 's#^([A-Za-z0-9+.-]+://)[^/]*@#\1#')
        if [ "$url" != "$allowed" ] && [ "$url" != DISABLED ]; then
            echo "Error: remote '$name' has a push URL that is not this project's, $allowed." >&2
            echo "Fix it with: git remote set-url --push $name DISABLED" >&2
            status=1
        fi
    done <<<"$urls"
done <<<"$remotes"

# Such a rule can redirect a push to a plain URL, which is how the sync job pushes.
if git -C "$repo_dir" config --name-only --get-regexp '^url\..*\.pushinsteadof$' >/dev/null; then
    echo "Error: a url.<base>.pushInsteadOf rule can redirect pushes." >&2
    status=1
fi

if [ "$status" -eq 0 ]; then
    echo "Git remotes can push only to $allowed."
fi
exit "$status"
