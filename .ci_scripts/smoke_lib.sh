#!/usr/bin/env bash
# Shared harness for the smoke scripts. Source it after setting SMOKE_NAME,
# the name on summary lines, and SMOKE_CLI, the Python script under test.
#
# Sets ROOT, PY ($PYTHON, else .venv/bin/python, else python3), WORK (a new
# temporary directory), and LOG. smoke_finish keeps WORK when a step failed.

ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
if [[ -n ${PYTHON:-} ]]; then
  PY=$PYTHON
elif [[ -x $ROOT/.venv/bin/python ]]; then
  PY=$ROOT/.venv/bin/python
else
  PY=python3
fi
PY=$(command -v "$PY")
WORK=$(mktemp -d)
LOG=$WORK/log.txt
pass=0
fail=0

# step EXPECTED_RC EXPECTED_OUTPUT_REGEX CLI_ARGS...
# Runs SMOKE_CLI with PATH set to CLI_PATH when CLI_PATH is set.
step() {
  local want=$1 pattern=$2 out rc
  shift 2
  out=$(PATH=${CLI_PATH:-$PATH} "$PY" "$SMOKE_CLI" "$@" 2>&1)
  rc=$?
  printf '$ %s %s\n%s\n[rc=%s]\n\n' "$SMOKE_NAME" "$*" "$out" "$rc" >>"$LOG"
  if [[ $rc == "$want" ]] && grep -Eq -- "$pattern" <<<"$out"; then
    pass=$((pass + 1))
  else
    fail=$((fail + 1))
    printf 'FAIL: %s %s (rc=%s, want %s, /%s/)\n%s\n' "$SMOKE_NAME" "$*" "$rc" "$want" "$pattern" "$out"
  fi
}

# check DESCRIPTION COMMAND...
check() {
  local what=$1
  shift
  if "$@" >>"$LOG" 2>&1; then
    pass=$((pass + 1))
  else
    fail=$((fail + 1))
    echo "FAIL: $what"
  fi
}

# Print the counts; keep WORK and exit 1 on any failure, else remove WORK.
smoke_finish() {
  echo "smoke_$SMOKE_NAME: passed=$pass failed=$fail"
  if ((fail > 0)); then
    echo "smoke_$SMOKE_NAME: kept $WORK; see $LOG"
    exit 1
  fi
  rm -rf "$WORK"
}
