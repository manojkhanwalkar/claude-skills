"""Scan a git repository's whole history for committed secrets (stdlib only; git 2.31+).

Usage:
    python3 -I scan_history.py <repo> [--reflog] [--allow <file>] [--key-file <file>] [--out <file.json>]
    python3 -I scan_history.py <repo> --context <commit>:<path>:<line> [--radius <n>]

Reads every commit reachable from any ref (and the reflog with --reflog), including what merge
commits add relative to their first parent, and checks the lines each commit added. Files git
treats as binary (such as UTF-16 text) are not scanned; they are counted and listed on stderr.
With git 2.41 or later a .gitattributes file or core.attributesFile can't make a text file binary;
.git/info/attributes still can. A shallow clone is an error, since most of its
history is missing. A secret's value is never printed or written: a finding carries a masked form
and a keyed fingerprint (HMAC-SHA256 with a local key), which is what an allow-list file lists,
one per line, with '#' comments. Fingerprints are only comparable on machines that share the key.

--context prints the lines around one finding with every recognised secret masked, so a finding
can be triaged without showing its value.

Exit status: 0 no findings, 1 findings, 2 usage, I/O or git error, or a shallow clone.
"""

import argparse
import codecs
import hashlib
import hmac
import json
import math
import os
import re
import secrets as token_source
import subprocess
import sys
from collections import Counter
from pathlib import Path

# Well-known token formats: (rule id, pattern). The first group holds the secret. Rule ids follow
# gitleaks' names where one rule maps to one of ours, so findings from both tools line up.
RULES = [
    ("aws-access-token", re.compile(r"\b((?:A3T[A-Z0-9]|AKIA|ASIA|ABIA|ACCA)[0-9A-Z]{16})\b")),
    ("github-token", re.compile(r"\b(gh[pousr]_[A-Za-z0-9]{36,})\b")),  # gitleaks: github-pat, -oauth, -app-token, -refresh-token
    ("github-fine-grained-pat", re.compile(r"\b(github_pat_[A-Za-z0-9_]{50,})\b")),
    ("gitlab-pat", re.compile(r"\b(glpat-[A-Za-z0-9_\-]{20,})")),
    ("anthropic-api-key", re.compile(r"\b(sk-ant-[A-Za-z0-9_\-]{20,})")),  # api03 and admin01 keys
    ("openai-api-key", re.compile(r"\b(sk-(?:proj-|svcacct-|admin-)?[A-Za-z0-9_\-]{32,})")),
    ("slack-token", re.compile(r"\b(xox[abposre]-[A-Za-z0-9-]{10,})\b")),  # gitleaks: slack-bot-token, -user-token, ...
    ("slack-app-token", re.compile(r"\b(xapp-\d-[A-Z0-9]+-\d+-[a-z0-9]+)\b")),
    ("slack-webhook-url", re.compile(r"(hooks\.slack\.com/(?:services|workflows|triggers)/[A-Za-z0-9+/]{43,56})")),
    ("gcp-api-key", re.compile(r"\b(AIza[0-9A-Za-z_\-]{35})\b")),
    ("stripe-access-token", re.compile(r"\b((?:sk|rk)_(?:test|live|prod)_[0-9A-Za-z]{10,99})\b")),
    ("npm-access-token", re.compile(r"\b(npm_[A-Za-z0-9]{36})\b")),
    ("pypi-upload-token", re.compile(r"\b(pypi-AgEIcHlwaS5vcmc[A-Za-z0-9_\-]{50,})")),
    ("huggingface-access-token", re.compile(r"\b(hf_[A-Za-z]{34})\b")),
    ("sendgrid-api-token", re.compile(r"\b(SG\.[A-Za-z0-9_\-]{22}\.[A-Za-z0-9_\-]{43})\b")),
    ("jwt", re.compile(r"\b(eyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,})\b")),
]
# Shapes loose enough to match ordinary identifiers (sk-some-long-css-class-name): a real key is
# random, so it mixes upper and lower case, and digits where its alphabet has them.
MUST_LOOK_RANDOM = {"openai-api-key": True, "huggingface-access-token": False}  # rule -> needs a digit
KEY_BEGIN = re.compile(r"-----BEGIN ((?:[A-Z0-9]+ )*PRIVATE KEY(?: BLOCK)?)-----")
KEY_END = re.compile(r"-----END ((?:[A-Z0-9]+ )*PRIVATE KEY(?: BLOCK)?)-----")
KEY_MAX_LINES = 200

# "<something>password<something> = value" in code, JSON, YAML or .env form, also with := (Go), =>
# (Ruby, PHP), a comparison, or an operator such as += or ||=. The name may be a key in brackets
# (config["password"] = ...) or a C array (password[] = ...). It is a whole run of name characters
# (the lookbehind anchors it at the run's start) and is checked for a secret-ish word apart: one
# pattern with the word between two unbounded runs is quadratic on a long run (a hex blob or
# minified line), which stalled the scan for minutes per line.
NAME_ASSIGN = re.compile(r"(?<![\w.-])([\w.-]+)(?:[\"']?(\])|(\[\w{0,40}\])|[\"'])?\s*(\??)"
                         r"((?:[:!+]|\|\||\?\?|&&)?={1,3}>?|:)\s*")
# Go's "var password string = " and SQL's "password varchar(20) := ": a type stands between. PHP's
# "$password .= " has the same shape.
DECLARED = re.compile(r"(?<![\w.-])([\w.-]+)[ \t]{1,4}[\w.]{1,40}(?:\(\d{1,4}\))?[ \t]{0,4}:?=[ \t]{0,4}(?=[\"'`])")
# A declared type between ":" and "=" (TypeScript, Python, Kotlin, Swift, Rust). It counts only when
# a quoted value follows, so a YAML value is never taken for a type. Every part is bounded.
TYPE_ASSIGN = re.compile(r"(?:&(?:'static )?)?\[{0,2}[A-Za-z_][\w.]{0,80}(?:[<\[][^\"'=;]{0,80}[>\]])?\]{0,2}[?!]?"
                         r"(?:\s{0,4}\|\s{0,4}[\w.]{1,80}){0,4}\s{0,8}=\s{0,8}(?=[\"'])")
GENERIC_NAME = re.compile(r"(?i)password|passwd|pwd|secret|api[_-]?key|access[_-]?key|auth[_-]?token|token")
# The quote may be a triple one or carry a prefix, as in b"..." or @"..." (not r"...": mostly a pattern).
GENERIC_VALUE = re.compile(r"((?:[bBuU@$]{0,2}(?:\"{3}|'{3}|[\"']))?)([^'\"\s,;]{12,})")
# A validation rule or a dotted key ('password' => 'required|string|min:8') is not a value.
RULE_WORDS = re.compile(r"(?:[a-z_-]+|\d{1,4})(?:[|:.](?:[a-z_-]+|\d{1,4}))+")
NOT_A_SECRET_NAME = re.compile(r"(?i)tokens|tokenizer|token_?(?:type|count|limit|url|endpoint|file|path)")
CODE_LIKE = re.compile(r"\(|^[A-Za-z_]\w*\.[A-Za-z_]")  # a call, or self.x / os.environ / process.env
# The user may be empty (redis://:password@host). A password holding "/" is matched up to a bound: without
# one, a long run of "://" would be quadratic.
URL_PASSWORD = re.compile(r"(://[^:/\s@]*:)([^@\s/]+|[^@\s]{1,256})(@)")
RANDOM_LOOKING = re.compile(r"[A-Za-z0-9_+/=\-]{12,}")
# Key material: a base64 line, a PEM header field, or a blank line inside the block. Lines kept
# in a block are still scanned for other secrets, so a bare token after a stray header is found.
BASE64_BODY = re.compile(r"^\s*(?:[A-Za-z0-9+/=]+|(?:Proc-Type|DEK-Info|Version|Comment): .*)?\s*$")
# For the --context view: any assignment to a secret-ish name, whatever the value's length. An unquoted
# value may hold spaces and commas, so it runs to the end of the line.
CONTEXT_NAME = re.compile(r"(?i)pass|pw|secret|api[_-]?key|access[_-]?key|auth[_-]?token|token|credential|pin")
CONTEXT_VALUE = re.compile(r"\"(?:\\.|[^\"\\])*\"|'(?:\\.|[^'\\])*'|.+")
# On a line that names a secret: from the first quote to the end, since an apostrophe or an odd escape can
# upset the pairing of quotes. On other lines: a string, also one that doesn't end on its line (a pattern
# that needs the end is quadratic without one).
FROM_QUOTE = re.compile(r"[\"'`].+")
STRING = re.compile(r"([\"'`])(?:\\.|(?!\1)[^\\])*(?:\1|\\?$)")
PLAIN_STRING = re.compile(r"[\"'`][a-z ]*[\"'`]?")
XML_TEXT = re.compile(r"(>|\[CDATA\[)([^<>]+)")
GENERIC_MIN_ENTROPY = 3.5
PLACEHOLDER = re.compile(r"(?i)(example|placeholder|changeme|dummy|xxxx|your[_-]|<|\$\{|\{\{|\$\(|%\()")
SHORT = 20  # values shorter than this get no visible prefix
GIT_TIMEOUT_S = 120  # each short git call (rev-parse, show); the history stream itself is unbounded
BINARY = re.compile(r'^Binary files .* and ("?b/.*) differ$')  # "and /dev/null": a deletion adds nothing
BINARY_SHOWN = 50  # paths listed in the notice; the count covers them all
HUNK = re.compile(r"^@@ -\d+(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")


class ScanError(Exception):
    """A scan problem the user can fix (bad key file, unreadable path, git failure or timeout); main reports it and exits 2."""
    pass


def entropy(value: str) -> float:
    """Shannon entropy in bits per character."""
    counts = Counter(value)
    return -sum(n / len(value) * math.log2(n / len(value)) for n in counts.values())


def mixed(value: str, digit: bool) -> bool:
    """True when a value mixes upper and lower case (and digits, if asked), as a random key does."""
    return (any(c.isupper() for c in value) and any(c.islower() for c in value)
            and (not digit or any(c.isdigit() for c in value)))


def fingerprint(value: str, key: bytes) -> str:
    return hmac.new(key, value.encode(), hashlib.sha256).hexdigest()[:24]


def mask(rule: str, value: str) -> str:
    if rule == "private-key":
        label = KEY_BEGIN.search(value)
        return f"[{label.group(1) if label else 'PRIVATE KEY'} block, {len(value)} chars]"
    if rule == "generic-secret-assignment" or len(value) < SHORT:
        return f"…({len(value)} chars)"
    return f"{value[:4]}…({len(value)} chars)"


def assignments(line: str, name: re.Pattern, value: re.Pattern):
    """Yield (name and operator match, value match) for each assignment whose name matches `name`, left to right.

    Linear in the line's length. After a match the search goes on past its value; otherwise right
    after the operator, so an assignment inside a value (a URL's ?token=...) is still found.
    """
    pos = 0
    while (match := NAME_ASSIGN.search(line, pos)):
        found = None
        if name.search(match.group(1)):
            typed = TYPE_ASSIGN.match(line, match.end()) if match.group(5) == ":" else None
            found = value.match(line, typed.end() if typed else match.end())
        if found:
            yield match, found
            pos = found.end()
        else:
            pos = match.end()


def generic_values(line: str):
    """Yield (name, value, whether it counts only if it looks random) for each assignment to a secret-ish name."""
    for match, found in assignments(line, GENERIC_NAME, GENERIC_VALUE):
        name, in_brackets, array, optional, operator = match.groups()
        quote, value = found.groups()
        if not quote and (CODE_LIKE.search(value) or optional and operator == ":"):  # or TypeScript's "token?: SomeType"
            continue
        if operator == "=>" and quote and RULE_WORDS.fullmatch(value):
            continue
        # After "=>", ":=" or a key in brackets an unquoted word is mostly a variable, and a comparison or a
        # "+=" is mostly with an ordinary word.
        plain = operator in (":", "=") and not in_brackets and not array
        yield name, value, not (plain or quote and operator in (":", "=", ":=", "=>"))
    for match in DECLARED.finditer(line):
        if GENERIC_NAME.search(match.group(1)) and (found := GENERIC_VALUE.match(line, match.end())):
            yield match.group(1), found.group(2), True  # "password class=" in HTML has the same shape


def find_in_line(line: str):
    """Yield (rule, value) for each single-line secret on a line."""
    seen = set()
    for rule, pattern in RULES:
        for match in pattern.finditer(line):
            value = match.group(1)
            if rule in MUST_LOOK_RANDOM and not mixed(value, MUST_LOOK_RANDOM[rule]):
                continue
            if value not in seen:  # an Anthropic key also matches the OpenAI shape
                seen.add(value)
                yield rule, value
    for name, value, only_random in generic_values(line):
        if value in seen or PLACEHOLDER.search(value) or entropy(value) < GENERIC_MIN_ENTROPY:
            continue
        if NOT_A_SECRET_NAME.search(name) or only_random and not mixed(value, True):
            continue
        if any(pattern.search(value) for _, pattern in RULES):
            continue
        seen.add(value)
        yield "generic-secret-assignment", value


def unquote_path(raw: str) -> str:
    """Path from a '+++ ' header: strip git's trailing tab, C-unquote, drop the 'b/' prefix."""
    raw = raw[:-1] if raw.endswith("\t") else raw
    if raw.startswith('"') and raw.endswith('"'):
        try:
            raw = codecs.escape_decode(raw[1:-1].encode("utf-8"))[0].decode("utf-8", "replace")
        except (ValueError, UnicodeError):
            raw = raw[1:-1]  # keep scanning; the path is only a label here
    return raw[2:] if raw.startswith("b/") else raw


def git(repo: Path, *args: str) -> subprocess.CompletedProcess:
    """One short git command, its output decoded with line endings as they are. Bounded by GIT_TIMEOUT_S: in a partial clone `git show` can fetch the
    blob over the network, and a hung fetch must end the scan with an error, not stall it."""
    try:
        done = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, check=False,
                              timeout=GIT_TIMEOUT_S)
    except subprocess.TimeoutExpired as error:
        raise ScanError(f"git {args[0]} timed out after {GIT_TIMEOUT_S}s") from error
    except OSError as error:
        raise ScanError(f"cannot run git: {error}") from error
    return subprocess.CompletedProcess(done.args, done.returncode, done.stdout.decode("utf-8", "replace"),
                                       done.stderr.decode("utf-8", "replace"))


def added_lines(repo: Path, reflog: bool, binary: list | None = None):
    """Yield (commit, date, path, line number, hunk id, text) for every added line, oldest first.

    Parses the diff with a state machine, so an added line that looks like a header can't
    change the current file, and quoted paths are decoded. Lines end at a line feed only, as git
    counts them: a carriage return inside a line stays in its text. Options that the user's git
    config could change are set here, and attributes (-diff, binary) from .gitattributes files and
    core.attributesFile are ignored, so they can't hide a text file. The path of each binary file version git doesn't show is
    appended to `binary`.
    """
    # Attributes are read from this tree instead (git 2.41; an older git ignores the variable).
    empty = git(repo, "hash-object", "-t", "tree", os.devnull).stdout.strip()
    args = ["-c", f"core.attributesFile={os.devnull}", "-c", "core.bigFileThreshold=512m",
            "-c", "core.quotePath=false", "-c", "log.showRoot=true", "log", "--all", "--topo-order", "--reverse", "-p",
            "--diff-merges=first-parent", "--no-color", "--no-ext-diff", "--no-textconv",
            "--no-renames", "--no-relative", "--src-prefix=a/", "--dst-prefix=b/", "--inter-hunk-context=0",
            "--unified=0", "--format=COMMIT %H %cI"]
    if reflog:
        args.insert(args.index("--all") + 1, "--reflog")
    try:
        proc = subprocess.Popen(["git", "-C", str(repo), *args], stdout=subprocess.PIPE,
                                stderr=subprocess.DEVNULL, env={**os.environ, "GIT_ATTR_SOURCE": empty})
    except OSError as error:
        raise ScanError(f"cannot run git: {error}") from error
    commit = date = path = None
    new_left = old_left = 0
    lineno = hunk = 0
    in_header = False
    with proc:
        assert proc.stdout is not None
        for raw in proc.stdout:  # bytes: text mode would also end a line at a lone carriage return
            line = raw.rstrip(b"\n").rstrip(b"\r").decode("utf-8", "replace")
            if new_left > 0 or old_left > 0:  # inside a hunk: only +, - and \ lines
                if line.startswith("+"):
                    new_left -= 1
                    yield commit, date, path, lineno, hunk, line[1:]
                    lineno += 1
                elif line.startswith("-"):
                    old_left -= 1
                continue
            if line.startswith("COMMIT "):
                _, commit, date = line.split(" ", 2)
                path, in_header = None, False
            elif line.startswith("diff --git ") or line.startswith("diff --cc "):
                path, in_header = None, True
            elif in_header and line.startswith("+++ "):
                target = line[4:]
                path = None if target == "/dev/null" else unquote_path(target)
                in_header = False
            elif in_header and binary is not None and (match := BINARY.match(line)):
                binary.append(unquote_path(match.group(1)))
            elif not in_header and path is not None and (match := HUNK.match(line)):
                old_left = int(match.group(1)) if match.group(1) is not None else 1
                lineno = int(match.group(2))
                new_left = int(match.group(3)) if match.group(3) is not None else 1
                hunk += 1
    if proc.returncode != 0:
        raise ScanError("git log failed")


def in_head(repo: Path, path: str, value: str) -> bool:
    """True when the file at path in HEAD still holds value (the secret is in the current tree)."""
    shown = git(repo, "show", "--no-textconv", "--end-of-options", f"HEAD:{path}")
    # A private key's lines are joined with line feeds, whatever the file's line endings are.
    return shown.returncode == 0 and (value in shown.stdout or value in shown.stdout.replace("\r\n", "\n"))


def scan(repo: Path, key: bytes, reflog: bool = False, allowed: frozenset = frozenset(),
         binary: list | None = None) -> list:
    """Findings for every secret added anywhere in the history, one per distinct value.

    Each finding holds the rule, a masked form, the keyed fingerprint, the first commit and date that added
    it, its paths, and in_head (the value is still in HEAD's files). Fingerprints in allowed are skipped.
    Multi-line private keys are joined into one value. The list is sorted with in-HEAD secrets first.
    The secret values themselves are dropped before returning. `binary` is filled as added_lines says.
    """
    findings: dict = {}

    def record(rule, value, commit, date, path, lineno):
        fp = fingerprint(value, key)
        if fp in allowed:
            return
        entry = findings.get(fp)
        if entry is None:  # history runs oldest first, so the first sighting introduced it
            entry = findings[fp] = {"rule": rule, "masked": mask(rule, value), "fingerprint": fp,
                                    "first_commit": commit, "first_date": date, "line": lineno,
                                    "paths": [], "_value": value}
        if path not in entry["paths"]:
            entry["paths"].append(path)

    key_block = None  # (hunk, commit, date, path, start line, lines)

    def close_block():
        nonlocal key_block
        _, commit, date, path, lineno, lines = key_block
        value = "\n".join(lines)
        if not any(re.search(r"[A-Za-z0-9+/=]{16,}", line) for line in lines[1:]):
            # no real key body (a stray header, or a header plus blank lines): unique to its place
            value += f"\n@{commit}:{path}:{lineno}"
        record("private-key", value, commit, date, path, lineno)
        key_block = None

    for commit, date, path, lineno, hunk, text in added_lines(repo, reflog, binary):
        if key_block and (key_block[0] != hunk or not (KEY_END.search(text) or BASE64_BODY.match(text))):
            close_block()  # the hunk ended, or this line isn't key material: scan it normally
        if key_block:
            key_block[5].append(text)
            for rule, value in find_in_line(text):  # key lines are scanned too, in case
                record(rule, value, commit, date, path, lineno)
            if KEY_END.search(text) or len(key_block[5]) >= KEY_MAX_LINES:
                close_block()
            continue
        rest = text
        begin = KEY_BEGIN.search(text)
        if begin:
            end = KEY_END.search(text, begin.end())
            if end:  # the whole key on one line (for example JSON with escaped newlines)
                record("private-key", text[begin.start():end.end()], commit, date, path, lineno)
                rest = text[:begin.start()] + " " + text[end.end():]
            else:
                key_block = (hunk, commit, date, path, lineno, [text[begin.start():]])
                rest = text[:begin.start()]
        for rule, value in find_in_line(rest):
            record(rule, value, commit, date, path, lineno)
    if key_block:
        close_block()

    result = []
    for entry in findings.values():
        value = entry.pop("_value")
        entry["in_head"] = any(in_head(repo, p, value) for p in entry["paths"])
        result.append(entry)
    return sorted(result, key=lambda e: (not e["in_head"], e["rule"], e["first_date"]))


def context(repo: Path, spec: str, radius: int) -> str:
    """Lines around <commit>:<path>:<line>, with every recognised secret masked."""
    try:
        commit, rest = spec.split(":", 1)
        path, line = rest.rsplit(":", 1)
        center = int(line)
    except ValueError as error:
        raise ScanError("--context needs <commit>:<path>:<line>") from error
    # --end-of-options: a spec starting with "-" is a revision that doesn't exist, never an
    # option such as --output=<file>, which would make git write a file.
    shown = git(repo, "show", "--no-textconv", "--end-of-options", f"{commit}:{path}")
    if shown.returncode != 0:
        raise ScanError(f"cannot read {path} at {commit}")
    out, in_key = [], False
    for number, text in enumerate(shown.stdout.removesuffix("\n").split("\n"), start=1):  # numbered as git does
        is_key_line = in_key or bool(KEY_BEGIN.search(text))
        in_key = is_key_line and not KEY_END.search(text)
        if abs(number - center) > radius:
            continue
        shown_text = "[private key material]" if is_key_line else mask_line(text, number == center)
        out.append(f"{number:6} | " + shown_text.rstrip("\r").replace("\r", "␍"))  # a raw one would overwrite the line
    return "\n".join(out)


def mask_known(text: str) -> str:
    """Mask every secret the scanner recognises in a text."""
    for rule, value in find_in_line(text):
        text = text.replace(value, mask(rule, value))
    return text


def hidden(match: re.Match) -> str:
    return f"…({len(match.group())} chars)"


def mask_line(text: str, finding_line: bool = False) -> str:
    """Mask everything on a line that could be a secret, recognised or not."""
    named = finding_line or CONTEXT_NAME.search(text)
    text = URL_PASSWORD.sub(lambda m: f"{m.group(1)}…{m.group(3)}", mask_known(text))
    if named:  # a default or a concatenated part can stand anywhere on it
        pieces, pos = [], 0
        for match, found in assignments(text, CONTEXT_NAME, CONTEXT_VALUE):
            pieces += [FROM_QUOTE.sub(hidden, text[pos:match.start()]), text[match.start():found.start()], hidden(found)]
            pos = found.end()
        text = "".join(pieces) + FROM_QUOTE.sub(hidden, text[pos:])
        text = XML_TEXT.sub(lambda m: f"{m.group(1)}…({len(m.group(2))} chars)", text)
    else:  # strings that hold a digit, a symbol or a capital
        text = STRING.sub(lambda m: m.group() if PLAIN_STRING.fullmatch(m.group()) else hidden(m), text)
    return RANDOM_LOOKING.sub(
        lambda m: m.group(0) if entropy(m.group(0)) < 3.0 or m.group(0).isalpha() else f"…({len(m.group(0))} chars)",
        text,
    )


def load_key(path: Path) -> bytes:
    """The local HMAC key: created owner-only on first use, kept owner-only, never printed.

    A missing, short or corrupt key would turn fingerprints into plain hashes that anyone could
    match against guessed passwords, so it is an error, not a fallback.
    """
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w") as handle:
            handle.write(token_source.token_hex(32))
    elif os.name == "posix" and path.stat().st_mode & 0o077:
        os.chmod(path, 0o600)
        print(f"note: {path} was readable by others; now owner-only", file=sys.stderr)
    tracked = git(path.parent, "ls-files", "--error-unmatch", "--", path.name)
    if tracked.returncode == 0:
        raise ScanError(f"{path} is tracked by git: move it out of the repository and make a new key")
    try:
        key = bytes.fromhex(path.read_text().strip())
    except ValueError:
        key = b""
    if len(key) < 32:
        raise ScanError(f"{path} is not a valid key (64 hex characters): delete it to make a new one; "
                        "existing allow-list fingerprints will then need regenerating")
    return key


def load_allow(path: str | None) -> frozenset:
    """The fingerprints listed in an allow-list file (one per line, '#' starts a comment), or none without a file."""
    if not path:
        return frozenset()
    lines = Path(path).read_text().splitlines()
    return frozenset(l.split("#", 1)[0].strip() for l in lines if l.split("#", 1)[0].strip())


def report_binary(binary: list) -> None:
    """Say on stderr which files were not scanned, so a clean result isn't read as covering them."""
    if not binary:
        return
    paths = sorted(set(binary))
    more = f" and {len(paths) - BINARY_SHOWN} more" if len(paths) > BINARY_SHOWN else ""
    print(f"note: {len(paths)} file(s) not scanned (binary, UTF-16, or marked -diff or binary in .git/info/attributes): "
          + ", ".join(mask_known(path) for path in paths[:BINARY_SHOWN]) + more, file=sys.stderr)


def main(argv: list[str]) -> int:
    """Run the scan or --context, print the findings JSON (or masked context), and return the exit status: 0 none, 1 findings, 2 error."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("repo")
    parser.add_argument("--reflog", action="store_true", help="also scan commits only in the reflog")
    parser.add_argument("--allow", help="file of allowed fingerprints")
    parser.add_argument("--key-file", default=str(Path.home() / ".claude" / "secret-history-scan.key"),
                        help="HMAC key for fingerprints (created on first use)")
    parser.add_argument("--out", help="write findings as JSON to this file")
    parser.add_argument("--context", metavar="COMMIT:PATH:LINE", help="print masked lines around a finding")
    parser.add_argument("--radius", type=int, default=3, help="lines of context on each side")
    args = parser.parse_args(argv)
    repo = Path(args.repo)
    try:
        if git(repo, "rev-parse", "--git-dir").returncode != 0:
            print(f"not a git repository: {repo}", file=sys.stderr)
            return 2
        if args.context:
            print(context(repo, args.context, args.radius))
            return 0
        if git(repo, "rev-parse", "--is-shallow-repository").stdout.strip() == "true":
            raise ScanError("this is a shallow clone, so most of its history is missing: run "
                            "`git fetch --unshallow` first")
        binary: list = []
        findings = scan(repo, load_key(Path(args.key_file)), args.reflog, load_allow(args.allow), binary)
        report_binary(binary)
        text = json.dumps(findings, indent=2)
        if args.out:
            Path(args.out).write_text(text + "\n")
    except (ScanError, OSError, ValueError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    print(text)
    return 1 if findings else 0


if __name__ == "__main__":  # pragma: no cover - exercised by test_cli_exit_codes_and_output
    sys.exit(main(sys.argv[1:]))
