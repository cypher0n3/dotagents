# Relaunch Into the Configured Home Requirements

## Overview

These requirements cover a resume relaunch of an agent that runs from a folder other than its configured home, for a kind that files its sessions by the folder it started in.
They also cover what every relaunch of a running agent checks around its exit: trust for the home, a prompt the exit opens, and the old process being gone.
[Relaunch Into the Configured Home](fleet-config.md#relaunch-into-the-configured-home) specifies how they are met.

## Requirements

Each requirement below carries the next free `R-FLEET` number, continuing the [Agent Fleet Coordination Requirements](agent-fleet-requirements.md).

### R-FLEET-184: Session Moves to the Configured Home

A resume relaunch of a running agent whose live folder differs from its configured home, for a kind that files sessions by start folder, SHALL stop the agent, confirm it is offline, move that session's files to where the kind files sessions for the home, and resume the session in the home.

Rationale: Without the move, the session stays filed under the old folder, and the agent's later starts from its home do not list it.

### R-FLEET-185: Session Move Refusals

The relaunch SHALL refuse with an `Error:` line that names the remedy, SHALL NOT start the agent, and SHALL NOT overwrite or delete any session file, when the agent is not offline after the exit, when the kind gives no session location the tool can move, when the session's transcript is found in no folder or in more than one folder where the kind files transcripts, or when the home's location already holds a file or folder of that session.
A refusal after the exit SHALL record the session in the fleet event log, so a later relaunch can resume it.

### R-FLEET-186: Moved Resume Confirmed

After a resume that moved a session, the relaunch SHALL confirm that the started agent runs that session from the home, and SHALL report a start it cannot confirm as not resumed, never as a resume.

### R-FLEET-187: Session Scope per Kind

Each agent kind's data SHALL say whether the kind files sessions by start folder or in one store for every folder, and SHALL give the date and source of that finding, marking a finding not checked live as unverified.

### R-FLEET-214: Transcript and Move Checked Before the Exit

When the session id is known before the exit, a resume relaunch of an agent whose kind files sessions by start folder in a place the tool can read SHALL check, before it sends anything to the agent's pane, that the session's transcript exists, whether or not the agent runs from its home, and SHALL check every condition a needed session move adds, such as that the home's location is free.
A transcript already where the kind files sessions for the home needs no move.
A failed check SHALL leave the agent running with nothing sent to its pane, and SHALL report an `Error:` line that says why and names the command to run.

Rationale: An agent exited before a check that then fails is left at a shell, and the operator must restart it by hand.

### R-FLEET-215: Transcript Found by Session Id

When the session's transcript is not where the kind files transcripts for the agent's live folder, the relaunch SHALL look for it by session id in every folder where the kind files transcripts, and SHALL move it, with its companion folder, from the one folder that holds it.
When no folder or more than one folder holds it, the relaunch SHALL refuse and name the paths it found.
A preview SHALL show the folder the transcript moves from.

Rationale: A session keeps its transcript in the folder it started from, which can differ from the live folder after the agent's folder is renamed.

### R-FLEET-226: Prompt Opened by the Exit

When the kind's data describes a prompt that the kind can open in answer to its exit command, and that prompt shows after the exit is sent, a relaunch or stop SHALL stop with an `Error:` line that names the prompt, the agent, its pane, and what to do next.
The tool SHALL NOT answer that prompt, SHALL NOT send the exit again while it shows, and SHALL NOT report the agent as stopped or start a new one.

Rationale: Claude asks before an exit that would end its running subagents and shells, and an answer or a second exit typed into that prompt can end that work.

### R-FLEET-227: Old Process Gone Before the New Start

Every relaunch SHALL confirm, after the exit and before it starts the new agent, that the old agent's process has left the pane and that herdr no longer lists its name, whether or not a session is moved and with or without `--fresh`.
A relaunch that cannot confirm it SHALL NOT start the agent.
A stop SHALL confirm the same before it reports the agent as stopped.

### R-FLEET-228: Trust for a New Home Checked Before the Exit

A relaunch of a running agent whose kind shows a trust dialog per folder SHALL check, before it sends anything to the agent's pane, that the kind's trust record covers the configured home.
When the record does not cover it, the relaunch SHALL refuse, SHALL leave the agent running, and SHALL report an `Error:` line that names the home and the record, says that the operator must accept the dialog, and gives the commands that show the dialog and retry the relaunch, and that names `--trust` only when R-FLEET-241 would allow it.
An agent of that kind already running from the home SHALL NOT be refused, and neither SHALL a kind whose record the tool cannot read.
A preview SHALL show the result of the check.

Rationale: A trust dialog found only after the exit leaves the agent down until the operator is present to accept it.

### R-FLEET-229: Memory Copied to the New Home

A relaunch of a running agent whose kind keeps a memory folder per project SHALL, before the new start, copy the agent's memory from the folder it ran in to where the kind keeps memory for the configured home, when the two differ.
The copy SHALL NOT change or remove the source, SHALL NOT overwrite a file at the destination, and SHALL report each file it kept there because its content differs.
A file that cannot be copied SHALL be reported and SHALL NOT stop the relaunch or affect the session.
A preview SHALL show the folders and copy nothing.

Rationale: Without the copy, an agent moved to a new home starts there without what it had learned.
