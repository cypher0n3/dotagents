# Fleet Setup Check Requirements

## Overview

These requirements define the fleet setup check and its one question-driven setup flow.
[Fleet Setup Check](fleet-setup-check.md) specifies their mechanisms.

## Requirements

These requirements say what the setup check and the setup flow must do.

### R-SETUP-001: Read-Only Check

The system SHALL provide a setup check that reports, as YAML, what is present, missing, or wrong in the local system's fleet setup.
It SHALL change nothing, except the safe automatic fixes that other requirements allow, each reported with a note.

### R-SETUP-002: Full Coverage

The check SHALL cover herdr, the agent command line tools, the agent names and roles, the fleet configuration and where it lives, the work root layout, agent homes and instruction files, inboxes, the task board, the decision log, the work log root and its time zone, the fleet monitor daemon and its units, the meta repository when there is one, and the envoy.

### R-SETUP-003: Setup Steps

Everything the check finds missing or wrong, and cannot fix safely, SHALL be listed as a setup step with what it is, why it matters, and a suggested question with lettered options and a recommendation.

### R-SETUP-004: Error Summary

The check SHALL end its output with the summary line of Reporting Every Error, SHALL gather every finding before reporting, and SHALL exit nonzero while any finding remains.

### R-SETUP-005: Check Drives the Setup Session

An agent using the skill SHALL run the check during its first kickoff, and, when findings remain, SHALL explain the setup to the user and ask one question at a time with lettered options and a recommendation, then set the system up from the answers, and rerun the check until it is clean.

### R-SETUP-006: One Setup Flow

First-time setup of a fleet, including the meta repository questions and the envoy question, SHALL be one flow, defined once.

### R-SETUP-007: Agent Names Are Asked

First-time setup SHALL ask the user what to name their agents and what role each has, including the captain and the envoy, one question at a time with a suggested default, and SHALL say in plain friendly words why unique names help.
Each name question SHALL say the name is the operator's choice and the suggestion only a default, so an agent asks it and never accepts the suggestion on the operator's behalf.
Peers of a worker lane SHALL keep the lane folders of the peer agents proposal.
The check SHALL accept an admiral acting as captain when no agent is the captain, as [Armada](armada-requirements.md) allows, and SHALL name the seat that fills the captain role; with neither, it SHALL name both options.

The check SHALL report a policy captain that has no entry in the agents map as [R-FLEET-222](agent-fleet-requirements.md#r-fleet-222-policy-captain-names-match-the-agents-map) requires.

### R-SETUP-008: Skills Checkout Sync

Fleet setup SHALL ask the operator whether and how to keep the skills checkout current with its upstream or private fork, and SHALL record the answer.
Before its own scheduled job is installed, the check SHALL list existing user scheduler jobs whose names contain `dotagents` and that `install` did not write, and SHALL ask whether to replace them, so the host does not run two syncs.
The scheduled job SHALL rerun the checkout's own install after every successful pull, SHALL skip the install and fail when the pull fails, and SHALL fail naming the install when the install fails.
The scheduled job SHALL leave a checkout with local changes, tracked or untracked, or on a branch other than its target's, untouched, and SHALL fail naming the reason and the fix.
After a scheduled run whose pull moved the checkout and whose install succeeded, the job SHALL send one notice to the admiral and to every captain of each fleet configured on the host, naming the commit range, the commit subjects, and the skills and docs touched, and asking them to review the updates and tell their fleets what matters; it SHALL send none when nothing changed.
A failed scheduled run SHALL send a short failure notice to the admiral only.
The `--at` time SHALL accept `9:30` and `0930` as `09:30`, with a Note.
A captain's kickoff under the `kickoff` answer SHALL sync the same way, with the same guard and notices, except that it SHALL rerun the install only when its pull moved the checkout.

### R-SETUP-009: Skills Checkout Sync Target

The skills checkout sync SHALL follow the private fork setting when one is set, else the upstream of a checked-out branch other than `main`, else upstream `main`.
When it follows a branch's upstream, it SHALL say so in a `Note:` line that names how to make that target explicit.
When it falls back to upstream `main` while another branch is checked out, its behind count SHALL warn that the count may not reflect that branch, and a refused pull SHALL name both switching to `main` and the private fork setting as remedies.
The behind count SHALL always name the ref it compared against.

### R-SETUP-010: Seats Scoped to the Fleet

On a herdr server that several fleets share, the check SHALL list as this fleet's only the unconfigured seats in the fleet's resolved workspaces, and SHALL count the seats in other workspaces in one line instead of attributing them to the fleet.
When no workspace is resolved, the check SHALL group the seats by workspace and ask, as a setup step, which workspace is this fleet's.

### R-SETUP-011: Daemon Boot Order

On a host with systemd, the check SHALL report an ordering cycle among the installed fleet monitor and herdr user units as a failure that names the unit and the fix, and SHALL report the check as not applicable where systemd is not available.

### R-SETUP-012: Declined Fleet Monitor

The check SHALL NOT report a fleet monitor that is missing or not running while the fleet configuration records that the operator declined it, and SHALL ask again once the record is removed.
