#!/usr/bin/env python3
"""Is a deep review due? Counts from GitHub, so a missing or stale memory counter cannot hide it.

Usage (in the repository): deep_review_due.py --base <default> [--since MERGED_AT] [--deferred]
Prints one JSON line: {"status": "not-due"|"due"|"deferred", "count": N, "last": PR number or null}.
`count` is the code-changing PRs merged since the last deep review: a merged PR whose branch is
`deep-review/...` or whose title starts `Deep review:`, or `--since` (from memory) when that is later.
`--since` is an ISO date or time (no offset means UTC); anything else, or a future time, exits 2: a bad
memory value must not hide a due review. `--deferred` (a recorded user decision) holds only below the
ceiling.
"""
import argparse
import datetime
import json
import re
import subprocess

CLOCK_SLACK = datetime.timedelta(minutes=1)  # GitHub's clock may be a little ahead of this one
FIELDS = "number,mergedAt,author,title,headRefName,files"
# Markdown that is the product (skills, agent definitions, prompt templates) counts as code.
PRODUCT = re.compile(r"(^|/)SKILL\.md$|(^|/)\.claude/agents/|^templates/")
NOT_CODE = re.compile(r"^\.github/|^docs/|^LICENSE|\.(md|markdown|rst|adoc)$")


def merged_prs(base, limit=200):
    """Every merged PR into `base`; the limit grows until the list is not cut off."""
    while True:
        out = subprocess.run(
            ["gh", "pr", "list", "--state", "merged", "--base", base, "--limit", str(limit),
             "--json", FIELDS], capture_output=True, text=True, check=True, timeout=120).stdout
        prs = json.loads(out)
        if len(prs) < limit:
            return prs
        limit *= 4


def utc_time(text):
    """`text` in the form of gh's mergedAt (2026-01-31T09:00:00Z), so the two compare as text."""
    if not text:
        return ""
    try:
        time = datetime.datetime.fromisoformat(re.sub(r"[Zz]$", "+00:00", text.strip()))
        if time.tzinfo is None:
            time = time.replace(tzinfo=datetime.timezone.utc)
        time = time.astimezone(datetime.timezone.utc)
    except (ValueError, OverflowError):
        raise argparse.ArgumentTypeError(f"not an ISO date or time: {text!r}") from None
    if time > datetime.datetime.now(datetime.timezone.utc) + CLOCK_SLACK:
        raise argparse.ArgumentTypeError(f"in the future: {text!r}")
    return time.replace(microsecond=0, tzinfo=None).isoformat() + "Z"


def is_deep_review(pr):
    return pr["headRefName"].startswith("deep-review/") or pr["title"].startswith("Deep review:")


def changes_code(pr):
    if "dependabot" in (pr.get("author") or {}).get("login", ""):
        return False
    paths = [f["path"] for f in pr["files"]]
    # gh returns at most 100 files; a longer list may hide code, so count it.
    return len(paths) >= 100 or any(PRODUCT.search(p) or not NOT_CODE.search(p) for p in paths)


def check(prs, since="", deferred=False, cadence=10, ceiling=30):
    reviews = [p for p in prs if is_deep_review(p)]
    last = max(reviews, key=lambda p: p["mergedAt"], default=None)
    after = max(since, last["mergedAt"] if last else "")
    count = sum(1 for p in prs
                if p["mergedAt"] > after and not is_deep_review(p) and changes_code(p))
    status = "not-due"
    if count >= cadence:
        status = "deferred" if deferred and count < ceiling else "due"
    return {"status": status, "count": count, "last": last["number"] if last else None}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--base", required=True)
    parser.add_argument("--since", type=utc_time, default="",
                        help="mergedAt of the last deep review in memory")
    parser.add_argument("--deferred", action="store_true")
    parser.add_argument("--cadence", type=int, default=10)
    parser.add_argument("--ceiling", type=int, default=30)
    args = parser.parse_args(argv)
    print(json.dumps(check(merged_prs(args.base), args.since, args.deferred,
                           args.cadence, args.ceiling)))


if __name__ == "__main__":
    main()
