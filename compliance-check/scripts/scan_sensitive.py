#!/usr/bin/env python3
"""Scan source trees for regulated data that should not be there.

Finds leads for the compliance-check skill:
  pan       a 13-19 digit number that passes the Luhn check and has a card-brand
            prefix (possible primary account number, PCI DSS 3.x)
  test-pan  a well-known payment-network test number (fine in tests, never in prod config)
  ssn       a US Social Security number in NNN-NN-NNNN form with valid ranges
  example-ssn  a well-known placeholder SSN such as 123-45-6789
  sad       a field or key that looks like sensitive authentication data
            (CVV/CVC, track data, PIN block) - storing it after authorization is
            prohibited (PCI DSS 3.3.1)
  log-pii   a log/print call that mentions a sensitive field name

Hits in test paths are tagged [test] (JSON: "in_test": true), going by the path below the
repository root. Synthetic data in tests is usually fine; real-looking data in tests or
fixtures that ship is not.

Every hit is a lead, not a finding: read the code before reporting it.
Matched values are never printed in full - only the last four characters.

Usage:
  scan_sensitive.py [PATH ...]           scan files or directories (default .)
  scan_sensitive.py --files-from -       read file paths from stdin (e.g. git diff --name-only);
                                         an empty list scans nothing
  scan_sensitive.py --json ...           one JSON object per line instead of text

Exit status 2 when a path given on the command line doesn't exist, else 0. What could not be scanned
(missing, over 2 MB, binary or UTF-16, unreadable, or a given file whose type is in SKIP_SUFFIXES) is
reported on stderr: up to 50 names, then the count per reason. A folder walk leaves out the folders in
SKIP_DIRS (dependencies, build output) and the types in SKIP_SUFFIXES (images, archives, PDFs, media,
compiled files) without a word.

Standard library only. Reads files as data; never executes or imports them.
"""
from __future__ import annotations

import argparse
import codecs
import collections
import functools
import json
import os
import re
import stat
import sys
from typing import Iterator, NamedTuple

MAX_FILE_BYTES = 2 * 1024 * 1024
MAX_NAMED = 50  # paths named on stderr; the rest are only counted
SKIP_DIRS = {
    ".git", ".hg", ".svn", "node_modules", "target", "build", "dist", "out", ".gradle", ".idea",
    ".venv", "venv", "__pycache__", ".mypy_cache", ".pytest_cache", ".tox", ".next", ".nuxt", ".svelte-kit",
    ".output", "coverage", "htmlcov", "vendor", "storybook-static", ".lighthouseci",
}
SKIP_SUFFIXES = (
    ".png", ".jpg", ".jpeg", ".gif", ".ico", ".pdf", ".zip", ".jar", ".class",
    ".gz", ".tar", ".woff", ".woff2", ".ttf", ".eot", ".mp4", ".mp3", ".so",
    ".dll", ".exe", ".bin", ".lock", ".min.js", ".map",
    ".webp", ".avif", ".heic", ".bmp", ".tif", ".tiff", ".icns", ".otf", ".webm", ".mov", ".wav", ".ogg",
    ".pyc", ".pyo", ".o", ".a", ".dylib", ".wasm",
)  # not databases or office files: those can hold regulated data, so they are reported as not scanned

# Well-known test PANs published by card networks and processors.
TEST_PANS = {
    "4111111111111111", "4012888888881881", "4222222222222", "4242424242424242",
    "4000056655665556", "5555555555554444", "5105105105105100", "2223003122003222",
    "5200828282828210", "378282246310005", "371449635398431", "378734493671000",
    "6011111111111117", "6011000990139424", "3530111333300000", "3566002020360505",
    "30569309025904", "38520000023237", "6200000000000005", "4000000000000002",
    "4000000000009995", "4000002500003155",
}

# Placeholder SSNs that appear in documentation and samples (and the famous
# Woolworth wallet-card number). Never issued to a real person for that use.
EXAMPLE_SSNS = {"123-45-6789", "078-05-1120", "219-09-9999", "111-11-1111", "222-22-2222", "333-33-3333"}

# A run of digit groups joined by single spaces or hyphens, not part of a decimal.
# Each run is split into groups and every window of consecutive groups holding
# 13-19 digits is tried, so "exp 12/25 4539 1488 0343 6467" still finds the PAN.
DIGIT_RUN = re.compile(r"(?<!\d)(?<!\d\.)\d+(?:[ -]\d+)*(?!\d|\.\d)")
DIGIT_GROUP = re.compile(r"\d+")
# Brand prefixes: Visa 4; Mastercard 51-55, 2221-2720; Amex 34/37; Discover 6011/64/65;
# Diners 36/38/300-305; JCB 3528-3589; UnionPay 62; Maestro 50/56-58/60/63/67.
BRAND_PREFIX = re.compile(
    r"^(4|5[1-5]|2(2[2-9][1-9]|2[3-9]\d|[3-6]\d\d|7[01]\d|720)|3[47]|6[02-57]|"
    r"3(0[0-5]|[68])|35(2[89]|[3-8]\d)|5[06-8])"
)
SSN = re.compile(r"(?<![\d-])(?!000|666|9\d\d)(\d{3})-(?!00)(\d{2})-(?!0000)(\d{4})(?![\d-])")
# Matched against normalised copies of the line (camelCase split with "_", lower
# case) so snake_case, camelCase and SCREAMING_CASE names all hit.
SAD_FIELD = re.compile(
    r"(?<![a-z0-9])(cvv2?|cvc2?|cav2|card_?verification(_?(code|value))?|security_?code|"
    r"track_?[12]|track_?data|mag_?stripe|pin_?block)(?![a-z0-9])"
)
HUMP = re.compile(r"(?<=[a-z0-9])(?=[A-Z])")  # card|Cvv
ACRONYM = re.compile(r"(?<=[A-Z])(?=[A-Z][a-z])")  # CVV|Code, but also PI|Nblock


def sad_field(line: str) -> re.Match | None:
    """The first sensitive-authentication-data name in the line. An acronym's end can't be told from its
    letters (CVVCode, PINblock), so the line is read both without and with a split there."""
    humps = HUMP.sub("_", line)
    return SAD_FIELD.search(humps.lower()) or SAD_FIELD.search(ACRONYM.sub("_", humps).lower())


# Logger names, also with leading underscores (self._logger: "_" passes the lookbehind) and Kotlin's
# lambda form. No "_*" before the name and one whitespace run per gap: both made a long run of
# underscores or spaces quadratic.
LOG_CALL = re.compile(
    r"(?<![A-Za-z0-9])(log(ger)?|LOG|LOGGER|console|logging|Log|slf4j|print(ln|f)?|System\.(out|err))"
    r"\s*(\.\s*\w+\s*)?[({]",
)
SENSITIVE_NAME = re.compile(
    r"(ssn|social_?security|tax_?id|\btin\b|\bpan\b|card_?number|cc_?num|account_?number|"
    r"iban|routing_?number|cvv|cvc|dob\b|date_?of_?birth|passport|driver_?licen[cs]e|"
    r"password|passwd|secret|api_?key|access_?token|credit_?report|first_?name|"
    r"last_?name|full_?name|email|phone|address)",
    re.IGNORECASE,
)


# Test directories, and test file names by language convention. File-name rules
# are tied to source extensions so data files such as CREDIT.csv or AUDIT.txt are
# never mistaken for tests.
TEST_PATH = re.compile(
    r"(^|[/\\])(tests?|__tests__|spec|fixtures?|testdata|src[/\\]test)[/\\]|"
    r"(^|[/\\])\w*[a-z0-9](Test|Tests|IT)\.(java|kt|groovy|scala|cs)$|"
    r"(^|[/\\])\w*Spec\.(groovy|scala|kt)$|"
    r"(^|[/\\])test_[^/\\]*\.py$|"
    r"(^|[/\\])[^/\\]*_(test\.(py|go)|spec\.rb)$|"
    r"(^|[/\\])[^/\\]*\.(test|spec)\.[cm]?[jt]sx?$"
)


class Hit(NamedTuple):
    """One lead: the file, the 1-based line, the kind, a masked detail, and whether the path is a test path."""
    path: str
    line: int
    kind: str
    detail: str
    in_test: bool = False


def luhn_ok(digits: str) -> bool:
    total = 0
    for i, ch in enumerate(reversed(digits)):
        n = ord(ch) - 48
        if i % 2:
            n *= 2
            if n > 9:
                n -= 9
        total += n
    return total % 10 == 0


def mask(value: str) -> str:
    return "…" + value[-4:]


def pan_hits(line: str) -> Iterator[tuple[str, str]]:
    """(kind, detail) for each PAN-like window of digit groups in the line."""
    for run in DIGIT_RUN.finditer(line):
        groups = DIGIT_GROUP.findall(run.group(0))
        i = 0
        while i < len(groups):
            found = None
            digits = ""
            for j in range(i, len(groups)):
                digits += groups[j]
                if len(digits) > 19:
                    break
                if len(digits) < 13 or len(set(digits)) == 1:
                    continue
                if digits in TEST_PANS:
                    found = ("test-pan", mask(digits), j)
                elif luhn_ok(digits) and BRAND_PREFIX.match(digits):
                    found = ("pan", f"{len(digits)} digits {mask(digits)}", j)
                if found:
                    break
            if found:
                yield found[0], found[1]
                i = found[2] + 1  # don't report overlapping windows
            else:
                i += 1


def shown(path: str) -> str:
    """A path as it is printed: a card number or SSN in a file name is masked too."""
    path = SSN.sub(lambda m: mask(m.group(0)), path)
    return DIGIT_RUN.sub(lambda m: mask(m.group(0)) if any(pan_hits(m.group(0))) else m.group(0), path)


def scan_line(path: str, lineno: int, line: str) -> Iterator[Hit]:
    """Leads on one line: card numbers, SSNs, sensitive authentication data and logged sensitive fields.

    Values are masked in the detail, never printed in full.
    """
    for kind, detail in pan_hits(line):
        yield Hit(path, lineno, kind, detail)
    for m in SSN.finditer(line):
        kind = "example-ssn" if m.group(0) in EXAMPLE_SSNS else "ssn"
        yield Hit(path, lineno, kind, mask(m.group(0)))
    sad = sad_field(line)
    if sad:
        yield Hit(path, lineno, "sad", sad.group(0))
    if LOG_CALL.search(line):
        name = SENSITIVE_NAME.search(line)
        if name:
            yield Hit(path, lineno, "log-pii", name.group(0))


def walk(root: str, skipped: list) -> Iterator[str]:
    if os.path.isfile(root):
        yield root
        return
    for dirpath, dirnames, filenames in os.walk(root, onerror=lambda e: skipped.append((e.filename, "unreadable folder"))):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
        for name in filenames:
            yield os.path.join(dirpath, name)


def iter_files(roots: list[str], skipped: list) -> Iterator[tuple[str, str]]:
    """(path, root it was found under) of each file once, even when roots overlap (a file and its
    directory, or a path listed twice).

    Paths are compared after normalisation, not symlink resolution: scan_file skips symlinks,
    so resolving one here could hide the real file it points to.
    """
    seen: set[str] = set()
    for root in roots:
        for path in walk(root, skipped):
            key = os.path.normcase(os.path.abspath(path))
            if key not in seen:
                seen.add(key)
                yield path, root


@functools.lru_cache(maxsize=None)
def repo_root(folder: str) -> str | None:
    """The nearest folder at or above an absolute folder that holds .git (a file in a worktree), or None."""
    while not os.path.lexists(os.path.join(folder, ".git")):
        parent = os.path.dirname(folder)
        if parent == folder:
            return None
        folder = parent
    return folder


def test_part(path: str, root: str) -> str:
    """The part of a path that can mark a test: below the repository, since a folder above it named test says
    nothing about the project.

    Outside a repository it is the part below the scan root (a file's own folder), or the path as given when
    it lies inside the current folder. So src/test/java scanned on its own by absolute path, with no .git
    above it, is not tagged: a missing tag gets a lead read, a wrong one gets it dismissed.
    """
    full = os.path.abspath(path)
    repo = repo_root(os.path.dirname(full))
    if repo:
        return os.path.relpath(full, repo)
    if os.path.isabs(root) or os.path.normpath(root).split(os.sep)[0] == "..":
        return os.path.relpath(path, root if os.path.isdir(root) else os.path.dirname(root))
    return path


def read_text(path: str) -> tuple[str | None, str]:
    """A file's text, or None and the reason why the file can't be scanned."""
    try:
        st = os.lstat(path)
        # Regular files only: no symlinks, FIFOs or devices (a FIFO would block forever).
        if not stat.S_ISREG(st.st_mode):
            return None, "not a regular file"
        with open(path, "rb") as fh:
            data = fh.read(MAX_FILE_BYTES + 1)
    except OSError as error:
        return None, f"unreadable ({error.strerror})"
    if len(data) > MAX_FILE_BYTES:
        return None, f"larger than {MAX_FILE_BYTES // 1024 // 1024} MB"
    if b"\0" in data[:8192] or data.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        return None, "binary or UTF-16"
    return data.decode("utf-8", errors="replace"), ""


def scan_file(path: str, skipped: list, root: str) -> Iterator[Hit]:
    """Leads for one file, tagged in_test for test paths; nothing for skipped suffixes. A file that can't be
    read as text goes to `skipped` with the reason."""
    if path.lower().endswith(SKIP_SUFFIXES):
        return
    text, reason = read_text(path)
    if text is None:
        skipped.append((path, reason))
        return
    in_test = bool(TEST_PATH.search(test_part(path, root)))
    for lineno, line in enumerate(text.splitlines(), start=1):
        for hit in scan_line(path, lineno, line):
            yield hit._replace(in_test=in_test)


def read_list(name: str) -> list[str]:
    """The paths in a --files-from list ('-' for stdin), one per line. git prints a path with special
    or non-ASCII characters in quotes ("caf\\303\\251.html"); that form is decoded."""
    paths = []
    with (sys.stdin if name == "-" else open(name, encoding="utf-8", errors="surrogateescape")) as src:
        for line in src:
            path = line.strip()
            if len(path) > 1 and path[0] == path[-1] == '"':
                path = os.fsdecode(codecs.escape_decode(path[1:-1].encode("utf-8", "surrogateescape"))[0])
            if path:
                paths.append(path)
    return paths


def find_roots(named: list[str], listed: list[str], skipped: list) -> tuple[list[str], int]:
    """(paths that exist, exit status). A path named on the command line must exist (status 2 when not);
    a missing one in a list is a file the diff deleted, which is only noted. A file given either way whose
    type is not read is noted too."""
    for path, reason in [(p, "not found") for p in named] + [(p, "not found (deleted?)") for p in listed]:
        if not os.path.exists(path):
            skipped.append((path, reason))
        elif os.path.isfile(path) and path.lower().endswith(SKIP_SUFFIXES):
            skipped.append((path, "file type not read"))
    return [p for p in named + listed if os.path.exists(p)], 0 if all(map(os.path.exists, named)) else 2


def report_skipped(skipped: list) -> None:
    """Say on stderr what was not scanned, so a clean result isn't read as covering it: up to MAX_NAMED names,
    those with the rarest reason first, then the count per reason."""
    counts = collections.Counter(reason for _, reason in skipped)
    for path, reason in sorted(skipped, key=lambda item: counts[item[1]])[:MAX_NAMED]:
        print(f"# not scanned: {shown(path)}: {reason}", file=sys.stderr)
    if len(skipped) > MAX_NAMED:
        print(f"# and {len(skipped) - MAX_NAMED} more, not named here", file=sys.stderr)
    if skipped:
        print(f"# {len(skipped)} path(s) not scanned: "
              + ", ".join(f"{n} {reason}" for reason, n in counts.most_common()), file=sys.stderr)


def main(argv: list[str] | None = None) -> int:
    """Scan the paths (or the --files-from list, default the current directory), print each lead and
    return the exit status: 0, or 2 when a path given on the command line doesn't exist.

    An empty --files-from list scans nothing.

    The lead count and the paths not scanned go to stderr; leads are plain lines or JSON lines with --json.
    """
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("paths", nargs="*", help="files or directories (default .)")
    ap.add_argument("--files-from", metavar="FILE", help="read paths, one per line ('-' for stdin)")
    ap.add_argument("--json", action="store_true", help="emit JSON lines")
    args = ap.parse_args(argv)
    # File names need not be valid UTF-8: read them as they are, and never fail to print one.
    for stream, errors in ((sys.stdin, "surrogateescape"), (sys.stdout, "backslashreplace")):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors=errors)

    skipped: list[tuple[str, str]] = []
    # An empty --files-from list (a diff with no files) scans nothing, not the whole tree.
    named = args.paths or ([] if args.files_from else ["."])
    roots, status = find_roots(named, read_list(args.files_from) if args.files_from else [], skipped)

    count = 0
    for path, root in iter_files(roots, skipped):
        for hit in scan_file(path, skipped, root):
            count += 1
            hit = hit._replace(path=shown(hit.path))
            if args.json:
                print(json.dumps(hit._asdict()))
            else:
                tag = " [test]" if hit.in_test else ""
                print(f"{hit.path}:{hit.line}: {hit.kind}: {hit.detail}{tag}")
    report_skipped(skipped)
    print(f"# {count} lead(s)", file=sys.stderr)
    return status


if __name__ == "__main__":
    sys.exit(main())
