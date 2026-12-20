"""The block YAML examples that --help prints for the ref switches and commands (spec: task-management.md, Refs)."""

ADD = """Refs: KIND:ID or KIND@TRACKER:ID, or a mapping through --input, for example:

  add:
    title: "Fix the login page"
    ref:
      - "issue@github:cypher0n3/dotagents#80"
      - kind: "epic"
        id: "fleet-budget"
        url: "https://example.com/epics/fleet-budget"

Run 'todos.py config' for the known kinds and trackers.
"""

UPDATE = """Refs: --add-ref, --remove-ref, and --clear-refs take KIND:ID or KIND@TRACKER:ID, for example:

  update:
    task_id: "fix-login"
    add-ref:
      - "chapter:3"
      - "issue@jira-acme:CORE-1234"
    remove-ref:
      - "issue:CORE-1000"

A subtask inherits its ancestors' refs; remove an inherited ref on the task that holds it.
"""

LIST = """--ref takes KIND, KIND:ID, or KIND:PREFIX*, with @TRACKER after KIND to name one tracker:

  list:
    ref:
      - "chapter:3"
      - "issue@github:cypher0n3/dotagents#*"
    any: true
    search: "login"

Refs inherited from a parent task count.
"""

REFS = """With no SPEC, every ref in use with its open and done counts; with SPEC, every task carrying it:

  refs:
    spec: "chapter:3"
"""

CONFIG = """Without a change flag, print the effective settings. Change the board's config section, or the
user file ${XDG_CONFIG_HOME:-~/.config}/dotagents/todos-config.yaml with --user, for example:

  config:
    ref-kind:
      - "faction"
    tracker: "jira-acme"
    type: "jira"
    url: "https://acme.atlassian.net/browse/{id}"
"""
