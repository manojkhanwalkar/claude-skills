#!/usr/bin/env bash
# Template: wait for a PR's CI with ONE call and no polling loop in the lead's session.
# Usage: scripts/wait-ci.sh <pr-number> [total-timeout-seconds, default 900]
# `gh pr checks --watch` fails with "no checks reported" right after a push or a branch update, so
# this waits (in this script, not as separate lead commands) until checks are registered, then
# watches once, then prints the merge state and every check that is not passing. Exit 0 only when
# the PR is CLEAN with every check passing or skipping.
set -uo pipefail
pr=${1:?pr number}; limit=${2:-900}
end=$((SECONDS + limit))
while [ "$(gh pr checks "$pr" --json name -q 'length' 2>/dev/null || echo 0)" = "0" ]; do
  [ $SECONDS -ge $end ] && { echo "no checks registered within ${limit}s"; exit 2; }
  sleep 5
done
remaining=$((end - SECONDS)); [ $remaining -lt 30 ] && remaining=30
timeout "$remaining" gh pr checks "$pr" --watch --interval 15 >/dev/null 2>&1 || true
gh pr view "$pr" --json mergeStateStatus,headRefOid -q '"\(.mergeStateStatus) \(.headRefOid[0:7])"'
bad=$(gh pr checks "$pr" --json name,bucket -q '.[] | select(.bucket != "pass" and .bucket != "skipping") | "\(.bucket) \(.name)"')
[ -n "$bad" ] && { echo "$bad"; exit 1; }
state=$(gh pr view "$pr" --json mergeStateStatus -q .mergeStateStatus)
[ "$state" = "CLEAN" ] || exit 1
