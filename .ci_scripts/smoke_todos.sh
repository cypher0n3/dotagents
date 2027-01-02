#!/usr/bin/env bash
# End-to-end smoke test of the task-management CLI.
#
# Runs every todos.py command and flag against a fresh file in a temporary
# directory, checking each exit code and output, then validates the final file
# against the schema and checks that no empty list was left behind.
# smoke_lib.sh picks the Python and keeps the temporary directory on failure.
#
# Usage: .ci_scripts/smoke_todos.sh
set -uo pipefail

SMOKE_NAME=todos
# shellcheck source=.ci_scripts/smoke_lib.sh
source "$(dirname "${BASH_SOURCE[0]}")/smoke_lib.sh"
SMOKE_CLI=$ROOT/skills/task-management/scripts/todos.py
SCRIPTS=$(dirname "$SMOKE_CLI")

export TODOS_FILE=$WORK/todos.yaml
# Keep the last good copy and any repair copy out of the user's real state and temporary directories.
export XDG_STATE_HOME=$WORK/state TMPDIR=$WORK/tmp
# Keep the user's todos-config.yaml out of the run.
export XDG_CONFIG_HOME=$WORK/config
mkdir -p "$TMPDIR"

no_empty_lists() {
  ! grep -q '\[\]' "$1"
}

# Help
step 0 'init.*list.*show.*add.*update' --help
step 0 'requires-human-review' update --help

# Create
step 1 'File not found' list
step 0 'Created' init --title "Smoke"
step 1 'already exists' init

# Meta
step 0 'title: Smoke' meta --show
step 0 "title='Smoke test'" meta --title "Smoke test"
step 0 "created='2026-11-01T00:00:00Z'" meta --created 2026-11-01T00:00:00Z
step 1 'invalid timestamp' meta --created yesterday
step 0 'No action' meta

# Add
step 0 "id: design" add "Design schema" --id design --priority critical --description "Schema first" \
  --assignee-kind human --assignee-name Ann --tags spec --acceptance-criteria "Schema validates" --due 2026-12-01
step 0 "id: build-cli" add "Build CLI" --priority high --depends-on design \
  --assignee-kind agent --agent-type coder --requires-human-review \
  --files 'src/cli.py:create' 'C:\win\path.py:update' --file-reason 'src/cli.py=Entry point'
step 0 "id: write-tests" add "Write tests" --id write-tests --parent build-cli --status in_progress
step 0 "status=blocked|id: wait" add "Wait on vendor" --id wait --blocked-reason "Vendor reply"
step 0 'Dry run: would add' add "Not added" --dry-run
step 1 'already exists' add "Dup" --id design
step 1 'not found' add "Orphan" --parent ghost
step 1 "Dependency 'ghost' not found" add "Bad dep" --depends-on ghost
step 1 'YYYY-MM-DD' add "Bad due" --due 2026-02-30
step 1 'cannot be combined' add "Conflict" --status pending --blocked-reason x
step 1 'agent-type required' add "No agent type" --assignee-kind agent
step 1 'Invalid file op' add "Bad op" --files 'a.py:move'
step 0 "id: pool-docs" add "Tidy docs" --id pool-docs --tag pool --repo api web --lands-together

# Read
step 0 'Open todos' list
step 0 'pending +design' list
step 0 'Design schema' list human
step 0 'Build CLI' list agent
step 0 'Wait on vendor' list unassigned
step 0 'wait' list --status blocked
step 0 'design' list --priority critical
step 0 'design' list --tag spec
step 0 'pool-docs' list unassigned --tag pool
step 0 'pool-docs' list --repo web
step 0 'Lands together: Yes' show pool-docs
step 0 'No todos found' list --status 'done'
step 0 'src/cli.py \(create\): Entry point' show build-cli
step 0 'Requires human review: Yes' show build-cli
step 0 'write-tests' show build-cli
step 0 'Due: 2026-12-01' show design
step 1 'not found' show ghost

# Update scalars
step 0 "title='Design the schema'" update design --title "Design the schema"
step 0 'priority removed' update design --clear-priority
step 0 "description removed" update design --description ""
step 0 "due='2027-01-15'" update design --due 2027-01-15
step 0 "created='2026-10-01T09:00:00Z'" update design --created 2026-10-01T09:00:00Z
step 1 'invalid timestamp' update design --created "last week"
step 0 'status=blocked' update build-cli --blocked-reason "Waiting on design"
step 0 'blocked_reason removed' update build-cli --status in_progress --blocked-reason ""
step 0 'No updates specified' update build-cli
step 0 'Dry run: would update' update build-cli --title "Not applied" --dry-run

# Update assignee
step 0 'assignee=human' update design --assignee-name Bob
step 0 'assignee=agent' update build-cli --no-requires-human-review
step 0 'assignee=agent' update build-cli --agent-type reviewer
step 1 'give one of them' update build-cli --assignee-name Bob --agent-type coder
step 0 'read --assignee-name as --assignee-kind human' update wait --assignee-name Bob
step 0 'assignee cleared' update wait --clear-assignee
step 0 'No updates specified' update wait --clear-assignee
step 0 'assignee cleared' update design --clear-assignee

# Update lists
step 0 'depends_on added' update wait --add-depends-on design build-cli
step 0 'depends_on removed' update wait --remove-depends-on build-cli
step 1 'cannot depend on itself' update wait --add-depends-on wait
step 0 'tags added' update design --add-tags spec core
step 0 'tags removed' update design --remove-tags core
step 0 'acceptance_criteria added' update design --add-acceptance-criteria "Reviewed"
step 0 'acceptance_criteria cleared' update design --clear-acceptance-criteria
step 0 'tags cleared' update design --clear-tags
step 0 'repos removed' update pool-docs --remove-repo web
step 0 'repos added' update pool-docs --add-repos ops
step 0 'lands_together removed' update pool-docs --no-lands-together

# Update files
step 0 "added file 'docs/x.md'" update build-cli --add-file 'docs/x.md:create'
step 0 "op='delete'" update build-cli --file-op 'docs/x.md=delete'
step 0 "renamed_to='src/main.py'" update build-cli --file-renamed-to 'src/cli.py=src/main.py'
step 0 'reason removed' update build-cli --file-reason 'src/cli.py='
step 0 'removed 1 file' update build-cli --remove-file 'docs/x.md'
step 1 'already exists' update build-cli --add-file 'src/cli.py:read'
step 1 'No file entry' update build-cli --file-reason 'nope.py=x'
step 0 "added file 'tmp.txt'" update wait --add-file 'tmp.txt:read'
step 0 'files cleared' update wait --clear-files

# Rename
step 0 "id renamed to 'design-v2'" update design --new-id design-v2
step 0 'Depends on: design-v2' show build-cli
step 1 'already exists' update wait --new-id build-cli

# Status shortcuts
step 0 'status=in_progress' start wait
step 0 'Dry run' 'done' wait --dry-run
step 0 'status=done, completed=now' 'done' write-tests
step 0 'status=pending, completed timestamp removed' update write-tests --status pending
step 0 'completed=now' 'done' design-v2
step 0 'design-v2' list --status 'done'

# Past times
step 0 'id: old-work' add "Old work" --id old-work --at 2026-01-05
step 0 'status=in_progress at 2026-01-06T09:00:00Z' start old-work --at 2026-01-06T09:00
step 0 'completed=2026-01-07T00:00:00Z' 'done' old-work --at 2026-01-07
step 0 'Status history' show old-work
step 1 'is before' update old-work --status pending --at 2026-01-01
step 1 'in the future' add "Later" --at 2999-01-01
step 1 'status change' update old-work --at 2026-01-08

# Move
step 0 'subtask of wait' move write-tests --parent wait
step 0 'already a subtask' move write-tests --parent wait
step 0 'Dry run' move write-tests --root --dry-run
step 0 'root level' move write-tests --root
step 0 'already at root' move write-tests --root
step 1 'Must specify' move write-tests
step 1 'Cannot specify both' move write-tests --root --parent wait

# Remove
step 0 "id: temp" add "Temp" --id temp --parent wait
step 1 'has subtasks' remove wait
step 0 'Dry run: would remove' remove wait --recursive --dry-run
step 0 "Removed task 'wait' and 1 subtask" remove wait --recursive
step 1 'not found' remove ghost

# Clean
step 0 'design-v2' clean --dry-run
step 0 'Pruning .* dependency|build-cli: removed design-v2' clean
step 0 'No completed todos' clean

# Refs and config
step 0 'Updated board config' config --ref-kind faction --tracker jira-acme --type jira \
  --url 'https://acme.atlassian.net/browse/{id}'
step 0 'Updated user config' config --user --ref-kind beat
step 0 'from: board' config
step 0 'id: epic-task' add "Epic task" --id epic-task --ref 'epci:budget' 'faction:red'
step 0 'inferred tracker jira-acme' update epic-task --add-ref 'issue:CORE-7'
step 0 'id: ref-child' add "Ref child" --id ref-child --parent epic-task --ref 'beat:b1'
step 0 'epic:budget \(from epic-task\)' show ref-child
step 0 'browse/CORE-7' show epic-task
step 0 'ref-child' list --ref epic:budget
step 0 'ref-child' list --ref 'issue@jira-acme:CORE-*' --ref beat --any
step 0 'epic-task' list --search core-7
step 0 'epic:budget' refs
step 0 'tasks: 2' refs epic:budget
step 1 'Unknown ref kind' update epic-task --add-ref 'zebra:1'
step 1 'inherited from' update ref-child --remove-ref 'epic:budget'
step 0 'refs removed' update epic-task --remove-ref 'faction:red'
step 0 'refs cleared' update ref-child --clear-refs
step 0 "Removed task 'epic-task' and 1 subtask" remove epic-task --recursive
step 0 'Updated user config' config --user --remove-ref-kind beat
step 0 'Updated board config' config --remove-ref-kind faction --remove-tracker jira-acme

# Final state
step 0 'Smoke test' meta --show
step 0 '.' list
check "final file validates against the schema" "$PY" -c '
import sys
sys.path.insert(0, sys.argv[1])
from todos_lib import io_ops
io_ops.validate_schema(io_ops.load_yaml(sys.argv[2]))
' "$SCRIPTS" "$TODOS_FILE"
check "final file has no empty lists" no_empty_lists "$TODOS_FILE"
check "final file round-trips through yaml_lite" "$PY" -c '
import sys
sys.path.insert(0, sys.argv[1])
import yaml_lite
text = open(sys.argv[2], encoding="utf-8").read()
sys.exit(yaml_lite.dumps(yaml_lite.loads(text)) != text)
' "$ROOT/skills/_lib" "$TODOS_FILE"

smoke_finish
