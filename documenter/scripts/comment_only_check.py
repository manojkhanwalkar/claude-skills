#!/usr/bin/env python3
"""Prove that the changes since a commit touch comments only.

Usage: comment_only_check.py START [--repo DIR]

Compares every file changed since START (committed, staged, unstaged, and untracked source files)
with its START version:
  * Java, Kotlin, TypeScript, JavaScript, Go, Rust, C# and Swift: the code left after removing
    comments must be the same line for line (indentation, blank lines and the width of the space
    between two tokens aside). A comment counts as the space it is to the compiler.
  * Python: the syntax trees must match once module, class and function docstrings are removed.
  * Every language: tool directives written as comments (//go:build, @ts-ignore, eslint-disable,
    # noqa, # type: ignore, /// <reference>, //DEPS, a "# /// script" block, ...) must not change or move
    to other code, since they are code to a tool.
  * A file's mode must not change, and where the lexer can't tell a string from a comment, or what a
    comment's removal leaves is not certain, the file fails with "check it by eye". That covers every
    character that ends a line, and so a comment, in some languages only.
  * A new file passes only as a package doc file (package-info.java, doc.go) holding comments
    and its package clause. A renamed, deleted or unsupported file fails.
Prints one FAIL line per problem, then a summary line. Exit 0 on PASS, 1 on FAIL, 2 on bad usage or when git fails or times out.
Stdlib only.
"""
import argparse
import ast
import functools
import io
import itertools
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
    "kotlin": re.compile(r"""/\*|//|[(){}]|(?:\$\$+)?(?:"{3}|")|['`]"""),
    "swift": re.compile(r"""/\*|//|[(){}]|(?<!#)#+/|(?<!#)#*"(?:"")?|`|/"""),
    # The rest of a #region, #error or #warning line is text, and that of a "#:" line is an argument.
    "csharp": re.compile(r"""/\*|//|[(){}]|(?<![$@"])[$@]*"+|'"""
                         r"""|^[ \t]*\#[ \t]*(?:(?:end)?region\b|error\b|warning\b|:)[^\n]*""", re.M),
    "js": re.compile(r"""/\*|//|[(){}]|["'`]|/"""),
    "jsx": re.compile(r"""/\*|//|[(){}]|["'`]|/|<"""),
}
_ESCAPE = r"\\[\s\S]"
_RUST_CHAR = re.compile(r"'(?:\\(?:u\{[0-9a-fA-F_]{1,8}\}|x[0-9a-fA-F]{2}|.)|[^'\\\n])'")  # else a lifetime
_REGEX = re.compile(r"/(?![/*])(?:\\.|\[(?:\\.|[^\]\\\n])*\]|[^/\\\n\[])+/")
_WORD = (r"(?<![\w$#])(?:return|typeof|case|do|else|in|of|void|yield|await|delete|throw|new|default"
         r"|instanceof)")
# Where a value can start, so a slash there starts a regex literal and "<" a JSX element.
_VALUE_BEFORE = re.compile(r"(?:^|[(,=:\[!&|?{};+\-*/%<>~^]|" + _WORD + r")$")
_PROPERTY = re.compile(r"(?<!\.)\.\s*[\w$]+$")  # "a.in" is a value, whatever the word; "...await" is not
_EITHER = re.compile(r"(?:\}|(?<![\w$#])(?:of|yield|await))$")  # "}" ends a block or an object
_CONTROL = re.compile(r"(?<![.\w$#])(?:if|while|for|with|for\s+await)$")  # "if (x) /re/": not a division
_MISLEADING = re.compile(r"[\"'`]|//|/\*")
_TAG = re.compile(r"<(/|\s+/(?!/))?\s*(?:[\w$][\w$.:-]*(?:<[^<>(){}]*>)?)?(?=[\s/>{])")
_IN_TAG = re.compile(r"""/\*|//|\{|"[^"]*"|'[^']*'|(?:/\s*)?>|[<"'}]""")
_TEXT_END = re.compile(r"[{}<>]")
_GENERIC = re.compile(r"<\s*(?:const\s+)?[\w$]+\s*(?:[,=]|extends\b(?!\s*[=>/]))")  # "<T,>(x: T) => x" in .tsx
# In Shift-JIS, GBK or Big5 the second byte of a letter can look like one of these.
_HALF_LETTER = re.compile(r"[\udc80-\udcff][\\`{}]")
# Characters besides the line feed that end a line, and so a "//" comment, in some of the languages. It is not
# the same set in each, so one outside a literal, or a lone carriage return anywhere, is unsure in all of them.
_LINE_END = re.compile(r"[\v\f\x1c-\x1e\x85\u2028\u2029]")
# A carriage return left after "\r\n" was read as "\n" (C# keeps it), and the characters that stand for protected
# white space and removed comments below.
_NEVER = {False: re.compile(r"[\r\x00-\x04]"), True: re.compile(r"\r(?!\n)|[\x00-\x04]")}
# Java reads these escapes before it looks for comments and strings.
_JAVA_ESCAPE = re.compile(r"(?<!\\)(?:\\\\)*\\u+([0-9a-fA-F]{4})")
_JAVA_ACTIVE = frozenset("\n\r*/\"'\\")
_INTERPRETER = re.compile(r"#!(?!\s*\[)[^\n]*")  # the first line of a script is no code; "#![...]" is, in Rust
_CSHARP_SKIP = re.compile(r"^[ \t]*#[ \t]*(?:if|elif|else|endif)\b", re.M)
_JSX_SPACE = re.compile(r"(?<=\S)(?:[ \t]{2,}|\t)(?=\S)")
_OPERATOR = frozenset("!#%&*+-./:<=>?@\\^|~")
_REMOVED = re.compile("(?<![ \t])[ \t]*\x04[ \t\x04]*")
MAX_REGEX = 2000  # characters; a bound keeps the check linear
MAX_NESTING = 40  # strings inside interpolations inside strings
# These reach a line further down, where a new comment would push the code out of reach.
NEXT_LINE = re.compile(r"next-?line|disable[-:]next|ignore next|nosemgrep|codeql|gitleaks:allow|deno-lint-ignore")
DIRECTIVE = re.compile(
    r"^(?:#!|//go:|//line |/\*line |//export |//extern |//\s*\+[\w./-]+|///\s*<(?:reference|amd)"
    r"|///?usr/bin/env\b"  # JBang's first line, which a shell runs when the file is executed
    r"|//[a-z0-9]+:[a-z0-9]"  # Go's general form, such as //easyjson:json or //lint:ignore
    # JBang
    r"|//(?:DEPS|GAV|REPOS|SOURCES|FILES|JAVA|KOTLIN|GROOVY|MAIN|MODULE|MANIFEST|JAVAAGENT|PREVIEW|CDS"
    r"|NOINTEGRATIONS|DESCRIPTION|DOCS|[A-Z]+_OPTIONS|Q:CONFIG)\b"
    r"|//\s*#(?:region|endregion)|(?:/\*|//)\s*(?:eslint|global|jshint)\b)"
    r"|@ts-(?:ignore|expect-error|nocheck|check|types|self-types)|@deno-types|eslint-(?:disable|enable|env)|prettier-ignore"
    r"|webpack[A-Z]\w*\s*:|[@#]__PURE__|istanbul ignore|c8 ignore|NOSONAR|NOPMD|noinspection"
    r"|ReSharper|CHECKSTYLE|@formatter:|nolint|noqa|type:\s*ignore|pragma:|fmt:\s*(?:off|on|skip)"
    r"|pylint:|mypy:|pyright:|isort:|biome-ignore|tslint:|deno-lint-ignore|-\*-\s*coding"
    r"|\bnosemgrep\b|\bnosec\b|gitleaks:allow|\bcodeql\s*\[|\blgtm\b|v8 ignore|spotless:(?:off|on)|^#\s*type:"
    r"|swiftlint:|@jsx|@flow\b|NON-NLS|@vite-ignore"
    r"|swift-tools-version|@(?:jest|vitest)-environment|ktlint-(?:disable|enable)|Stryker (?:disable|restore)"
    r"|@(?:Router|Param|Success|Failure|Summary|Description|Tags|Accept|Produce|Security|ID)\b")


# A Go example is run, and its output compared, only when it ends in this comment; the "//" lines under it
# are the expected output.
_GO_OUTPUT = re.compile(r"(?://|/\*)\s*(?:unordered )?output:", re.IGNORECASE)


# An inline script metadata block (PEP 723), which tools such as "uv run" read: every line of it is a directive.
_SCRIPT_BLOCK = re.compile(r"(?m)^# /// [a-zA-Z0-9-]+$\s(?:^#(?:| .*)$\s)+^# ///$")


GIT_TIMEOUT_S = 120  # per git call; in a partial clone `git show` can fetch over the network


def _git(repo, *args):
    """Run git in repo and return the bytes of its stdout; raise CalledProcessError on failure or TimeoutExpired."""
    try:
        return subprocess.run(["git", "-C", repo, *args], check=True, capture_output=True, timeout=GIT_TIMEOUT_S).stdout
    except subprocess.CalledProcessError as e:
        e.stderr = e.stderr.decode("utf-8", "surrogateescape")
        raise


def git(repo, *args):
    """_git() as text."""
    return _git(repo, *args).decode("utf-8", "surrogateescape")


def _text(data, path):
    """The text of a source file with "\\r\\n" read as a line feed, as its compiler does. C# keeps it in a string
    that spans lines, so there it stays, and any other carriage return is left for the lexer to judge."""
    text = data.decode("utf-8", "surrogateescape")
    if kind(path) == "python":
        return text.replace("\r\n", "\n").replace("\r", "\n")
    return text if path.lower().endswith(".cs") else text.replace("\r\n", "\n")


def changed_files(repo, start):
    """Return (changes as (status, path, old_path), untracked files that aren't source).

    Untracked source and package doc files count as added ('A'); other untracked files (local
    settings, build output not ignored) are returned apart, since the clean-tree rule allows them.
    A modified file whose mode changed has the status 'mode OLD to NEW'.
    """
    # A .gitmodules or a setting of the user's can hide a changed submodule from the diff. The index refresh that
    # "git diff" does by default drops a file that an attribute such as ident cleans back to its START version.
    out = git(repo, "-c", "diff.autoRefreshIndex=false", "diff", "--raw", "-z", "-M", "--no-abbrev",
              "--ignore-submodules=none", start).split("\0")
    changes, i = [], 0
    while i < len(out) - 1:
        old_mode, new_mode, old_blob, _, status = out[i].lstrip(":").split(" ")
        if status[0] in "RC":
            changes.append((status[0], out[i + 2], out[i + 1]))
            i += 3
        else:
            moded = status == "M" and old_mode != new_mode
            # Without the refresh a file that was only touched is listed too: the bytes tell.
            if status == "M" and not moded and old_mode.startswith("100") \
                    and git(repo, "hash-object", "--no-filters", "--", out[i + 1]).strip() == old_blob:
                i += 2
                continue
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


def _html_comment(text, pos, end, after_comment):
    """Where the code text[pos:end] of a JavaScript script has "<!--", or "-->" first in its line, or -1. Both
    start a comment there that runs to the end of the line. after_comment: no code comes before pos in its line."""
    close = text.find("-->", pos, end)
    while close >= 0:
        line = text.rfind("\n", pos, close) + 1
        if (line or after_comment) and not text[line or pos:close].strip():
            return close
        close = text.find("-->", close + 1, end)
    return text.find("<!--", pos, end)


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
        # Without JSX, "<" can't start a value in JavaScript; in plain TypeScript it starts a type.
        self.tokens = _TOKENS["jsx" if ext in JS - {".ts", ".mts", ".cts"} else self.language]
        if (m := _HALF_LETTER.search(text) or _NEVER[self.language == "csharp"].search(text)):
            raise _Unsure(m.start())
        for m in _JAVA_ESCAPE.finditer(text) if self.language == "java" else ():
            if chr(int(m[1], 16)) in _JAVA_ACTIVE:
                raise _Unsure(m.start())

    def spans(self):
        """code() for the whole text. Raises _Unsure where the compiler may end a comment elsewhere or not see it."""
        text, language = self.text, self.language
        first = _INTERPRETER.match(text)
        found, pos, after_comment = self.code(first.end() if first else 0)[0], 0, True
        for is_comment, start, end in [*found, (True, len(text), len(text))]:
            if (m := _LINE_END.search(text, pos, end if is_comment else start)):
                raise _Unsure(m.start())
            if language == "js" and (at := _html_comment(text, pos, start, after_comment)) >= 0:
                raise _Unsure(at)
            if language == "csharp" and (m := _CSHARP_SKIP.search(text, start, end)):
                raise _Unsure(m.start())             # one build may skip where it starts, and another where it ends
            pos, after_comment = end, is_comment
        return found

    def code(self, pos=0, close=None, depth=0):
        """Return ([(is a comment, start, end)], end) for the code from pos to the bracket `close` that
        ends an interpolation, or to the end of the text. Raises _Unsure rather than guess."""
        text, found, brackets, opened = self.text, [], [], pos
        last = ""  # the end of the code so far, for telling a regex literal from a division
        if depth > MAX_NESTING:
            raise _Unsure(pos)
        while (m := self.tokens.search(text, pos)):
            start, token = m.start(), m.group()
            last = self._tail(last, pos, start)
            pos = m.end()
            if token in ("/*", "//"):
                pos = self._comment_end(start, token)
                found.append((True, start, pos))
                last += "\n" if text.find("\n", start, pos) >= 0 else " "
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
                last = ";" if token == ")" and _CONTROL.search(before.rstrip()) else token
            elif token == "<":
                if self._starts_element(start, last):
                    inside, pos = self._element(start, depth)
                    found += inside
                    last = '"'
                else:
                    last += token
            elif token == "/" and self.language == "swift":
                self._check_swift_slash(start, last, close)
            elif token == "/":
                end = self._regex_end(start, last)
                last = '"' if end else "/"
                if end:
                    found.append((False, start, end))
                    pos = end
            elif self.language != "csharp" or "#" not in token:
                end = None if token.endswith("/") else self._string_end(start, token, depth)
                if end:
                    found.append((False, start, end))
                    pos, last = end, '"'
                elif not (self.language == "rust" and token == "'"):
                    raise _Unsure(start)             # not a lifetime: a string that never ends
        if close:
            raise _Unsure(opened)
        return found, len(text)

    def _comment_end(self, start, token):
        """The end of the comment that token opens at start. Raises _Unsure where comments can nest and do."""
        text = self.text
        if token == "//":
            end = text.find("\n", start)
            return len(text) if end < 0 else end
        end = text.find("*/", start + 2) + 2
        if end < 2 or self.language in ("rust", "kotlin", "swift") and text.find("/*", start + 2, end) >= 0:
            raise _Unsure(start)
        return end

    def _tail(self, last, pos, end):
        """The last characters of the code up to end, given those up to pos: spaces around line breaks dropped."""
        lines = [line.strip() for line in self.text[pos:end].split("\n")]
        kept = "\n".join(line for i, line in enumerate(lines) if line or i in (0, len(lines) - 1))
        return (last.rstrip(" ") + kept if kept.startswith("\n") else last + kept)[-40:]

    def _after_value(self, last):
        """Whether the code so far ends in a value (True), where a value can start (False), or either (None)."""
        last = last.rstrip()
        if last.endswith("!"):                       # "a!" in TypeScript, or a "!/re/" that starts a value
            last = last.rstrip("!").rstrip(" ")
            return False if last.endswith("\n") else self._after_value(last)
        if last.endswith(("++", "--")) or _PROPERTY.search(last):
            return True
        return None if _EITHER.search(last) else not _VALUE_BEFORE.search(last)

    def _regex_end(self, start, last):
        """The end of the JavaScript regex literal at start, or None when the slash is a division."""
        after_value = self._after_value(last)
        if after_value:
            return None
        m = _REGEX.match(self.text, start, start + MAX_REGEX)
        if bool(m) == (after_value is None):         # a regex literal where either can stand, or none where one must
            raise _Unsure(start)
        return m.end() if m else None

    def _check_swift_slash(self, start, last, close):
        """Raise _Unsure if a Swift slash can start a regex literal that hides a quote, a comment opener or,
        in an interpolation, a bracket. Whether it does start one depends on the compiler's settings."""
        text, before = self.text, self.text[start - 1:start]
        if text[start + 1:start + 2].isspace() or not _VALUE_BEFORE.search(last) \
                and (before.isalnum() or before and before in "_)]\"`"):
            return                                   # a division
        end = text.find("\n", start, start + MAX_REGEX)
        if end < 0 and len(text) <= start + MAX_REGEX:
            end = len(text)
        end = text.rfind("/", start + 1, end) if end >= 0 else start + MAX_REGEX
        if end >= 0 and (close or _MISLEADING.search(text, start, end + 2)):
            raise _Unsure(start)

    def _starts_element(self, start, last):
        """Whether the "<" at start opens a JSX element rather than compares or holds a type."""
        last = last.rstrip()
        if last.endswith("}") and _TAG.match(self.text, start):
            raise _Unsure(start)
        return not last.endswith("<") and not self._after_value(last) and not _GENERIC.match(self.text, start)

    def _element(self, start, depth):
        """Return (what code() finds, end) for the JSX element at start. Its text is code to compare,
        whatever quotes and slashes it holds."""
        text, found, opened, pos = self.text, [], 0, start
        while True:
            tag = _TAG.match(text, pos)
            if not tag:
                raise _Unsure(pos)
            pos, mark = tag.end(), ""
            while not mark.endswith(">"):
                m = _IN_TAG.search(text, pos)
                if not m or m.group() in ("<", '"', "'", "}"):
                    raise _Unsure(m.start() if m else start)
                pos, mark = m.end(), m.group()
                if mark == "{":
                    inside, pos = self.code(pos, "}", depth + 1)
                    found += inside
                elif mark in ("/*", "//"):
                    pos = self._comment_end(m.start(), mark)
                    found.append((True, m.start(), pos))
                elif mark[0] in "\"'":
                    found.append((False, m.start(), pos))
            opened += -1 if tag.group(1) else mark == ">"
            if opened <= 0:
                return found, pos
            while (m := _TEXT_END.search(text, pos)) and m.group() == "{":
                found += self._spaces(pos, m.start())
                inside, pos = self.code(m.end(), "}", depth + 1)
                found += inside
            if not m or m.group() != "<":            # JSX text can't hold "}" or ">"
                raise _Unsure(m.start() if m else start)
            found += self._spaces(pos, m.start())
            pos = m.start()

    def _spaces(self, pos, end):
        """The white space inside a line of JSX text, which is part of the text; line breaks and indentation are not."""
        return [(False, *m.span()) for m in _JSX_SPACE.finditer(self.text, pos, end + 1)]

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
        elif language == "kotlin" and token.endswith('"'):
            block, hole = token.endswith('"""'), r"\$" * (token.count("$") or 1) + r"\{"
            pattern = _literal('"{3,}' if block else '"', None if block else _ESCAPE, hole, lines=block)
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
    """Return (code lines as (line number, normalised text), directive comments as (text, position)) of
    a C-like file.

    Literals are kept verbatim (their whitespace protected from normalisation), and so is any white space
    but the space and the tab. A comment is dropped but keeps its line breaks, so line numbers still match
    the file, and leaves a space where its neighbours could join. In a Go test file the comments that hold an
    example's expected output count as directives. Raises _Unsure where a string can't be told from a comment.
    """
    directives, pieces, pos, seen, line = [], [], 0, 0, 0
    go_test, output_line = path.endswith("_test.go"), -2  # the last line of a Go example's expected output
    for is_comment, start, end in _Lexer(text, path).spans():
        token = text[start:end]
        first = line + text.count("\n", pos, start)
        line = first + token.count("\n")
        kept = "" if is_comment else token.replace(" ", "\x01").replace("\t", "\x02").replace("\n", "\x03\n")
        pieces += [text[pos:start], kept or "\x04" + "\n" * (line - first)]  # a blank line in a string is kept too
        seen += _size(text[pos:start]) + _size(kept)
        output = is_comment and go_test and bool(_GO_OUTPUT.match(token) or first == output_line + 1
                                                 and not text[text.rfind("\n", 0, start) + 1:start].strip())
        if output:
            output_line = line
        if is_comment and (output or DIRECTIVE.search(token)):
            # Expected output is compared as written; elsewhere the width of white space doesn't matter.
            directives.append((token.rstrip() if output else " ".join(token.split()), seen, first, line))
        pos = end
    pieces.append(text[pos:])
    code = _REMOVED.sub(_space_left, "".join(pieces)).split("\n")
    above = [*itertools.accumulate(map(_size, code), initial=0), 0]  # how much code stands above each line
    return [(n, line) for n, raw in enumerate(code, 1) if (line := re.sub("[ \t]+", " ", raw).strip(" \r"))], \
        [(token, _position(token, seen, seen > above[first], seen < above[last + 1], above[last + 1] < above[last + 2]))
         for token, seen, first, last in directives]


def _space_left(removed):
    """What to leave for removed comments and the white space around them: a space, unless a line break or a
    bracket, comma or semicolon keeps their neighbours apart anyway. Where nothing but the comment stood
    between a token and an operator the space stays, since it can matter there (Swift)."""
    code = removed.string
    before, after = code[removed.start() - 1:removed.start()], code[removed.end():removed.end() + 1]
    if before in ("", "\n", "(", "[") or after in ("", "\n", ")", "]", ",", ";"):
        return ""
    if removed.group().strip("\x04"):
        return " "
    if before in "{,;" or after == "}":
        return ""
    return "" if before in ")]}" and after not in _OPERATOR or after in "([{" and before not in _OPERATOR else " "


def _size(code):
    """The number of characters that are not white space."""
    return sum(map(len, code.split()))


def _position(token, seen, before, after, next_line):
    """Where a directive stands: how much code comes before it, whether its own line holds code before and
    after it, and, for one that reaches only a line down, whether the next line holds code."""
    return seen, before, after, next_line and bool(NEXT_LINE.search(token))


def _directive_problems(old, new, same_code):
    """Compare two lists of (directive, position); positions only mean something in the same code."""
    if [token for token, _ in old] != [token for token, _ in new]:
        return ["a tool directive comment changed"]
    return ["a tool directive comment moved to other code"] if same_code and old != new else []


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
    """Return (syntax tree without docstrings, directive comments as (text, position)) of Python source.

    Python gets the bytes, so that it reads them in the encoding the file declares.
    """
    data = text.encode("utf-8", "surrogateescape")
    tree = ast.parse(data)
    block_lines = {n for m in _SCRIPT_BLOCK.finditer(text)
                   for n in range(text.count("\n", 0, m.start()) + 1, text.count("\n", 0, m.end()) + 2)}
    directives, code_lines = [], set()
    before, code_end = 0, 0  # the tokens before this logical line, and the last line that holds a token
    logical = []             # this logical line; one that is only a docstring may come and go, so it doesn't count
    for tok in tokenize.tokenize(io.BytesIO(data).readline):
        if tok.type == tokenize.COMMENT:
            if tok.start[0] in block_lines or DIRECTIVE.search(tok.string):
                directives.append((tok.string, before + len(logical), code_end == tok.start[0], tok.start[0]))
        elif tok.type == tokenize.NEWLINE:
            if any(t.type != tokenize.STRING for t in logical):
                before += len(logical)
                code_lines.update(t.start[0] for t in logical)
            logical = []
        elif tok.type not in (tokenize.NL, tokenize.INDENT, tokenize.DEDENT, tokenize.ENCODING, tokenize.ENDMARKER):
            logical.append(tok)
            code_end = tok.end[0]
    return _strip_docstrings(tree), \
        [(token, _position(token, seen, trailing, False, line + 1 in code_lines))
         for token, seen, trailing, line in directives]


def _printable(text):
    """The text with bytes that are not UTF-8 shown as escapes; print can't write them."""
    return text.encode("utf-8", "backslashreplace").decode("utf-8")


def _shown(line):
    return line.replace("\x01", " ").replace("\x02", "\t").replace("\x03", "")[:80]


def compare(path, old, new):
    """Return a list of problems where new differs from old outside comments."""
    if re.match(r"#!\s*/", old) and not new.startswith("#!"):
        return ["the #! line is no longer the first line"]
    if kind(path) == "python":
        try:
            old_shape, new_shape = python_shape(old), python_shape(new)
        except (SyntaxError, ValueError, tokenize.TokenError) as e:
            return [f"does not parse ({e.__class__.__name__}); check it by eye"]
        problems = [] if old_shape[0] == new_shape[0] else ["code changed (syntax tree differs)"]
        problems += _directive_problems(old_shape[1], new_shape[1], not problems)
        # "uv run" reads the raw text, so a block counts in a docstring too, which the shapes leave out.
        if not problems and _SCRIPT_BLOCK.findall(old) != _SCRIPT_BLOCK.findall(new):
            problems = ["a tool directive comment changed"]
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
            spaced = i < len(old_lines) and old_lines[i].replace(" ", "") == line.replace(" ", "")
            problems.append(f"line {n}: a space came or went, which can join or split tokens; check it by eye: "
                            f"{_shown(line)}" if spaced else f"line {n}: code changed: {_shown(line)}")
            break
    else:
        if len(old_lines) > len(new_code):
            problems.append(f"code removed: {_shown(old_lines[len(new_code)])}")
    return problems + _directive_problems(old_dir, new_dir, not problems)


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
            # Such a file that was only touched is listed until the index is refreshed, if its bytes are not
            # the START blob's (eol=crlf, a clean filter).
            hint = " (if you did not change it, run `git status` first, then this check again)"
            failures.append(f"{path}: not a supported source file{hint if status == 'M' else ''}")
        else:
            with open(os.path.join(repo, path), "rb") as f:
                new = _text(f.read(), path)
            if status == "A":
                problems = check_new(path, new)
            else:
                old = _text(_git(repo, "show", f"{start}:{path}"), path)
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
        print(f"error: {_printable(e.stderr.strip() or 'not a commit: ' + args.start)}", file=sys.stderr)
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
        print(f"error: could not check the changes: {_printable(reason or str(e))}", file=sys.stderr)
        return 2
    for path in others:
        print(f"NOTE {_printable(path)}: untracked and not source, so not checked; leave it out of the commit")
    for failure in failures:
        print(f"FAIL {_printable(failure)}")
    if failures:
        print(f"COMMENT-ONLY CHECK: FAIL ({len(failures)} problems in {count} files)")
        return 1
    print(f"COMMENT-ONLY CHECK: PASS ({count} files)")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
