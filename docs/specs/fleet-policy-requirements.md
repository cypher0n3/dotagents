# Fleet Policy Requirements

## Overview

These requirements cover changes to the fleet policy through `fleet-monitor-policy`, beyond the validating writer of [R-FLEET-020](agent-fleet-requirements.md#r-fleet-020-one-validating-writer-per-structured-file).
The [Agent Fleet Coordination](agent-fleet.md) specification describes how each requirement is met.

## Requirements

Each requirement below carries the next free `R-FLEET` number.

### R-FLEET-177: Policy Key Removal

`fleet-monitor-policy` SHALL remove a dotted policy key, a section, or a list item through the same validating write as `set` (R-FLEET-020).
It SHALL refuse, without writing, a key the schema requires and a removal whose result fails validation.
Removing a key the policy does not hold SHALL change nothing and succeed.

Rationale: The policy may be changed only through this tool, so a setting that can be added must also be removable.

### R-FLEET-259: Policy Set Accepts KEY=VALUE

`fleet-monitor-policy set` SHALL read a `KEY=VALUE` word in a key position as the pair `KEY VALUE`, split at the first `=`, with a Note, and SHALL read `KEY=` as `KEY` with an empty value.
