#!/usr/bin/env bash
# Template: measured facts for a PR's findings table, so the lead never copies numbers from a hand-back.
# Usage: scripts/pr-facts.sh <pr-number> [worktree] [test-dir]
# Prints changed lines, the @Test count under test-dir (default src/test/java) and the CI check summary.
# Exit: 2 when the test folder does not exist (name it: a wrong folder is not "0 tests"), otherwise
# not 0 when a gh call fails or takes over 60 s.
set -euo pipefail
pr=${1:?pr number}; wt=${2:-.}; td=${3:-src/test/java}
[ -d "$wt/$td" ] || { echo "no test folder $wt/$td: pass [worktree] [test-dir]" >&2; exit 2; }
timeout 60 gh pr view "$pr" --json additions,deletions,mergeStateStatus,headRefOid \
  -q '"changed lines: \(.additions + .deletions) (+\(.additions) -\(.deletions)); state: \(.mergeStateStatus); head: \(.headRefOid[0:7])"'
# grep exits 1 when nothing matches: that is a count of 0, not an error.
tests=$({ grep -rEh '^\s*@(Test|ParameterizedTest|RepeatedTest|TestFactory)\b' "$wt/$td" || [ $? -eq 1 ]; } | wc -l)
echo "@Test methods: $tests"
timeout 60 gh pr checks "$pr" --json name,bucket -q '.[] | "\(.bucket)\t\(.name)"' | sort | uniq -c
