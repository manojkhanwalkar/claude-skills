#!/usr/bin/env python3
"""Static lead finder for common accessibility (ADA / WCAG 2.2 AA) defects in UI source.

Scans HTML, templates, JSX/TSX, Vue/Svelte and CSS. Every hit is a lead: read the code
(a label may be added by script, a name may come from aria-labelledby elsewhere).

Kinds (WCAG success criterion in brackets):
  img-alt            <img> without an alt attribute                         [1.1.1]
  input-label        form control with no id-linked <label>, aria-label(ledby),
                     title, or wrapping <label>                             [1.3.1, 3.3.2, 4.1.2]
  button-name        <button> / role=button with no text and no aria-label  [4.1.2]
  link-name          <a href> with no text and no aria-label                [2.4.4, 4.1.2]
  html-lang          <html> without lang                                    [3.1.1]
  page-title         a full HTML page without a non-empty <title>           [2.4.2]
  positive-tabindex  tabindex greater than 0                                [2.4.3]
  click-no-key       onClick/@click/(click) on div/span/li/td/img without a role
                     and tabindex (not keyboard operable)                   [2.1.1, 4.1.2]
  anchor-no-href     <a> used as a button (no href, or href="#"/"javascript:") [2.1.1, 4.1.2]
  aria-hidden-focus  aria-hidden="true" on a focusable element              [4.1.2]
  no-zoom            viewport meta that blocks zoom (user-scalable=no, maximum-scale<2) [1.4.4]
  outline-none       outline: none/0 in CSS (check a visible :focus-visible style exists) [2.4.7]
  autoplay           <video>/<audio> with autoplay                         [1.4.2, 2.2.2]
  heading-skip       heading level jumps by more than one (h2 -> h4) in a file [1.3.1]
  paste-blocked      a paste handler that prevents paste (onpaste, @paste.prevent, (paste),
                     on:paste|preventDefault, addEventListener('paste'))     [3.3.8]

Bound attributes count as the attribute (:alt, v-bind:alt, th:alt, [attr.alt] -> alt), and
th:text / v-text / v-html / [innerHTML] count as content. Test files (*.test.*, *.spec.*, and
test, tests, __tests__, __mocks__ folders) are skipped: markup in them is test data, not UI.
Web only: mobile screens (SwiftUI, Compose, layouts) are reviewed by reading them. A tag longer than
4,096 characters, not counting base64 data in it, is not read (or, in JSX, only in part), and is
reported like a file that could not be scanned.

Usage:
  scan_a11y.py [PATH ...]           (default .)
  scan_a11y.py --files-from -       paths from stdin, e.g. git diff --name-only;
                                    an empty list scans nothing
  scan_a11y.py --json ...

Exit status 2 when a path given on the command line doesn't exist, else 0. What could not be scanned
(missing, over 2 MB, binary or UTF-16, unreadable, or a file named on the command line that this scanner
leaves out) is reported on stderr: up to 50 names, then the count per reason. A folder walk or a
--files-from list leaves out other file types and test files without a word, and a walk the folders in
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
MAX_TAG_CHARS = 4096
LONG_TAG = "tag longer than 4,096 characters"
# An embedded image can be far longer than a tag may be. It is cut out before tags are read; it holds no
# line break, so line numbers stay right.
EMBEDDED = re.compile(r";base64,[A-Za-z0-9+/=%]+")
SKIP_DIRS = {
    ".git", ".hg", ".svn", "node_modules", "target", "build", "dist", "out", ".gradle", ".idea",
    ".venv", "venv", "__pycache__", ".mypy_cache", ".pytest_cache", ".tox", ".next", ".nuxt", ".svelte-kit",
    ".output", "coverage", "htmlcov", "vendor", "storybook-static", ".lighthouseci",
}
TEST_DIRS = {"test", "tests", "__tests__", "__mocks__"}
TEST_FILE = re.compile(r"\.(?:test|spec)\.[a-z]+$", re.IGNORECASE)
MARKUP_SUFFIXES = (".html", ".htm", ".jsx", ".tsx", ".vue", ".svelte", ".jsp", ".ftl", ".erb", ".hbs",
                   ".mustache", ".twig", ".jinja", ".j2", ".cshtml", ".razor", ".php", ".astro")
SCRIPT_SUFFIXES = (".js", ".mjs", ".cjs", ".ts", ".mts", ".cts")  # may build markup in template literals
STYLE_SUFFIXES = (".css", ".scss", ".sass", ".less")

TAG_OPEN = re.compile(r"<([a-zA-Z][a-zA-Z0-9-]*)\b")
# Attribute keys include Vue (:x, @x, v-bind:x), Svelte (on:x) and Angular ([x], (x), [attr.x]) bindings.
ATTR = re.compile(r"""(\[[\w.:-]+\]|\([\w.:-]+\)|[:@#*a-zA-Z_][-:.\w]*)(?:\s*=\s*(?:"([^"]*)"|'([^']*)'|\{([^{}]*)\}|([^\s"'>]+)))?""")
LABEL_FOR = re.compile(r"""<label\b[^>]{0,500}?\s(?:(?::|v-bind:|th:)?for|htmlFor|\[for\]|\[attr\.for\])\s*=\s*(?:["'{]\s*["']?)?([^"'}\s>]+)""",
                       re.IGNORECASE)
STYLE_OPEN = re.compile(r"<style", re.IGNORECASE | re.ASCII)
STYLE_CLOSE = re.compile(r"</style", re.IGNORECASE | re.ASCII)
TITLE = re.compile(r"<title\b[^>]{0,200}>\s*([^<\s][^<]*)</title>", re.IGNORECASE)
HEADING = re.compile(r"<h([1-6])\b", re.IGNORECASE)
NONE_VALUE = r"\s*(?:none|0(?:px|em|rem)?)\s*(?:!important\s*)?[;}]"
OUTLINE_NONE = re.compile(r"outline\s*:\s*(?:none|0(?:px|em|rem)?)(?![\w.])", re.IGNORECASE)
# A replacement focus indicator: a visible outline, box-shadow or border on a :focus rule (not "none"/0).
FOCUS_STYLE = re.compile(r":focus(?:-visible|-within)?\b[^{]{0,500}\{[^}]{0,2000}?"
                         r"(?:outline|box-shadow|border(?:-[a-z]+)?)\s*:(?!" + NONE_VALUE + r")", re.IGNORECASE)
PASTE_BLOCK = re.compile(r"""on[Pp]aste\s*=\s*["'{][^"'}]*(?:return\s+false|preventDefault)"""
                         r"""|(?:@|v-on:)paste\.prevent\b|on:paste\|preventDefault"""
                         r"""|\(paste\)\s*=\s*["'][^"']*preventDefault"""
                         r"""|addEventListener\(\s*["']paste["'][^;]{0,200}?preventDefault""")

FORM_CONTROLS = {"input", "select", "textarea"}
NO_LABEL_INPUT_TYPES = {"hidden", "submit", "reset", "button", "image"}
CLICK_ATTRS = {"onclick", "@click", "v-on:click", "(click)", "on:click"}
NON_INTERACTIVE = {"div", "span", "li", "td", "tr", "img", "p", "section", "article", "svg"}
NATIVELY_FOCUSABLE = {"a", "button", "input", "select", "textarea", "summary", "iframe"}
# Attributes that fill an element's content at render time (Thymeleaf, Vue, Angular, React).
CONTENT_ATTRS = {"text", "utext", "v-text", "v-html", "innerhtml", "textcontent", "dangerouslysetinnerhtml"}


class Hit(NamedTuple):
    """One lead: the file, the 1-based line, the kind (see the module docstring) and a short detail."""
    path: str
    line: int
    kind: str
    detail: str


class Tag(NamedTuple):
    """One opening tag: name, attribute map, and its start and end offsets in the text."""
    name: str
    attrs: dict
    start: int
    end: int          # index just after '>'
    self_closing: bool


def parse_tags(text: str, jsx: bool = False, unread: list | None = None) -> Iterator[Tag]:
    """Opening tags with attributes, in one left-to-right pass.

    Each tag is read up to the next '>' within MAX_TAG_CHARS. In JSX, a '>' inside {...} doesn't end
    the tag, so braces are balanced incrementally. The next search starts after the tag, so no text is
    read twice and the cost stays linear in the file size. The name and start of a tag that goes on past
    MAX_TAG_CHARS are added to `unread`.
    """
    pos = 0
    unread = [] if unread is None else unread
    while True:
        m = TAG_OPEN.search(text, pos)
        if not m:
            return
        name = m.group(1)
        limit = m.end() + MAX_TAG_CHARS
        stop = text.find(">", m.end(), limit)
        if stop < 0:
            pos = m.end()
            if limit < len(text):  # else the file ends before the tag does
                unread.append((name, m.start()))
            continue
        if jsx:
            balance = text.count("{", m.end(), stop) - text.count("}", m.end(), stop)
            while balance > 0:
                nxt = text.find(">", stop + 1, limit)
                if nxt < 0:
                    if limit < len(text):
                        unread.append((name, m.start()))
                    break
                balance += text.count("{", stop + 1, nxt) - text.count("}", stop + 1, nxt)
                stop = nxt
        pos = stop + 1
        body = text[m.end():stop]
        attrs = {}
        for a in ATTR.finditer(body):
            key = normalise_key(a.group(1))
            value = next((g for g in a.groups()[1:] if g is not None), None)
            attrs[key] = value if value is not None else ""
        yield Tag(name, attrs, m.start(), stop + 1, body.rstrip().endswith("/"))


def normalise_key(key: str) -> str:
    """Bound attributes count as the attribute: [attr.x], [x], :x, v-bind:x and th:x -> x.

    Vue event modifiers are dropped (@click.stop -> @click); (click) and on:click stay.
    """
    key = key.lower()
    if key.startswith("[") and key.endswith("]"):
        key = key[1:-1]
        if key.startswith("attr."):
            key = key[5:]
    for prefix in ("v-bind:", "th:", ":"):
        if key.startswith(prefix) and len(key) > len(prefix):
            return key[len(prefix):]
    if key.startswith(("@", "v-on:")):
        return key.split(".", 1)[0]
    return key


def blank_comments(text: str) -> str:
    """HTML comments replaced by spaces (newlines kept, so line numbers stay right); linear."""
    out, pos = [], 0
    while True:
        start = text.find("<!--", pos)
        if start < 0:
            out.append(text[pos:])
            return "".join(out)
        end = text.find("-->", start + 4)
        end = len(text) if end < 0 else end + 3
        out.append(text[pos:start])
        out.append("".join(c if c == "\n" else " " for c in text[start:end]))
        pos = end


def inner_text(text: str, tag: Tag, limit: int = 2000) -> str | None:
    """Content up to the matching close tag (same name, not nested-aware beyond depth counting)."""
    if tag.self_closing:
        return ""
    name = re.escape(tag.name)
    depth, pos = 1, tag.end
    pattern = re.compile(rf"<(/?){name}\b[^>]*>", re.IGNORECASE)
    end_limit = min(len(text), tag.end + limit)
    while depth:
        m = pattern.search(text, pos, end_limit)
        if not m:
            return None  # unknown (too long or unclosed): don't guess
        depth += -1 if m.group(1) else 1
        pos = m.end()
        if depth == 0:
            return text[tag.end:m.start()]
    return None


def visible_text(fragment: str) -> str:
    """Text content: tags removed, but img alt text and aria-label values count as names."""
    alts = " ".join(re.findall(r"""\b(?:alt|aria-label)\s*=\s*["']([^"']+)["']""", fragment))
    stripped = re.sub(r"<[^>]*>", " ", fragment)
    return (stripped + " " + alts).strip()


NAME_ATTRS = ("aria-label", "aria-labelledby", "title")


def has_name(attrs: dict) -> bool:
    return any(attrs.get(key, "").strip() for key in NAME_ATTRS)


def has_content(attrs: dict) -> bool:
    return any(key in attrs for key in CONTENT_ATTRS)


class Lines:
    """Line numbers by binary search over newline offsets, so a big file stays linear-ish."""

    def __init__(self, text: str):
        self.starts = [i for i, c in enumerate(text) if c == "\n"]

    def of(self, index: int) -> int:
        import bisect
        return bisect.bisect_left(self.starts, index) + 1


def scan_markup(path: str, text: str, skipped: list | None = None) -> Iterator[Hit]:
    """Leads for one markup or template file, from its opening tags and the whole text.

    Comments are blanked first, so a commented-out tag is never reported. Capitalised tags are skipped
    outside plain HTML (they are components, whose markup is elsewhere). It also yields the page-title and
    paste-blocked leads, which come from the whole text and not from one tag. A tag longer than MAX_TAG_CHARS,
    embedded images not counted, goes to `skipped`.
    """
    import bisect
    text = EMBEDDED.sub(";base64,", blank_comments(text))
    lower_path = path.lower()
    jsx = lower_path.endswith((".jsx", ".tsx", ".astro") + SCRIPT_SUFFIXES)
    # Outside plain HTML, a capitalised tag is a component (<Button label=…>), not the HTML element.
    components_capitalised = not lower_path.endswith((".html", ".htm"))
    labelled_ids = {m.group(1) for m in LABEL_FOR.finditer(text)}
    unread: list[tuple[str, int]] = []
    tags = list(parse_tags(text, jsx, unread))
    label_spans = []
    for tag in tags:
        if tag.name.lower() == "label":
            content = inner_text(text, tag, 4000)
            if content is not None:
                label_spans.append((tag.end, tag.end + len(content)))
    label_spans.sort()
    label_starts = [start for start, _ in label_spans]

    def inside_a_label(index: int) -> bool:
        i = bisect.bisect_right(label_starts, index) - 1
        return i >= 0 and label_spans[i][0] <= index < label_spans[i][1]
    # Script files (JSX, Next.js layouts) set the title by other means, such as metadata exports.
    full_page = not jsx and re.search(r"<html\b", text, re.IGNORECASE) is not None
    lines = Lines(text)
    if skipped is not None:
        skipped.extend((f"{path}:{lines.of(start)}", LONG_TAG) for name, start in unread
                       if not (components_capitalised and name[0].isupper()))
    last_heading = 0

    for tag in tags:
        if components_capitalised and tag.name[0].isupper():
            continue
        name = tag.name.lower()
        a = tag.attrs
        ln = lines.of(tag.start)
        role = a.get("role", "").lower()

        if name == "html" and "lang" not in a:
            yield Hit(path, ln, "html-lang", "<html> has no lang")

        if name == "img" and "alt" not in a and "aria-hidden" not in a \
                and role not in {"presentation", "none"}:
            yield Hit(path, ln, "img-alt", "<img> without alt (use alt=\"\" if decorative)")

        if name in FORM_CONTROLS:
            kind = a.get("type", "text").lower()
            if not (name == "input" and kind in NO_LABEL_INPUT_TYPES):
                control_id = a.get("id") or ""
                inside_label = inside_a_label(tag.start)
                if not (has_name(a) or (control_id and control_id in labelled_ids) or inside_label):
                    yield Hit(path, ln, "input-label", f"<{name}{' type=' + kind if name == 'input' else ''}> has no label")

        if name == "button" or role == "button":
            content = inner_text(text, tag)
            if content is not None and not visible_text(content) and not has_name(a) and not has_content(a):
                yield Hit(path, ln, "button-name", f"<{tag.name}> has no accessible name")

        if name == "a":
            href = a.get("href")
            if href is None and "to" not in a and "routerlink" not in a:
                if any(k in a for k in CLICK_ATTRS) and role != "button":
                    yield Hit(path, ln, "anchor-no-href", "<a> without href used as a button")
            elif href is not None and (href.strip() in {"#", ""} or href.strip().lower().startswith("javascript:")):
                yield Hit(path, ln, "anchor-no-href", f"<a href=\"{href.strip()[:20]}\"> used as a button")
            if href is not None or "to" in a:
                content = inner_text(text, tag)
                if content is not None and not visible_text(content) and not has_name(a) and not has_content(a):
                    yield Hit(path, ln, "link-name", "link has no accessible name")

        tabindex = a.get("tabindex", "")
        if re.fullmatch(r"\s*[1-9]\d*\s*", tabindex):
            yield Hit(path, ln, "positive-tabindex", f"tabindex={tabindex.strip()}")

        if name in NON_INTERACTIVE and any(k in a for k in CLICK_ATTRS):
            if not role or "tabindex" not in a:
                yield Hit(path, ln, "click-no-key", f"<{name}> with a click handler but no role/tabindex")

        if a.get("aria-hidden", "").lower() == "true" and (name in NATIVELY_FOCUSABLE or "tabindex" in a) \
                and a.get("tabindex", "").strip() != "-1":
            yield Hit(path, ln, "aria-hidden-focus", f"aria-hidden on focusable <{name}>")

        if name == "meta" and a.get("name", "").lower() == "viewport":
            content = a.get("content", "").lower().replace(" ", "")
            scale = re.search(r"maximum-scale=(\d+(?:\.\d+)?)", content)
            if "user-scalable=no" in content or "user-scalable=0" in content or (scale and float(scale.group(1)) < 2):
                yield Hit(path, ln, "no-zoom", "viewport blocks zoom")

        if name in {"video", "audio"} and "autoplay" in a:
            yield Hit(path, ln, "autoplay", f"<{name} autoplay>")

        m = re.fullmatch(r"h([1-6])", name)
        if m:
            level = int(m.group(1))
            if last_heading and level > last_heading + 1:
                yield Hit(path, ln, "heading-skip", f"h{last_heading} -> h{level}")
            last_heading = level

    if full_page and not TITLE.search(text):
        yield Hit(path, 1, "page-title", "page has no non-empty <title>")
    yield from scan_paste(path, text, lines)


def scan_paste(path: str, text: str, lines: Lines) -> Iterator[Hit]:
    for m in PASTE_BLOCK.finditer(text):
        yield Hit(path, lines.of(m.start()), "paste-blocked", "paste is prevented")


def scan_style(path: str, text: str) -> Iterator[Hit]:
    if FOCUS_STYLE.search(text):
        return  # a replacement focus style exists in this file; still verify it applies
    lines = Lines(text)
    for m in OUTLINE_NONE.finditer(text):
        yield Hit(path, lines.of(m.start()), "outline-none", "outline removed with no focus style in this file")


def scan_text(path: str, text: str, skipped: list | None = None) -> list[Hit]:
    """Leads for one file's text, picked by its suffix (style, markup or script), sorted by line.

    The <style> blocks of HTML, Vue and Svelte files are scanned as CSS with their lines offset.
    """
    lower = path.lower()
    hits: list[Hit] = []
    if lower.endswith(STYLE_SUFFIXES):
        hits.extend(scan_style(path, text))
    elif lower.endswith(MARKUP_SUFFIXES) or (lower.endswith(SCRIPT_SUFFIXES) and "<" in text):
        hits.extend(scan_markup(path, text, skipped))
        if lower.endswith((".html", ".htm", ".vue", ".svelte")):
            # Searched in the text itself: lower() can change its length, which moves every offset.
            pos = counted = offset = 0
            while (start := STYLE_OPEN.search(text, pos)):
                open_end = text.find(">", start.end())
                close = STYLE_CLOSE.search(text, open_end + 1) if open_end >= 0 else None
                if not close:
                    break
                offset += text.count("\n", counted, open_end + 1)  # each newline counted once
                counted = open_end + 1
                body = text[open_end + 1:close.start()]
                hits.extend(h._replace(line=h.line + offset) for h in scan_style(path, body))
                pos = close.end()
    elif lower.endswith(SCRIPT_SUFFIXES):
        hits.extend(scan_paste(path, text, Lines(text)))  # no markup, but a listener may still block paste
    return sorted(hits, key=lambda h: h.line)


def walk(root: str, skipped: list) -> Iterator[str]:
    """The root itself when it is a file, else the files below it. Test files and folders are left out, but
    only below the root: the folders above it don't make it a test folder."""
    if os.path.isfile(root):
        if not is_test_path(root):
            yield root
        return
    for dirpath, dirnames, filenames in os.walk(root, onerror=lambda e: skipped.append((e.filename, "unreadable folder"))):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS and d not in TEST_DIRS]
        for name in filenames:
            if not TEST_FILE.search(name):
                yield os.path.join(dirpath, name)


def iter_files(roots: list[str], skipped: list) -> Iterator[str]:
    """Each file once, even when roots overlap (a file and its directory, or a path listed twice)."""
    seen: set[str] = set()
    for root in roots:
        for path in walk(root, skipped):
            key = os.path.normcase(os.path.abspath(path))
            if key not in seen:
                seen.add(key)
                yield path


def is_test_path(path: str) -> bool:
    """A test file, or a relative path (as git lists it) inside a test folder.

    Folders of an absolute path, or of one that starts with "..", aren't checked, so a checkout under
    /home/me/test/ is still scanned; the directory walk leaves out test folders below the scan root.
    """
    parts = re.split(r"[\\/]", os.path.normpath(path))
    if TEST_FILE.search(parts[-1]):
        return True
    return not os.path.isabs(path) and parts[0] != ".." and any(p in TEST_DIRS for p in parts[:-1])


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
    if not lower.endswith(MARKUP_SUFFIXES + SCRIPT_SUFFIXES + STYLE_SUFFIXES) or lower.endswith(".min.js"):
        return "file type not read"
    return "test file" if is_test_path(path) else ""


def scan_file(path: str, skipped: list) -> list[Hit]:
    """Leads for one file on disk, or none when it is not a UI source file (another suffix, a minified script).

    A UI file that can't be read as text goes to `skipped` with the reason.
    """
    lower = path.lower()
    if not lower.endswith(MARKUP_SUFFIXES + SCRIPT_SUFFIXES + STYLE_SUFFIXES) or lower.endswith(".min.js"):
        return []
    text, reason = read_text(path)
    if text is None:
        skipped.append((path, reason))
        return []
    return scan_text(path, text, skipped)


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
    """Scan the paths (or the --files-from list), print one lead per line (or JSON), and return the exit status:
    0, or 2 when a path given on the command line doesn't exist.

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
