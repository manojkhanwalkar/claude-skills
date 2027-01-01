#!/usr/bin/env bash
# Print the number of changed lines that decides a PR's review (250 or more: an independent reviewer):
# the additions plus deletions of the checked-out branch against its base, committed but not
# necessarily pushed, without what documenter's own commits added.
# Usage: changed-lines.sh <base ref, such as origin/main> [--all]   (--all: leave nothing out, for an untrusted PR)
# A commit is documenter's when its subject starts with "Docs: " and comment_only_check.py passes on it.
# The count is the sum of the diffs between those commits, so a comment documenter reworded is not
# taken off twice, and never more than the whole diff. Whatever can't be checked is counted.
# A PR that adds, changes or deletes any .gitattributes file, in its diff or in any of its commits, gets
# nothing taken off: the whole diff counts.
# The PR's own .gitattributes and git's settings can't lower the count: every file is counted as text, so a
# real binary file counts too, and the comment check reads the files as committed.
# Exit: 0 with the count on stdout, otherwise not 0 and no count (never read that as a small PR).
set -euo pipefail
{ [ $# -eq 1 ] || { [ $# -eq 2 ] && [ "$2" = --all ]; }; } ||
  { echo "usage: changed-lines.sh <base ref> [--all]" >&2; exit 64; }
base=$1
check=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/../../documenter/scripts/comment_only_check.py
export GIT_NO_REPLACE_OBJECTS=1
# Counted from the patch: --numstat shows "-" for a file that an attribute or a setting makes binary, even
# with --text. Each option overrides something that could hide lines or change the count.
lines() {
  git diff --text --no-ext-diff --no-textconv --no-color --no-relative --find-renames --diff-algorithm=myers \
    --ignore-submodules=none --submodule=short --unified=0 "$1" -- |
    LC_ALL=C awk '/^diff --git /{hunks = 0} /^@@/{hunks = 1; next} hunks && /^[+-]/{s++} END {print s + 0}'
}

total=$(lines "$base...HEAD")
[ $# -eq 1 ] || { echo "$total"; exit; }
# Attributes decide what git shows of a file. Each commit is looked at, since a later one can undo a change,
# and a merge where it differs from all its parents.
attributes=':(top,icase,glob)**/.gitattributes'
net=$(git diff --name-only --no-relative --no-renames "$base...HEAD" -- "$attributes")
each=$(git log -c --full-history --format= --name-only --no-relative --no-renames --no-show-signature \
  "$base..HEAD" -- "$attributes")
[ -z "$net$each" ] || { echo "$total"; exit; }
commits=$(git log --first-parent --format='%H %P %s' "$base..HEAD")
tmp=$(mktemp -d)
trap 'git worktree remove --force "$tmp/wt" 2>/dev/null || true; rm -rf "$tmp"' EXIT

# The check reads the worktree, where an attribute such as ident can have rewritten a file: put the
# committed bytes back.
as_committed() { # commit, parent
  git diff --raw -z --no-renames --no-abbrev --no-relative --ignore-submodules=none "$2" "$1" -- |
    while IFS= read -r -d '' meta && IFS= read -r -d '' path; do
      read -r _ mode _ blob _ <<<"$meta"
      [[ $mode != 100* ]] || git cat-file blob "$blob" >"$tmp/wt/$path" || exit 1
    done
}

comment_only() { # commit, parent
  git worktree add -q --detach "$tmp/wt" "$1" >&2 || return 1
  local passed=1
  as_committed "$1" "$2" && python3 -I "$check" "$2" --repo "$tmp/wt" >/dev/null && passed=0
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
