#!/usr/bin/env bash
# Wait for a PR's CI with ONE call and no polling loop in the caller's session. pr-review, fix-ci and
# resolve-conflicts run it from the skills folder; a project may copy it to scripts/.
# Usage: wait-ci.sh <pr-number> [total-timeout-seconds, default 900] [-R owner/repo]
# It waits for checks to register and finish, retrying watcher errors (GitHub unreachable, rate limit,
# 5xx) with backoff, then prints the merge state and head, and every check that is not passing.
# Exit codes:
#   0  every check passes or is skipped, and the PR is CLEAN
#   1  red: a check failed or was cancelled
#   2  still pending when the time ran out (not red: run it again)
#   3  watcher problem: the checks could not be read, or none registered (neither red nor green)
#   4  every check passes or is skipped, but the merge state is not CLEAN
#   64 bad arguments
set -uo pipefail
usage() { echo "usage: wait-ci.sh <pr-number> [timeout-seconds] [-R owner/repo]" >&2; exit 64; }
pr='' limit='' repo=()
while [ $# -gt 0 ]; do
  case $1 in
    -R) [ $# -ge 2 ] || usage; repo=(-R "$2"); shift ;;
    -*) usage ;;
    *) if [ -z "$pr" ]; then pr=$1; elif [ -z "$limit" ]; then limit=$1; else usage; fi ;;
  esac
  shift
done
limit=${limit:-900}
[[ $pr =~ ^[0-9]+$ && $limit =~ ^[0-9]+$ ]] || usage
end=$((SECONDS + limit))
max_errors=5
errfile=$(mktemp) || exit 3
trap 'rm -f "$errfile"' EXIT

gh_call() { timeout 60 gh "$@" ${repo[@]+"${repo[@]}"} 2>"$errfile"; }

# Sleep $1 seconds, but never past the deadline.
pause() {
  local left=$((end - SECONDS)) want=$1
  [ "$want" -gt "$left" ] && want=$left
  [ "$want" -gt 0 ] && sleep "$want"
}

# The checks as "bucket<TAB>name" lines in $checks. Judged by the output, not gh's exit code.
read_checks() {
  checks=$(gh_call pr checks "$pr" --json name,bucket -q '.[] | "\(.bucket)\t\(.name)"')
  [ -n "$checks" ] && ! grep -qvE $'^(pass|fail|pending|skipping|cancel)\t' <<<"$checks"
}

errors=0
while :; do
  if read_checks; then
    errors=0
    grep -q $'^pending\t' <<<"$checks" || break
    if [ $SECONDS -ge $end ]; then
      echo "still pending after ${limit}s"
      grep -E $'^(fail|cancel)\t' <<<"$checks" && exit 1
      grep $'^pending\t' <<<"$checks"
      exit 2
    fi
    timeout $((end - SECONDS)) gh pr checks "$pr" --watch --interval 15 ${repo[@]+"${repo[@]}"} \
      >/dev/null 2>&1 || true
    pause 5
  else
    # "no checks reported" is normal for a moment after a push, so only the time limit ends it.
    if grep -q 'no checks reported' "$errfile"; then
      errors=0
      wait_for=5
    else
      errors=$((errors + 1))
      wait_for=$((errors * 20 + RANDOM % 10))
    fi
    if [ $errors -ge $max_errors ] || [ $SECONDS -ge $end ]; then
      echo "watcher problem, not a red check: GitHub unreachable or no checks reported"
      tail -n 3 "$errfile"
      exit 3
    fi
    pause "$wait_for"
  fi
done

# GitHub computes the merge state lazily: UNKNOWN or a failed read is read again a few times.
state=''
for attempt in 1 2 3 4 5; do
  state=$(gh_call pr view "$pr" --json mergeStateStatus,headRefOid \
    -q '"\(.mergeStateStatus) \(.headRefOid[0:7])"') || state=''
  [ -n "$state" ] && [ "${state%% *}" != UNKNOWN ] && break
  [ "$attempt" -lt 5 ] && sleep $((attempt * 3))
done
[ -n "$state" ] && echo "$state"
if grep -E $'^(fail|cancel)\t' <<<"$checks"; then exit 1; fi
if [ -z "$state" ]; then
  echo "watcher problem, not a red check: could not read the merge state"
  tail -n 3 "$errfile"
  exit 3
fi
[ "${state%% *}" = CLEAN ] || exit 4
