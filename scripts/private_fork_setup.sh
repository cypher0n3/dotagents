#!/usr/bin/env bash
# Set up the current clone as a private fork of dotagents; see
# docs/specs/private-forks.md, "Setup Command".
#
# Usage: private_fork_setup.sh [options] <private-remote-url>
#   --remote <name>         private remote name (default priv)
#   --branch <name>         private branch (default priv)
#   --public-remote <name>  public remote name (default origin)
#   --mirror <name>         mirror branch on the private remote (default main)
#   --public-url <url>      the public repository's HTTPS URL, when it cannot be
#                           derived from the public remote
#   --force                 replace a pre-push hook or a copied file that differs,
#                           saving the old one under ${TMPDIR:-/tmp}
#   --dry-run               print each action and change nothing
#
# Running it again changes nothing. It never commits, never pushes, never
# writes a tracked shared file, and fetches only from the private remote. It
# stops before any change when git runs this clone's hooks from another place.

set -euo pipefail

marker="dotagents private-fork pre-push hook"
script_dir=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
templates="$script_dir/../templates/private-fork"

private_remote=priv
private_branch=priv
public_remote=origin
public_url_option=
mirror=main
force=false
dry_run=false
url=

usage() {
    sed -n '4,14p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'
}

die() {
    echo "Error: $*" >&2
    exit 1
}

while [ "$#" -gt 0 ]; do
    case $1 in
        --remote | --branch | --public-remote | --public-url | --mirror)
            [ "$#" -ge 2 ] || die "$1 needs a value"
            case $1 in
                --remote) private_remote=$2 ;;
                --branch) private_branch=$2 ;;
                --public-remote) public_remote=$2 ;;
                --public-url) public_url_option=$2 ;;
                --mirror) mirror=$2 ;;
            esac
            shift 2
            continue
            ;;
        --force) force=true ;;
        --dry-run) dry_run=true ;;
        -h | --help)
            usage
            exit 0
            ;;
        -*)
            usage >&2
            die "unknown option $1"
            ;;
        *)
            [ -z "$url" ] || die "only one private remote URL may be given"
            url=$1
            ;;
    esac
    shift
done
[ -n "$url" ] || {
    usage >&2
    die "the private remote URL is required"
}

# run <description> <command...>: print and run, or only print under --dry-run.
run() {
    local description=$1
    shift
    if [ "$dry_run" = true ]; then
        echo "would: $description"
    else
        "$@"
        echo "$description"
    fi
}

# redact: copy standard input, without the user name and password of any URL in it.
redact() {
    sed 's#://[^/[:space:]]*@#://#g'
}

top=$(git rev-parse --show-toplevel) || die "run this inside a git clone"
cd "$top"

# https_url <url>: the credential-free HTTP(S) form of a public URL, or nothing
# when the mapping is not clear: an ssh alias or a local path, a port, or a path
# relative to a home directory says nothing certain about the HTTPS address.
https_url() {
    local host path pattern='^[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)+$'
    case $1 in
        http://* | https://*)
            printf '%s\n' "$1" | sed -E 's#^(https?://)[^/]*@#\1#'
            return
            ;;
        ssh://*)
            path=${1#ssh://}
            host=${path%%/*}
            path=${path#"$host"}
            path=${path#/}
            host=${host##*@}
            host=${host%:22}
            ;;
        *://* | /* | .*) return ;;
        *:*)
            host=${1%%:*}
            path=${1#*:}
            host=${host##*@}
            ;;
        *) return ;;
    esac
    [[ $host =~ $pattern ]] || return 0
    case $path in
        '' | /* | '~'*) return ;;
    esac
    printf 'https://%s/%s\n' "$host" "$path"
}

# backup <path>: copy a file about to be replaced out of the repository, and say where.
backup_dir=
backup() {
    if [ -z "$backup_dir" ]; then
        backup_dir=$(mktemp -d "${TMPDIR:-/tmp}/dotagents-private-fork-$(date -u +%Y%m%dT%H%M%SZ)-XXXXXX")
    fi
    local saved
    saved="$backup_dir/$(basename "$1")"
    cp -p "$1" "$saved"
    echo "saved the original $1 as $saved"
}

# 1. The public remote must exist, and its repository must have an HTTPS URL the
# sync job can fetch. The URL is rendered into files meant to be committed, so it
# carries no credentials.
public_url=$(git remote get-url "$public_remote" 2>/dev/null) ||
    die "the public remote '$public_remote' does not exist; pass --public-remote"
[ -n "$public_url" ] || die "the public remote '$public_remote' has no URL"
if [ -n "$public_url_option" ]; then
    case $public_url_option in
        https://?*) upstream_url=$(https_url "$public_url_option") ;;
        *) die "--public-url must be an https:// URL" ;;
    esac
else
    effective_url=$(git ls-remote --get-url "$public_remote")
    upstream_url=$(https_url "$effective_url")
    [ -n "$upstream_url" ] ||
        die "cannot derive an HTTPS URL for '$public_remote' from its URL; pass --public-url https://<host>/<path>"
    case $effective_url in
        http://* | https://*) ;;
        *) echo "Note: the sync job cannot fetch over ssh; using $upstream_url, derived from the '$public_remote' remote" ;;
    esac
fi

# The hook lets every push to the private remote's push URL through, so there must
# be exactly one, and it must not be the public repository's.
# Without a pushurl, git pushes to every url of the remote.
push_urls=$(git config --get-all "remote.$private_remote.pushurl" || true)
effective_push_urls=${push_urls:-$(git config --get-all "remote.$private_remote.url" || true)}
[ "$(printf '%s\n' "$effective_push_urls" | wc -l)" -eq 1 ] ||
    die "the remote '$private_remote' has more than one push URL; keep only the private one"

# comparable <url>: one spelling for the ways to write a URL. Without a clear HTTPS
# form, only a local path and the end of the URL are normalized.
comparable() {
    local url=$1 mapped
    case $url in
        file://*) url=${url#file://} ;;
        *://* | /*) ;;
        *:/*) url="${url%%:/*}:${url#*:/}" ;;
    esac
    mapped=$(https_url "$url" | tr '[:upper:]' '[:lower:]' |
        sed -E 's#^http:#https:#; s#^(https://[^/]*):443(/|$)#\1\2#')
    printf '%s\n' "${mapped:-$url}" | sed -E 's#/+$##; s#/?\.git$##'
}

# check_not_public <url>: fail when url is, in any spelling, the public
# repository, the public remote's URL, or one of its push URLs.
check_not_public() {
    local public private
    private=$(comparable "$1")
    while IFS= read -r public; do
        [ "$private" != "$(comparable "$public")" ] || die "the private remote pushes to the public repository; give the URL of a private one"
    done <<<"$upstream_url
$public_url
$(git remote get-url --push --all "$public_remote")"
}

check_not_public "$url"
check_not_public "$(git ls-remote --get-url "$url")"
[ -z "$push_urls" ] || check_not_public "$push_urls"

# The hook must go into this clone alone. A shared core.hooksPath would guard, and
# block, every other repository that uses it; one in the work tree vanishes with a checkout.
# real_path <path>: path with symbolic links resolved, even when its end does not exist yet.
real_path() {
    local path=$1 rest=
    while [ ! -d "$path" ]; do
        rest="/$(basename "$path")$rest"
        path=$(dirname "$path")
    done
    printf '%s%s\n' "$(cd "$path" && pwd -P)" "$rest"
}
hooks_dir=$(git rev-parse --git-path hooks)
git_dir=$(real_path "$(git rev-parse --git-common-dir)")
case "$(real_path "$hooks_dir")/" in
    */../*) own_hooks=false ;;
    "$git_dir"/*) own_hooks=true ;;
    *) own_hooks=false ;;
esac
if [ "$own_hooks" = false ]; then
    cat >&2 <<HOOKS
Error: git runs this clone's hooks from $hooks_dir, outside its own $git_dir.
That is usually core.hooksPath. Setup changed nothing. To chain it:
1. Give this clone its own hooks: git config --local core.hooksPath '$git_dir/hooks'
2. Run this command again, which installs the pre-push hook there.
3. Git then runs no hook from $hooks_dir in this clone. For each one you still
   want, add $git_dir/hooks/<name> that runs the shared <name> with the same
   arguments and input. Merge a shared pre-push into the installed one by hand.
HOOKS
    exit 1
fi

# 2. The private remote, added or repointed, and fetched.
shown_url=$(printf '%s' "$url" | redact)
if current=$(git remote get-url "$private_remote" 2>/dev/null); then
    if [ "$current" != "$url" ]; then
        run "repointed remote $private_remote at $shown_url" git remote set-url "$private_remote" "$url"
    fi
else
    run "added remote $private_remote: $shown_url" git remote add "$private_remote" "$url"
fi
if [ "$dry_run" = true ]; then
    echo "would: fetch $private_remote"
else
    fetched=true
    fetch_output=$(git fetch --quiet "$private_remote" 2>&1) || fetched=false
    [ -z "$fetch_output" ] || printf '%s\n' "$fetch_output" | redact >&2
    [ "$fetched" = true ] || die "fetching $private_remote failed"
fi

# 3. The local private branch, tracking the private remote's branch. Tracking is
# written as config, so it also works before the remote branch exists.
if ! git show-ref --verify --quiet "refs/heads/$private_branch"; then
    start=HEAD
    for ref in "refs/remotes/$private_remote/$private_branch" "refs/remotes/$public_remote/main"; do
        if git show-ref --verify --quiet "$ref"; then
            start=$ref
            break
        fi
    done
    run "created branch $private_branch from $start" git branch --quiet --no-track "$private_branch" "$start"
fi

# 4. Configuration keys and branch settings.
set_config() {
    local key=$1 value=$2
    if [ "$(git config --get "$key" || true)" != "$value" ]; then
        run "set $key=$(printf '%s' "$value" | redact)" git config "$key" "$value"
    fi
}
set_config "branch.$private_branch.remote" "$private_remote"
set_config "branch.$private_branch.merge" "refs/heads/$private_branch"
set_config "branch.$private_branch.pushRemote" "$private_remote"
set_config "branch.$private_branch.rebase" false
set_config dotagents.privateFork.remote "$private_remote"
set_config dotagents.privateFork.branch "$private_branch"
# The URL git passes to the hook, after insteadOf and pushInsteadOf rules.
if [ "$dry_run" = true ]; then
    echo "would: record the push URL of $private_remote for the hook"
else
    private_url=$(git remote get-url --push --all "$private_remote")
    check_not_public "$private_url"
    set_config dotagents.privateFork.privateUrl "$private_url"
fi
# The hook keeps the public main it fetched in this ref; one from another URL proves nothing.
if [ "$(git config --get dotagents.privateFork.publicUrl || true)" != "$upstream_url" ] &&
    git show-ref --verify --quiet refs/dotagents/public-main; then
    run "dropped the public main fetched from the earlier public URL" git update-ref -d refs/dotagents/public-main
fi
set_config dotagents.privateFork.publicUrl "$upstream_url"
set_config dotagents.privateFork.mirror "$mirror"

# The host kind the local sync runner opens a conflict request on; a value set by hand is kept.
provider_for() {
    local host=
    case $1 in
        *://*)
            host=${1#*://}
            host=${host#*@}
            host=${host%%[/:]*}
            ;;
        *@*:*)
            host=${1#*@}
            host=${host%%:*}
            ;;
    esac
    host=$(printf '%s' "$host" | tr '[:upper:]' '[:lower:]')
    case $host in
        github.com) echo github ;;
        *gitlab*) echo gitlab ;;
        *) echo none ;;
    esac
}
provider=$(git config --get dotagents.privateFork.provider || true)
if [ -z "$provider" ]; then
    provider=$(provider_for "${private_url:-$url}")
    set_config dotagents.privateFork.provider "$provider"
    if [ "$provider" = none ]; then
        echo "note: the private host is neither GitHub nor GitLab, so the local sync runner cannot open a request;" \
            "set dotagents.privateFork.provider to github or gitlab by hand if it is one"
    fi
fi

# 5. The pre-push hook, a copy in the clone's hooks directory.
hook="$hooks_dir/pre-push"
install_hook() {
    mkdir -p "$hooks_dir"
    # Never write through a link to a hook someone shares.
    rm -f "$hook"
    cp "$templates/hooks/pre-push" "$hook"
    chmod +x "$hook"
}
if ! cmp -s "$templates/hooks/pre-push" "$hook"; then
    if [ -e "$hook" ] && ! grep -q "$marker" "$hook"; then
        [ "$force" = true ] || die "$hook exists and was not installed by setup; merge it by hand or rerun with --force"
        run "replacing the hook at $hook" backup "$hook"
    fi
    run "installed the pre-push hook at $hook" install_hook
fi

# 6. The templates, rendered into the working tree.
render() {
    local text
    text=$(cat "$1")
    text=${text//"{{UPSTREAM_URL}}"/"$upstream_url"}
    text=${text//"{{PUBLIC_REMOTE}}"/"$public_remote"}
    text=${text//"{{PRIVATE_REMOTE}}"/"$private_remote"}
    text=${text//"{{PRIVATE_BRANCH}}"/"$private_branch"}
    text=${text//"{{MIRROR_BRANCH}}"/"$mirror"}
    printf '%s\n' "$text"
}

# place <rendered-file> <dest>: write a rendered template, saving any file it replaces.
place() {
    [ ! -e "$2" ] || backup "$2"
    mkdir -p "$(dirname "$2")"
    cp -p "$1" "$2"
}

rendered=$(mktemp -d)
trap 'rm -rf "$rendered"' EXIT
# copy_template <template> <dest>: render template and place it at dest, unless
# dest already matches, or differs and --force was not given.
copy_template() {
    local source=$1 dest=$2 tmp
    tmp="$rendered/$(basename "$dest")"
    render "$templates/$source" >"$tmp"
    if [ -x "$templates/$source" ]; then
        chmod +x "$tmp"
    fi
    if cmp -s "$tmp" "$dest"; then
        return 0
    fi
    if [ -e "$dest" ] && [ "$force" != true ]; then
        echo "warning: $dest differs from its template; left alone (rerun with --force to replace it)" >&2
        return 0
    fi
    run "wrote $dest" place "$tmp" "$dest"
}
copy_template PRIVATE.md.tmpl PRIVATE.md
copy_template gitlab/private-ci.yml.tmpl .private-fork/private-ci.yml
copy_template guard-public-push.sh .private-fork/guard-public-push.sh
if [ "$provider" = github ]; then
    copy_template github/private-fork-sync.yml.tmpl .github/workflows/private-fork-sync.yml
fi

cat <<NEXT
Next steps, not done by setup:
- Check that this is your private repository; the hook lets every push to it through:
  $(printf '%s' "${private_url:-$url}" | redact)
- Switch to $private_branch, review the copied files, and commit them there.
- Fill the private remote; the sync needs both branches to exist:
  - the mirror, after git fetch $public_remote: git push $private_remote refs/remotes/$public_remote/main:refs/heads/$mirror
  - the private branch: git push $private_remote $private_branch
- Create private skills with: just private-skill-new <name>
- Choose how the sync runs:
  - on GitLab CI: point the pipeline-file setting at .private-fork/private-ci.yml,
    add a schedule on $private_branch, set SYNC_GIT_NAME and SYNC_GIT_EMAIL, and
    allow the job token to push to the private project;
  - on GitHub Actions: make $private_branch the default branch, add the SYNC_TOKEN
    secret (a fine-grained token for this repository with Contents, Pull requests,
    and Workflows write) and the SYNC_GIT_NAME and SYNC_GIT_EMAIL variables, and
    commit .github/workflows/private-fork-sync.yml, or delete it to sync locally;
  - on this machine, with your own git credentials: just private-fork-sync install
- Protect $mirror (maintainers push, no merges, force push for the sync identity
  only: the CI job, or you for the local runner) and $private_branch (maintainers
  push and merge, no force push); leave upstream-sync/* unprotected.
- Keep $public_remote fetch-only: git remote set-url --push $public_remote DISABLED
NEXT
