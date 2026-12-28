# Services

## Reload Configuration Without a Restart

A long-running service or server picks up ordinary configuration changes while it runs, never by a full restart.

- A process that acts in steps (a loop, a tick, a job) checks its configuration files just before each action and reloads if they changed; no timer.
  A server that waits on requests watches its files instead, coalescing bursts, and polls when watches are unavailable.
- Load and validate the whole new configuration, and publish it as one numbered generation that consumers apply as a unit.
  On a bad file, keep the last good generation and report the error.
- Name the few settings that genuinely need a restart, and report a change to one as pending, never silently.
