# Armada Requirements

## Scope

These requirements govern cooperating fleets and their optional hierarchy.
[Armada](armada.md) defines the terms, operating procedures, and compatibility contract.

## Requirements

Each item defines an observable hierarchy or compatibility contract.

### R-ARMADA-001: Fleet Autonomy

Each fleet SHALL be able to plan, dispatch, land, and review its own work without another fleet, quartermaster, or admiral directing its day-to-day steps.

### R-ARMADA-002: Direct Fleet Messaging

Fleets SHALL be able to message each other directly without needing the quartermaster.

### R-ARMADA-003: Shared Resource Authority

The quartermaster SHALL be the sole role allocating, reserving, reclaiming, and redistributing resources shared across fleets by configured policy and the admiral's priorities when a separate quartermaster is configured; otherwise the admiral holds that authority under R-ARMADA-007.

### R-ARMADA-004: Separate Strategy and Resources

The quartermaster SHALL NOT set priorities.

### R-ARMADA-005: Optional Hierarchy

An armada SHALL be able to run without an admiral and a fleet without a captain.

### R-ARMADA-006: Absent Captain

The admiral SHALL act as captain for a fleet with no captain.

### R-ARMADA-007: Admiral Holds Quartermaster Duties

The admiral SHALL perform the quartermaster duties itself unless a separate quartermaster is configured, keeping priority decisions and resource moves in separate records.

### R-ARMADA-008: Admiral Identity

The admiral SHALL default to an agent directed by the owner.

### R-ARMADA-009: Owner Direction

The admiral SHALL treat direction from the owner directly or through any envoy as the owner's direction.

### R-ARMADA-010: Task Force Lifecycle

The admiral SHALL name a cross-fleet task force for its objective in lowercase, form it by a brief listing its members, and dissolve it by a message when the objective is met, after which each captain closes its member seats.

### R-ARMADA-011: Permanent Input Compatibility

Tools SHALL accept old lead and coordinator input names permanently as aliases for the canonical names in flags, configuration keys, role values, and environment variables while emitting canonical names in output and written files.

### R-ARMADA-012: Admiral Resource Boundary

While a quartermaster is present, the admiral SHALL NOT hold or move shared resources.

### R-ARMADA-013: Grand Admiral Precedence

Where a grand admiral is declared, its instructions SHALL win over another admiral's where the two differ.
A fleet whose owner differs from the grand admiral's owner SHALL follow the grand admiral only after its own owner agrees, and that owner MAY decline.
A grand admiral SHALL NOT grant escalation or hold authority over another owner's agents, budgets, or machines, and each owner's direction SHALL win for their own fleet.
