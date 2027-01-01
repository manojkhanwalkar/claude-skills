#!/bin/bash
# Fast inner loop, NO Maven: javac (no Error Prone, no Checkstyle) + JUnit launcher, prints failing test names
# (FAIL = assertion failure, ERROR = any other failure).
# Usage: fast-test.sh <worktree> <fully.qualified.TestClass>...
# - Dependency jars come from a surefire report of an earlier Maven build in the worktree, and the
#   JUnit launcher of the same version from beside the platform engine it lists.
# - The baseline (all sources at HEAD) is compiled ONCE per commit into a cache dir; each call then
#   recompiles only the files that differ from HEAD (tracked changes + untracked), so a mutant costs
#   about the javac time of one file plus the test run. The class of a deleted source stays in the
#   baseline until the deletion is committed.
# - The cache dir is per worktree path, so worktrees can share one copy of these scripts.
# - It never writes into the worktree or its target/. Its temporary folder is made in $FAST_TEST_TMP when set
#   (fast-mutate.py sets it, and removes what a stopped run left), else beside this script.
# Exit: 0 all passed, 1 test failures, 2 setup problem or no test started, 3 compile error,
# 143 stopped by a signal while the baseline was compiled.
set -u
[ $# -ge 2 ] || { echo "usage: fast-test.sh <worktree> <TestClass>..."; exit 2; }
WT=$(cd "$1" && pwd -P) || exit 2
shift
HERE="$(cd "$(dirname "$0")" && pwd)"
cd "$WT" || exit 2
XML=$(ls target/surefire-reports/TEST-*.xml 2>/dev/null | head -1)
[ -n "$XML" ] || { echo "no surefire report: run one Maven build in $WT first"; exit 2; }
ALL=$(grep -o 'name="surefire.test.class.path" value="[^"]*' "$XML" | head -1 | sed 's/.*value="//')
JARS=$(echo "$ALL" | tr ':' '\n' | grep -v '/target/' | tr '\n' ':')
ENGINE=$(echo "$JARS" | tr ':' '\n' | grep '/junit-platform-engine-[^/]*\.jar$' | head -1)
LAUNCH=${ENGINE//junit-platform-engine/junit-platform-launcher}
[ -f "$LAUNCH" ] || { echo "no JUnit launcher jar for the class path in $XML (looked for: ${LAUNCH:-a platform engine})"; exit 2; }
DEPS="${JARS}${LAUNCH}"
HEAD_SHA=$(git rev-parse HEAD) || exit 2
KEY=$(printf %s "$WT" | sha256sum | cut -c1-16)
BASE="$HERE/base-$KEY-$HEAD_SHA"
WORK=''
trap '[ -z "$WORK" ] || rm -rf "$WORK"' EXIT
WORK=$(mktemp -d "${FAST_TEST_TMP:-$HERE}/tmp.XXXXXX") || exit 2
OUT="$WORK/out"
mkdir "$OUT" || exit 2
if [ ! -d "$BASE" ]; then
  # Not $BASE itself: another run of this worktree may have stored it a moment ago.
  for old in "$HERE/base-$KEY"-*; do
    [ "$old" = "$BASE" ] || rm -rf "$old"
  done
  # A signal waits until javac has ended, or javac would write into the folder that is being removed.
  trap 'exit 143' TERM INT HUP
  # compile the committed versions (git show) so local edits do not leak into the baseline
  TMP="$WORK/base" SRC="$WORK/src"
  mkdir "$TMP" "$SRC" || exit 2
  git archive HEAD src | tar -x -C "$SRC"
  ( cd "$SRC" && find src/main/java src/test/java -name '*.java' > files.txt && javac -proc:none -nowarn -d "$TMP" -cp "$DEPS" @files.txt 2>&1 | grep -E "error" | head -10 )
  [ -n "$(find "$TMP" -name '*.class' -print -quit)" ] || { echo "baseline compile failed"; exit 2; }
  # Renamed whole, so no run sees half a baseline; when another run was first, its copy is used.
  mv -T "$TMP" "$BASE" 2>/dev/null
  [ -d "$BASE" ] || { echo "could not store the baseline in $HERE"; exit 2; }
  trap - TERM INT HUP
fi
if [ ! -f "$HERE/RunTests.class" ] || [ "$HERE/RunTests.java" -nt "$HERE/RunTests.class" ]; then
  mkdir "$WORK/run" && javac -d "$WORK/run" -cp "$DEPS" "$HERE/RunTests.java" && mv "$WORK/run"/*.class "$HERE/" || exit 2
fi
# Paths from this folder, not from the repository's root (--relative; ls-files does so by itself), and
# as they are (-z), not quoted.
mapfile -d '' -t FILES < <({ git diff -z --relative --name-only --diff-filter=d HEAD -- 'src/main/java/*.java' 'src/test/java/*.java'; git ls-files -z --others --exclude-standard -- 'src/main/java/*.java' 'src/test/java/*.java'; } | sort -zu)
if [ ${#FILES[@]} -gt 0 ]; then
  javac -proc:none -nowarn -d "$OUT" -cp "$BASE:$DEPS" "${FILES[@]}" 2>&1 | grep -E "error" | head -20
  [ "${PIPESTATUS[0]}" = 0 ] || { echo COMPILE-FAIL; exit 3; }
fi
RES="$WT/src/main/resources:$WT/src/test/resources"
timeout -s KILL 120 java -cp "$OUT:$BASE:$RES:$DEPS:$HERE" RunTests "$@" 2>&1 | grep -E "^TESTS|^FAIL|^ERROR"
exit "${PIPESTATUS[0]}"
