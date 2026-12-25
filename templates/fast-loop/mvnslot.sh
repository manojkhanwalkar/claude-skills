#!/bin/bash
# Run any command while holding one of TWO global Maven slots, so at most two Maven builds run at once
# on this machine (8 cores / 30 GB; a third caused out-of-memory kills). Waits up to 20 minutes for a slot.
# Usage: mvnslot.sh timeout -s KILL 150 ./mvnw -q test -Dtest=Foo
LOCKDIR="$(cd "$(dirname "$0")" && pwd)"
deadline=$(( $(date +%s) + 1200 ))
while :; do
  for n in 1 2; do
    exec 9>"$LOCKDIR/mvn$n.lock"
    if flock -n 9; then
      "$@"
      exit $?
    fi
    exec 9>&-
  done
  [ "$(date +%s)" -lt "$deadline" ] || { echo "mvnslot: no Maven slot within 20 minutes"; exit 75; }
  sleep 5
done
