#!/usr/bin/env bash
# Link this repository's skills into the agent tools that read them.
#
# It also generates the agents from agent_sources/ into generated/ with
# .ci_scripts/generate_agents.py, the same code `just ci` runs, and links each
# generated Claude Code agent into ~/.claude/agents, the directory Claude Code
# reads user-level subagent definitions from. It links the global
# AGENTS.md into the tools that document a global
# instruction file of their own, installs the Claude Code and Cursor status
# line scripts and points each tool's settings at its script, and turns off
# agent commit and PR attribution in every tool that supports the setting;
# scripts/install_settings.py makes those settings changes.
# The last two steps can be skipped with --no-statusline and --no-attribution.
# Existing Hermes setups scan skills/ via skills.external_dirs; --no-hermes
# skips registration without replacing Hermes-owned skills or identity.
# Pi discovers skills from ~/.pi/agent/skills/ and reads ~/.pi/agent/AGENTS.md
# as a user-level instruction file; --no-pi skips both Pi steps.
#
# The generated Codex and Cursor agents are installed the same way as the
# Claude agents: one symlink per file in generated/codex/agents and
# generated/cursor/agents, into ~/.codex/agents and ~/.cursor/agents, whether or
# not the tool is installed, like the skill links. Without python3 the agent
# steps, external skills, and settings changes are skipped, and everything else
# is still installed. Hermes has no agent files, so each generated personality
# is set in its config through the hermes CLI. A personality this installer did
# not set, or one changed since it did, is replaced only with --force;
# ownership is recorded in
# ${XDG_STATE_HOME:-~/.local/state}/dotagents/install-state.json.
#
# Xorc reads ~/.agents itself: AGENTS.md as global instructions, skills/, and
# agent_sources/. A clone at ~/.agents needs nothing. For a clone anywhere else,
# when Xorc's configuration directory exists, the installer links AGENTS.md and
# each skill into ~/.agents one at a time, and agent_sources/ as a whole, so an
# agent added to the clone appears without reinstalling and a model Xorc saves
# with /model is written into the clone. AGENTS.override.md holds this
# repository's own rules and is never linked. --no-xorc skips the step.
#
# Skills are linked one directory at a time into a real skills directory that
# each tool owns. A tool can write its own skills next to ours (Claude Code
# syncs vendored ones into ~/.claude/skills), and a symlink to skills/ as a
# whole would land that content in this repository. An older install that
# linked skills/ as a whole is migrated to a real directory. A skills/ entry
# without a SKILL.md is not a skill and is never linked; it is reported, since
# it is usually content a tool wrote through that older link. A _-prefixed
# entry such as _lib is a shared library, neither linked nor reported. Links to skills
# that no longer exist are reported rather than removed.
#
# The agents are linked one file at a time for the same reason:
# ~/.claude/agents is usually a real directory that already holds agents
# Claude Code or the user put there, and a link_one on the directory
# itself would refuse to touch it and install nothing. Linking file by file
# cannot clean up after itself, so anything else found in that directory,
# including a link left dangling by a renamed agent, is reported rather than
# removed. An older install that linked agents/ as a whole is migrated to a real
# directory the same way skills are.
#
# External skills, listed in an untracked external-skills.yaml, and private
# skills, in private-skills/, are prepared before any skill is linked.
# scripts/external_skills.py plans them, and this script carries out the
# plan; without python3 the step is skipped. The rules, also for skills/ links
# that other tools manage, are in docs/specs/external-skills.md and
# docs/specs/private-forks.md.
#
# Existing paths are never replaced unless --force is given, and a symlink that
# already points at the right place is reported as already installed. A
# symlink that points elsewhere inside this repository, such as an agent
# linked from the agents/ directory of an older layout, is ours and is relinked.

set -euo pipefail

repo_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
skills_dir="${repo_root}/skills"
agents_file="${repo_root}/AGENTS.md"
generated_dir="${repo_root}/generated"
agents_dir="${generated_dir}/claude/agents"
agent_sources_dir="${repo_root}/agent_sources"
generator="${repo_root}/.ci_scripts/generate_agents.py"
claude_statusline_source="${repo_root}/claude/statusline-command.sh"
claude_statusline_link="${HOME}/.claude/statusline-command.sh"
claude_statusline_command="sh ~/.claude/statusline-command.sh"
cursor_statusline_source="${repo_root}/cursor/statusline-command.sh"
cursor_statusline_link="${HOME}/.cursor/statusline-command.sh"
cursor_statusline_command="${HOME}/.cursor/statusline-command.sh"

dry_run=0
force=0
no_statusline=0
no_attribution=0
no_hermes=0
no_codex_agents=0
no_cursor_agents=0
no_hermes_personalities=0
no_xorc=0
no_pi=0

# Targets that receive one symlink per agent file. Only Claude Code reads this
# file format today, so only its agents directory is linked.
per_agent_targets=(
    "${HOME}/.claude/agents"
)

# Targets that receive one symlink per skill directory.
per_skill_targets=(
    "${HOME}/.claude/skills"
    "${HOME}/.cursor/skills"
    "${HOME}/.gemini/config/skills"
    "${HOME}/.copilot/skills"
    "${HOME}/.codex/skills"
    "${HOME}/.grok/skills"
)
# Pi targets are conditionally prepended below when --no-pi is not passed.
per_skill_pi_target="${HOME}/.pi/agent/skills"

# Targets that receive a symlink to the global AGENTS.md instruction file.
# Each entry is the path that tool reads for user-level instructions. The Gemini
# entry uses that tool's own filename, which is what it reads by default.
instruction_targets=(
    "${HOME}/.claude/AGENTS.md"
    "${HOME}/.codex/AGENTS.md"
    "${HOME}/.cursor/rules/AGENTS.md"
    "${HOME}/.gemini/GEMINI.md"
    "${HOME}/.grok/AGENTS.md"
)
# Pi targets are conditionally prepended below when --no-pi is not passed.
instruction_pi_target="${HOME}/.pi/agent/AGENTS.md"

usage() {
    cat <<'USAGE'
Usage: install.sh [--dry-run] [--force] [--no-statusline]
                  [--no-attribution] [--no-hermes] [--no-codex-agents]
                  [--no-cursor-agents] [--no-hermes-personalities] [--no-xorc]
                  [--no-pi] [--help]

  --dry-run                  Print the changes that would be made and change nothing.
  --force                    Replace an existing symlink that points somewhere else, or a
                             Hermes personality this installer does not own.
  --no-statusline            Skip installing and configuring the Claude Code and Cursor status lines.
  --no-attribution           Skip turning off agent commit and PR attribution.
  --no-hermes                Skip both Hermes steps: skill registration and personalities.
  --no-codex-agents          Skip linking the generated Codex agents.
  --no-cursor-agents         Skip linking the generated Cursor agents.
  --no-hermes-personalities  Skip setting the generated Hermes personalities.
  --no-xorc                  Skip exposing a clone outside ~/.agents to Xorc.
  --no-pi                    Skip installing links for Pi (pi.dev).
  --help                     Show this message.
USAGE
}

while [ "$#" -gt 0 ]; do
    case "$1" in
        --dry-run) dry_run=1 ;;
        --force) force=1 ;;
        --no-statusline) no_statusline=1 ;;
        --no-attribution) no_attribution=1 ;;
        --no-hermes) no_hermes=1 ;;
        --no-codex-agents) no_codex_agents=1 ;;
        --no-cursor-agents) no_cursor_agents=1 ;;
        --no-hermes-personalities) no_hermes_personalities=1 ;;
        --no-xorc) no_xorc=1 ;;
        --no-pi) no_pi=1 ;;
        -h | --help)
            usage
            exit 0
            ;;
        *)
            echo "error: unknown argument '$1'" >&2
            usage >&2
            exit 2
            ;;
    esac
    shift
done

# Conditionally prepend Pi targets so the existing loops pick them up.
if [ "$no_pi" -eq 0 ]; then
    per_skill_targets=("${per_skill_pi_target}" "${per_skill_targets[@]}")
    instruction_targets=("${instruction_pi_target}" "${instruction_targets[@]}")
fi

run() {
    if [ "$dry_run" -eq 1 ]; then
        echo "  would run: $*"
    else
        "$@"
    fi
}

# report_extra_agents <source_dir> <target_dir> [extension]
# Report entries in the target that this repository did not just link, and
# remove nothing. A leftover from a renamed agent and an agent the user added
# deliberately look identical from here, so the choice is theirs to make.
report_extra_agents() {
    local source_dir="$1" target_dir="$2" extension="${3:-md}" entry name resolved
    local -a stale=() unmanaged=()

    [ -d "$target_dir" ] || return 0
    for entry in "$target_dir"/*."$extension"; do
        [ -e "$entry" ] || [ -L "$entry" ] || continue
        name="$(basename "$entry")"
        if [ -L "$entry" ] && [ ! -e "$entry" ]; then
            stale+=("${name} -> $(readlink "$entry")")
            continue
        fi
        resolved="$(readlink -f "$entry" 2>/dev/null || true)"
        case "$resolved" in
            "$source_dir"/*) continue ;;
        esac
        unmanaged+=("$name")
    done

    if [ "${#stale[@]}" -gt 0 ]; then
        echo "  note: broken link(s) in ${target_dir}, left in place for you to remove:" >&2
        for entry in "${stale[@]}"; do
            echo "    stale: ${entry}" >&2
        done
    fi
    if [ "${#unmanaged[@]}" -gt 0 ]; then
        echo "  note: agent(s) in ${target_dir} that this repository does not provide, left as they are:" >&2
        for entry in "${unmanaged[@]}"; do
            echo "    local: ${entry}" >&2
        done
    fi
}

# link_one <source> <link_path>
link_one() {
    local source="$1" link_path="$2" existing

    if [ "$(readlink -f "$link_path" 2>/dev/null || true)" = "$(readlink -f "$source")" ]; then
        echo "  ok: ${link_path} (already linked)"
        return 0
    fi

    if [ -e "$link_path" ] || [ -L "$link_path" ]; then
        if [ ! -L "$link_path" ]; then
            echo "  skip: ${link_path} exists and is not a symlink" >&2
            return 0
        fi
        existing="$(readlink "$link_path")"
        case "$existing" in
            "$repo_root"/*)
                echo "  relink: ${link_path} pointed at ${existing} in this repository"
                ;;
            *)
                if [ "$force" -eq 0 ]; then
                    echo "  skip: ${link_path} points at ${existing} (use --force to replace)" >&2
                    return 0
                fi
                ;;
        esac
        run rm -f "$link_path"
    fi

    [ -d "$(dirname "$link_path")" ] || run mkdir -p "$(dirname "$link_path")"
    run ln -sfn "$source" "$link_path"
    if [ "$dry_run" -eq 0 ]; then
        echo "  linked: ${link_path} -> ${source}"
    fi
}

# prepare_real_dir <target_dir> <source_dir>
# Make the target a real directory. A symlink to the matching source directory
# in this repository (skills/ or agents/) is the layout an older install
# created, so it is replaced without --force. A symlink anywhere else is the
# user's own and needs --force. Returns non-zero when the target must be left
# alone.
prepare_real_dir() {
    local target="$1" source="$2"

    if [ -L "$target" ]; then
        if [ "$(readlink -f "$target")" = "$(readlink -f "$source")" ]; then
            echo "  migrate: ${target} links the whole $(basename "$source") directory; replacing it with a real directory"
        elif case "$(readlink "$target")" in "$repo_root"/*) true ;; *) false ;; esac; then
            echo "  migrate: ${target} links $(readlink "$target") in this repository; replacing it with a real directory"
        elif [ "$force" -eq 1 ]; then
            echo "  migrate: ${target} points at $(readlink "$target"); replacing it with a real directory"
        else
            echo "  skip: ${target} points at $(readlink "$target") (use --force to replace)" >&2
            return 1
        fi
        run rm -f "$target"
    elif [ -e "$target" ] && [ ! -d "$target" ]; then
        echo "  skip: ${target} exists and is not a directory" >&2
        return 1
    fi
    [ -d "$target" ] || run mkdir -p "$target"
}

# Folders in skills/ that hold only stray files, such as .DS_Store, as the helper
# reports them. A removed copy leaves its stray files in such a folder.
leftover_names=()

# is_leftover <name>
is_leftover() {
    local name
    for name in ${leftover_names[@]+"${leftover_names[@]}"}; do
        [ "$name" != "$1" ] || return 0
    done
    return 1
}

# report_stale_skills <target_dir>
# Report links in the target that point into skills/ at a skill that no longer
# exists, and remove nothing.
report_stale_skills() {
    local target_dir="$1" entry
    local -a stale=()

    [ -d "$target_dir" ] || return 0
    for entry in "$target_dir"/*; do
        [ -L "$entry" ] || continue
        if [ -e "$entry" ] && { [ -e "${entry}/SKILL.md" ] || ! is_leftover "$(basename "$(readlink "$entry")")"; }; then
            continue
        fi
        case "$(readlink "$entry")" in
            "$skills_dir"/*) stale+=("$(basename "$entry") -> $(readlink "$entry")") ;;
        esac
    done

    if [ "${#stale[@]}" -gt 0 ]; then
        echo "  note: broken link(s) in ${target_dir}, left in place for you to remove:" >&2
        for entry in "${stale[@]}"; do
            echo "    stale: ${entry}" >&2
        done
    fi
}

# Names whose tool links point at a private folder or merged copy, and those targets.
override_names=()
override_targets=()

# Names of skills/ links that other tools manage, which are never linked into a tool.
skipped_names=()

# Tracked names whose private version has a problem in this run, and whether the
# helper planned private skills at all. Their existing private links are kept.
held_names=()
private_planned=0

# is_held <name>
is_held() {
    local name
    for name in ${held_names[@]+"${held_names[@]}"}; do
        [ "$name" != "$1" ] || return 0
    done
    return 1
}

# keep_private_link <name> <link_path>
# Succeed, and say so, when the link points at a private version of the skill
# that this run has no plan for.
keep_private_link() {
    local name="$1" link_path="$2" existing

    [ -L "$link_path" ] && [ -e "$link_path" ] || return 1
    [ "$private_planned" -eq 0 ] || is_held "$name" || return 1
    existing="$(readlink "$link_path")"
    case "$existing" in
        "$repo_root"/private-skills/* | "$repo_root"/.cache/private-skills/*) ;;
        *) return 1 ;;
    esac
    echo "  keep: ${link_path} -> ${existing} (the private version could not be checked)"
}

# is_skipped <name>
is_skipped() {
    local name
    for name in ${skipped_names[@]+"${skipped_names[@]}"}; do
        [ "$name" != "$1" ] || return 0
    done
    return 1
}

# skill_source <name>
# Print the folder each tool's link for a skill points at.
skill_source() {
    local index
    for index in ${override_names[@]+"${!override_names[@]}"}; do
        if [ "${override_names[$index]}" = "$1" ]; then
            printf '%s\n' "${override_targets[$index]}"
            return 0
        fi
    done
    printf '%s\n' "${skills_dir}/$1"
}

# link_skills <target_dir>
link_skills() {
    local target="$1" skill_path skill_name

    prepare_real_dir "$target" "$skills_dir" || return 0
    if [ "$dry_run" -eq 1 ] && [ -L "$target" ]; then
        echo "  would link each skill into ${target}"
        return 0
    fi
    for skill_path in "$skills_dir"/*/; do
        [ -f "${skill_path}SKILL.md" ] || continue
        skill_name="$(basename "$skill_path")"
        is_skipped "$skill_name" && continue
        keep_private_link "$skill_name" "${target}/${skill_name}" && continue
        link_one "$(skill_source "$skill_name")" "${target}/${skill_name}"
    done
    report_stale_skills "$target"
}

# report_non_skill_entries
# Report directories in skills/ that have no SKILL.md, and remove nothing.
# A directory whose name starts with _, such as the shared _lib, is not a skill
# and is not reported; skills reach it through their resolved path. A
# tool that wrote through a whole-directory link from an older install leaves
# its content here, and migrating the link does not move it back out. A folder
# with only stray files, such as .DS_Store, counts as empty and is not reported.
report_non_skill_entries() {
    local entry
    local -a extra=()

    for entry in "$skills_dir"/*/; do
        case "$(basename "$entry")" in _*) continue ;; esac
        is_skipped "$(basename "$entry")" && continue
        [ -f "${entry}SKILL.md" ] || is_leftover "$(basename "$entry")" ||
            extra+=("$(basename "$entry")")
    done

    if [ "${#extra[@]}" -gt 0 ]; then
        echo "  note: non-skill director(ies) in ${skills_dir}, left in place for you to remove:" >&2
        for entry in "${extra[@]}"; do
            echo "    extra: ${entry}" >&2
        done
    fi
}

# install_external_skills
# Carry out the plan scripts/external_skills.py prints; see the header. A failed
# action is a warning, not an abort, and the managed block then lists exactly the
# entries that are present afterwards, so a later install can retry or remove them.
install_external_skills() {
    local helper="${repo_root}/scripts/external_skills.py" plan status=0 action name value path
    local -a installed=() plan_args=(plan) block_args=()
    local unrecorded="could not record external skills in .git/info/exclude; git status may list them"

    echo "External skills:"
    if ! command -v python3 >/dev/null 2>&1; then
        echo "  skip: python3 not found; install Python 3 to install external skills"
        # Only the helper can tell whose a link is, so leave every link alone.
        for path in "$skills_dir"/*; do
            [ -L "$path" ] || continue
            echo "  warning: skipping skills/$(basename "$path"): a link python3 is needed to check" >&2
            skipped_names+=("$(basename "$path")")
        done
        return 0
    fi
    [ "$no_xorc" -eq 0 ] || plan_args+=(--no-xorc)
    if [ "$dry_run" -eq 1 ]; then block_args+=(--dry-run); else plan_args+=(--fetch --record); fi
    private_planned=1
    plan="$(python3 "$helper" --repo "$repo_root" "${plan_args[@]}")" || status=$?
    # 2 is a problem the plan describes; with any other failure there is no plan.
    case "$status" in 0 | 2) ;; *) private_planned=0 ;; esac
    while IFS=$'\t' read -r action name value; do
        path="${skills_dir}/${name}"
        case "$action" in
            warn) echo "  warning: ${name}" >&2 ;;
            note) echo "  note: ${name}" ;;
            error | problem) echo "  error: ${name}" >&2 ;;
            skip)
                echo "  warning: skipping skills/${name}: ${value}" >&2
                skipped_names+=("$name")
                ;;
            keep) echo "  ok: ${path} (linked by another tool)" ;;
            hold) held_names+=("$name") ;;
            unplanned) private_planned=0 ;;
            leftover) leftover_names+=("$name") ;;
            override | extend | cache-remove | lib-link | xorc-*)
                apply_private_action "$action" "$name" "$value"
                ;;
            ok)
                echo "  ok: ${path} (already linked)"
                installed+=("$name")
                ;;
            link | copy | remove)
                if [ "$dry_run" -eq 1 ]; then
                    case "$action" in
                        link) echo "  would link: ${path} -> ${value}" ;;
                        copy) echo "  would copy: ${value} -> ${path} (renamed)" ;;
                        remove) echo "  would remove: ${path} (no longer configured)" ;;
                    esac
                    [ "$action" = "remove" ] || installed+=("$name")
                    continue
                fi
                if apply_external_action "$action" "$name" "$value" "$path"; then
                    case "$action" in
                        link) echo "  linked: ${path} -> ${value}" ;;
                        copy) echo "  copied: ${value} -> ${path} (renamed)" ;;
                        remove) echo "  removed: ${path} (no longer configured)" ;;
                    esac
                else
                    echo "  warning: could not ${action} ${path}; continuing" >&2
                fi
                if [ -e "$path" ] || [ -L "$path" ]; then installed+=("$name"); fi
                ;;
        esac
    done <<< "$plan"

    if [ "$status" -ne 0 ]; then
        echo "  skip: external skills were not changed; fix the problems above and rerun" >&2
        python3 "$helper" --repo "$repo_root" refresh-block ${block_args[@]+"${block_args[@]}"} |
            while IFS= read -r line; do echo "  ${line}"; done || echo "  warning: ${unrecorded}" >&2
        return 0
    fi
    python3 "$helper" --repo "$repo_root" write-block ${block_args[@]+"${block_args[@]}"} -- \
        ${installed[@]+"${installed[@]}"} | while IFS= read -r line; do echo "  ${line}"; done ||
        echo "  warning: ${unrecorded}" >&2
}

# Xorc's native skills root, from the plan's xorc-dir line.
xorc_skills_dir=""

# apply_private_action ACTION NAME VALUE
# Carry out one private-skill line of the plan; see the header. A failed build
# leaves every link of the skill as it is, and a failed link is a warning.
apply_private_action() {
    local helper="${repo_root}/scripts/external_skills.py" action="$1" name="$2" value="$3"
    case "$action" in
        override)
            echo "  override: skills/${name} replaced by private-skills/${name}"
            override_names+=("$name")
            override_targets+=("$value")
            ;;
        extend)
            echo "  extend: skills/${name} extended by private-skills/${name}/SKILL.addendum.md"
            if [ "$dry_run" -eq 1 ]; then
                echo "  would build: ${value}"
            elif ! python3 "$helper" --repo "$repo_root" build -- "$name"; then
                echo "  warning: could not build ${value}; links for ${name} stay as they are" >&2
                held_names+=("$name")
                return 0
            fi
            override_names+=("$name")
            override_targets+=("$value")
            ;;
        cache-remove)
            if [ "$dry_run" -eq 1 ]; then
                echo "  would remove: ${value} (no longer extended)"
            elif python3 "$helper" --repo "$repo_root" remove-cache -- "$name"; then
                echo "  removed: ${value} (no longer extended)"
            fi
            ;;
        lib-link)
            if [ "$dry_run" -eq 1 ]; then
                echo "  would link: ${name} -> ${value}"
            elif rm -f "$name" && mkdir -p "$(dirname "$name")" && ln -s "$value" "$name"; then
                echo "  linked: ${name} -> ${value}"
            else
                echo "  warning: could not link ${name}; private skills that use skills/_lib may not run" >&2
            fi
            ;;
        xorc-dir) xorc_skills_dir="$name" ;;
        xorc-ok) echo "  ok: ${xorc_skills_dir}/${name} (already linked)" ;;
        xorc-remove)
            is_held "$name" && return 0
            if [ "$dry_run" -eq 1 ]; then
                echo "  would remove: ${xorc_skills_dir}/${name}"
            elif rm -f "${xorc_skills_dir}/${name}"; then
                echo "  removed: ${xorc_skills_dir}/${name}"
            fi
            ;;
        xorc-link)
            [ "$(skill_source "$name")" = "$value" ] || return 0
            if [ "$dry_run" -eq 1 ]; then
                echo "  would link: ${xorc_skills_dir}/${name} -> ${value}"
            elif mkdir -p "$xorc_skills_dir" && ln -s "$value" "${xorc_skills_dir}/${name}"; then
                echo "  linked: ${xorc_skills_dir}/${name} -> ${value}"
            else
                echo "  warning: could not link ${xorc_skills_dir}/${name}; continuing" >&2
            fi
            ;;
    esac
}

# apply_external_action ACTION NAME VALUE PATH
# Make one change from the plan; the helper copies and removes copies, so a
# removal never follows a link inside a copy.
apply_external_action() {
    local helper="${repo_root}/scripts/external_skills.py"
    case "$1" in
        link)
            # A removed copy can have left its stray files in the link's place.
            if [ -d "$4" ]; then python3 "$helper" --repo "$repo_root" make-way -- "$2" || return 1; fi
            ln -s "$3" "$4"
            ;;
        copy) python3 "$helper" --repo "$repo_root" copy -- "$2" "$3" ;;
        remove)
            if [ "$3" = "link" ]; then rm -f "$4"; else python3 "$helper" --repo "$repo_root" remove -- "$2"; fi
            ;;
    esac
}

echo "Source: ${skills_dir}"

install_external_skills

echo "Skill targets:"
for target in "${per_skill_targets[@]}"; do
    link_skills "$target"
done
report_non_skill_entries

# Generate the agents with the same code `just ci` runs. generated/ lives in
# this clone and is not installed anywhere by itself, so a dry run generates too.
agents_available=0
agents_skip=""
echo "Agent generation:"
if [ ! -d "$agent_sources_dir" ] || [ ! -f "$generator" ]; then
    agents_skip="no agent sources in ${agent_sources_dir}"
elif ! command -v python3 >/dev/null 2>&1; then
    agents_skip="python3 not found; install Python 3 to install the agents"
else
    python3 "$generator" --root "$repo_root" | while IFS= read -r line; do echo "  ${line}"; done
    agents_available=1
fi
[ -z "$agents_skip" ] || echo "  skip: ${agents_skip}"

# link_generated <label> <switch> <skipped> <source_dir> <target_dir> <extension>
# Link each generated file into a real directory the tool owns, one file at a
# time, and report what else is there.
link_generated() {
    local label="$1" switch="$2" skipped="$3" source_dir="$4" target="$5" extension="$6" path

    echo "${label}:"
    if [ -n "$switch" ] && [ "$skipped" -eq 1 ]; then
        echo "  skipped (${switch})."
        return 0
    fi
    if [ "$agents_available" -eq 0 ]; then
        echo "  skip: ${agents_skip}"
        return 0
    fi
    if ! compgen -G "${source_dir}/*.${extension}" >/dev/null; then
        echo "  skip: no generated files in ${source_dir}"
        report_extra_agents "$source_dir" "$target" "$extension"
        return 0
    fi
    prepare_real_dir "$target" "$source_dir" || return 0
    if [ "$dry_run" -eq 1 ] && [ -L "$target" ]; then
        echo "  would link each file into ${target}"
        return 0
    fi
    for path in "$source_dir"/*."$extension"; do
        link_one "$path" "${target}/$(basename "$path")"
    done
    report_extra_agents "$source_dir" "$target" "$extension"
}

for target in "${per_agent_targets[@]}"; do
    link_generated "Claude agents" "" 0 "$agents_dir" "$target" md
done
link_generated "Codex agents" --no-codex-agents "$no_codex_agents" \
    "${generated_dir}/codex/agents" "${HOME}/.codex/agents" toml
link_generated "Cursor agents" --no-cursor-agents "$no_cursor_agents" \
    "${generated_dir}/cursor/agents" "${HOME}/.cursor/agents" md

echo "Global instruction file:"
for target in "${instruction_targets[@]}"; do
    link_one "$agents_file" "$target"
done

# Xorc discovers ~/.agents only, so a clone elsewhere is linked there; see the
# header. Its configuration directory is found by the rule of xorc_config_dir in
# scripts/private_skills.py; with a relative XORC_ROOT, Xorc does not start.
agents_home="${HOME}/.agents"
case "${XDG_CONFIG_HOME:-}" in
    /*) xorc_config_dir="${XDG_CONFIG_HOME}/xorc" ;;
    *) xorc_config_dir="${HOME}/.config/xorc" ;;
esac
case "${XORC_ROOT:-}" in
    "") ;;
    /*) xorc_config_dir="${XORC_ROOT}/config" ;;
    *) xorc_config_dir="" ;;
esac
echo "Xorc:"
if [ "$no_xorc" -eq 1 ]; then
    echo "  skipped (--no-xorc)."
elif [ -z "$xorc_config_dir" ]; then
    echo "  skip: XORC_ROOT is not an absolute path: ${XORC_ROOT}"
elif [ "$(readlink -f "$agents_home" 2>/dev/null || true)" = "$(readlink -f "$repo_root")" ]; then
    echo "  ok: Xorc reads this clone at ${agents_home} directly"
elif [ ! -d "$xorc_config_dir" ]; then
    echo "  skip: Xorc configuration not found at ${xorc_config_dir}"
elif { [ -e "$agents_home" ] || [ -L "$agents_home" ]; } && [ ! -d "$agents_home" ]; then
    echo "  skip: ${agents_home} exists and is not a directory" >&2
else
    link_one "$agents_file" "${agents_home}/AGENTS.md"
    link_skills "${agents_home}/skills"
    if [ -d "$agent_sources_dir" ]; then
        link_one "$agent_sources_dir" "${agents_home}/agent_sources"
    fi
fi

if [ "$no_statusline" -eq 1 ]; then
    echo "Status line: skipped (--no-statusline)."
else
    echo "Status line:"
    link_one "$claude_statusline_source" "$claude_statusline_link"
    link_one "$cursor_statusline_source" "$cursor_statusline_link"
fi

# Pin CLI calls to the selected Hermes home rather than its sticky profile.
hermes_home="${HERMES_HOME-}"
hermes_home="${hermes_home#"${hermes_home%%[![:space:]]*}"}"
hermes_home="${hermes_home%"${hermes_home##*[![:space:]]}"}"
hermes_home="${hermes_home:-${HOME}/.hermes}"
hermes_enabled=0
hermes_personalities_enabled=0
hermes_command="$(type -P hermes || true)"
hermes_skip=""
if [ "$no_hermes" -eq 1 ]; then
    hermes_skip="skipped (--no-hermes)."
elif [ ! -f "$hermes_home/config.yaml" ]; then
    hermes_skip="skip: Hermes config not found at $hermes_home/config.yaml"
elif [ -z "$hermes_command" ]; then
    hermes_skip="skip: hermes command not found on PATH"
else
    hermes_enabled=1
fi
echo "Hermes skills:"
[ -z "$hermes_skip" ] || echo "  ${hermes_skip}"
if [ "$hermes_enabled" -eq 1 ]; then
    for name in ${override_names[@]+"${override_names[@]}"}; do
        echo "  notice: Hermes reads skills/ directly and will see the tracked ${name}, not the private version"
    done
fi
personalities_skip="skipped (--no-hermes-personalities)."
if [ -n "$hermes_skip" ]; then
    personalities_skip="$hermes_skip"
elif [ "$agents_available" -eq 0 ]; then
    personalities_skip="skip: ${agents_skip}"
fi
if [ "$hermes_enabled" -eq 1 ] && [ "$no_hermes_personalities" -eq 0 ] && [ "$agents_available" -eq 1 ]; then
    hermes_personalities_enabled=1
fi

if [ "$no_statusline" -eq 1 ] && [ "$no_attribution" -eq 1 ] && [ "$hermes_enabled" -eq 0 ]; then
    echo "Hermes personalities:"
    echo "  ${personalities_skip}"
    echo "Commit attribution: skipped (--no-attribution)."
elif ! command -v python3 >/dev/null 2>&1; then
    echo "Settings:"
    echo "  skip: python3 not found; install Python 3 to change the status line, attribution, and Hermes settings"
else
    # Keep all settings mutations in one process so each file is backed up once.
    settings_args=(
        --claude-statusline-command="$claude_statusline_command"
        --cursor-statusline-command="$cursor_statusline_command"
        --hermes-home="$hermes_home"
        --hermes-command="$hermes_command"
        --skills-dir="$skills_dir"
        --personalities-dir="${generated_dir}/hermes/personalities"
        --personalities-skip="$personalities_skip"
    )
    [ "$dry_run" -eq 0 ] || settings_args+=(--dry-run)
    [ "$force" -eq 0 ] || settings_args+=(--force)
    [ "$no_statusline" -eq 0 ] || settings_args+=(--no-statusline)
    [ "$no_attribution" -eq 0 ] || settings_args+=(--no-attribution)
    [ "$hermes_enabled" -eq 0 ] || settings_args+=(--hermes-skills)
    [ "$hermes_personalities_enabled" -eq 0 ] || settings_args+=(--personalities)
    python3 "${repo_root}/scripts/install_settings.py" "${settings_args[@]}"
fi

if [ "$dry_run" -eq 1 ]; then
    echo "Dry run: nothing was changed."
fi
