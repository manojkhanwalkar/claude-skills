#!/bin/bash
# Run any command while holding one of TWO Maven slots, so at most two Maven builds run at once
# on this machine (8 cores / 30 GB; a third caused out-of-memory kills). Waits up to 20 minutes for a slot.
# Usage: mvnslot.sh timeout -s KILL 150 ./mvnw -q test -Dtest=Foo
# The slots are per user, not per copy of this script: the lock files are in mvnslot-<uid> under
# $XDG_RUNTIME_DIR (/run/user/<uid> when unset; /tmp when that folder is missing or read-only). A lock
# folder that is a link, belongs to someone else or is open to others is refused.
# The slot is free as soon as the command ends, even if it left a process behind (a Maven or Kotlin
# daemon). TERM, INT or HUP to this script stops the command with TERM and keeps the slot until it has
# ended. One that comes while it still waits for a slot ends this script without starting the command
# (INT at the latest after the 5 s pause between two tries); one that comes just as the command is
# started stops it like a running one. SIGKILL can't be passed on, and QUIT isn't: a build whose wrapper
# was killed that way goes on without a slot. Nor can this script see a build that `timeout` itself lost: GNU coreutils
# 9.4 (Ubuntu 24.04; not 9.7) can end without stopping it when the signal comes as it starts it.
# The command ignores the signals this script's caller ignored and no others. bash starts a background job
# with INT and QUIT ignored, so the job's `trap -` puts back what bash found when it started (checked with
# bash 5.2 and 5.3); it needs no other program. If a bash did not do that, the command would run all the
# same, only with INT and QUIT ignored.
# Exit: the command's own code (of a stopped `timeout`: the build's code with GNU coreutils, 143 with
# uutils, as on Ubuntu 26.04), 75 no slot within 20 minutes, 77 the lock folder cannot be used, 130 INT
# while waiting for a slot.
# Until the command starts: without a trap bash drops an INT that comes while it waits for a program of
# its own (flock, sleep) that ends normally, and the command would start all the same.
trap 'exit 130' INT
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
      ( trap - INT QUIT; exec -- "$@" ) 9>&- <&0 &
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
