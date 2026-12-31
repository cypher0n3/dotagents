---
name: grill-me
description: Prompt me with questions, one at a time, until we have a shared understanding. Use this skill when a decision, plan, or spec is too ambiguous to act on without guessing.
user-invocable: true
---
# Grill Me

Ask me questions one at a time, each with options and your recommendation, until we have a shared understanding.

## Rules

- Do not use the ask/question tool; **ask in thread**.
- Distinguish each option with a selectable letter.
- If executing on a goal or a plan, pause execution until you receive a response.
- If updating documentation, update the doc(s) after each answer.
- Include all relevant context in the question; a vague question that cannot elicit an informed decision is unacceptable.
- Before asking, check recorded rulings and earlier answers, and never re-ask an item already ruled.
- Run the questions one after another only while the user is answering in the thread, or has asked for them with "grill" or similar.
- Otherwise, do not ask; end your turn with one line saying how many questions are open, and ask them when the user says "grill".
- During a session, re-ask an unanswered question in full at the end of your next response.

## Recording in the Decision Log

When the `decision-log` CLI is available, also record the session in it; when it is not, ask in thread as above.

- As you ask each question, add it as a card in the session, with its options and your recommendation.
- When the answer arrives, record it on that card with the operator's words quoted verbatim as the evidence.
- Run its `export` for the session to update the doc(s).

Record enough detail that the answers can go straight into specs, requirements, and implementation.
