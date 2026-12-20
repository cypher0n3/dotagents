#!/usr/bin/env bash
# Bring the public repository into a private fork; see the Sync Algorithm and
# Sync Runners sections of docs/specs/private-forks.md.
#
# Usage:
#   private_fork_sync.sh --runner gitlab
#   private_fork_sync.sh --runner github
#   private_fork_sync.sh --runner local [run|install|uninstall|status] [--at HH:MM] [--dry-run]
#
# Two branches take part:
# - the mirror is an exact copy of public main and moves by fast-forward, or
#   by a reset leased on the fetched mirror when upstream rewrote its history;
# - the private branch is the mirror plus the private commits, takes upstream
#   by fast-forward or by a merge commit, and is only pushed plainly, so Git
#   refuses the push if someone pushed during the run.
#
# A merge conflict leaves the private branch alone: the public commit goes to
# an upstream-sync/<date>-<sha> branch with a request into the private branch,
# and the run fails. The sync runs no checks of its own; the private branch's
# pipeline checks a synced commit after it lands.
#
# The gitlab runner works in the job's clone and pushes with CI_JOB_TOKEN
# through a credential helper that reads the variable when git asks, so the
# token never appears in a URL, the git config, or the log. The github runner
# does the same with a user's personal access token from the SYNC_TOKEN secret,
# because GITHUB_TOKEN cannot push a change to .github/workflows/. The local runner
# works in its own clone under the cache folder and pushes with the git
# credentials the user already has. Do not add `set -x` to this script.

set -euo pipefail

script_dir=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
script_path="$script_dir/$(basename "${BASH_SOURCE[0]}")"
repo_root=$(cd "$script_dir/.." && pwd)
guard_script="$repo_root/templates/private-fork/guard-public-push.sh"
templates="$repo_root/templates/private-fork/schedule"
default_at=07:30

usage() {
    sed -n '5,8p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//' >&2
    exit 2
}

die() {
    echo "Error: $*" >&2
    exit 1
}

# ---------------------------------------------------------------- arguments

runner=
command=
at=
dry_run=false
while [ $# -gt 0 ]; do
    case $1 in
        --runner)
            [ $# -ge 2 ] || usage
            runner=$2
            shift 2
            ;;
        --at)
            [ $# -ge 2 ] || usage
            at=$2
            shift 2
            ;;
        --dry-run)
            dry_run=true
            shift
            ;;
        run | install | uninstall | status)
            [ -z "$command" ] || usage
            command=$1
            shift
            ;;
        *) usage ;;
    esac
done
case $runner in
    gitlab | github)
        if [ -n "$command" ] || [ -n "$at" ] || [ "$dry_run" != false ]; then
            die "--runner $runner takes no command or options"
        fi
        ;;
    local) command=${command:-run} ;;
    *) usage ;;
esac

# ------------------------------------------------------- shared sync steps
#
# Each runner sets: target, mirror, upstream_url, origin_url, provider, and
# request_note, and defines git_private and gh_private (git and gh with the
# runner's credentials).

# Fail unless every push URL in this clone is the private one. The gitlab
# runner passes no URL, so the guard derives it from the CI variables.
guard() {
    if [ "$runner" = gitlab ]; then
        bash "$guard_script" .
    else
        bash "$guard_script" . "$origin_url"
    fi
}

# report_conflict <upstream-sha>: push the conflicting public commit to its own
# branch and open a request for it. Each upstream commit gets one branch; a
# later run that hits the same commit finds it and opens no second request.
report_conflict() {
    local upstream_sha=$1 short branch existing title description
    short=$(git rev-parse --short=12 "$upstream_sha")
    existing=$(git_private ls-remote --heads "$origin_url" "refs/heads/upstream-sync/*-${short}")
    if [ -n "$existing" ]; then
        echo "A sync branch for upstream ${short} already exists; not opening another request."
        echo "$existing" | awk '{print "  " $2}'
        return 0
    fi
    branch="upstream-sync/$(date -u +%F)-${short}"
    title="Upstream sync $(date -u +%F): merge conflict"
    description="The scheduled merge of upstream main (${short}) into ${target} conflicts, so ${target} was not changed. ${request_note} Fix the merge locally as PRIVATE.md describes, push ${target}, then close this request."
    guard
    case $provider in
        gitlab)
            git_private push \
                -o ci.skip \
                -o merge_request.create \
                -o "merge_request.target=${target}" \
                -o "merge_request.title=${title}" \
                -o "merge_request.description=${description}" \
                -o merge_request.remove_source_branch \
                "$origin_url" "${upstream_sha}:refs/heads/${branch}"
            echo "Pushed ${branch} and opened a merge request into ${target}."
            ;;
        github)
            git_private push "$origin_url" "${upstream_sha}:refs/heads/${branch}"
            if command -v gh >/dev/null &&
                gh_private pr create --base "$target" --head "$branch" --title "$title" --body "$description"; then
                echo "Pushed ${branch} and opened a pull request into ${target}."
            else
                echo "Pushed ${branch}; gh could not open the pull request, so open one into ${target} by hand."
            fi
            ;;
        *)
            git_private push "$origin_url" "${upstream_sha}:refs/heads/${branch}"
            echo "Pushed ${branch}; open a request from it into ${target} by hand."
            ;;
    esac
}

sync_steps() {
    local target_sha mirror_sha upstream_sha
    # The ci.skip push option means something only to GitLab.
    local skip=()
    if [ "$provider" = gitlab ]; then
        skip=(-o ci.skip)
    fi

    if [ "$target" = "$mirror" ]; then
        die "${mirror} is the upstream mirror; sync the private branch instead."
    fi

    # The public repository is fetch-only. Recreate the remote so its push URL is always disabled.
    git remote remove upstream >/dev/null 2>&1 || true
    git remote add upstream "$upstream_url"
    git remote set-url --push upstream DISABLED
    git remote set-url --push origin "$origin_url"
    guard

    git_private fetch --quiet --no-tags "$origin_url" \
        "+refs/heads/${target}:refs/remotes/origin/${target}" \
        "+refs/heads/${mirror}:refs/remotes/origin/${mirror}"
    git fetch --quiet --no-tags upstream "+refs/heads/main:refs/remotes/upstream/main"

    target_sha=$(git rev-parse "refs/remotes/origin/${target}")
    mirror_sha=$(git rev-parse "refs/remotes/origin/${mirror}")
    upstream_sha=$(git rev-parse refs/remotes/upstream/main)
    echo "Upstream main: ${upstream_sha}"
    echo "${mirror}: ${mirror_sha}"
    echo "${target}: ${target_sha}"

    # 1. Move the mirror to upstream.
    if [ "$mirror_sha" = "$upstream_sha" ]; then
        echo "${mirror} already matches upstream."
    elif git merge-base --is-ancestor "$mirror_sha" "$upstream_sha"; then
        guard
        git_private push ${skip[@]+"${skip[@]}"} "$origin_url" "${upstream_sha}:refs/heads/${mirror}"
        echo "Fast-forwarded ${mirror} to ${upstream_sha}."
    else
        echo "WARNING: ${mirror} (${mirror_sha}) is not an ancestor of upstream ${upstream_sha}."
        echo "WARNING: resetting the ${mirror} mirror to upstream with a lease on ${mirror_sha}. ${target} is never forced."
        guard
        git_private push ${skip[@]+"${skip[@]}"} --force-with-lease="refs/heads/${mirror}:${mirror_sha}" \
            "$origin_url" "${upstream_sha}:refs/heads/${mirror}"
        echo "Reset ${mirror} from ${mirror_sha} to ${upstream_sha}."
    fi

    # 2. Bring upstream into the private branch: fast-forward when possible, else merge.
    git checkout --quiet --force -B "$target" "$target_sha"
    if git merge-base --is-ancestor "$upstream_sha" HEAD; then
        echo "${target} already contains upstream ${upstream_sha}; nothing to merge."
        return 0
    elif git merge-base --is-ancestor HEAD "$upstream_sha"; then
        git merge --quiet --ff-only "$upstream_sha"
        echo "Fast-forwarded ${target} to ${upstream_sha}."
    else
        echo "Merging upstream ${upstream_sha} into ${target}."
        if ! git merge --quiet -m "Merge upstream main into ${target}" "$upstream_sha"; then
            git diff --name-only --diff-filter=U | sed 's/^/  conflict: /'
            git merge --abort
            report_conflict "$upstream_sha"
            return 1
        fi
    fi

    # 3. Publish with a plain push; Git rejects it if the branch moved since the fetch.
    guard
    git_private push "$origin_url" "HEAD:refs/heads/${target}"
    echo "Pushed ${target} (was ${target_sha}, now $(git rev-parse HEAD))."
}

# ------------------------------------------------------------ gitlab runner

if [ "$runner" = gitlab ]; then
    target=${CI_COMMIT_BRANCH:?CI_COMMIT_BRANCH is not set; run this from a branch pipeline}
    mirror=${SYNC_MIRROR_BRANCH:-main}
    upstream_url=${UPSTREAM_URL:?UPSTREAM_URL must name the public repository}
    origin_url="${CI_SERVER_URL:?}/${CI_PROJECT_PATH:?}.git"
    sync_name=${SYNC_GIT_NAME:?SYNC_GIT_NAME must name the sync committer}
    sync_email=${SYNC_GIT_EMAIL:?SYNC_GIT_EMAIL must give the sync committer email}
    provider=gitlab
    request_note="Job log: ${CI_JOB_URL:-unknown}."

    # The escaped dollar sign keeps the helper literal; git expands CI_JOB_TOKEN
    # only when it runs the helper.
    git_private() {
        git -c credential.helper= \
            -c "credential.helper=!f() { echo username=gitlab-ci-token; echo \"password=\${CI_JOB_TOKEN}\"; }; f" \
            "$@"
    }

    export GIT_AUTHOR_NAME=$sync_name GIT_COMMITTER_NAME=$sync_name
    export GIT_AUTHOR_EMAIL=$sync_email GIT_COMMITTER_EMAIL=$sync_email
    git config user.name "$sync_name"
    git config user.email "$sync_email"
    sync_steps
    exit
fi

# ------------------------------------------------------------ github runner

if [ "$runner" = github ]; then
    target=${GITHUB_REF_NAME:?GITHUB_REF_NAME is not set; run this from a workflow on a branch}
    mirror=${SYNC_MIRROR_BRANCH:-main}
    upstream_url=${UPSTREAM_URL:?UPSTREAM_URL must name the public repository}
    origin_url="${GITHUB_SERVER_URL:?}/${GITHUB_REPOSITORY:?}.git"
    sync_name=${SYNC_GIT_NAME:?SYNC_GIT_NAME must name the sync committer}
    sync_email=${SYNC_GIT_EMAIL:?SYNC_GIT_EMAIL must give the sync committer email}
    [ -n "${SYNC_TOKEN:-}" ] ||
        die "the SYNC_TOKEN repository secret is empty; set it to a fine-grained personal access token with Contents, Pull requests, and Workflows write access to this repository"
    provider=github
    request_note="Workflow run: ${GITHUB_SERVER_URL}/${GITHUB_REPOSITORY}/actions/runs/${GITHUB_RUN_ID:-unknown}."

    # As for gitlab, git expands SYNC_TOKEN only when it runs the helper.
    git_private() {
        git -c credential.helper= \
            -c "credential.helper=!f() { echo username=x-access-token; echo \"password=\${SYNC_TOKEN}\"; }; f" \
            "$@"
    }
    gh_private() {
        GH_TOKEN=$SYNC_TOKEN GH_REPO=$GITHUB_REPOSITORY gh "$@"
    }

    export GIT_AUTHOR_NAME=$sync_name GIT_COMMITTER_NAME=$sync_name
    export GIT_AUTHOR_EMAIL=$sync_email GIT_COMMITTER_EMAIL=$sync_email
    git config user.name "$sync_name"
    git config user.email "$sync_email"
    sync_steps
    exit
fi

# ------------------------------------------------------------- local runner

system=$(uname -s)
lock=
lock_taken=false
log_hint="its log"

# A scheduled run reports a failure on the desktop; a run from a terminal
# reports it there. macOS 26 drops notifications from osascript, so macOS gets
# an alert, which closes itself after an hour. The alert runs detached so the
# run exits at once; the launchd agent sets AbandonProcessGroup so it stays up.
notify() {
    [ "${DOTAGENTS_PRIVATE_FORK_SYNC_SCHEDULED:-}" = 1 ] || return 0
    local message="The private fork sync failed; see ${log_hint}."
    if [ "$system" = Darwin ] && command -v osascript >/dev/null; then
        nohup osascript -e "display alert \"dotagents\" message \"$message\" giving up after 3600" >/dev/null 2>&1 &
    elif command -v notify-send >/dev/null; then
        notify-send --urgency critical dotagents "$message" >/dev/null 2>&1 || true
    fi
}

# Set before the first configuration read, so a run that fails on a missing
# key notifies too. Only a lock this run took is removed.
on_exit() {
    local status=$?
    [ "$lock_taken" = false ] || rm -rf "$lock"
    [ "$status" -eq 0 ] || notify
    exit "$status"
}
trap on_exit EXIT

# config <key>: a required dotagents.privateFork key, or fail naming it.
config() {
    git -C "$repo_root" config --get "dotagents.privateFork.$1" ||
        die "dotagents.privateFork.$1 is not set in $repo_root; run just private-fork-setup"
}

# Some Linux systems ship hostnamectl but no hostname command.
host_name() {
    if command -v hostname >/dev/null; then
        hostname
    elif command -v hostnamectl >/dev/null; then
        hostnamectl hostname
    else
        uname -n
    fi
}

# sha1sum on Linux, shasum on macOS.
sha1() {
    if command -v sha1sum >/dev/null; then
        printf '%s' "$1" | sha1sum | cut -c1-40
    else
        printf '%s' "$1" | shasum -a 1 | cut -c1-40
    fi
}

target=$(config branch)
origin_url=$(config privateUrl)
upstream_url=$(config publicUrl)
mirror=$(git -C "$repo_root" config --get dotagents.privateFork.mirror || echo main)
provider=$(git -C "$repo_root" config --get dotagents.privateFork.provider || echo none)
case $provider in
    github | gitlab | none) ;;
    *) die "dotagents.privateFork.provider is '$provider'; use github, gitlab, or none" ;;
esac
# One work clone, lock, schedule, and log per fork, named by its private URL.
fork_id=$(sha1 "$origin_url" | cut -c1-12)
work="${XDG_CACHE_HOME:-$HOME/.cache}/dotagents/private-fork-sync/$fork_id"
lock="$work.lock"
label="com.dotagents.private-fork-sync.$fork_id"
unit="dotagents-private-fork-sync-$fork_id"
log_file="$HOME/Library/Logs/dotagents-private-fork-sync.$fork_id.log"

if [ "$system" = Darwin ]; then
    log_hint=$log_file
else
    log_hint="journalctl --user -u ${unit}"
fi
request_note="Run by the local runner on $(host_name); log: ${log_hint}."

# The local runner pushes with whatever credentials git already has.
git_private() {
    git "$@"
}
gh_private() {
    gh "$@"
}

# launchd appends to the log and never rotates it, so each run keeps its tail.
trim_log() {
    local kept
    [ "$system" = Darwin ] && [ -f "$log_file" ] || return 0
    kept=$(tail -n 1000 "$log_file") || return 0
    printf '%s\n' "$kept" >"$log_file"
}

take_lock() {
    local holder
    mkdir -p "$(dirname "$lock")"
    if ! mkdir "$lock" 2>/dev/null; then
        holder=$(cat "$lock/pid" 2>/dev/null || true)
        if [ -n "$holder" ] && kill -0 "$holder" 2>/dev/null; then
            echo "Another sync (process $holder) is running for this fork; it will finish the work."
            exit 0
        fi
        echo "warning: removing the stale lock $lock" >&2
        rm -rf "$lock"
        mkdir "$lock"
    fi
    lock_taken=true
    echo $$ >"$lock/pid"
}

prepare_work_clone() {
    if [ -e "$work" ] && ! git -C "$work" rev-parse --git-dir >/dev/null 2>&1; then
        echo "warning: $work is not a usable clone; cloning again" >&2
        rm -rf "$work"
    fi
    if [ ! -e "$work" ]; then
        mkdir -p "$(dirname "$work")"
        git clone --quiet --no-checkout --origin origin "$origin_url" "$work"
    fi
    git -C "$work" remote set-url origin "$origin_url"
}

dry_run_sync() {
    local upstream_sha mirror_sha target_sha
    upstream_sha=$(git ls-remote "$upstream_url" refs/heads/main | cut -f1)
    mirror_sha=$(git ls-remote "$origin_url" "refs/heads/${mirror}" | cut -f1)
    target_sha=$(git ls-remote "$origin_url" "refs/heads/${target}" | cut -f1)
    echo "would: sync in $work"
    echo "upstream main: ${upstream_sha:-missing}; ${mirror}: ${mirror_sha:-missing}; ${target}: ${target_sha:-missing}"
    if [ "$mirror_sha" = "$upstream_sha" ]; then
        echo "would: leave ${mirror} as it is"
    else
        echo "would: move ${mirror} to ${upstream_sha}"
    fi
    echo "would: bring ${upstream_sha} into ${target} by fast-forward or merge, unless it is already there"
}

run_sync() {
    if [ "$dry_run" = true ]; then
        dry_run_sync
        return 0
    fi
    trim_log
    echo "== $(date '+%Y-%m-%d %H:%M:%S') sync ${target} from ${upstream_url}"
    take_lock
    prepare_work_clone
    cd "$work"
    sync_steps
}

# The run time: --at, then the environment variable, then the default.
resolve_at() {
    local value=$at source=--at
    if [ -z "$value" ]; then
        value=${DOTAGENTS_PRIVATE_FORK_SYNC_AT:-}
        source=DOTAGENTS_PRIVATE_FORK_SYNC_AT
    fi
    if [ -z "$value" ]; then
        value=$default_at
        source=default
    fi
    [[ $value =~ ^([01][0-9]|2[0-3]):[0-5][0-9]$ ]] ||
        die "the run time '$value' from $source is not a 24-hour HH:MM time"
    printf '%s\n' "$value"
}

render() {
    local text hour=$2 minute=$3
    text=$(cat "$1")
    text=${text//"{{LABEL}}"/"$label"}
    text=${text//"{{SCRIPT}}"/"$script_path"}
    text=${text//"{{PATH}}"/"$PATH"}
    text=${text//"{{HOUR}}"/"$hour"}
    text=${text//"{{MINUTE}}"/"$minute"}
    text=${text//"{{LOG}}"/"$log_file"}
    printf '%s\n' "$text"
}

scheduler_files() {
    case $system in
        Darwin) echo "$HOME/Library/LaunchAgents/$label.plist" ;;
        Linux)
            local dir="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"
            echo "$dir/$unit.service"
            echo "$dir/$unit.timer"
            ;;
    esac
}

install_job() {
    local time hour minute file
    case $system in
        Darwin | Linux) ;;
        *) die "scheduling is not supported on $system; schedule 'just private-fork-sync run' by hand" ;;
    esac
    time=$(resolve_at)
    hour=$((10#${time%%:*}))
    minute=$((10#${time##*:}))
    if [ "$dry_run" = true ]; then
        scheduler_files | sed 's/^/would: write /'
        echo "would: run $(basename "${BASH_SOURCE[0]}") daily at $time"
        return 0
    fi
    while IFS= read -r file; do
        mkdir -p "$(dirname "$file")"
        case $file in
            *.plist) render "$templates/launchd.plist.tmpl" "$hour" "$minute" >"$file" ;;
            *.service) render "$templates/systemd.service.tmpl" "$hour" "$minute" >"$file" ;;
            *.timer) render "$templates/systemd.timer.tmpl" "$(printf '%02d' "$hour")" "$(printf '%02d' "$minute")" >"$file" ;;
        esac
        echo "wrote $file"
    done < <(scheduler_files)
    if [ "$system" = Darwin ]; then
        mkdir -p "$(dirname "$log_file")"
        launchctl bootout "gui/$(id -u)/$label" >/dev/null 2>&1 || true
        launchctl bootstrap "gui/$(id -u)" "$(scheduler_files)"
    else
        systemctl --user daemon-reload
        systemctl --user enable --now "$unit.timer"
    fi
    echo "Installed the private fork sync, daily at $time."
}

uninstall_job() {
    local file
    if [ "$dry_run" = true ]; then
        scheduler_files | sed 's/^/would: remove /'
        return 0
    fi
    case $system in
        Darwin) launchctl bootout "gui/$(id -u)/$label" >/dev/null 2>&1 || true ;;
        Linux) systemctl --user disable --now "$unit.timer" >/dev/null 2>&1 || true ;;
    esac
    while IFS= read -r file; do
        if [ -e "$file" ]; then
            rm -f "$file"
            echo "removed $file"
        fi
    done < <(scheduler_files)
    [ "$system" != Linux ] || systemctl --user daemon-reload >/dev/null 2>&1 || true
    echo "The private fork sync is not scheduled."
}

show_status() {
    local file installed=false
    while IFS= read -r file; do
        [ ! -e "$file" ] || installed=true
    done < <(scheduler_files)
    if [ "$installed" = false ]; then
        echo "The private fork sync is not scheduled."
        return 0
    fi
    scheduler_files | sed 's/^/scheduled by: /'
    if [ "$system" = Darwin ]; then
        local hour minute
        hour=$(sed -n '/<key>Hour<\/key>/{n;s/[^0-9]//gp;}' "$(scheduler_files)")
        minute=$(sed -n '/<key>Minute<\/key>/{n;s/[^0-9]//gp;}' "$(scheduler_files)")
        printf 'daily at %02d:%02d\n' "$hour" "$minute"
        [ ! -f "$log_file" ] || tail -n 20 "$log_file"
    else
        local timer
        timer=$(scheduler_files | tail -n 1)
        if [ -f "$timer" ]; then
            grep '^OnCalendar=' "$timer"
        else
            echo "The timer is missing, so the sync never runs; run just private-fork-sync install again."
        fi
        journalctl --user -u "$unit.service" -n 20 --no-pager 2>/dev/null || true
    fi
}

case $command in
    run) run_sync ;;
    install) install_job ;;
    uninstall) uninstall_job ;;
    status) show_status ;;
esac
