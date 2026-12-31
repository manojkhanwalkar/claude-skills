#!/bin/bash
# Run any command while holding one of TWO Maven slots, so at most two Maven builds run at once
# on this machine (8 cores / 30 GB; a third caused out-of-memory kills). Waits up to 20 minutes for a slot.
# Usage: mvnslot.sh timeout -s KILL 150 ./mvnw -q test -Dtest=Foo
# The slots are per user, not per copy of this script: the lock files are in mvnslot-<uid> under
# $XDG_RUNTIME_DIR (/run/user/<uid> when unset; /tmp when that folder is missing or read-only). A lock
# folder that is a link, belongs to someone else or is open to others is refused.
# The slot is free as soon as the command ends, even if it left a process behind (a Maven or Kotlin
# daemon). TERM, INT or HUP to this script stops the command with TERM and keeps the slot until it has
# ended. SIGKILL can't be passed on: a build whose wrapper was killed that way goes on without a slot.
# Exit: the command's own code, 75 no slot within 20 minutes, 77 the lock folder cannot be used.
base=${XDG_RUNTIME_DIR:-/run/user/$UID}
[[ $base == /* && -d $base && -w $base ]] || base=/tmp
LOCKDIR=$base/mvnslot-$UID
mkdir -m 700 "$LOCKDIR" 2>/dev/null
# stat does not follow a link; 077 is any permission for group or others.
if ! read -r owner mode type < <(LC_ALL=C stat -c '%u %a %F' "$LOCKDIR") ||
    [ "$owner" != "$UID" ] || [ "$type" != directory ] || [ $((8#$mode & 077)) -ne 0 ]; then
  echo "mvnslot: $LOCKDIR must be a folder of your own with mode 700" >&2
  exit 77
fi
deadline=$(( $(date +%s) + 1200 ))
while :; do
  for n in 1 2; do
    { exec 9>"$LOCKDIR/mvn$n.lock"; } 2>/dev/null || { echo "mvnslot: cannot write in $LOCKDIR" >&2; exit 77; }
    if flock -n 9; then
      # In the background, so a signal reaches the traps at once. "stop" also catches one that comes
      # before the process id is known; a wait that a signal cut short is started again.
      build='' stop=''
      trap 'stop=1; [ -z "$build" ] || kill "$build" 2>/dev/null' TERM INT HUP
      "$@" 9>&- <&0 &
      build=$!
      [ -z "$stop" ] || kill "$build" 2>/dev/null
      while stop=''; wait "$build"; code=$?; [ -n "$stop" ]; do :; done
      exit $code
    fi
    exec 9>&-
  done
  [ "$(date +%s)" -lt "$deadline" ] || { echo "mvnslot: no Maven slot within 20 minutes"; exit 75; }
  sleep 5
done
