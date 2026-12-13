# Why Grill Me Asks in Thread

This note is for people reading or forking the skill.
It stays out of `SKILL.md` because that file is loaded into the model's context on every invocation, and the model does not need this reasoning to follow the rule.

The rule is that questions are asked as ordinary text in the conversation, not through the harness question or ask tool.
Both reasons concern how those tools behave.

The first is capacity.
Harness question tools cannot carry enough context to pose or answer a complex question, which is the kind this skill exists to ask.
A question worth stopping for usually needs several paragraphs of evidence and trade-offs before its options mean anything, and the options need room to state real differences.

The second is failure on timeout.
The tool gets called, the user has moved on to something else, the call errors out, and the whole question has to be asked again from scratch.

Asking in thread avoids both: the question waits in the transcript until the user returns.
