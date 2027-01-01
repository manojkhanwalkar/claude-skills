#!/usr/bin/env python3
"""Static lead finder for front-end loading problems: heavy images and markup that blocks or shifts.

Every hit is a lead, not a finding: Lighthouse and reading the code decide (an image may be
served through a resizing CDN, a script may be injected late on purpose).

Kinds:
  image-heavy        image file larger than --max-kib (default 200 KiB; SVG uses --max-svg-kib, 50)
  image-dimensions   raster image wider or taller than --max-px (default 2560 px)
  gif-animation      GIF over 100 KiB: a muted looping <video> (MP4/WebM) is usually far smaller
  img-no-size        <img> without both width and height (layout shift, CLS)
  img-loading-unset  <img> with no loading attribute: decide above or below the fold
  lazy-and-high      loading="lazy" together with fetchpriority="high" (contradictory)
  iframe-eager       <iframe> without loading="lazy"
  script-blocking    <script src> without defer, async or type="module" (blocks parsing)
  css-import         @import in a stylesheet (serial, render-blocking request chain)
  font-display       @font-face without font-display
  whole-library      whole-library import of a large package (lodash, moment, rxjs, date-fns
                     namespace, @mui/icons-material, antd) instead of the parts used

Bound attributes count as the attribute (:width, v-bind:width, [width], [attr.width]).
Test files (*.test.*, *.spec.*, test, tests, __tests__, __mocks__ folders) are skipped. A tag longer
than 4,096 characters, not counting base64 data in it, is not read, nor is one with an unpaired quote or
brace; both are reported like a file that could not be scanned.

Usage:
  ui_scan.py [PATH ...]            (default .)
  ui_scan.py --files-from -        paths from stdin, e.g. git diff --name-only
  ui_scan.py --json ...

Exit status 2 when a path given on the command line doesn't exist, else 0. What could not be scanned
(missing, over 2 MB, binary or UTF-16, unreadable, or a file named on the command line that this scanner
leaves out) is reported on stderr: up to 50 names, then the count per reason. A folder walk or a
--files-from list leaves out other file types and test files without a word, and a walk the folders in
SKIP_DIRS (dependencies, build output).

Standard library only. Reads files as data; never executes or imports them.
"""
from __future__ import annotations

import argparse
import bisect
import codecs
import collections
import json
import os
import re
import stat
import struct
import sys
from typing import Iterator, NamedTuple

MAX_FILE_BYTES = 2 * 1024 * 1024
MAX_NAMED = 50  # paths named on stderr; the rest are only counted
HEADER_BYTES = 256 * 1024
SKIP_DIRS = {
    ".git", ".hg", ".svn", "node_modules", "target", "build", "dist", "out", ".gradle", ".idea",
    ".venv", "venv", "__pycache__", ".mypy_cache", ".pytest_cache", ".tox", ".next", ".nuxt", ".svelte-kit",
    ".output", "coverage", "htmlcov", "vendor", "storybook-static", ".lighthouseci",
}
TEST_DIRS = {"test", "tests", "__tests__", "__mocks__"}
TEST_FILE = re.compile(r"\.(?:test|spec)\.[a-z]+$", re.IGNORECASE)
RASTER = (".png", ".jpg", ".jpeg", ".gif", ".webp", ".avif")
MARKUP = (".html", ".htm", ".jsx", ".tsx", ".vue", ".svelte", ".astro", ".jsp", ".ftl", ".erb", ".hbs",
          ".mustache", ".twig", ".jinja", ".j2", ".cshtml", ".razor", ".php")
SCRIPT = (".js", ".mjs", ".cjs", ".ts", ".mts", ".cts", ".jsx", ".tsx", ".vue", ".svelte")
STYLE = (".css", ".scss", ".sass", ".less")

TAG_OPEN = re.compile(r"<(img|iframe|script)\b", re.IGNORECASE)
TAG_REST = re.compile(r"""((?:"[^"]*"|'[^']*'|\{[^}]*\}|[^>"'{])*)>""")
MAX_TAG_CHARS = 4096  # without a bound, many unclosed tags take quadratic time
LONG_TAG = "tag longer than 4,096 characters"
UNREAD_TAG = "tag could not be read"  # it has a ">" in reach, so a quote or brace in it isn't closed there
# An embedded image can be far longer than a tag may be. It is cut out before tags are read; it holds no
# line break, so line numbers stay right.
EMBEDDED = re.compile(r";base64,[A-Za-z0-9+/=%]+")
COMPONENT_FILES = (".jsx", ".tsx", ".vue", ".svelte", ".astro")
ATTR = re.compile(r"""(?:^|\s)(?:v-bind:|v-on:|:|@|#|\*|\(|\[\(?(?:attr\.)?)?([a-zA-Z_][\w.-]*)\)?\]?\s*(?:=\s*("[^"]*"|'[^']*'|\{[^}]*\}|[^\s>]+))?""")
# Not \s at the start: it would also take the blank lines above, and the lead would name the first of them.
CSS_IMPORT = re.compile(r"^[ \t]*@import\s", re.MULTILINE)
# Sass and Less inline @import at build time; only url(), .css and remote targets stay runtime requests.
PRE_IMPORT = re.compile(r"""^[ \t]*@import\s+(?:url\(|["'][^"']*\.css["']|["']https?:)""", re.MULTILINE)
# Stops at the next @font-face: without that, many unclosed rules take quadratic time.
FONT_FACE = re.compile(r"@font-face\s*\{((?:(?!@font-face)[^}])*)\}", re.IGNORECASE)
WHOLE_LIB = re.compile(
    r"""^[ \t]*import\s+(?:\*\s+as\s+\w+|\w+)\s+from\s+['"](lodash|moment|rxjs|date-fns|@mui/icons-material|antd)['"]"""
    r"""|require\(\s*['"](lodash|moment)['"]\s*\)""", re.MULTILINE)


class Hit(NamedTuple):
    """One lead: the file, the 1-based line, the kind and a short detail."""
    path: str
    line: int
    kind: str
    detail: str


def is_test_path(path: str) -> bool:
    """A test file, or a relative path (as git lists it) inside a test folder.

    Folders of an absolute path, or of one that starts with "..", aren't checked, so a checkout under
    /home/me/test/ is still scanned; the directory walk leaves out test folders below the scan root.
    """
    parts = re.split(r"[\\/]", os.path.normpath(path))
    if TEST_FILE.search(parts[-1]):
        return True
    return not os.path.isabs(path) and parts[0] != ".." and any(p in TEST_DIRS for p in parts[:-1])


def attrs(text: str) -> dict:
    found = {}
    for m in ATTR.finditer(text):
        raw = m.group(2) or ""
        value = raw.strip("\"'{}").strip() if raw[:1] in "\"'{" else raw.rstrip("/")
        found[m.group(1).lower()] = value.lower()
    return found


def liner(text: str):
    """A line-number lookup for many positions in one text: the newlines are found once, then each
    lookup is a binary search (counting newlines per hit rescanned the text: 40 s on a 2 MB file)."""
    newlines = [m.start() for m in re.finditer("\n", text)]
    return lambda pos: bisect.bisect_left(newlines, pos) + 1


def scan_markup(path: str, text: str, skipped: list | None = None) -> list[Hit]:
    """Leads from <img>, <iframe> and <script> tags; capitalised framework components are skipped in component
    files. A tag longer than MAX_TAG_CHARS, embedded images not counted, or one that can't be read goes
    to `skipped`."""
    hits = []
    text = EMBEDDED.sub(";base64,", text)
    components = path.lower().endswith(COMPONENT_FILES)
    line_at = liner(text)
    pos = 0
    while (m := TAG_OPEN.search(text, pos)):
        limit = m.end() + MAX_TAG_CHARS
        closed = text.find(">", m.end(), limit) >= 0
        rest = TAG_REST.match(text, m.end(), limit) if closed else None
        pos = rest.end() if rest else m.end()
        if components and m.group(1)[0].isupper():
            continue  # a framework component such as next/script <Script> or <Img>, not the HTML tag
        if not rest:
            if skipped is not None and (closed or limit < len(text)):  # else the file ends before the tag does
                skipped.append((f"{path}:{line_at(m.start())}", UNREAD_TAG if closed else LONG_TAG))
            continue
        name, a = m.group(1).lower(), attrs(rest.group(1))
        line = line_at(m.start())
        if name == "img":
            if "width" not in a or "height" not in a:
                hits.append(Hit(path, line, "img-no-size", "add width and height (or aspect-ratio) to reserve space"))
            if "loading" not in a:
                hits.append(Hit(path, line, "img-loading-unset", "above the fold: eager (LCP: fetchpriority=high); below: loading=lazy"))
            if a.get("loading") == "lazy" and a.get("fetchpriority") == "high":
                hits.append(Hit(path, line, "lazy-and-high", "an image can't be both lazy and high priority"))
        elif name == "iframe" and a.get("loading") != "lazy":
            hits.append(Hit(path, line, "iframe-eager", "add loading=lazy, or a click-to-load facade"))
        elif name == "script" and "src" in a and not ({"defer", "async"} & a.keys()) and a.get("type") != "module":
            hits.append(Hit(path, line, "script-blocking", f"src={a['src'][:80]}: add defer (order kept) or async"))
    return hits


def scan_style(path: str, text: str) -> list[Hit]:
    pattern = PRE_IMPORT if path.lower().endswith((".scss", ".sass", ".less")) else CSS_IMPORT
    line_at = liner(text)
    hits = [Hit(path, line_at(m.start()), "css-import", "inline it in the build or use <link>")
            for m in pattern.finditer(text)]
    for m in FONT_FACE.finditer(text):
        if "font-display" not in m.group(1).lower():
            hits.append(Hit(path, line_at(m.start()), "font-display", "add font-display: swap (or optional)"))
    return hits


def scan_script(path: str, text: str) -> list[Hit]:
    line_at = liner(text)
    return [Hit(path, line_at(m.start()), "whole-library",
                f"import only what is used from {m.group(1) or m.group(2)}")
            for m in WHOLE_LIB.finditer(text)]


def scan_text(path: str, text: str, skipped: list | None = None) -> list[Hit]:
    """Leads for one text file, from the checks for its suffix (markup, style and script)."""
    lower = path.lower()
    hits: list[Hit] = []
    if lower.endswith(MARKUP):
        hits += scan_markup(path, text, skipped)
    if lower.endswith(STYLE):
        hits += scan_style(path, text)
    if lower.endswith((".html", ".htm", ".vue", ".svelte", ".astro")):
        hits += [h for h in scan_style(path, text) if h.kind == "font-display"]
    if lower.endswith(SCRIPT):
        hits += scan_script(path, text)
    return hits


def _jpeg_size(data: bytes) -> tuple[int, int] | None:
    """Width and height from the first JPEG frame header (SOF0-SOF15, not DHT, JPG or DAC), or None."""
    i = 2
    while i + 9 < len(data):
        if data[i] != 0xFF:
            i += 1
            continue
        marker = data[i + 1]
        if marker in (0xD8, 0x01) or 0xD0 <= marker <= 0xD7 or marker == 0xFF:
            i += 1 if marker == 0xFF else 2
            continue
        length = struct.unpack(">H", data[i + 2:i + 4])[0]
        if 0xC0 <= marker <= 0xCF and marker not in (0xC4, 0xC8, 0xCC):
            h, w = struct.unpack(">HH", data[i + 5:i + 9])
            return w, h
        i += 2 + length
    return None


def image_size(data: bytes) -> tuple[int, int] | None:
    """Pixel width and height from the file header, or None when the format or file is unknown."""
    if data.startswith(b"\x89PNG\r\n\x1a\n") and len(data) >= 24:
        return struct.unpack(">II", data[16:24])
    if data[:6] in (b"GIF87a", b"GIF89a") and len(data) >= 10:
        return struct.unpack("<HH", data[6:10])
    if data.startswith(b"\xff\xd8"):
        return _jpeg_size(data)
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP" and len(data) >= 30:
        chunk = data[12:16]
        if chunk == b"VP8X":
            return (int.from_bytes(data[24:27], "little") + 1, int.from_bytes(data[27:30], "little") + 1)
        if chunk == b"VP8L":
            bits = int.from_bytes(data[21:25], "little")
            return ((bits & 0x3FFF) + 1, ((bits >> 14) & 0x3FFF) + 1)
        if chunk == b"VP8 ":
            w, h = struct.unpack("<HH", data[26:30])
            return (w & 0x3FFF, h & 0x3FFF)
    i = data.find(b"ispe")
    if b"ftypavif" in data[:32] and i >= 0 and len(data) >= i + 16:
        return struct.unpack(">II", data[i + 8:i + 16])
    return None


def scan_image(path: str, size: int, head: bytes, max_kib: int, max_svg_kib: int, max_px: int) -> list[Hit]:
    """Leads for one image file: over the byte limit, a large GIF, or pixel dimensions over max_px."""
    lower, kib = path.lower(), size / 1024
    hits = []
    limit = max_svg_kib if lower.endswith(".svg") else max_kib
    if kib > limit:
        hits.append(Hit(path, 0, "image-heavy", f"{kib:.0f} KiB (limit {limit}): resize, AVIF/WebP, compress"))
    if lower.endswith(".gif") and kib > 100:
        hits.append(Hit(path, 0, "gif-animation", f"{kib:.0f} KiB GIF: use a muted looping <video>"))
    if lower.endswith(RASTER):
        dims = image_size(head)
        if dims and max(dims) > max_px:
            hits.append(Hit(path, 0, "image-dimensions", f"{dims[0]}x{dims[1]} px (limit {max_px}): serve srcset sizes"))
    return hits


def walk(paths: list[str], skipped: list) -> Iterator[str]:
    """Each file once, even when roots overlap. Test files and folders are left out, but only below a root:
    the folders above it don't make it a test folder."""
    seen: set[str] = set()
    for root in paths:
        for path in walk_root(root, skipped):
            key = os.path.normcase(os.path.abspath(path))
            if key not in seen:
                seen.add(key)
                yield path


def walk_root(root: str, skipped: list) -> Iterator[str]:
    if os.path.isfile(root):
        if not is_test_path(root):
            yield root
        return
    for d, dirs, files in os.walk(root, onerror=lambda e: skipped.append((e.filename, "unreadable folder"))):
        dirs[:] = sorted(x for x in dirs if x not in SKIP_DIRS and x not in TEST_DIRS)
        for f in sorted(files):
            if not TEST_FILE.search(f):
                yield os.path.join(d, f)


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
    if not path.lower().endswith(RASTER + (".svg",) + MARKUP + SCRIPT + STYLE):
        return "file type not read"
    return "test file" if is_test_path(path) else ""


def scan_paths(paths: list[str], max_kib: int = 200, max_svg_kib: int = 50, max_px: int = 2560,
               skipped: list | None = None) -> list[Hit]:
    """Scan files and directory trees, skipping tests, vendor and build output and anything not a regular
    file: symlinked files and directories inside a tree too, so a link there can't make the scan read
    (and print from) a file outside it. A directory you name is scanned as given, even when it is a link.
    An image or UI file that can't be read goes to `skipped` with the reason."""
    hits: list[Hit] = []
    skipped = [] if skipped is None else skipped
    for path in walk(paths, skipped):
        rel = os.path.relpath(path)
        lower = rel.lower()
        if lower.endswith(RASTER + (".svg",)):
            try:
                st = os.lstat(path)
                if not stat.S_ISREG(st.st_mode):
                    skipped.append((rel, "not a regular file"))
                    continue
                with open(path, "rb") as fh:
                    hits += scan_image(rel, st.st_size, fh.read(HEADER_BYTES), max_kib, max_svg_kib, max_px)
            except OSError as error:  # skipped rather than ending the whole scan
                skipped.append((rel, f"unreadable ({error.strerror})"))
        elif lower.endswith(MARKUP + SCRIPT + STYLE):
            text, reason = read_text(path)
            if text is None:
                skipped.append((rel, reason))
            else:
                hits += scan_text(rel, text, skipped)
    return hits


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
    """CLI entry point: print leads as text with a per-kind summary, or as JSON, and name the paths
    not scanned on stderr. Returns 0, or 2 when a path given on the command line doesn't exist."""
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("paths", nargs="*")
    p.add_argument("--files-from", help="read paths from this file, '-' for stdin")
    p.add_argument("--json", action="store_true")
    p.add_argument("--max-kib", type=int, default=200)
    p.add_argument("--max-svg-kib", type=int, default=50)
    p.add_argument("--max-px", type=int, default=2560)
    args = p.parse_args(argv)
    # File names need not be valid UTF-8: read them as they are, and never fail to print one.
    for stream, errors in ((sys.stdin, "surrogateescape"), (sys.stdout, "backslashreplace")):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors=errors)
    skipped: list[tuple[str, str]] = []
    # An empty --files-from list (a diff with no files) scans nothing, not the whole tree.
    named = args.paths or ([] if args.files_from else ["."])
    paths, status = find_roots(named, read_list(args.files_from) if args.files_from else [], skipped)
    if not paths:
        report_skipped(skipped)
        print("ui_scan: no existing files to scan")
        return status
    hits = scan_paths(paths, args.max_kib, args.max_svg_kib, args.max_px, skipped)
    report_skipped(skipped)
    if args.json:
        print(json.dumps([h._asdict() for h in hits], indent=2))
    else:
        for h in hits:
            print(f"{h.path}:{h.line}: {h.kind}: {h.detail}")
        counts: dict[str, int] = {}
        for h in hits:
            counts[h.kind] = counts.get(h.kind, 0) + 1
        print("ui_scan: " + (", ".join(f"{k} {v}" for k, v in sorted(counts.items())) or "no leads"))
    return status


if __name__ == "__main__":
    sys.exit(main())
