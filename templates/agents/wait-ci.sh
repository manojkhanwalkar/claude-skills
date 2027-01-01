#!/usr/bin/env bash
# Wait for a PR's CI with ONE call and no polling loop in the caller's session. pr-review, fix-ci and
# resolve-conflicts run it from the skills folder; a project may copy it to scripts/.
# Usage: wait-ci.sh <pr-number> [timeout-seconds, default 480] [-R owner/repo] [--head <sha>]
# The default ends before a 600-second foreground tool call does; exit 2 means run it again.
# It waits for checks to register and finish, retrying watcher errors (GitHub unreachable, rate limit,
# 5xx) with backoff, then prints the merge state and head, and every check that is not passing. --head names
# the commit just pushed: until the PR shows it, nothing is judged. A head that moves between the reads
# is read again.
# A job with `needs:` registers its check only when the jobs it needs are done, so passing checks alone
# are not the end: the workflow runs that the push or the PR started for the head (events push,
# pull_request, pull_request_target and dynamic, such as CodeQL's default setup) must be finished too.
# One that never finishes ends in exit 2 with its name, never in green. Runs of other events (a manual
# run, a deployment, a schedule) are not waited for; their registered checks count like any other.
# A run can also end without ever making a check: startup_failure (GitHub refused the workflow file) is
# red, action_required (a fork's run nobody has approved) is pending. Only the newest run of a workflow
# and event counts here, and a cancelled run without checks counts for nothing (a newer push or run replaced it).
# Reading the runs needs a token with read access to Actions. The time limit can be overrun by the last gh calls (60 s each at most).
# Exit codes:
#   0  every check passes or is skipped, and the PR is CLEAN
#   1  red: a check failed or was cancelled, or a workflow could not start
#   2  a check or a workflow run still pending when the time ran out (not red: run it again; a run
#      named "needs approval" waits for a person)
#   3  watcher problem: the checks or the workflow runs could not be read, none registered, or the head is not --head or keeps
#      moving (neither red nor green)
#   4  every check passes or is skipped, but the merge state is not CLEAN
#   64 bad arguments
set -uo pipefail
usage() { echo "usage: wait-ci.sh <pr-number> [timeout-seconds] [-R owner/repo] [--head <sha>]" >&2; exit 64; }
pr='' limit='' want='' repo=()
while [ $# -gt 0 ]; do
  case $1 in
    -R)
      [ $# -ge 2 ] && [[ $2 =~ ^[^/[:space:]]+(/[^/[:space:]]+){1,2}$ ]] || usage
      repo=(-R "$2"); shift ;;
    --head)
      [ $# -ge 2 ] && [[ $2 =~ ^[0-9a-f]{7,40}$ ]] || usage
      want=$2; shift ;;
    -*) usage ;;
    *) if [ -z "$pr" ]; then pr=$1; elif [ -z "$limit" ]; then limit=$1; else usage; fi ;;
  esac
  shift
done
limit=${limit:-480}
[[ $pr =~ ^[0-9]+$ && $limit =~ ^[0-9]+$ ]] || usage
limit=$((10#$limit)) # a leading zero is not octal
end=$((SECONDS + limit))
max_errors=5
errfile=$(mktemp) || exit 3
trap 'rm -f "$errfile"' EXIT

gh_call() { timeout 60 gh "$@" ${repo[@]+"${repo[@]}"} 2>"$errfile"; }

# Sleep $1 seconds, but never past the deadline.
pause() {
  local left=$((end - SECONDS)) want_s=$1
  [ "$want_s" -gt "$left" ] && want_s=$left
  [ "$want_s" -gt 0 ] && sleep "$want_s"
}

# "STATE full-head-sha" in $state.
read_state() {
  state=$(gh_call pr view "$pr" --json mergeStateStatus,headRefOid \
    -q '"\(.mergeStateStatus) \(.headRefOid)"') && [ -n "$state" ]
}

# The checks as "bucket<TAB>name" lines in $checks. Judged by the output, not gh's exit code.
read_checks() {
  checks=$(gh_call pr checks "$pr" --json name,bucket -q '.[] | "\(.bucket)\t\(.name)"')
  [ -n "$checks" ] && ! grep -qvE $'^(pass|fail|pending|skipping|cancel)\t' <<<"$checks"
}

# The head's workflow runs that its checks don't show, in $runs, as lines like those of $checks:
# unfinished ones, and the newest of a workflow and event when it ended without making a check. Read
# before the checks: once a run is finished, the next read of the checks holds all of its jobs. The
# first line tells "none" from "no answer".
read_runs() {
  runs=$(gh_call run list --commit "$head" --limit 100 \
    --json status,conclusion,event,workflowName,workflowDatabaseId,databaseId \
    -q '"runs", ([.[] | select(.event | IN("push", "pull_request", "pull_request_target", "dynamic"))] |
      (.[] | select(.status != "completed") | "pending\tworkflow run: \(.workflowName)"),
      (group_by([.workflowDatabaseId, .event])[] | max_by(.databaseId) |
        if .conclusion == "startup_failure" then "fail\tworkflow run: \(.workflowName) (could not start)"
        elif .conclusion == "action_required" then "pending\tworkflow run: \(.workflowName) (needs approval)"
        else empty end))') || return 1
  [ "${runs%%$'\n'*}" = runs ] || return 1
  runs=$(tail -n +2 <<<"$runs")
}

errors=0
while :; do
  problem=''
  # With no check registered yet, the head is judged by its runs, if it has any to name.
  if read_state && head=${state##* } && read_runs &&
      { read_checks || { [ -n "$runs" ] && grep -q 'no checks reported' "$errfile"; }; }; then
    errors=0
    all=$checks${runs:+$'\n'$runs}
    if [ -n "$want" ] && [[ $head != "$want"* ]]; then
      problem="the PR still shows head ${head:0:7}, not ${want:0:7}"
    elif grep -q $'^pending\t' <<<"$checks" ||
        { grep -q $'^pending\t' <<<"$runs" && ! grep -qE $'^(fail|cancel)\t' <<<"$all"; }; then
      if [ $SECONDS -ge $end ]; then
        echo "still pending after ${limit}s"
        grep -E $'^(fail|cancel)\t' <<<"$all" && exit 1
        grep $'^pending\t' <<<"$all"
        exit 2
      fi
      if ! grep -q $'^pending\t' <<<"$checks"; then # between two jobs of a run: nothing to watch
        pause 10
        continue
      fi
      left=$((end - SECONDS)) # "timeout 0" would mean no limit
      [ $left -gt 0 ] && timeout "$left" gh pr checks "$pr" --watch --interval 15 \
        ${repo[@]+"${repo[@]}"} >/dev/null 2>&1
      pause 5
      continue
    else
      # GitHub computes the merge state lazily: UNKNOWN or a failed read is read again a few times.
      for attempt in 1 2 3 4 5; do
        read_state && [ "${state%% *}" != UNKNOWN ] && break
        [ "$attempt" -lt 5 ] && pause $((attempt * 3))
        [ $SECONDS -ge $end ] && break
      done
      if [ -z "$state" ] || [ "${state##* }" = "$head" ]; then break; fi
      problem="the PR head moved while it was being read"
    fi
    wait_for=5
  elif grep -q 'no checks reported' "$errfile"; then
    # Normal for a moment after a push, so only the time limit ends it.
    errors=0
    wait_for=5
    problem="no checks registered"
  else
    errors=$((errors + 1))
    wait_for=$((errors * 20 + RANDOM % 10))
    problem="GitHub could not be read"
  fi
  if [ $errors -ge $max_errors ] || [ $SECONDS -ge $end ]; then
    echo "watcher problem, not a red check: $problem"
    tail -n 3 "$errfile"
    exit 3
  fi
  pause "$wait_for"
done

[ -n "$state" ] && echo "${state%% *} ${head:0:7}"
if grep -E $'^(fail|cancel)\t' <<<"$all"; then exit 1; fi
if [ -z "$state" ]; then
  echo "watcher problem, not a red check: could not read the merge state"
  tail -n 3 "$errfile"
  exit 3
fi
[ "${state%% *}" = CLEAN ] || exit 4
