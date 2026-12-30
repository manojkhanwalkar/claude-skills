#!/bin/bash
# Fast inner loop, NO Maven: javac (no Error Prone, no Checkstyle) + JUnit launcher, prints failing test names
# (FAIL = assertion failure, ERROR = any other failure).
# Usage: fast-test.sh <worktree> <fully.qualified.TestClass>...
# - Dependency jars come from a surefire report of an earlier Maven build in the worktree.
# - The baseline (all sources at HEAD) is compiled ONCE per commit into a cache dir; each call then
#   recompiles only the files that differ from HEAD (tracked changes + untracked), so a mutant costs
#   about the javac time of one file plus the test run.
# - It never writes into the worktree or its target/.
# Exit: 0 all passed, 1 test failures, 2 setup problem, 3 compile error.
set -u
WT="$1"; shift
HERE="$(cd "$(dirname "$0")" && pwd)"
cd "$WT" || exit 2
XML=$(ls target/surefire-reports/TEST-*.xml 2>/dev/null | head -1)
[ -n "$XML" ] || { echo "no surefire report: run one Maven build in $WT first"; exit 2; }
ALL=$(grep -o 'name="surefire.test.class.path" value="[^"]*' "$XML" | head -1 | sed 's/.*value="//')
JARS=$(echo "$ALL" | tr ':' '\n' | grep -v '/target/' | tr '\n' ':')
LAUNCH=$(ls ~/.m2/repository/org/junit/platform/junit-platform-launcher/6.1.3/*.jar | head -1)
DEPS="${JARS}${LAUNCH}"
HEAD_SHA=$(git rev-parse --short HEAD)
BASE="$HERE/base-$(basename "$PWD")-$HEAD_SHA"
if [ ! -d "$BASE" ]; then
  rm -rf "$HERE"/base-"$(basename "$PWD")"-*
  mkdir -p "$BASE.tmp"
  git ls-files 'src/main/java/*.java' 'src/test/java/*.java' > "$BASE.tmp/files.txt"
  # compile the committed versions (git show) so local edits do not leak into the baseline
  SRC=$(mktemp -d "$HERE/src.XXXXXX")
  git archive HEAD src | tar -x -C "$SRC"
  ( cd "$SRC" && find src/main/java src/test/java -name '*.java' > files.txt && javac -proc:none -nowarn -d "$BASE.tmp" -cp "$DEPS" @files.txt 2>&1 | grep -E "error" | head -10 )
  [ -n "$(find "$BASE.tmp" -name '*.class' -print -quit)" ] || { echo "baseline compile failed"; rm -rf "$SRC" "$BASE.tmp"; exit 2; }
  mkdir -p "$BASE" && cp -r "$BASE.tmp"/. "$BASE"/ && rm -rf "$BASE.tmp"
  [ -d "$WT/src/main/resources" ] && true
  rm -rf "$SRC"
fi
if [ ! -f "$HERE/RunTests.class" ] || [ "$HERE/RunTests.java" -nt "$HERE/RunTests.class" ]; then
  javac -d "$HERE" -cp "$DEPS" "$HERE/RunTests.java" || exit 2
fi
OUT=$(mktemp -d "$HERE/out.XXXXXX")
trap 'rm -rf "$OUT"' EXIT
FILES=$( { git diff --name-only HEAD -- 'src/main/java/*.java' 'src/test/java/*.java'; git ls-files --others --exclude-standard -- 'src/main/java/*.java' 'src/test/java/*.java'; } | sort -u)
if [ -n "$FILES" ]; then
  # shellcheck disable=SC2086
  javac -proc:none -nowarn -d "$OUT" -cp "$BASE:$DEPS" $FILES 2>&1 | grep -E "error" | head -20
  [ "${PIPESTATUS[0]}" = 0 ] || { echo COMPILE-FAIL; exit 3; }
fi
RES="$WT/src/main/resources:$WT/src/test/resources"
timeout -s KILL 120 java -cp "$OUT:$BASE:$RES:$DEPS:$HERE" RunTests "$@" 2>&1 | grep -E "^TESTS|^FAIL|^ERROR"
exit "${PIPESTATUS[0]}"
