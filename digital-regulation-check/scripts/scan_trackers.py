#!/usr/bin/env python3
"""Find tracking, storage and third-party data flows in a source tree.

Leads for the digital-regulation-check skill (ePrivacy/GDPR consent, DSA ads and
recommenders, DMA data combination, cross-border transfers):

  third-party-script  <script src> or dynamic import from another origin
  tracker             a known analytics/ads/session-replay SDK or endpoint
  cookie-write        code that sets a cookie (document.cookie, Set-Cookie, addCookie, ...)
  client-storage      localStorage / sessionStorage / IndexedDB writes
  fingerprinting      APIs typical of device fingerprinting
  no-sri              a third-party <script src> without an integrity= attribute
  gpc-signal          handling of the Global Privacy Control / Do-Not-Track signal (good)
  consent-check       a consent-management call or gate (good - verify it runs first)

Every hit is a lead: read the code. Prints file:line: kind: detail. A <script> tag longer than 4,096
characters is not read, and is reported like a file that could not be scanned.

Usage:
  scan_trackers.py [PATH ...]          (default .)
  scan_trackers.py --files-from -      paths from stdin, e.g. git diff --name-only
  scan_trackers.py --json ...

Exit status 2 when a path given on the command line doesn't exist, else 0. What could not be scanned
(missing, over 2 MB, binary or UTF-16, unreadable, or a file named on the command line that this scanner
leaves out) is reported on stderr: up to 50 names, then the count per reason. A folder walk or a
--files-from list leaves out other file types without a word, and a walk the folders in
SKIP_DIRS (dependencies, build output).

Standard library only. Reads files as data; never executes or imports them.
"""
from __future__ import annotations

import argparse
import codecs
import collections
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
SCAN_SUFFIXES = (
    ".html", ".htm", ".js", ".mjs", ".cjs", ".jsx", ".ts", ".mts", ".cts", ".tsx", ".vue", ".svelte", ".astro",
    ".cshtml", ".razor",
    ".java", ".kt", ".py", ".go", ".rb", ".php", ".cs", ".swift", ".m", ".dart",
    ".jsp", ".ftl", ".erb", ".hbs", ".mustache", ".twig", ".jinja", ".j2",
    ".xml", ".gradle", ".kts", ".json", ".yml", ".yaml", ".properties", ".toml",
)

# name -> pattern. Analytics, ads, attribution, session replay, CDPs, social pixels.
TRACKERS = {
    "Google Analytics/Tag Manager": r"google-analytics\.com|googletagmanager\.com|gtag\(|\bga\(\s*['\"](create|send)|firebase/analytics|firebase-analytics",
    "Google Ads/DoubleClick": r"doubleclick\.net|googleadservices\.com|googlesyndication\.com|adservice\.google",
    "Meta Pixel/SDK": r"connect\.facebook\.net|fbq\(|facebook-android-sdk|FBSDKCoreKit|facebook_app_events",
    "LinkedIn Insight": r"snap\.licdn\.com|_linkedin_partner_id",
    "TikTok Pixel": r"analytics\.tiktok\.com|ttq\.(load|track)",
    "X/Twitter pixel": r"static\.ads-twitter\.com|twq\(",
    "Microsoft Clarity/UET": r"clarity\.ms|bat\.bing\.com",
    "Hotjar": r"hotjar\.com|hjid",
    "FullStory": r"fullstory\.com|\bFS\.identify",
    "LogRocket": r"logrocket|LogRocket\.init",
    "Mixpanel": r"mixpanel",
    "Amplitude": r"amplitude\.com|@amplitude/|amplitude\.getInstance",
    "Segment": r"segment\.(com|io)|analytics\.identify\(|@segment/",
    "Heap": r"heapanalytics\.com|heap\.identify",
    "PostHog": r"posthog",
    "Intercom": r"widget\.intercom\.io|Intercom\(\s*['\"]boot",
    "Braze/AppsFlyer/Adjust/Branch": r"braze|appsflyer|adjust\.com|com\.adjust\.sdk|branch\.io",
    "Sentry (may capture PII)": r"sentry\.io|@sentry/|io\.sentry|sentry_sdk",
    "Datadog RUM": r"datadoghq|@datadog/browser-rum",
    "New Relic browser": r"js-agent\.newrelic\.com|nr-data\.net",
}
TRACKER_RES = [(name, re.compile(p, re.IGNORECASE)) for name, p in TRACKERS.items()]

SCRIPT_OPEN = re.compile(r"<script\b", re.IGNORECASE)
# The quotes are optional, as in minified HTML.
SRC_ATTR = re.compile(r"\bsrc\s*=\s*['\"]?((?:https?:)?//[^'\"\s>]+)", re.IGNORECASE)
MAX_TAG_CHARS = 4096
LONG_TAG = "tag longer than 4,096 characters"
INTEGRITY = re.compile(r"\bintegrity\s*=", re.IGNORECASE)
DYNAMIC_SCRIPT = re.compile(r"createElement\(\s*['\"]script['\"]\s*\)|import\(\s*['\"]https?://")
COOKIE_WRITE = re.compile(
    r"document\.cookie\s*=|set-cookie|\baddCookie\s*\(|\bset_?cookie\s*\(|"
    r"\bres(ponse)?\.cookie\s*\(|cookies(\(\s*\))?\.set\s*\(|ResponseCookie\.from|new\s+Cookie\s*\(|"
    r"HttpCookie\s*\(",
    re.IGNORECASE,
)
CLIENT_STORAGE = re.compile(r"\b(localStorage|sessionStorage)\.setItem\s*\(|\bindexedDB\.open\s*\(")
FINGERPRINT = re.compile(
    r"toDataURL\s*\(|getImageData\s*\(|navigator\.(plugins|hardwareConcurrency|deviceMemory|getBattery)|"
    r"AudioContext|OfflineAudioContext|WEBGL_debug_renderer_info|fingerprintjs|clientjs",
)
GPC = re.compile(r"Sec-GPC|globalPrivacyControl|navigator\.doNotTrack|\bDNT\b", re.IGNORECASE)
CONSENT = re.compile(
    r"__tcfapi|__gpp|OneTrust|Optanon|Cookiebot|CookieConsent|Didomi|Usercentrics|"
    r"iubenda|klaro|consent_?(given|granted|status)|hasConsent|gtag\(\s*['\"]consent",
    re.IGNORECASE,
)
FIRST_PARTY_HOSTS = re.compile(r"//(localhost|127\.0\.0\.1|\[::1\])([:/]|$)")


class Hit(NamedTuple):
    """One lead: the file, the 1-based line, the kind and a short detail."""
    path: str
    line: int
    kind: str
    detail: str


def scan_scripts(path: str, text: str, skipped: list | None = None) -> Iterator[Hit]:
    """Third-party <script src> tags, also when the tag spans several lines.

    Finds each "<script" and reads up to the next ">" (bounded), and counts newlines
    from the previous tag on, so the cost is linear in the file size whatever the
    markup looks like. A longer tag goes to `skipped`.
    """
    counted, lineno = 0, 1  # tags come in order, so each newline is counted once
    for m in SCRIPT_OPEN.finditer(text):
        limit = m.end() + MAX_TAG_CHARS
        end = text.find(">", m.end(), limit)
        lineno += text.count("\n", counted, m.start())
        counted = m.start()
        if end < 0:
            if skipped is not None and limit < len(text):  # else the file ends before the tag does
                skipped.append((f"{path}:{lineno}", LONG_TAG))
            continue
        tag = text[m.start():end + 1]
        src = SRC_ATTR.search(tag)
        if not src or FIRST_PARTY_HOSTS.search(src.group(1)):
            continue
        host = src.group(1).split("//", 1)[1].split("/", 1)[0]
        yield Hit(path, lineno, "third-party-script", host)
        if not INTEGRITY.search(tag):
            yield Hit(path, lineno, "no-sri", host)


def scan_line(path: str, lineno: int, line: str) -> Iterator[Hit]:
    """Line-level leads (everything except <script src> tags, see scan_scripts)."""
    if DYNAMIC_SCRIPT.search(line):
        yield Hit(path, lineno, "third-party-script", "dynamic script load")
    for name, rx in TRACKER_RES:
        if rx.search(line):
            yield Hit(path, lineno, "tracker", name)
    m = COOKIE_WRITE.search(line)
    if m:
        yield Hit(path, lineno, "cookie-write", m.group(0).strip())
    m = CLIENT_STORAGE.search(line)
    if m:
        yield Hit(path, lineno, "client-storage", m.group(0).split("(")[0])
    m = FINGERPRINT.search(line)
    if m:
        yield Hit(path, lineno, "fingerprinting", m.group(0).split("(")[0].strip())
    m = GPC.search(line)
    if m:
        yield Hit(path, lineno, "gpc-signal", m.group(0))
    m = CONSENT.search(line)
    if m:
        yield Hit(path, lineno, "consent-check", m.group(0))


def walk(root: str, skipped: list) -> Iterator[str]:
    if os.path.isfile(root):
        yield root
        return
    for dirpath, dirnames, filenames in os.walk(root, onerror=lambda e: skipped.append((e.filename, "unreadable folder"))):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
        for name in filenames:
            yield os.path.join(dirpath, name)


def iter_files(roots: list[str], skipped: list) -> Iterator[str]:
    """Each file once, even when roots overlap (a file and its directory, or a path listed twice).

    Paths are compared after normalisation, not symlink resolution: scan_file skips symlinks,
    so resolving one here could hide the real file it points to.
    """
    seen: set[str] = set()
    for root in roots:
        for path in walk(root, skipped):
            key = os.path.normcase(os.path.abspath(path))
            if key not in seen:
                seen.add(key)
                yield path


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


def left_out(path: str) -> str:
    """Why this scanner doesn't read a file, going by its name: "" when it does."""
    lower = path.lower()
    return "" if lower.endswith(SCAN_SUFFIXES) and not lower.endswith(".min.js") else "file type not read"


def scan_file(path: str, skipped: list) -> Iterator[Hit]:
    """Leads for one file on disk; nothing for other suffixes and minified scripts. A file that can't be read
    as text goes to `skipped` with the reason."""
    if left_out(path):
        return
    text, reason = read_text(path)
    if text is None:
        skipped.append((path, reason))
        return
    yield from scan_text(path, text, skipped)


def scan_text(path: str, text: str, skipped: list | None = None) -> Iterator[Hit]:
    hits = list(scan_scripts(path, text, skipped))
    for lineno, line in enumerate(text.splitlines(), start=1):
        hits.extend(scan_line(path, lineno, line))
    yield from sorted(hits, key=lambda h: h.line)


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
    a missing one in a list is a file the diff deleted, which is only noted. A file named on the command
    line that this scanner leaves out is noted too; a list, such as a diff, holds many of those."""
    for path, reason in [(p, "not found") for p in named] + [(p, "not found (deleted?)") for p in listed]:
        if not os.path.exists(path):
            skipped.append((path, reason))
    for path in named:
        if os.path.isfile(path) and (reason := left_out(path)):
            skipped.append((path, reason))
    return [p for p in named + listed if os.path.exists(p)], 0 if all(map(os.path.exists, named)) else 2


def report_skipped(skipped: list) -> None:
    """Say on stderr what was not scanned, so a clean result isn't read as covering it: up to MAX_NAMED names,
    those with the rarest reason first, then the count per reason."""
    counts = collections.Counter(reason for _, reason in skipped)
    for path, reason in sorted(skipped, key=lambda item: counts[item[1]])[:MAX_NAMED]:
        print(f"# not scanned: {path}: {reason}", file=sys.stderr)
    if len(skipped) > MAX_NAMED:
        print(f"# and {len(skipped) - MAX_NAMED} more, not named here", file=sys.stderr)
    if skipped:
        print(f"# {len(skipped)} path(s) not scanned: "
              + ", ".join(f"{n} {reason}" for reason, n in counts.most_common()), file=sys.stderr)


def main(argv: list[str] | None = None) -> int:
    """Scan the paths (or the --files-from list, default the current directory), print each lead and
    return the exit status: 0, or 2 when a path given on the command line doesn't exist.

    The lead count and the paths not scanned go to stderr. An empty --files-from list scans nothing.
    """
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("paths", nargs="*")
    ap.add_argument("--files-from", metavar="FILE", help="read paths, one per line ('-' for stdin)")
    ap.add_argument("--json", action="store_true")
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
    for path in iter_files(roots, skipped):
        for hit in scan_file(path, skipped):
            count += 1
            print(json.dumps(hit._asdict()) if args.json else f"{hit.path}:{hit.line}: {hit.kind}: {hit.detail}")
    report_skipped(skipped)
    print(f"# {count} lead(s)", file=sys.stderr)
    return status


if __name__ == "__main__":
    sys.exit(main())
