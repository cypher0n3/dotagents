"""The safe-send checks: target resolution, agent state, and the empty-input proof from the visible screen.

references/safe-send.md, Checks and Send Tiers, describes what each check refuses.
"""

from __future__ import annotations

import functools
import json
import os
import re
import sys
import unicodedata
from pathlib import Path
from typing import Any

from . import fleet_config
from .errors import SendError
from .exit_codes import (
    EXIT_BLOCKED,
    EXIT_BUSY,
    EXIT_HERDR_ERROR,
    EXIT_INVALID_INPUT,
    EXIT_NOT_IN_HERDR,
    EXIT_TARGET_ERROR,
    EXIT_USAGE_ERROR,
    EXIT_WORKING_REFUSED,
)
from .runner import HerdrError, HerdrRunner, list_agents, list_workspaces
from .address import FleetSelection, local_fleet, qualify

_PROFILES_PATH = Path(__file__).parent.parent.parent / "assets" / "tui-profiles.json"


def check_herdr_env() -> None:
    """Check HERDR_ENV=1 is set."""
    if os.environ.get("HERDR_ENV") != "1":
        raise SendError(EXIT_NOT_IN_HERDR, "Not running inside Herdr (HERDR_ENV != 1)")


def _build_agent_list(agents: list[dict[str, Any]]) -> list[tuple[str, str, str]]:
    """Build list of (pane_id, name, kind) tuples from agent data."""
    result = []
    named = {}
    for agent in agents:
        pane_id = agent.get("pane_id")
        if not pane_id:
            continue
        name = agent.get("name") or ""
        previous = named.setdefault(name.casefold(), name)
        if previous != name:
            raise SendError(EXIT_INVALID_INPUT, f"agent names differ only in case: {previous} and {name}")
        # herdr reports the TUI in "agent"; agent_session.kind is the session id type ("id").
        agent_session = agent.get("agent_session") or {}
        kind = agent.get("agent") or agent_session.get("agent") or ""
        result.append((pane_id, name, kind))
    return result


def _find_matching_agents(
    agent_list: list[tuple[str, str, str]],
    target: str,
) -> list[tuple[str, str, str]]:
    """Find agents matching target by pane_id or name."""
    return [
        (pane_id, name, kind)
        for pane_id, name, kind in agent_list
        if pane_id == target or (name and name.casefold() == target.casefold())
    ]


def _validate_resolved_target(
    pane_id: str,
    agent_kind: str,
    expect_kind: str | None,
    own_pane: str | None,
) -> None:
    """Validate resolved target against constraints."""
    if pane_id == own_pane:
        raise SendError(EXIT_TARGET_ERROR, "Cannot send to own pane")

    if expect_kind and agent_kind != expect_kind:
        raise SendError(
            EXIT_TARGET_ERROR,
            f"Expected kind '{expect_kind}' but target is '{agent_kind}'",
        )


def _fleet_address(runner, target: str, own_pane: str | None, fleet: FleetSelection, dry_run: bool) -> None:
    """Refuse lane addresses before native delivery and prepare known peers' inboxes."""
    if ":" in target:
        return
    try:
        config = fleet.config
        if config.work_root is not None and config.entries:
            name, separator, fleet = target.partition("@")
            configured = local_fleet(runner, config, own_pane) if separator else None
            if separator and (configured is None or configured.casefold() != fleet.casefold()):
                return
            name = config.message_agent(name)
            config.ensure_inbox(name, dry_run=dry_run)
    except fleet_config.FleetConfigError as error:
        raise SendError(EXIT_INVALID_INPUT, str(error)) from error


def resolve_target(
    runner: HerdrRunner,
    target: str,
    expect_kind: str | None,
    own_pane: str | None,
    *, dry_run: bool = False,
    fleet: FleetSelection | None = None,
) -> tuple[str, str, str]:
    """Resolve target to pane ID, name, and agent kind; fleet is the command's selection, else a new one."""
    selection = fleet or FleetSelection()
    if "@" not in target:
        _fleet_address(runner, target, own_pane, selection, dry_run)  # rejects a bare lane name before Herdr I/O
    everyone = list_agents(runner)
    listed, labels = _listed_workspaces(runner, target, selection)
    _refuse_duplicate(everyone, listed, target)
    bare, agents = target, everyone
    if "@" in target:
        bare, agents = qualify(runner, target, everyone, selection)
        _fleet_address(runner, target, own_pane, selection, dry_run)
    if "@" not in target:
        agents = _prefer_listed(agents, listed, labels, bare)
    if not agents:
        if "@" in target:
            raise SendError(EXIT_TARGET_ERROR, f"Target '{target}' not found", "target_missing")
        raise SendError(EXIT_TARGET_ERROR, "No agents found")

    agent_list = _build_agent_list(agents)
    candidates = _find_matching_agents(agent_list, bare)

    if not candidates:
        raise SendError(EXIT_TARGET_ERROR, f"Target '{target}' not found", "target_missing")

    if len(candidates) > 1:
        raise SendError(
            EXIT_TARGET_ERROR,
            f"Target '{target}' matches {len(candidates)} agents; be more specific",
        )

    pane_id, name, agent_kind = candidates[0]
    _validate_resolved_target(pane_id, agent_kind, expect_kind, own_pane)

    return pane_id, name, agent_kind


def _listed_workspaces(runner, target: str, fleet: FleetSelection) -> tuple[dict[str, str], dict[str, str]]:
    """Return the fleet's listed workspaces by ID and every workspace's label by ID; none without a `workspaces` list.

    A pane ID, or an address to another fleet, is not looked up by the fleet's list.
    """
    if ":" in target:
        return {}, {}
    try:
        config = fleet.config
    except fleet_config.FleetConfigError as error:
        raise SendError(EXIT_INVALID_INPUT, str(error)) from error
    label = target.partition("@")[2]
    if not config.workspaces or (label and label.casefold() != str(config.fleet or config.fleet_name).casefold()):
        return {}, {}
    rows = list_workspaces(runner)
    listed, _ = fleet_config.resolve_labels(config.workspaces, rows)
    return listed, {fleet_config.workspace_id(row): str(row.get("label") or "") for row in rows}


def _refuse_duplicate(agents: list[dict], listed: dict[str, str], target: str) -> None:
    """Refuse with a usage error naming the workspaces when the target name has two seats in the listed ones."""
    name = target.partition("@")[0]
    try:
        fleet_config.refuse_duplicate(agents, listed, name)
    except fleet_config.DuplicateSeatError as error:
        raise SendError(EXIT_USAGE_ERROR, str(error)) from error
    inside = [seat for seat in agents if _named_in(seat, name, listed)]
    if len(inside) > 1:
        raise SendError(EXIT_USAGE_ERROR, f"agent {name} has {len(inside)} seats in workspace "
                                          f"{listed[fleet_config.workspace_of(inside[0])]}; rename one")


def _named_in(seat: dict, name: str, listed: dict[str, str]) -> bool:
    """Return whether the seat carries the name, ignoring case, in one of the listed workspaces."""
    return str(seat.get("name") or "").casefold() == name.casefold() and fleet_config.workspace_of(seat) in listed


def _prefer_listed(agents: list[dict], listed: dict[str, str], labels: dict[str, str], name: str) -> list[dict]:
    """Keep the one seat named in a listed workspace over namesakes elsewhere, noting each one passed over."""
    inside = [seat for seat in agents if _named_in(seat, name, listed)]
    passed = [seat for seat in agents if str(seat.get("name") or "").casefold() == name.casefold()
              and seat not in inside]
    if not inside or not passed:
        return agents
    places = [f"{seat['name']} in {labels.get(fleet_config.workspace_of(seat)) or fleet_config.workspace_of(seat)}"
              for seat in passed]
    print(f"Note: sent to {inside[0]['name']} in {listed[fleet_config.workspace_of(inside[0])]}; "
          f"passed over {', '.join(places)}", file=sys.stderr)
    return [seat for seat in agents if seat not in passed]


def get_agent_snapshot(runner: HerdrRunner, pane_id: str) -> dict[str, Any]:
    """Get agent snapshot via herdr agent get."""
    try:
        result = runner.run(["agent", "get", pane_id])
    except HerdrError as e:
        raise SendError(EXIT_HERDR_ERROR, f"Failed to get agent state: {e.message}") from e

    agent = result.get("result", {}).get("agent", {})
    if not agent:
        raise SendError(EXIT_HERDR_ERROR, "No agent data returned")

    if "state_change_seq" not in agent:
        raise SendError(EXIT_WORKING_REFUSED, "Agent missing state_change_seq field; refusing send", "missing_field")

    if "agent_status" not in agent:
        raise SendError(EXIT_WORKING_REFUSED, "Agent missing agent_status field; refusing send", "missing_field")

    return agent


def check_not_blocked(agent: dict[str, Any], runner: HerdrRunner, pane_id: str) -> None:
    """Check agent is not blocked."""
    status = agent.get("agent_status")

    if status == "blocked":
        try:
            dialog = runner.read_text(["agent", "read", pane_id, "--source", "recent-unwrapped", "--lines", "50"])
        except HerdrError:
            dialog = "(dialog unavailable)"

        raise SendError(
            EXIT_BLOCKED,
            f"Agent is blocked (approval or question dialog showing):\n{dialog}",
            "blocked",
        )


def check_state_allowed(agent: dict[str, Any], disable_working: bool) -> None:
    """Check agent state is allowed for send."""
    status = agent.get("agent_status")

    if status == "unknown":
        raise SendError(EXIT_WORKING_REFUSED, "Agent state is unknown; refusing send", "unknown_state")

    # herdr omits interactive_ready for some live panes; only an explicit false refuses.
    # The visible-screen check still has to prove the input box is empty.
    if agent.get("interactive_ready") is False:
        raise SendError(EXIT_WORKING_REFUSED, "Agent is not interactive_ready; refusing send", "not_interactive_ready")

    if status == "working" and disable_working:
        raise SendError(
            EXIT_WORKING_REFUSED,
            "Agent is working and --disable-working is set; refusing send (by default the agent queues it)",
            "working",
        )


def verify_state_unchanged(agent: dict[str, Any], expected_seq: int) -> None:
    """Verify state_change_seq has not changed since checks."""
    current_seq = agent.get("state_change_seq")

    if current_seq != expected_seq:
        raise SendError(
            EXIT_BUSY,
            f"Agent state changed during checks (seq {expected_seq} -> {current_seq}); refusing send",
            "state_changed",
        )


@functools.cache
def load_profiles() -> dict[str, Any]:
    """Load TUI profiles from assets once."""
    with open(_PROFILES_PATH, encoding="utf-8") as f:
        return json.load(f)


def load_tui_profile(agent_kind: str, tui_override: str | None) -> dict[str, Any]:
    """Return the profile named by tui_override, else by agent_kind; refuse as no_profile when there is none."""
    profiles = load_profiles()

    tui_name = tui_override if tui_override else agent_kind
    profile = profiles.get(tui_name)

    if not profile:
        raise SendError(
            EXIT_BUSY,
            f"No TUI profile for '{tui_name}'; cannot verify input is empty (fail closed)",
            "no_profile",
        )

    return profile


def read_visible_screen(runner: HerdrRunner, pane_id: str, profile: dict[str, Any] | None = None) -> list[str]:
    """Read the visible screen as plain lines; a profile with faint_is_suggestion reads styles to drop it."""
    argv = ["pane", "read", pane_id, "--source", "visible"]
    if profile and profile.get("faint_is_suggestion"):
        argv.append("--ansi")
    try:
        output = runner.read_text(argv)
    except HerdrError as e:
        raise SendError(EXIT_HERDR_ERROR, f"Failed to read pane: {e.message}") from e

    return screen_lines(output, profile)


_ESCAPE = re.compile(r"\x1b(?:\[([0-9;:?]*)([@-~])|\][^\x07\x1b]*(?:\x07|\x1b\\)|[@-Z\\-_])")


def _faint_after(params: str, faint: bool) -> bool:
    """Return the faint state after one SGR sequence, skipping the arguments of extended colors."""
    codes = params.replace(":", ";").split(";")
    i = 0
    while i < len(codes):
        code = codes[i] or "0"
        if code in ("38", "48", "58"):
            i += 5 if codes[i + 1:i + 2] == ["2"] else 3
            continue
        if code in ("0", "22"):
            faint = False
        elif code == "2":
            faint = True
        i += 1
    return faint


def screen_lines(text: str, profile: dict[str, Any] | None) -> list[str]:
    """Return a screen read as plain lines: escapes removed, and faint text too when the profile marks it.

    Claude Code draws a suggested prompt in faint text (SGR 2) inside an empty input box; it is not input.
    Plain text passes through unchanged.
    """
    drop_faint = bool(profile and profile.get("faint_is_suggestion"))
    faint = False
    lines = []
    for line in text.splitlines():
        kept, pos = [], 0
        for match in _ESCAPE.finditer(line):
            if not (drop_faint and faint):
                kept.append(line[pos:match.start()])
            if match.group(2) == "m":
                faint = _faint_after(match.group(1), faint)
            pos = match.end()
        if not (drop_faint and faint):
            kept.append(line[pos:])
        lines.append("".join(kept))
    return lines


FRAME_WIDTH_SLACK = 5


def _width(line: str) -> int:
    """Return the terminal columns line fills, counting wide characters as two and ignoring trailing spaces."""
    return sum(2 if unicodedata.east_asian_width(char) in "WF" else 1 for char in line.rstrip())


def find_input_frame(lines: list[str], frame_rule_regex: str) -> list[str]:
    """Return the lines between the last two rule lines, the framed input box.

    A TUI draws both edges of its box across the pane. A top edge wider than the bottom one, or more than
    FRAME_WIDTH_SLACK columns narrower (room for a titled edge), is text pasted into the box, and the box is
    refused rather than read from the wrong line.
    """
    frame_rule = re.compile(frame_rule_regex)
    rule_indices = [i for i, line in enumerate(lines) if frame_rule.match(line)]
    framed = len(rule_indices) >= 2 and 0 <= (
        _width(lines[rule_indices[-1]]) - _width(lines[rule_indices[-2]])) <= FRAME_WIDTH_SLACK
    input_lines = lines[rule_indices[-2] + 1:rule_indices[-1]] if framed else []

    if not input_lines:
        raise SendError(
            EXIT_BUSY,
            "No input frame found in visible screen (pane scrolled or unrecognized TUI); refusing send",
            "no_input_frame",
        )

    return input_lines


def find_prompt_region(lines: list[str], prompt_regex: str) -> list[str]:
    """Find the last prompt row and every line below it, for TUIs without a framed input box."""
    prompt = re.compile(prompt_regex)
    prompt_indices = [i for i, line in enumerate(lines) if prompt.match(line)]

    if not prompt_indices:
        raise SendError(
            EXIT_BUSY,
            "No input prompt found in visible screen (pane scrolled or unrecognized TUI); refusing send",
            "no_prompt_row",
        )

    return lines[prompt_indices[-1]:]


def _is_chrome(line: str, chrome_patterns: list[re.Pattern[str]]) -> bool:
    """True when the line is blank or matches one of the profile's known empty shapes."""
    return not line.strip() or any(pat.match(line) for pat in chrome_patterns)


def _footer_model(region: list[str], end: int, footer: dict[str, str]) -> int | None:
    """Return the index of the footer's model line ending the region at end, joining its wrapped tail if any."""
    model, model_line = end - 1, region[end - 1]
    if end > 2 and re.match(footer["wrap"], region[end - 1]):
        model, model_line = end - 2, region[end - 2].rstrip() + " " + region[end - 1].strip()
    return model if model >= 2 and re.match(footer["model"], model_line) else None


def _strip_footer(region: list[str], profile: dict[str, Any]) -> list[str]:
    """Drop the profile's trailing footer block and the trailing blank lines below it.

    The block, from the top: an optional status row, the model line, an optional wrapped tail of the model
    line, and an optional shortcuts line. It counts only as the last lines of the region, at least two lines
    below the prompt row and below a blank line, so a footer-shaped line anywhere else, such as directly under
    the prompt row, stays unknown.
    """
    footer = profile.get("footer")
    if not footer:
        return region
    end = len(region)
    while end > 1 and not region[end - 1].strip():
        end -= 1
    if "shortcuts" in footer and end > 1 and re.match(footer["shortcuts"], region[end - 1]):
        end -= 1
    start = _footer_model(region, end, footer) if end > 1 else None
    if start is None:
        return region
    if "status" in footer and re.match(footer["status"], region[start - 1]):
        start -= 1
    return region[:start] if start >= 2 and not region[start - 1].strip() else region


# The shared frame rule shape (references/safe-send.md, Checks): a line that begins and ends with rule characters,
# holding a run of at least 20; anything may sit between its ends.
RULE_SHAPE = r"^(?=.*[─━]{20})[─━].*[─━]\s*$"


def input_region(lines: list[str], profile: dict[str, Any]) -> list[str]:
    """Return the input region of a visible screen: the framed box, or the last prompt row and all below it."""
    if "prompt_regex" in profile:
        return find_prompt_region(lines, profile["prompt_regex"])
    return find_input_frame(lines, profile.get("frame_rule_regex", RULE_SHAPE))


def unknown_lines(region: list[str], profile: dict[str, Any]) -> list[str]:
    """Return the region's lines that are neither blank, known chrome, nor the profile's trailing footer."""
    chrome_patterns = [re.compile(p) for p in profile["idle_chrome_patterns"]]
    return [line for line in _strip_footer(region, profile) if not _is_chrome(line, chrome_patterns)]


def is_reflow_tail(unknown: list[str], profile: dict[str, Any]) -> bool:
    """True when the unknown lines are only the profile's reflow_tail split over two or more rows.

    Cursor redraws its follow-up line for a moment after a width change, leaving 'ctrl+c to st' and 'op' on
    rows of their own; such a screen is unverified, never empty and never a draft.
    """
    tail = profile.get("reflow_tail")
    parts = [line.strip() for line in unknown]
    return bool(tail) and len(parts) > 1 and all(parts) and "".join(parts).replace(" ", "") == tail.replace(" ", "")


def check_lines_empty(lines: list[str], profile: dict[str, Any]) -> None:
    """Reject unsafe submit chrome, then check that the input region holds only known empty shapes.

    For a prompt-row profile, an unknown line directly below an empty prompt row, before the first known
    chrome or blank line, is a typed continuation line and is reported as typed_text. An empty prompt row
    whose only unknown lines sit below known chrome or a blank line is reported as unrecognized_chrome
    (the profile does not know this status bar). Any other unknown line is typed_text.
    """
    if any(re.match(pattern, line) for pattern in profile.get("unsafe_submit_patterns", []) for line in lines):
        raise SendError(
            EXIT_BUSY,
            "The screen shows queued input or a send-now action; refusing Enter to avoid interrupting the turn",
            "unsafe_submit",
        )
    input_lines = input_region(lines, profile)
    unknown = unknown_lines(input_lines, profile)
    if not unknown and ("prompt_regex" in profile or len(input_lines) == 1):
        return
    chrome_patterns = [re.compile(p) for p in profile["idle_chrome_patterns"]]
    prompt_row_empty = "prompt_regex" in profile and all(
        _is_chrome(line, chrome_patterns) for line in input_lines[:2])
    if prompt_row_empty:
        raise SendError(
            EXIT_BUSY,
            f"Prompt row is empty but the profile does not recognize: {unknown[0].strip()}; refusing send",
            "unrecognized_chrome",
        )
    raise SendError(
        EXIT_BUSY,
        "Input box contains unsubmitted text; refusing send to avoid fusing with operator input",
        "typed_text",
    )


# Visible signs that a pane is working, holding queued input, or showing a dialog. The raw tier
# (tier 3) refuses on any of them, since it cannot prove the input box is empty.
RAW_DANGER_PATTERNS = [
    re.compile(p, re.IGNORECASE)
    for p in (
        r"esc to interrupt",
        r"ctrl\+c to stop",
        r"messages to be submitted",
        r"queued messages?",
        r"\bworking\.\.\.",
        r"do you want to",
        r"\(y/n\)",
        r"trust (this|the) (workspace|folder|files)",
        r"workspace trust",
    )
]


def check_raw_screen(lines: list[str], tui_name: str) -> None:
    """Refuse a raw send when the screen shows typed text the profile can identify, or a danger sign."""
    profile = load_profiles().get(tui_name)
    if profile:
        try:
            check_lines_empty(lines, profile)
        except SendError as e:
            if e.reason in ("typed_text", "unsafe_submit"):
                raise
    for line in lines:
        if any(pat.search(line) for pat in RAW_DANGER_PATTERNS):
            raise SendError(
                EXIT_BUSY,
                f"Raw fallback refused: the screen shows a busy or dialog sign: {line.strip()}",
                "raw_unsafe",
            )


def check_raw_state(agent: dict[str, Any]) -> None:
    """Refuse a raw send to a detected agent that is working, unclassified, or not ready."""
    status = agent.get("agent_status")
    if status in ("working", "unknown") or agent.get("interactive_ready") is False:
        raise SendError(
            EXIT_WORKING_REFUSED,
            f"Raw fallback refused: agent status is {status} (interactive_ready "
            f"{agent.get('interactive_ready')}); the raw tier sends only to an idle agent",
            "working" if status == "working" else "unknown_state",
        )
