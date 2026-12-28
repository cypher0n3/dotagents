# Services

## Reload Configuration Without a Restart

A long-running service or server picks up ordinary configuration changes while it runs, never by a full restart.

- Watch its configuration files.
  Coalesce bursts of change events, and poll when file watches are unavailable.
- Load and validate the whole new configuration, and publish it as one numbered generation that consumers apply as a unit.
  On a bad file, keep the last good generation and report the error.
- Name the few settings that genuinely need a restart, and report a change to one as pending, never silently.
