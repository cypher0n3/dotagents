# Event Stream

`scripts/herdr_lib/events.py` subscribes to herdr's socket API and reads its events, standard library only.
The agent-fleet seat watcher is its consumer; other tools that need herdr's lifecycle events import it the same way.

## Socket

`socket_path(env, home)` returns `$HERDR_SOCKET_PATH` when it is set, otherwise `herdr/herdr.sock` under `$XDG_CONFIG_HOME`, falling back to `~/.config`.
An alternate `XDG_CONFIG_HOME` therefore also moves the socket unless `HERDR_SOCKET_PATH` is set.

## Subscribing

`subscribe(path, kinds)` connects to the Unix socket, sends one `events.subscribe` request with the id `seat-watch` and one subscription per event type, and waits up to 5 seconds for the acknowledgement.
It returns an `EventStream` once herdr answers with the same id and a `subscription_started` result.
The default kinds, `SEAT_EVENTS`, are `pane.created`, `pane.closed`, `pane.exited`, `pane.agent_detected`, and `workspace.closed`.
The schema has no `agent_started` event; `pane.agent_detected` is herdr's agent lifecycle event, and it carries `released: true` when herdr stops tracking the agent.

## Reading Events

`EventStream.next(timeout)` returns the next event as a dict, one JSON object per line, or `None` when none arrives within `timeout` seconds.
`EventStream.close()` closes the socket.

## Errors

Every failure raises `EventStreamError`, so a caller can fall back to polling `herdr agent list`:

- the socket cannot be reached or the request cannot be sent;
- herdr refuses the subscription or never acknowledges it;
- the socket fails or herdr closes it while reading;
- herdr sends a line that is not JSON, not a JSON object, or longer than 1 MiB.
