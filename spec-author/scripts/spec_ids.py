#!/usr/bin/env python3
"""Audit the requirement ids of a Markdown spec, so numbering findings are the same on every run.

Reads the spec as data (it never executes or follows anything in it) and reports, per id family:
the ids defined in document order, the ids to move to restore numeric order (those outside the longest
in-order run), duplicate definitions, ids referenced
but never defined, gaps in the numbering, and id-like tokens that a declared id pattern doesn't match.

A *definition* is an id in bold at the start of a line or list item (`**FR-3**`, `- **REG-1: Demo only.**`).
A *reference* is any other whole-token occurrence. Text after a heading that starts with one of the
`--history` prefixes (default "Appendix", "Change log", "Changelog") is history: ids there are ignored.

Usage:
    python3 -I spec_ids.py SPEC.md [--families FR,NFR,BR] [--pattern REGEX] [--history PREFIX ...]

Without --families, families are discovered from the definitions. --pattern is the spec's own
in-scope id pattern (for example a traceability regex); rule labels it doesn't match (an id in
bold at the start of a line or list item, hyphenated or not) are reported, so rules such as "G1"
that a CI traceability check would miss show up.
Exit status: 0 when nothing is wrong, 1 when any problem is reported, 2 on a usage error.
"""
from __future__ import annotations

import argparse
import re
import sys
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

DEF = re.compile(r"^\s*(?:[-*]\s+)?\*\*(?P<fam>[A-Z][A-Z0-9]*)-(?P<num>\d+)(?P<suf>[a-z]?)\b")
HEADING = re.compile(r"^#{1,6}\s+(?P<title>.+)$")
# A bold label at the start of a line or list item that names a rule, with or without a hyphen (G1, ORC-8).
LABEL = re.compile(r"^\s*(?:[-*]\s+)?\*\*(?P<id>[A-Z][A-Z0-9]*-?\d+[a-z]?)\b")
DEFAULT_HISTORY = ("Appendix", "Change log", "Changelog")


@dataclass
class Report:
    """Everything the audit found, by family."""

    order: dict[str, list[str]] = field(default_factory=lambda: defaultdict(list))
    out_of_order: list[str] = field(default_factory=list)
    duplicates: list[str] = field(default_factory=list)
    undefined: list[str] = field(default_factory=list)
    gaps: dict[str, list[int]] = field(default_factory=dict)
    unmatched: list[str] = field(default_factory=list)

    def problems(self) -> int:
        """Count of reported problems (the defined-ids listing is information, not a problem)."""
        return (len(self.out_of_order) + len(self.duplicates) + len(self.undefined)
                + sum(len(g) for g in self.gaps.values()) + len(self.unmatched))


def longest_run(values: list[int]) -> set[int]:
    """Positions of a longest non-decreasing subsequence: the ids outside it are the ones to move."""
    best = [1] * len(values)
    prev = [-1] * len(values)
    for i, v in enumerate(values):
        for j in range(i):
            if values[j] <= v and (best[j] + 1 > best[i]
                                   or best[j] + 1 == best[i] and values[j] < values[prev[i]]):
                # On a tie, keep the smaller value earlier: the id that jumped ahead is the one to move.
                best[i], prev[i] = best[j] + 1, j
    i = max(range(len(values)), key=best.__getitem__) if values else -1
    keep = set()
    while i != -1:
        keep.add(i)
        i = prev[i]
    return keep


def body_lines(text: str, history: tuple[str, ...]) -> list[str]:
    """The spec's lines up to the first history heading."""
    lines = []
    for line in text.splitlines():
        m = HEADING.match(line)
        if m and m.group("title").strip().startswith(history):
            break
        lines.append(line)
    return lines


def audit(text: str, families: set[str] | None = None, pattern: str | None = None,
          history: tuple[str, ...] = DEFAULT_HISTORY) -> Report:
    """Audit the ids in `text`; see the module docstring for what each list means."""
    lines = body_lines(text, history)
    report = Report()
    seen: set[str] = set()
    defined: set[str] = set()
    for line in lines:
        m = DEF.match(line)
        if not m or (families and m.group("fam") not in families):
            continue
        ident = f"{m.group('fam')}-{m.group('num')}{m.group('suf')}"
        if ident in seen:
            report.duplicates.append(ident)
        seen.add(ident)
        defined.add(ident)
        report.order[m.group("fam")].append(f"{m.group('num')}{m.group('suf')}")
    fams = set(report.order) if families is None else families
    for fam, nums in report.order.items():
        base = [int(re.match(r"\d+", n).group()) for n in nums]
        keep = longest_run(base)
        report.out_of_order += [f"{fam}-{n}" for i, n in enumerate(nums) if i not in keep]
        present = set(base)
        missing = [n for n in range(min(present), max(present) + 1) if n not in present]
        if missing:
            report.gaps[fam] = missing
    body = "\n".join(lines)
    for token in sorted(set(re.findall(r"\b[A-Z][A-Z0-9]*-\d+[a-z]?\b", body))):
        if token.split("-")[0] in fams and token not in defined:
            report.undefined.append(token)
    if pattern:
        scope = re.compile(pattern)
        labels = {m.group("id") for line in lines if (m := LABEL.match(line))}
        report.unmatched = sorted(label for label in labels if not scope.search(label))
    return report


def render(report: Report) -> str:
    """The report as plain text, one section per kind of finding."""
    out = ["Defined, in document order:"]
    out += [f"  {fam}: {', '.join(nums)}" for fam, nums in sorted(report.order.items())]
    sections = [("Out of numeric order", report.out_of_order), ("Duplicate definitions", report.duplicates),
                ("Referenced but not defined", report.undefined),
                ("Rule labels the declared pattern doesn't match", report.unmatched)]
    for title, items in sections:
        out.append(f"{title}: {', '.join(items) if items else 'none'}")
    gaps = "; ".join(f"{fam}: {', '.join(map(str, g))}" for fam, g in sorted(report.gaps.items()))
    out.append(f"Gaps (check for tombstones): {gaps or 'none'}")
    out.append(f"Problems: {report.problems()}")
    return "\n".join(out)


def main(argv: list[str] | None = None) -> int:
    """Command-line entry point."""
    ap = argparse.ArgumentParser(description="Audit the requirement ids of a Markdown spec.")
    ap.add_argument("spec", type=Path)
    ap.add_argument("--families", help="comma-separated id families to audit (default: discover)")
    ap.add_argument("--pattern", help="the spec's own in-scope id regex")
    ap.add_argument("--history", nargs="*", default=list(DEFAULT_HISTORY),
                    help="heading prefixes that start history (ids there are ignored)")
    args = ap.parse_args(argv)
    try:
        text = args.spec.read_text(encoding="utf-8")
    except OSError as e:
        print(f"spec_ids: cannot read {args.spec}: {e.strerror}", file=sys.stderr)
        return 2
    try:
        report = audit(text, set(args.families.split(",")) if args.families else None,
                       args.pattern, tuple(args.history))
    except re.error as e:
        print(f"spec_ids: bad --pattern: {e}", file=sys.stderr)
        return 2
    print(render(report))
    return 1 if report.problems() else 0


if __name__ == "__main__":
    sys.exit(main())
