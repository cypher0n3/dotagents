# Requirements and Specifications

## Overview

A designed area of this repository has two documents in [`docs/specs/`](../specs/README.md): requirements, `<area>-requirements.md`, and a specification, `<area>.md`.
Requirements say what the area must do and why; the specification says how it does it.
Each fact lives in exactly one of them.

## Requirements

- Give each requirement its own heading, `### R-<AREA>-NNN: <Title>`, and one `SHALL` or `SHALL NOT` statement.
- Add a `Rationale:` line only when the reason is not obvious from the statement.
- State behavior a user, an operator, or another tool can observe.
  Name a file, command, configuration key, or format only when it is part of the external contract.
- Leave out mechanism: algorithms, internal steps, function names, and how a check is implemented.
- Never renumber or reuse an ID; other documents and tests cite them.

## Specifications

- Describe the mechanism: algorithms, ordering, state, file layout, error handling, and failure modes.
- Start each section with a `Traces To:` line that cites the requirement IDs the section implements.
- Cite a requirement by ID instead of restating it.
  When the reader needs its substance, link to it.
- Keep every requirement traced by at least one section.

## Deciding Where a Fact Goes

- An obligation that someone outside the code can check belongs in the requirements.
- How the code meets it belongs in the specification.
- When a sentence would read the same in both, keep it in the requirements and cite it from the specification.
