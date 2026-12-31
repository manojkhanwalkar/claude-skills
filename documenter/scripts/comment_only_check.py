#!/usr/bin/env python3
"""Prove that the changes since a commit touch comments only.

Usage: comment_only_check.py START [--repo DIR]

Compares every file changed since START (committed, staged, unstaged, and untracked source files)
with its START version:
  * Java, Kotlin, TypeScript, JavaScript, Go, Rust, C# and Swift: the code left after removing
    comments must be the same line for line (indentation and blank lines aside).
  * Python: the syntax trees must match once module, class and function docstrings are removed.
  * Every language: tool directives written as comments (//go:build, @ts-ignore, eslint-disable,
    # noqa, # type: ignore, /// <reference>, ...) must not change, since they are code to a tool.
  * A file's mode must not change, and where the lexer can't tell a string from a comment the file
    fails with "check it by eye".
  * A new file passes only as a package doc file (package-info.java, doc.go) holding comments
    and its package clause. A renamed, deleted or unsupported file fails.
Prints one FAIL line per problem, then a summary line. Exit 0 on PASS, 1 on FAIL, 2 on bad usage or when git fails or times out.
Stdlib only.
"""
import argparse
import ast
import functools
import io
import os
import re
import subprocess
import sys
import tokenize

C_LIKE = {".java", ".kt", ".kts", ".ts", ".tsx", ".mts", ".cts", ".js", ".jsx", ".mjs", ".cjs",
          ".go", ".rs", ".cs", ".swift"}
PYTHON = {".py", ".pyi"}
PACKAGE_DOC = {"package-info.java": re.compile(r"package\s+[\w.]+\s*;"),
               "doc.go": re.compile(r"package\s+\w+")}

JS = {".ts", ".tsx", ".mts", ".cts", ".js", ".jsx", ".mjs", ".cjs"}
_LANGUAGE = {**dict.fromkeys(JS, "js"), ".kt": "kotlin", ".kts": "kotlin", ".go": "go", ".rs": "rust",
             ".cs": "csharp", ".swift": "swift", ".java": "java"}
# What can start a comment, a literal or, in languages with interpolation or regex literals, a bracket pair.
_TOKENS = {
    "java": re.compile(r"""/\*|//|"{3}|["']"""),
    "go": re.compile(r"""/\*|//|["'`]"""),
    "rust": re.compile(r"""/\*|//|(?<!\w)[bc]?r#*"|["']"""),
    "kotlin": re.compile(r"""/\*|//|[(){}]|"{3}|["'`]"""),
    "swift": re.compile(r"""/\*|//|[(){}]|(?<!#)#+/|(?<!#)#*"(?:"")?|`"""),
    "csharp": re.compile(r"""/\*|//|[(){}]|(?<![$@"])[$@]*"+|'"""),
    "js": re.compile(r"""/\*|//|[(){}]|["'`]|/"""),
}
_ESCAPE = r"\\[\s\S]"
_RUST_CHAR = re.compile(r"'(?:\\(?:u\{[0-9a-fA-F_]{1,8}\}|x[0-9a-fA-F]{2}|.)|[^'\\\n])'")  # else a lifetime
_REGEX = re.compile(r"/(?![/*])(?:\\.|\[(?:\\.|[^\]\\\n])*\]|[^/\\\n\[])+/")
_REGEX_BEFORE = re.compile(r"(?:^|[(,=:\[!&|?{};+\-*%<>~^]|\b(?:return|typeof|case|do|else|in|of|"
                           r"void|yield|await|delete|throw|new))\s*$")
_CONTROL = re.compile(r"(?<![.\w$])(?:if|while|for|with|for\s+await)$")  # "if (x) /re/": not a division
_MISLEADING = re.compile(r"[\"'`]|//|/\*")
MAX_REGEX = 2000  # characters; a bound keeps the check linear
MAX_NESTING = 40  # strings inside interpolations inside strings
DIRECTIVE = re.compile(
    r"^(?:#!|//go:|//line |//export |//extern |//\s*\+[\w./-]+|///\s*<(?:reference|amd)"
    r"|//\s*#(?:region|endregion)|(?:/\*|//)\s*(?:eslint|global|jshint)\b)"
    r"|@ts-(?:ignore|expect-error|nocheck|check)|eslint-(?:disable|enable|env)|prettier-ignore"
    r"|webpack[A-Z]\w*\s*:|[@#]__PURE__|istanbul ignore|c8 ignore|NOSONAR|NOPMD|noinspection"
    r"|ReSharper|CHECKSTYLE|@formatter:|nolint|noqa|type:\s*ignore|pragma:|fmt:\s*(?:off|on|skip)"
    r"|pylint:|mypy:|pyright:|isort:|biome-ignore|tslint:|deno-lint-ignore|-\*-\s*coding"
    r"|\bnosemgrep\b|\bnosec\b|gitleaks:allow|\bcodeql\s*\[|\blgtm\b|v8 ignore|spotless:(?:off|on)|^#\s*type:"
    r"|swiftlint:|@jsx|@flow\b|NON-NLS|@vite-ignore"
    r"|@(?:Router|Param|Success|Failure|Summary|Description|Tags|Accept|Produce|Security|ID)\b")


GIT_TIMEOUT_S = 120  # per git call; in a partial clone `git show` can fetch over the network


def git(repo, *args):
    """Run git in repo and return its stdout; raise CalledProcessError on failure or TimeoutExpired."""
    return subprocess.run(["git", "-C", repo, *args], check=True, capture_output=True,
                          text=True, encoding="utf-8", errors="replace", timeout=GIT_TIMEOUT_S).stdout


def changed_files(repo, start):
    """Return (changes as (status, path, old_path), untracked files that aren't source).

    Untracked source and package doc files count as added ('A'); other untracked files (local
    settings, build output not ignored) are returned apart, since the clean-tree rule allows them.
    A modified file whose mode changed has the status 'mode OLD to NEW'.
    """
    out = git(repo, "diff", "--raw", "-z", "-M", start).split("\0")
    changes, i = [], 0
    while i < len(out) - 1:
        old_mode, new_mode, _, _, status = out[i].lstrip(":").split(" ")
        if status[0] in "RC":
            changes.append((status[0], out[i + 2], out[i + 1]))
            i += 3
        else:
            moded = status == "M" and old_mode != new_mode
            changes.append((f"mode {old_mode} to {new_mode}" if moded else status[0], out[i + 1], None))
            i += 2
    others = []
    for path in filter(None, git(repo, "ls-files", "--others", "--exclude-standard", "-z").split("\0")):
        if kind(path) or os.path.basename(path) in PACKAGE_DOC:
            changes.append(("A", path, None))
        else:
            others.append(path)
    return changes, others


def kind(path):
    """Return 'c', 'python' or None for the file's language family."""
    ext = os.path.splitext(path)[1].lower()
    return "c" if ext in C_LIKE else "python" if ext in PYTHON else None


class _Unsure(Exception):
    """The lexer can't tell what is a string, a comment or a regex literal; args[0] is the offset."""


@functools.lru_cache(maxsize=None)
def _literal(end, escape=None, hole=None, lines=False):
    """The pattern for what matters inside a literal: an escape, an interpolation hole, its end, and a
    line break where the literal can't hold one."""
    parts = [escape] if escape else []
    parts += [f"(?P<hole>{hole})"] if hole else []
    parts += [f"(?P<end>{end})"] + ([] if lines else [r"(?P<broken>\n)"])
    return re.compile("|".join(parts))


class _Lexer:
    """Finds the comments and literals of one C-like file, in one pass from left to right.

    Interpolated code (`${...}`, `\\(...)`, `{...}` in C#) is lexed as code, so a string or a regex literal
    inside it can't end the outer string early.
    """

    def __init__(self, text, path):
        ext = os.path.splitext(path)[1].lower()
        self.text, self.language = text, _LANGUAGE.get(ext, "java")
        self.tokens = _TOKENS[self.language]
        # JSX text can hold a lone quote or a URL, which is an error or a comment anywhere else.
        self.jsx = ext in (".jsx", ".tsx") or ext in (".js", ".mjs") and bool(re.search(r"</[\w>]|/>", text))

    def code(self, pos=0, close=None, depth=0):
        """Return ([(is a comment, start, end)], end) for the code from pos to the bracket `close` that
        ends an interpolation, or to the end of the text. Raises _Unsure rather than guess."""
        text, found, brackets, opened = self.text, [], [], pos
        last = ""  # the end of the code so far, for telling a regex literal from a division
        if depth > MAX_NESTING:
            raise _Unsure(pos)
        while (m := self.tokens.search(text, pos)):
            start, token = m.start(), m.group()
            last = self._tail(pos, start) or last
            pos = m.end()
            if token == "/*":
                pos = text.find("*/", pos) + 2
                if pos < 2:
                    raise _Unsure(start)
                found.append((True, start, pos))
            elif token == "//":
                pos = text.find("\n", pos)
                pos = len(text) if pos < 0 else pos
                if self.jsx and not text[start - 1:start].isspace() \
                        and text[text.rfind("\n", 0, start) + 1:start].strip():
                    if text.count("`", start, pos) % 2:
                        raise _Unsure(start)
                    continue                         # JSX text such as https://...: the line is code
                found.append((True, start, pos))
            elif token in "({":
                brackets.append((token, last))
                last = token
            elif token in ")}":
                if token == close and not brackets:
                    return found, pos
                before = ""
                if brackets and brackets[-1][0] == "({"[")}".index(token)]:
                    before = brackets.pop()[1]
                elif close:
                    raise _Unsure(start)
                last = ";" if token == ")" and _CONTROL.search(before) else token
            elif token == "/":
                end = self._regex_end(start, last)
                last = '"' if end else "/"
                if end:
                    found.append((False, start, end))
                    pos = end
            else:
                end = None if token.endswith("/") else self._string_end(start, token, depth)
                if end:
                    found.append((False, start, end))
                    pos, last = end, '"'
                elif not (self.language == "rust" and token == "'" or self.jsx and token in "\"'"):
                    raise _Unsure(start)             # not a lifetime or JSX text: a string that never ends
        if close:
            raise _Unsure(opened)
        return found, len(text)

    def _tail(self, pos, end):
        """The last characters of code between two tokens, without trailing space ("" when blank)."""
        while end > pos and self.text[end - 1].isspace():
            end -= 1
        return self.text[max(pos, end - 20):end]

    def _regex_end(self, start, last):
        """The end of the JavaScript regex literal at start, or None when the slash is something else."""
        text = self.text
        if not _REGEX_BEFORE.search(last) or last.endswith(("++", "--")) \
                or self.jsx and (last.endswith("<") or last.endswith("}") and text.startswith("/>", start)):
            return None                              # a division, or the slash of a JSX tag
        m = _REGEX.match(text, start, start + MAX_REGEX)
        if not self.jsx:
            # After "}" either can follow; that matters only if the two are lexed differently.
            either = last.endswith("}")
            if either and m and _MISLEADING.search(text, start, m.end() + 1) or not either and not m:
                raise _Unsure(start)
        return m.end() if m else None

    def _string_end(self, start, token, depth):
        """The end of the string or character literal at start, or None when it never ends."""
        after, language, close = start + len(token), self.language, "}"
        if language == "rust" and token == "'":
            m = _RUST_CHAR.match(self.text, start)
            return m.end() if m else None
        if language == "rust" and "r" in token:
            pattern = _literal('"' + token[token.index("r") + 1:-1], lines=True)
        elif language == "rust" or language == "java" and len(token) == 3:
            pattern = _literal(token, _ESCAPE, lines=True)
        elif language == "go" and token == "`":
            pattern = _literal("`", lines=True)
        elif language == "js" and token == "`":
            pattern = _literal("`", _ESCAPE, r"\$\{", lines=True)
        elif language == "kotlin" and len(token) == 3:
            pattern = _literal('"{3,}', None, r"\$\{", lines=True)
        elif language == "kotlin" and token == '"':
            pattern = _literal('"', _ESCAPE, r"\$\{")
        elif token == "`":                           # a quoted name in Kotlin or Swift
            pattern = _literal("`")
        elif language == "swift":
            hashes, close = token.count("#"), ")"
            block = token.endswith('"""') and (not hashes or self.text.startswith("\n", after))
            after = after if block else start + hashes + 1
            slash = r"\\" + "#" * hashes
            pattern = _literal(('"""' if block else '"') + "#" * hashes, slash + r"(?!\()[\s\S]",
                               slash + r"\(", lines=block)
        elif language == "csharp" and token != "'":
            prefix = token.rstrip('"')
            quotes, holes = len(token) - len(prefix), prefix.count("$")
            if quotes >= 3 and "@" not in prefix:    # a raw string
                pattern = _literal('"{%d,}' % quotes, None, r"\{" * holes + r"(?!\{)" if holes else None, lines=True)
            else:
                after = start + len(prefix) + 1
                verbatim = "@" in prefix
                pattern = _literal('"', ('""' if verbatim else _ESCAPE) + (r"|\{\{" if holes else ""),
                                   r"\{" if holes else None, lines=verbatim)
        else:
            pattern = _literal(token, _ESCAPE)
        while (m := pattern.search(self.text, after)):
            if m.lastgroup == "end":
                return m.end()
            if m.lastgroup == "broken":
                return None
            after = self.code(m.end(), close, depth + 1)[1] if m.lastgroup == "hole" else m.end()
        return None


def split_c_like(text, path):
    """Return (code lines as (line number, normalised text), directive comments) of a C-like file.

    Literals are kept verbatim (their whitespace protected from normalisation); comments are
    dropped but keep their line breaks, so line numbers still match the file. Raises _Unsure where a
    string can't be told from a comment.
    """
    directives, pieces, pos = [], [], 0
    for is_comment, start, end in _Lexer(text, path).code()[0]:
        pieces.append(text[pos:start])
        token = text[start:end]
        if is_comment:
            if DIRECTIVE.search(token):
                directives.append(" ".join(token.split()))
            pieces.append("\n" * token.count("\n"))
        else:                                        # a blank line in a string is kept too
            pieces.append(token.replace(" ", "\x01").replace("\t", "\x02").replace("\n", "\x03\n"))
        pos = end
    pieces.append(text[pos:])
    code = "".join(pieces).split("\n")
    return [(n, " ".join(line.split())) for n, line in enumerate(code, 1) if line.strip()], directives


def _unsure(text, error):
    line = text.count("\n", 0, error.args[0]) + 1
    return f"line {line}: can't tell strings from comments here; check it by eye"


def _strip_docstrings(tree):
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            body = node.body
            if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant) \
                    and isinstance(body[0].value.value, str):
                node.body = body[1:]
    return ast.dump(tree)


def python_shape(text):
    """Return (syntax tree without docstrings, directive comments) of Python source."""
    tree = ast.parse(text)
    directives = [tok.string for tok in tokenize.generate_tokens(io.StringIO(text).readline)
                  if tok.type == tokenize.COMMENT and DIRECTIVE.search(tok.string)]
    return _strip_docstrings(tree), directives


def _shown(line):
    return line.replace("\x01", " ").replace("\x02", "\t").replace("\x03", "")[:80]


def compare(path, old, new):
    """Return a list of problems where new differs from old outside comments."""
    if kind(path) == "python":
        try:
            old_shape, new_shape = python_shape(old), python_shape(new)
        except (SyntaxError, ValueError, tokenize.TokenError) as e:
            return [f"does not parse ({e.__class__.__name__}); check it by eye"]
        problems = [] if old_shape[0] == new_shape[0] else ["code changed (syntax tree differs)"]
        if old_shape[1] != new_shape[1]:
            problems.append("a tool directive comment changed")
        return problems
    if path.endswith(".go") and re.search(r'^import\s+"C"', old, re.M) and old != new:
        return ['cgo file: the comment above import "C" is C code; check it by eye']
    sides = []
    for text in (old, new):
        try:
            sides.append(split_c_like(text, path))
        except _Unsure as error:
            return [_unsure(text, error)]
    (old_code, old_dir), (new_code, new_dir) = sides
    problems = []
    old_lines = [t for _, t in old_code]
    for i, (n, line) in enumerate(new_code):
        if i >= len(old_lines) or old_lines[i] != line:
            problems.append(f"line {n}: code changed: {_shown(line)}")
            break
    else:
        if len(old_lines) > len(new_code):
            problems.append(f"code removed: {_shown(old_lines[len(new_code)])}")
    if old_dir != new_dir:
        problems.append("a tool directive comment changed")
    return problems


def check_new(path, text):
    """Return problems with a file created since START (only package doc files may be new)."""
    rule = PACKAGE_DOC.get(os.path.basename(path))
    if not rule:
        return ["new file; this skill only edits comments in existing files"]
    try:
        code, directives = split_c_like(text, path)
    except _Unsure as error:
        return [_unsure(text, error)]
    if len(code) != 1 or not rule.fullmatch(code[0][1]) or directives:
        return ["new package doc file holds more than comments and its package clause"]
    return []


def check(repo, start):
    """Return (number of files checked, list of 'path: problem' strings, untracked non-source)."""
    failures, (changes, others) = [], changed_files(repo, start)
    for status, path, old_path in changes:
        if status == "R":
            failures.append(f"{path}: renamed from {old_path}; this skill never moves files")
        elif status == "D":
            failures.append(f"{path}: deleted")
        elif status.startswith("mode"):
            failures.append(f"{path}: file {status}; this skill only edits comments")
        elif status not in "AM":
            failures.append(f"{path}: changed in an unexpected way (git status {status})")
        elif not kind(path) and os.path.basename(path) not in PACKAGE_DOC:
            failures.append(f"{path}: not a supported source file")
        else:
            with open(os.path.join(repo, path), encoding="utf-8", errors="replace") as f:
                new = f.read().replace("\r\n", "\n")
            if status == "A":
                problems = check_new(path, new)
            else:
                old = git(repo, "show", f"{start}:{path}").replace("\r\n", "\n")
                problems = compare(path, old, new)
            failures.extend(f"{path}: {p}" for p in problems)
    return len(changes), failures, others


def main(argv):
    """Check the changes since the given commit, print FAIL and NOTE lines and a summary, and return the exit status.

    Returns 0 on PASS, 1 on FAIL, and 2 when the commit is unknown or git fails or times out (an error, not a verdict).
    """
    parser = argparse.ArgumentParser(description="Prove the changes since START touch comments only.")
    parser.add_argument("start", help="the commit the edits began from")
    parser.add_argument("--repo", default=".", help="the repository (default: current directory)")
    args = parser.parse_args(argv)
    try:
        repo = git(args.repo, "rev-parse", "--show-toplevel").strip()
        git(repo, "rev-parse", "--verify", "--quiet", f"{args.start}^{{commit}}")
    except subprocess.CalledProcessError as e:
        print(f"error: {e.stderr.strip() or 'not a commit: ' + args.start}", file=sys.stderr)
        return 2
    except subprocess.TimeoutExpired:
        print(f"error: git did not answer within {GIT_TIMEOUT_S}s", file=sys.stderr)
        return 2
    except OSError as e:
        print(f"error: cannot run git: {e}", file=sys.stderr)
        return 2
    try:
        count, failures, others = check(repo, args.start)
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired, OSError) as e:
        # An error, not a verdict: exit 2, so a caller never reads a crash (exit 1) as FAIL or retries it as one.
        reason = (e.stderr or "").strip() if isinstance(e, subprocess.CalledProcessError) else str(e)
        print(f"error: could not check the changes: {reason or e}", file=sys.stderr)
        return 2
    for path in others:
        print(f"NOTE {path}: untracked and not source, so not checked; leave it out of the commit")
    for failure in failures:
        print(f"FAIL {failure}")
    if failures:
        print(f"COMMENT-ONLY CHECK: FAIL ({len(failures)} problems in {count} files)")
        return 1
    print(f"COMMENT-ONLY CHECK: PASS ({count} files)")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
