# Relaunch Into the Configured Home Requirements

## Overview

These requirements cover a resume relaunch of an agent that runs from a folder other than its configured home, for a kind that files its sessions by the folder it started in.
[Relaunch Into the Configured Home](fleet-config.md#relaunch-into-the-configured-home) specifies how they are met.

## Requirements

Each requirement below carries the next free `R-FLEET` number, continuing the [Agent Fleet Coordination Requirements](agent-fleet-requirements.md).

### R-FLEET-184: Session Moves to the Configured Home

A resume relaunch of a running agent whose live folder differs from its configured home, for a kind that files sessions by start folder, SHALL stop the agent, confirm it is offline, move that session's files to where the kind files sessions for the home, and resume the session in the home.

Rationale: Without the move, the session stays filed under the old folder, and the agent's later starts from its home do not list it.

### R-FLEET-185: Session Move Refusals

The relaunch SHALL refuse with an `Error:` line that names the remedy, SHALL NOT start the agent, and SHALL NOT overwrite or delete any session file, when the agent is not offline after the exit, when the kind gives no session location the tool can move, when the session's files are not where the kind files them for the old folder, or when the home's location already holds a file or folder of that session.
A refusal after the exit SHALL record the session in the fleet event log, so a later relaunch can resume it.

### R-FLEET-186: Moved Resume Confirmed

After a resume that moved a session, the relaunch SHALL confirm that the started agent runs that session from the home, and SHALL report a start it cannot confirm as not resumed, never as a resume.

### R-FLEET-187: Session Scope per Kind

Each agent kind's data SHALL say whether the kind files sessions by start folder or in one store for every folder, and SHALL give the date and source of that finding, marking a finding not checked live as unverified.
