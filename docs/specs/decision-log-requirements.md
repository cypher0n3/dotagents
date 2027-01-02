# Decision Log Requirements

## Overview

These requirements cover ruling cards, interim rulings, and follow-on answer context of the `decision-log` skill.
[Decision Log](decision-log.md) specifies how they are met.

## Requirements

Each requirement below carries the next free `R-FLEET` number, continuing the [Fleet Search Requirements](fleet-search-requirements.md), whose last requirement is R-FLEET-249; the [Agent Fleet Coordination Requirements](agent-fleet-requirements.md) are at their length limit.

### R-FLEET-250: Decision Log Ruling Cards

The decision log SHALL let a user record a standing operator ruling directly as a ruling card that holds a statement, the operator's verbatim evidence with where and when it was given, an optional scope, and optional tags, and holds no question, options, recommendation, or answer.
The decision log SHALL refuse a ruling card without evidence and SHALL write nothing then, SHALL give it the next ruling number, and SHALL find it, with answered cards, by ruling number, status, and search.
The decision log SHALL list answered cards' rulings and ruling cards together in ruling-number order, and a ruling card SHALL change state only by being superseded by a later card.

Rationale: An operator ruling given outside any card still needs a citable number and the operator's own words.

### R-FLEET-251: Decision Log Interim Rulings

The decision log SHALL let an agent record that it is acting on one option of an open decision or question before the operator answers, with the option, the reason, who applied it, and when, and SHALL refuse that on any card that is not open.
An interim card SHALL stay listed as open and SHALL still block the work that cites it.
Answering an interim card SHALL record whether the answer confirmed or overturned the interim option, and the interim record SHALL stay on the card after it is answered, withdrawn, or superseded.

Rationale: The operator reads what an agent did in the meantime, and whether the answer agreed with it, from the card.

### R-FLEET-258: Decision Log Answers Take Follow-On Context

The decision log SHALL let a user add an operator's follow-on message to a recorded answer or ruling card with one command that takes the message, without replacing the ruling number, and SHALL keep the earlier answer or ruling in the card's revisions.
The decision log SHALL record the evidence of an answer and of a ruling card as a list with one entry per operator message, each with its own verbatim quote, place, and time, SHALL read a single-quote answer or ruling card as a one-entry list, SHALL show, search, and export every entry, and SHALL refuse any other answer on a ruling card with a message that names the follow-up command.

Rationale: An operator often adds context after an answer; the record keeps each message in the operator's words without a longer command than a direct file edit.
