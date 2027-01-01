#!/usr/bin/env bash
# Runs every skill script's unit tests (and the validator's) under coverage, combines the results,
# and fails when the total or any one file is below the coverage gate (a small untested script barely
# moves the total). A Python file in a folder with no tests fails the run too, so a new script can't
# slip past the gate. Run from the repository root:
#   python3 -m pip install -r tools/requirements.txt && tools/run_tests.sh
set -euo pipefail
GATE="${COVERAGE_GATE:-95}"
ROOT="$(pwd)"
rm -f "$ROOT"/.coverage "$ROOT"/.coverage.*
# Combine whatever was measured, even when a test fails, so CI can still show the report.
trap 'python3 -m coverage combine --quiet --data-file="$ROOT/.coverage" >/dev/null 2>&1 || true' EXIT

# Every folder holding tracked Python code must have tests beside it (git ls-files: ignored folders
# such as a local venv or synced/ don't count).
untested=0
while IFS= read -r dir; do
  if ! compgen -G "$dir/test_*.py" >/dev/null; then
    echo "No tests for the Python code in $dir (add test_*.py next to it)" >&2
    untested=1
  fi
done < <(git ls-files '*.py' | grep -v '/test_[^/]*\.py$' | grep -v '^test_' | xargs -r -n1 dirname | sort -u)
[[ $untested -eq 0 ]] || exit 1

while IFS= read -r dir; do
  echo "== $dir"
  # Each test imports its module from its own directory, so run from there.
  (cd "$dir" && python3 -m coverage run --parallel-mode --data-file="$ROOT/.coverage" \
      --source=. --omit='test_*.py' -m unittest -q)
done < <(git ls-files '*test_*.py' | xargs -r -n1 dirname | sort -u)

python3 -m coverage combine --quiet --data-file="$ROOT/.coverage"
trap - EXIT
failed=0
python3 -m coverage report --data-file="$ROOT/.coverage" --fail-under="$GATE" || failed=1
python3 -m coverage json --quiet --data-file="$ROOT/.coverage" -o - | python3 -c '
import json, sys
gate = float(sys.argv[1])
files = {name: f["summary"]["percent_covered"] for name, f in json.load(sys.stdin)["files"].items()}
low = {name: percent for name, percent in sorted(files.items()) if percent < gate}
for name, percent in low.items():
    print(f"{name}: {percent:.1f}% covered, below the {gate:g}% every file needs", file=sys.stderr)
sys.exit(1 if low else 0)' "$GATE" || failed=1
exit "$failed"
