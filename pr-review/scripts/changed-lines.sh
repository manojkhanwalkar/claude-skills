#!/usr/bin/env bash
# Print the number of changed lines that decides a PR's review (250 or more: an independent reviewer):
# the additions plus deletions of the checked-out branch against its base, committed but not
# necessarily pushed, without what documenter's own commits added.
# Usage: changed-lines.sh <base ref, such as origin/main> [--all]   (--all: leave nothing out, for an untrusted PR)
# A commit is documenter's when its subject starts with "Docs: " and comment_only_check.py passes on it.
# The count is the sum of the diffs between those commits, so a comment documenter reworded is not
# taken off twice, and never more than the whole diff. Whatever can't be checked is counted.
# Exit: 0 with the count on stdout, otherwise not 0 and no count (never read that as a small PR).
set -euo pipefail
{ [ $# -eq 1 ] || { [ $# -eq 2 ] && [ "$2" = --all ]; }; } ||
  { echo "usage: changed-lines.sh <base ref> [--all]" >&2; exit 64; }
base=$1
check=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/../../documenter/scripts/comment_only_check.py
lines() { git diff --numstat "$1" | awk '{s += $1 + $2} END {print s + 0}'; }

total=$(lines "$base...HEAD")
[ $# -eq 1 ] || { echo "$total"; exit; }
commits=$(git log --first-parent --format='%H %P %s' "$base..HEAD")
tmp=$(mktemp -d)
trap 'git worktree remove --force "$tmp/wt" 2>/dev/null || true; rm -rf "$tmp"' EXIT

comment_only() { # commit, parent
  git worktree add -q --detach "$tmp/wt" "$1" >&2 || return 1
  local passed=1
  python3 -I "$check" "$2" --repo "$tmp/wt" >/dev/null && passed=0
  git worktree remove --force "$tmp/wt" >&2 || return 1
  return $passed
}

count=0 end=HEAD
# Newest first. A merge has a second parent before its subject, so it never matches.
while read -r commit parent subject; do
  if [[ $subject == "Docs: "* ]] && comment_only "$commit" "$parent" </dev/null; then
    part=$(lines "$commit..$end")
    count=$((count + part))
    end=$parent
  fi
done <<<"$commits"
part=$(lines "$base...$end")
count=$((count + part))
echo $((count < total ? count : total))
