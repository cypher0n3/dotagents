#!/usr/bin/env bash
# Bring the public repository into a private fork. Run by the sync-upstream
# job of the private GitLab pipeline; see PRIVATE.md for the design.
#
# Two branches take part:
# - the mirror (SYNC_MIRROR_BRANCH, default main) is an exact copy of public
#   main and moves by fast-forward, or by a reset leased on the fetched mirror
#   when upstream rewrote its history;
# - the private branch, the one the pipeline runs on, is the mirror plus the
#   private commits, and is never rebased or forced.
#
# The private branch takes upstream by fast-forward when it has no commits of
# its own, and otherwise by a merge commit. The job runs `just ci` and pushes
# the private branch with a plain push, which Git refuses if someone pushed
# during the run. A merge conflict or a failing `just ci` leaves the private
# branch alone: the attempt goes to an upstream-sync/<date>-<sha> branch with
# a merge request into the private branch, and the job fails.
#
# GitLab starts no pipeline for a push made with the job token, so the
# `just ci` run here is the only check a synced commit gets.
#
# Both branches must exist on the private remote before the first run; setup
# prints the two pushes that create them.
#
# Required variables: UPSTREAM_URL, SYNC_GIT_NAME, SYNC_GIT_EMAIL, and the
# GitLab job variables. Optional: SYNC_MIRROR_BRANCH, and
# SYNC_SIMULATE_CI_FAILURE=true to test the failure path.
#
# Pushes authenticate with CI_JOB_TOKEN through a credential helper that reads
# the variable when git asks, so the token never appears in a URL, the git
# config, or the log. Do not add `set -x` to this script.

set -euo pipefail

target=${CI_COMMIT_BRANCH:?CI_COMMIT_BRANCH is not set; run this from a branch pipeline}
mirror=${SYNC_MIRROR_BRANCH:-main}
upstream_url=${UPSTREAM_URL:?UPSTREAM_URL must name the public repository}
origin_url="${CI_SERVER_URL:?}/${CI_PROJECT_PATH:?}.git"
sync_name=${SYNC_GIT_NAME:?SYNC_GIT_NAME must name the sync committer}
sync_email=${SYNC_GIT_EMAIL:?SYNC_GIT_EMAIL must give the sync committer email}
script_dir=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
today=$(date -u +%F)

if [ "$target" = "$mirror" ]; then
    echo "Error: ${mirror} is the upstream mirror; run the sync on the private branch instead." >&2
    exit 1
fi

# Run git against the GitLab project with the job token. The escaped dollar sign
# keeps the helper literal; git expands CI_JOB_TOKEN only when it runs the helper.
git_private() {
    git -c credential.helper= \
        -c "credential.helper=!f() { echo username=gitlab-ci-token; echo \"password=\${CI_JOB_TOKEN}\"; }; f" \
        "$@"
}

guard() {
    bash "$script_dir/guard-public-push.sh" .
}

run_ci() {
    if [ "${SYNC_SIMULATE_CI_FAILURE:-}" = "true" ]; then
        echo "SYNC_SIMULATE_CI_FAILURE=true: treating just ci as failed without running it."
        return 1
    fi
    just venv
    if [ -d .venv/bin ]; then
        export PATH="$PWD/.venv/bin:$PATH"
    elif [ -d .venv/Scripts ]; then
        export PATH="$PWD/.venv/Scripts:$PATH"
    fi
    pip install --quiet skills-ref==0.1.1
    just ci
}

# Push the failed attempt to its own branch and open a merge request for it.
# Each upstream commit gets one branch; a later run that hits the same commit
# finds it and opens no second merge request.
report_failure() {
    local reason=$1 commit=$2 short branch existing title description
    short=$(git rev-parse --short=12 "$upstream_sha")
    existing=$(git_private ls-remote --heads "$origin_url" "refs/heads/upstream-sync/*-${short}")
    if [ -n "$existing" ]; then
        echo "A sync branch for upstream ${short} already exists; not opening another merge request."
        echo "$existing" | awk '{print "  " $2}'
        return 0
    fi
    branch="upstream-sync/${today}-${short}"
    title="Upstream sync ${today}: ${reason}"
    description="The scheduled merge of upstream main (${short}) into ${target} failed: ${reason}. ${target} was not changed. Job log: ${CI_JOB_URL:-unknown}. Fix the merge locally as PRIVATE.md describes, push ${target}, then close this request."
    guard
    git_private push \
        -o ci.skip \
        -o merge_request.create \
        -o "merge_request.target=${target}" \
        -o "merge_request.title=${title}" \
        -o "merge_request.description=${description}" \
        -o merge_request.remove_source_branch \
        "$origin_url" "${commit}:refs/heads/${branch}"
    echo "Pushed ${branch} and opened a merge request into ${target}."
}

export GIT_AUTHOR_NAME=$sync_name GIT_COMMITTER_NAME=$sync_name
export GIT_AUTHOR_EMAIL=$sync_email GIT_COMMITTER_EMAIL=$sync_email
git config user.name "$sync_name"
git config user.email "$sync_email"

# The public repository is fetch-only. Recreate the remote so its push URL is always disabled.
git remote remove upstream >/dev/null 2>&1 || true
git remote add upstream "$upstream_url"
git remote set-url --push upstream DISABLED
git remote set-url --push origin "$origin_url"
guard

git_private fetch --no-tags "$origin_url" \
    "+refs/heads/${target}:refs/remotes/origin/${target}" \
    "+refs/heads/${mirror}:refs/remotes/origin/${mirror}"
git fetch --no-tags upstream "+refs/heads/main:refs/remotes/upstream/main"

target_sha=$(git rev-parse "refs/remotes/origin/${target}")
mirror_sha=$(git rev-parse "refs/remotes/origin/${mirror}")
upstream_sha=$(git rev-parse refs/remotes/upstream/main)
echo "Upstream main: ${upstream_sha}"
echo "${mirror}: ${mirror_sha}"
echo "${target}: ${target_sha}"

# 1. Move the mirror to upstream, skipping CI, because the mirror has no private CI file.
if [ "$mirror_sha" = "$upstream_sha" ]; then
    echo "${mirror} already matches upstream."
elif git merge-base --is-ancestor "$mirror_sha" "$upstream_sha"; then
    guard
    git_private push -o ci.skip "$origin_url" "${upstream_sha}:refs/heads/${mirror}"
    echo "Fast-forwarded ${mirror} to ${upstream_sha}."
else
    echo "WARNING: ${mirror} (${mirror_sha}) is not an ancestor of upstream ${upstream_sha}."
    echo "WARNING: resetting the ${mirror} mirror to upstream with a lease on ${mirror_sha}. ${target} is never forced."
    guard
    git_private push -o ci.skip --force-with-lease="refs/heads/${mirror}:${mirror_sha}" \
        "$origin_url" "${upstream_sha}:refs/heads/${mirror}"
    echo "Reset ${mirror} from ${mirror_sha} to ${upstream_sha}."
fi

# 2. Bring upstream into the private branch: fast-forward when possible, else merge.
git checkout -B "$target" "$target_sha"
changed=false
if git merge-base --is-ancestor "$upstream_sha" HEAD; then
    echo "${target} already contains upstream ${upstream_sha}; nothing to merge."
elif git merge-base --is-ancestor HEAD "$upstream_sha"; then
    git merge --ff-only "$upstream_sha"
    echo "Fast-forwarded ${target} to ${upstream_sha}."
    changed=true
else
    echo "Merging upstream ${upstream_sha} into ${target}."
    if ! git merge -m "Merge upstream main into ${target}" "$upstream_sha"; then
        git diff --name-only --diff-filter=U | sed 's/^/  conflict: /'
        git merge --abort
        report_failure "merge conflict" "$upstream_sha"
        exit 1
    fi
    changed=true
fi

# 3. Check the result.
if ! run_ci; then
    if [ "$changed" = true ]; then
        report_failure "just ci failed after the merge" HEAD
    else
        echo "just ci failed on ${target} with nothing new from upstream." >&2
    fi
    exit 1
fi

# 4. Publish with a plain push; Git rejects it if the branch moved since the fetch.
if [ "$changed" = true ]; then
    guard
    git_private push "$origin_url" "HEAD:refs/heads/${target}"
    echo "Pushed ${target} (was ${target_sha}, now $(git rev-parse HEAD))."
fi
