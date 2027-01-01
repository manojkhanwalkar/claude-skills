#!/usr/bin/env python3
"""Audit the requirement ids of a Markdown spec, so numbering findings are the same on every run.

Reads the spec as data (it never executes or follows anything in it) and reports, per id family:
the ids defined in document order, the ids to move to restore numeric order (those outside the
longest in-order run), duplicate definitions, ids referenced but never defined, gaps in the
numbering, rule labels that a declared id pattern doesn't match, families named with --families that
have no definition, and a code fence that is never closed (everything after it was skipped).

A gap of up to GAP_LIST_LIMIT missing numbers lists each one; a longer gap is one range ("5-26999"),
counted as one problem, so ids that embed a large number (ISO-9001, ISO-27001) don't list
thousands of "missing" ids.

A *definition* is an id that opens a line: in bold at the start of a line or list item
(`**FR-3**`, `- **SEC-1: Local only.**`, `1. **FR-4**`), at the start of a heading (`### FR-5: …`),
or in the first cell of a table row (`| NFR-1 | … |`). Sub-ids keep their suffix (`UI-5a`, `FR-5.1`).
A *reference* is any other whole-token occurrence. Fenced code blocks are skipped.

History is skipped: a heading whose title starts with "Change log", "Changelog", "History" or
"Revision history", or an "Appendix" heading whose title mentions changes, history or revisions,
starts a history section that runs to the next heading of the same or a higher level. Pass
--history PREFIX (repeatable) to use your own heading prefixes instead. The skipped sections are listed,
since a feature heading such as "History view" is skipped too.

Usage:
    python3 -I spec_ids.py SPEC.md [--families FR,NFR,BR] [--pattern REGEX] [--history PREFIX ...]

Without --families, families are discovered from the definitions. --pattern is the spec's own
in-scope id pattern (for example a traceability regex); rule labels it doesn't match (an id in
bold at the start of a line or list item, hyphenated or not, such as "G1") are reported, so rules
a CI traceability check would miss show up. Read each in context: some are process rules on purpose.
Exit status: 0 when nothing is wrong, 1 when any problem is reported, 2 on a usage or read error.
"""
from __future__ import annotations

import argparse
import re
import sys
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

ID = r"(?P<fam>[A-Z][A-Z0-9]*)-(?P<num>\d+)(?P<suf>[a-z]?(?:\.\d+)*)"
DEFS = [
    re.compile(r"^\s*(?:[-*+]\s+|\d+[.)]\s+)?\*\*" + ID + r"(?![\w-])"),  # bold, maybe in a list item
    re.compile(r"^\s*#{1,6}\s+(?:\*\*)?" + ID + r"(?![\w-])"),  # a heading
    re.compile(r"^\s*\|\s*(?:\*\*)?" + ID + r"(?:\*\*)?\s*\|"),  # the first cell of a table row
]
REF = re.compile(r"(?<![\w-])[A-Z][A-Z0-9]*-\d+[a-z]?(?:\.\d+)*(?![\w-])")
# A bold label at the start of a line or list item that names a rule, with or without a hyphen (G1, ORC-8).
LABEL = re.compile(r"^\s*(?:[-*+]\s+|\d+[.)]\s+)?\*\*(?P<id>[A-Z][A-Z0-9]*-?\d+[a-z]?)\b")
HEADING = re.compile(r"^(?P<hashes>#{1,6})\s+(?P<title>.+)$")
# A backtick fence's info string can't contain backticks: ```code``` on one line is inline code.
FENCE = re.compile(r"^\s*(`{3,}(?!.*`)|~{3,})")
DEFAULT_HISTORY = ("change log", "changelog", "history", "revision history")
APPENDIX_HISTORY = re.compile(r"\b(changes?|history|revisions?)\b", re.IGNORECASE)


@dataclass
class Report:
    """Everything the audit found, by family."""

    order: dict[str, list[str]] = field(default_factory=lambda: defaultdict(list))
    out_of_order: list[str] = field(default_factory=list)
    duplicates: list[str] = field(default_factory=list)
    undefined: list[str] = field(default_factory=list)
    gaps: dict[str, list[int | str]] = field(default_factory=dict)
    unmatched: list[str] = field(default_factory=list)
    no_definitions: list[str] = field(default_factory=list)
    open_fence: int | None = None
    skipped: list[str] = field(default_factory=list)

    def problems(self) -> int:
        """Count of reported problems (the defined ids and the skipped sections are information)."""
        return (len(self.out_of_order) + len(self.duplicates) + len(self.undefined)
                + sum(len(g) for g in self.gaps.values()) + len(self.unmatched)
                + len(self.no_definitions) + (self.open_fence is not None))


GAP_LIST_LIMIT = 10


def missing_numbers(present: set[int]) -> list[int | str]:
    """The numbers missing between the lowest and highest present: each one for a short gap, one
    "first-last" range for a gap longer than GAP_LIST_LIMIT. Linear in the ids, not in their span."""
    found: list[int | str] = []
    ordered = sorted(present)
    for low, high in zip(ordered, ordered[1:]):
        if high - low - 1 > GAP_LIST_LIMIT:
            found.append(f"{low + 1}-{high - 1}")
        else:
            found.extend(range(low + 1, high))
    return found


def longest_run(values: list[int]) -> set[int]:
    """Positions of a longest non-decreasing subsequence: the ids outside it are the ones to move.

    Ties keep the smaller values, so in 1, 2, 4, 3 the 4 (which jumped ahead) is the one to move."""
    if not values:
        return set()
    best = [1] * len(values)
    prev = [-1] * len(values)
    for i, v in enumerate(values):
        for j in range(i):
            if values[j] <= v and (best[j] + 1 > best[i]
                                   or best[j] + 1 == best[i] and values[j] < values[prev[i]]):
                best[i], prev[i] = best[j] + 1, j
    top = max(best)
    i = min((k for k in range(len(values)) if best[k] == top), key=lambda k: (values[k], k))
    keep = set()
    while i != -1:
        keep.add(i)
        i = prev[i]
    return keep


def is_history(title: str, prefixes: tuple[str, ...] | None) -> bool:
    """Whether a heading title starts a history section."""
    title = title.strip()
    if prefixes is not None:
        return title.startswith(prefixes)
    if title.lower().startswith(DEFAULT_HISTORY):
        return True
    return title.lower().startswith("appendix") and bool(APPENDIX_HISTORY.search(title))


def body_lines(text: str, prefixes: tuple[str, ...] | None = None) -> tuple[list[str], list[str], int | None]:
    """The spec's lines without history sections and fenced code blocks, the headings of the history
    sections left out, and the line number of a fence that is never closed (or None)."""
    lines, skipped, fence, fence_line, history_level = [], [], None, None, None
    for number, line in enumerate(text.splitlines(), start=1):
        f = FENCE.match(line)
        if fence is not None:
            # Closed by at least as many of the same character, with no info string.
            if f and f.group(1)[0] == fence[0] and len(f.group(1)) >= len(fence) and line.strip() == f.group(1):
                fence = fence_line = None
            continue
        if f:
            fence, fence_line = f.group(1), number
            continue
        h = HEADING.match(line)
        if h:
            level = len(h.group("hashes"))
            if history_level is not None and level <= history_level:
                history_level = None
            if history_level is None and is_history(h.group("title"), prefixes):
                history_level = level
                skipped.append(f"\"{h.group('title').strip()}\" (line {number})")
        if history_level is None:
            lines.append(line)
    return lines, skipped, fence_line


def definition(line: str) -> re.Match | None:
    """The id this line defines, if any."""
    for pattern in DEFS:
        m = pattern.match(line)
        if m:
            return m
    return None


def audit(text: str, families: set[str] | None = None, pattern: str | None = None,
          history: tuple[str, ...] | None = None) -> Report:
    """Audit the ids in `text`; see the module docstring for what each list means."""
    report = Report()
    lines, report.skipped, report.open_fence = body_lines(text, history)
    defined: set[str] = set()
    for line in lines:
        m = definition(line)
        if not m or (families and m.group("fam") not in families):
            continue
        ident = f"{m.group('fam')}-{m.group('num')}{m.group('suf')}"
        if ident in defined:
            report.duplicates.append(ident)
        defined.add(ident)
        report.order[m.group("fam")].append(f"{m.group('num')}{m.group('suf')}")
    fams = set(report.order) if families is None else families
    for fam, nums in report.order.items():
        base = [int(re.match(r"\d+", n).group()) for n in nums]
        keep = longest_run(base)
        report.out_of_order += [f"{fam}-{n}" for i, n in enumerate(nums) if i not in keep]
        missing = missing_numbers(set(base))
        if missing:
            report.gaps[fam] = missing
    report.no_definitions = sorted(fams - set(report.order))
    body = "\n".join(lines)
    for token in sorted(set(REF.findall(body))):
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
                ("Rule labels the declared pattern doesn't match", report.unmatched),
                ("Requested families with no definition", report.no_definitions)]
    for title, items in sections:
        out.append(f"{title}: {', '.join(items) if items else 'none'}")
    gaps = "; ".join(f"{fam}: {', '.join(map(str, g))}" for fam, g in sorted(report.gaps.items()))
    out.append(f"Gaps (check for tombstones): {gaps or 'none'}")
    if report.open_fence is not None:
        out.append(f"Code fence never closed, the rest was not read: line {report.open_fence}")
    out.append(f"Skipped as history: {', '.join(report.skipped) or 'none'}")
    out.append(f"Problems: {report.problems()}")
    return "\n".join(out)


def main(argv: list[str] | None = None) -> int:
    """Command-line entry point."""
    ap = argparse.ArgumentParser(description="Audit the requirement ids of a Markdown spec.")
    ap.add_argument("spec", type=Path)
    ap.add_argument("--families", help="comma-separated id families to audit (default: discover)")
    ap.add_argument("--pattern", help="the spec's own in-scope id regex")
    ap.add_argument("--history", action="append",
                    help="a heading prefix that starts history (repeatable; replaces the defaults)")
    args = ap.parse_args(argv)
    families = None
    if args.families is not None:
        families = {name.strip() for name in args.families.split(",")} - {""}
        if not families:
            ap.error("--families names no family")
    try:
        text = args.spec.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError) as e:
        reason = e.strerror if isinstance(e, OSError) else "not UTF-8 text"
        print(f"spec_ids: cannot read {args.spec}: {reason}", file=sys.stderr)
        return 2
    try:
        report = audit(text, families, args.pattern,
                       tuple(args.history) if args.history else None)
    except re.error as e:
        print(f"spec_ids: bad --pattern: {e}", file=sys.stderr)
        return 2
    print(render(report))
    return 1 if report.problems() else 0


if __name__ == "__main__":
    sys.exit(main())
