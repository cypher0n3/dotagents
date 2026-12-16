#!/usr/bin/env bash
# Fail when a git remote in a clone could push anywhere but the private project.
#
# Usage: guard-public-push.sh [REPO_DIR [ALLOWED_URL]]
#
# The one allowed push URL is ALLOWED_URL when given, which the local sync
# runner passes, and otherwise the CI project's own,
# CI_SERVER_URL/CI_PROJECT_PATH.git; GitLab sets both variables, and the
# pipeline of another provider has to. Any other remote must have its push URL
# disabled (git remote set-url --push <remote> DISABLED). The sync runs this
# before every push, and the guard:no-public-push job runs it in every
# pipeline. Credentials in a URL are ignored, and no URL of a remote is
# printed except the allowed one, without credentials.

set -euo pipefail

repo_dir=${1:-.}
strip_credentials() {
    printf '%s' "$1" | sed -E 's#^([A-Za-z0-9+.-]+://)[^/]*@#\1#'
}
if [ -n "${2:-}" ]; then
    allowed=$(strip_credentials "$2")
elif [ -z "${CI_SERVER_URL:-}" ] || [ -z "${CI_PROJECT_PATH:-}" ]; then
    echo "Error: pass the allowed push URL, or set CI_SERVER_URL and CI_PROJECT_PATH to name this project." >&2
    exit 2
else
    allowed="${CI_SERVER_URL}/${CI_PROJECT_PATH}.git"
fi

status=0
remotes=$(git -C "$repo_dir" remote)
while IFS= read -r name; do
    [ -n "$name" ] || continue
    urls=$(git -C "$repo_dir" remote get-url --push --all "$name")
    while IFS= read -r url; do
        url=$(strip_credentials "$url")
        if [ "$url" != "$allowed" ] && [ "$url" != DISABLED ]; then
            echo "Error: remote '$name' has a push URL that is not the private project's, $allowed." >&2
            echo "Fix it with: git remote set-url --push $name DISABLED" >&2
            status=1
        fi
    done <<<"$urls"
done <<<"$remotes"

# Such a rule can redirect a push to a plain URL, which is how the sync pushes.
if git -C "$repo_dir" config --name-only --get-regexp '^url\..*\.pushinsteadof$' >/dev/null; then
    echo "Error: a url.<base>.pushInsteadOf rule can redirect pushes." >&2
    status=1
fi

if [ "$status" -eq 0 ]; then
    echo "Git remotes can push only to $allowed."
fi
exit "$status"
