"""Unit tests for comment_only_check.py. Run: python3 -I -m unittest discover -s <this dir> -p 'test_*.py'"""
import io
import itertools
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import comment_only_check as c  # noqa: E402

JAVA = "class A {\n  int f(int i) {\n    return i\n      * 2;\n  }\n}\n"
PY = 'import os  # noqa: F401\n\n\ndef f(x):\n    return x + 1  # add one\n'


class RepoTest(unittest.TestCase):
    """Each test gets a fresh repository with one commit; START is that commit."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.repo = self._tmp.name
        self.git("init", "-q")
        self.git("config", "user.email", "t@example.com")
        self.git("config", "user.name", "t")
        self.git("config", "commit.gpgsign", "false")

    def tearDown(self):
        self._tmp.cleanup()

    def git(self, *args):
        subprocess.run(["git", "-C", self.repo, *args], check=True, capture_output=True)

    def write(self, path, text):
        full = os.path.join(self.repo, path)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "w", encoding="utf-8", newline="") as f:
            f.write(text)

    def start(self, files):
        for path, text in files.items():
            self.write(path, text)
        self.git("add", "-A")
        self.git("commit", "-qm", "start")
        return subprocess.run(["git", "-C", self.repo, "rev-parse", "HEAD"], check=True,
                              capture_output=True, text=True).stdout.strip()

    def failures(self, files, edits):
        start = self.start(files)
        for path, text in edits.items():
            self.write(path, text)
        return c.check(self.repo, start)[1]


class CLikeTest(RepoTest):
    def test_added_and_changed_comments_pass(self):
        new = ("/** Adds things. */\nclass A {\n  /**\n   * Doubles.\n   *\n   * @param i x\n   */\n"
               "  int f(int i) { // inline\n    return i\n      * 2; /* why */\n  }\n}\n")
        self.assertEqual(self.failures({"A.java": JAVA}, {"A.java": new}), [])

    def test_continuation_line_starting_with_star_is_code(self):
        new = JAVA.replace("* 2;", "* 3;")
        self.assertEqual(len(self.failures({"A.java": JAVA}, {"A.java": new})), 1)

    def test_increment_at_column_zero_is_code(self):
        fails = self.failures({"s.js": "let c = 0;\n++c;\n"}, {"s.js": "let c = 0;\n++c; c = 9;\n"})
        self.assertIn("line 2: code changed", fails[0])

    def test_removed_code_line(self):
        fails = self.failures({"s.ts": "a();\nb();\n"}, {"s.ts": "a();\n"})
        self.assertIn("code removed: b();", fails[0])

    def test_code_after_comment_close_is_code(self):
        fails = self.failures({"A.kt": "/* x */ val a = 1\n"}, {"A.kt": "/* y */ val a = 2\n"})
        self.assertEqual(len(fails), 1)

    def test_comment_marker_inside_string_is_code(self):
        old = 'const u = "http://a.example";\nconst t = `//x`;\n'
        new = 'const u = "http://b.example";\nconst t = `//x`;\n'
        self.assertEqual(len(self.failures({"u.js": old}, {"u.js": new})), 1)

    def test_text_block_and_char_literal(self):
        old = 'class T {\n  String s = """\n    // not a comment\n    """;\n  char q = \'"\';\n}\n'
        new = old.replace("// not a comment", "// changed")
        self.assertEqual(len(self.failures({"T.java": old}, {"T.java": new})), 1)

    def test_rust_lifetimes_and_doc_comments(self):
        old = "fn f<'a>(x: &'a str) -> &'a str { x }\n"
        new = "/// Returns `x` unchanged.\n///\n/// # Panics\n/// Never.\n" + old
        self.assertEqual(self.failures({"l.rs": old}, {"l.rs": new}), [])

    def test_go_directive_change_fails(self):
        old = "//go:build linux\n\npackage p\n"
        fails = self.failures({"p.go": old}, {"p.go": old.replace("linux", "darwin")})
        self.assertEqual(fails, ["p.go: a tool directive comment changed"])

    def test_go_doc_comment_passes(self):
        old = "package p\n\nfunc F() int { return 1 }\n"
        new = "package p\n\n// F returns one.\nfunc F() int { return 1 }\n"
        self.assertEqual(self.failures({"p.go": old}, {"p.go": new}), [])

    def test_ts_directive_change_fails(self):
        old = "// @ts-ignore\nconst a: number = 'x';\n"
        fails = self.failures({"a.ts": old}, {"a.ts": "const a: number = 'x';\n"})
        self.assertIn("directive", fails[0])

    def test_cgo_file_needs_a_look(self):
        old = 'package p\n\n// #include <stdio.h>\nimport "C"\n'
        fails = self.failures({"c.go": old}, {"c.go": old.replace("stdio", "stdlib")})
        self.assertIn("cgo", fails[0])

    def test_comment_openers_inside_js_regex_literals_are_code(self):
        old = ('p.replace(/\\/*$/, "");\nfunction f(amount) {\n  return amount * 100;\n}\n'
               's.replace(/^https?:\\/\\//, ""); keep();\n')
        fails = self.failures({"r.js": old}, {"r.js": old.replace("* 100", "* 1000")})
        self.assertIn("line 3", fails[0])
        fails = self.failures({"r.ts": old}, {"r.ts": old.replace("keep()", "evil()")})
        self.assertIn("line 5", fails[0])

    def test_division_is_not_a_regex(self):
        old = "const a = b / c / d; // ratio\nconst e = (f) / 2;\n"
        new = "/** Ratios. */\nconst a = b / c / d; // the ratio\nconst e = (f) / 2;\n"
        self.assertEqual(self.failures({"d.js": old}, {"d.js": new}), [])

    def test_jsx_text_with_a_url_is_code(self):
        old = "const P = () => <p>See https://example.com to pay 10 dollars</p>;\nx();// tail\n"
        fails = self.failures({"p.tsx": old}, {"p.tsx": old.replace("10", "99")})
        self.assertEqual(len(fails), 1)

    def test_jsx_comment_without_space_cannot_open_a_block(self):
        old = "a();// note /* x\nkeep(1);\n// */\n"
        self.assertEqual(len(self.failures({"k.tsx": old}, {"k.tsx": old.replace("keep(1)", "keep(2)")})), 1)

    def test_raw_and_verbatim_strings(self):
        cs = 'class A {\n  string p = @"C:\\"; string u = "http://x"; void M() { Run(1); }\n}\n'
        self.assertEqual(len(self.failures({"A.cs": cs}, {"A.cs": cs.replace("Run(1)", "Run(2)")})), 1)
        rs = 'fn f() { let p = r#"a"\\"#; let u = "http://x"; run(1); }\n'
        self.assertEqual(len(self.failures({"a.rs": rs}, {"a.rs": rs.replace("run(1)", "run(2)")})), 1)
        sw = 'let p = #"a\\"#; let u = "http://x"; run(1)\n'
        self.assertEqual(len(self.failures({"a.swift": sw}, {"a.swift": sw.replace("run(1)", "run(2)")})), 1)

    def test_whitespace_inside_strings_is_code(self):
        old = 'class S {\n  String s = "a  b";\n}\n'
        fails = self.failures({"S.java": old}, {"S.java": old.replace("a  b", "a b")})
        self.assertEqual(fails, ['S.java: line 2: code changed: String s = "a b";'])

    def test_every_directive_name_is_protected(self):
        names = ("go:build linux", "line a.go:1", "export F", "extern f", " +build linux", "+kubebuilder:object",
                 "/ <reference types=x />", "/ <amd-module />", "#region A", "#endregion", " eslint no-alert: 0",
                 " global window", " jshint esversion: 6", "@ts-ignore", "@ts-expect-error", "@ts-nocheck",
                 "@ts-check", "eslint-disable", "eslint-enable", "eslint-env node", "prettier-ignore",
                 'webpackChunkName: "a"', "#__PURE__", "@__PURE__", "istanbul ignore next", "c8 ignore next",
                 "v8 ignore next", "NOSONAR", "NOPMD", "noinspection unused", "ReSharper disable All",
                 "CHECKSTYLE:OFF", "@formatter:off", "nolint", "noqa", "type: ignore", "pragma: no cover",
                 "fmt: off", "fmt: on", "fmt: skip", "pylint: disable=x", "mypy: ignore-errors", "pyright: basic",
                 "isort: skip", "biome-ignore lint: x", "tslint:disable", "deno-lint-ignore", "-*- coding: utf-8 -*-",
                 "nosemgrep", "nosec", "gitleaks:allow", "codeql[js/x]", "lgtm", "spotless:off", "spotless:on",
                 "swiftlint:disable all", "@jsx h", "@flow", "$NON-NLS-1$", "@vite-ignore", "@Router /a [get]",
                 "@Param id path int true", "@Success 200", "@Failure 400", "@Summary a", "@Description a",
                 "@Tags a", "@Accept json", "@Produce json", "@Security key", "@ID a",
                 " swift-tools-version:5.9", "@jest-environment jsdom", "@vitest-environment node",
                 "ktlint-disable", "ktlint-enable", "Stryker disable all", "Stryker restore all")
        for name in names:
            with self.subTest(name=name):
                self.assertEqual(c.compare("a.ts", f"//{name}\na();\n", "// why\na();\n"),
                                 ["a tool directive comment changed"])

    def test_a_go_examples_expected_output_is_protected(self):
        old = "func ExampleF() {\n\tF()\n\t// Output:\n\t// a  b\n\t// c\n}\n"
        for edit in (old.replace("// Output:", "// prints:"), old.replace("a  b", "a b"), old.replace("// c", "// d"),
                     old.replace("\t// c\n", "")):
            with self.subTest(edit=edit):
                self.assertEqual(c.compare("a_test.go", old, edit), ["a tool directive comment changed"])
        for first in ("// Unordered output: 1", "/* output: 1 */"):
            self.assertEqual(c.compare("a_test.go", first + "\n", "// one\n"), ["a tool directive comment changed"])
        # Not a test file, or not part of the output: an ordinary comment.
        self.assertEqual(c.compare("a.go", old, old.replace("// c", "// d")), [])
        after = old.replace("}\n", "}\n\n// F does.\nfunc F() {} // one\n")
        below = "\t// Output: 1\n\tf() // one\n"
        self.assertEqual(c.compare("a_test.go", below, below.replace("// one", "// 1")), [])
        self.assertEqual(c.compare("a_test.go", after, after.replace("F does", "F did").replace("// one", "// 1")), [])

    def test_comments_that_name_code_to_install_or_run_are_directives(self):
        cases = [("A.java", "//DEPS a:b:1", "//DEPS a:b:2"), ("A.java", "// x", "//JAVA_OPTIONS -javaagent:x.jar"),
                 ("A.java", "//SOURCES A.java", "//SOURCES B.java"), ("A.java", "//JAVA 21", "//JAVA 8"),
                 ("A.java", "//Q:CONFIG a=1", "//Q:CONFIG a=2"), ("a.ts", '// @deno-types="a"', '// @deno-types="b"'),
                 ("a.ts", '// @ts-types="a"', '// @ts-types="b"'),
                 ("a.ts", '/* @ts-self-types="a" */', '/* @ts-self-types="b" */'),
                 ("a.go", "// x", "//easyjson:json"), ("a.go", "// x", "//lint:ignore U1000 why")]
        for path, old, new in cases:
            with self.subTest(new=new):
                self.assertEqual(c.compare(path, f"{old}\nx\n", f"{new}\nx\n"),
                                 ["a tool directive comment changed"])
        self.assertEqual(c.compare("a.go", "// see http://a\nx\n", "// see http://b\nx\n"), [])

    def rewrite(self, path, data):
        """Commit data as the file's blob, as written, and leave it in the worktree: "git add" would convert it."""
        with open(os.path.join(self.repo, path), "wb") as f:
            f.write(data)
        blob = subprocess.run(["git", "-C", self.repo, "hash-object", "-w", "--no-filters", path], check=True,
                              capture_output=True, text=True).stdout.strip()
        self.git("update-index", "--add", "--cacheinfo", f"100644,{blob},{path}")
        self.git("commit", "-qm", "change")

    def test_a_working_tree_encoding_drops_no_file(self):
        start = self.start({".gitattributes": "*.java working-tree-encoding=IBM037\n"})
        self.rewrite("A.java", JAVA.encode().decode("cp037").encode())  # checked out, these are JAVA's bytes
        start = subprocess.run(["git", "-C", self.repo, "rev-parse", "HEAD"], check=True,
                               capture_output=True, text=True).stdout.strip()
        self.rewrite("A.java", JAVA.encode())
        count, failures, _ = c.check(self.repo, start)
        self.assertEqual((1, True), (count, bool(failures)))

    def test_an_ident_keyword_in_the_start_version_drops_no_file(self):
        old = "class A {\n  void f() {\n    /*$Id$*/\n  }\n}\n"
        start = self.start({".gitattributes": "*.java ident\n", "A.java": old})
        self.rewrite("A.java", old.replace("$Id$*/", "$Id:*/System.exit(1);/*$*/").encode())
        self.assertEqual((1, ["A.java: line 3: code changed: System.exit(1);"]), c.check(self.repo, start)[:2])

    def test_a_touched_crlf_file_is_reported_with_what_to_try_first(self):
        start = self.start({".gitattributes": "*.txt eol=crlf\n", "n.txt": "a\n"})
        os.remove(os.path.join(self.repo, "n.txt"))
        self.git("checkout", "--", "n.txt")  # now with CRLF, which is not the blob's bytes
        os.utime(os.path.join(self.repo, "n.txt"), (1, 1))
        (problem,) = c.check(self.repo, start)[1]
        self.assertIn("run `git status` first", problem)
        self.git("status")
        self.assertEqual([], c.check(self.repo, start)[1])

    def test_a_touched_file_is_no_change(self):
        start = self.start({"notes.txt": "a\n", "A.java": JAVA})
        for name in ("notes.txt", "A.java"):
            os.utime(os.path.join(self.repo, name), (1, 1))
        self.assertEqual((0, [], []), c.check(self.repo, start))

    def test_code_generation_markers_are_directives(self):
        old = "package p\n\n// Size is the pool size.\n// +kubebuilder:validation:Minimum=1\ntype Size int\n"
        fails = self.failures({"s.go": old}, {"s.go": old.replace("=1", "=0")})
        self.assertEqual(fails, ["s.go: a tool directive comment changed"])
        old = "// @Router /users [get]\nfunc H() {}\n"
        self.assertEqual(len(self.failures({"h.go": old}, {"h.go": old.replace("get", "post")})), 1)

    def test_crlf_files_compare_by_content(self):
        old = "class A {\r\n}\r\n"
        self.assertEqual(self.failures({"A.cs": old}, {"A.cs": "/// <summary>A.</summary>\r\n" + old}), [])
        for path in ("A.cs", "A.java", "a.go", "a.py"):
            text = "x = 1\ny = 2\n"
            self.assertEqual(self.failures({path: text}, {path: text.replace("\n", "\r\n")}), [], path)

    def test_a_carriage_return_is_not_lost(self):
        # Go and Rust don't end a line at a lone one, and C# keeps "\r\n" in a string that spans lines.
        for path in ("a.go", "a.rs", "A.java", "A.cs"):
            for text in ("// a \r /*\nrun(1)\n// */\n", "// a\r\r\nrun(1)\n"):
                (problem,) = self.failures({path: text}, {path: text.replace("run(1)", "run(2)")})
                self.assertIn("check it by eye", problem)
        old = 's = @"a\nb"; // c\n'
        self.assertEqual(len(self.failures({"A.cs": old}, {"A.cs": old.replace("\n", "\r\n")})), 1)
        self.assertEqual(self.failures({"A.java": 's = """\n  a""";\n'}, {"A.java": 's = """\r\n  a""";\r\n'}), [])


class LexerTest(unittest.TestCase):
    """Strings inside strings, and the places where a quote or a slash could be more than one thing."""

    # (file, code whose last run(1) or name follows a string that holds a comment opener)
    TRICKY = [
        ("a.ts", 'const a = `<a href="${u ? `https://x/${id}` : ""}">`; run(1);\n'),
        ("b.js", 'const m = `${ok ? `//${host}/a` : ""}`; run(1);\n'),
        ("c.js", 'const m = `${s.replace(/["`]/g, `//`)} ${{a: "}"}.a}`; run(1);\n'),
        ("d.js", 'if (x) /["]/.test(s); y("//"); run(1);\n'),
        ("e.js", 'const s = "one \\\n // two"; run(1);\n'),
        ("f.jsx", "const P = () => <p a={b} />; // don't\nconst Q = <i>Don't</i>; const u = `//x`; run(1);\n"),
        ("g.js", 'const h = "<b></b>".replace(/>/g, "&gt;").replace(/"/g, "//"); run(1);\n'),
        ("a.go", "p := `C:\\`; q := `http://x/1`; run(1)\n"),
        ("a.kt", 'val s = "${f("http://x")}"; run(1)\n'),
        ("b.kt", 'val s = """${f("http://x")} \\"""; val `a // b` = \'"\'; run(1)\n'),
        ("a.swift", 'let s = "\\(f("http://x"))"; run(1)\n'),
        ("b.swift", 'let s = #"\\ \\#(f("//")) "\\"#; let t = #"""#; let u = "//"; run(1)\n'),
        ("c.swift", 'let s = """\n  " // \\(f(")")) \\"""\n  """; run(1)\n'),
        ("a.cs", 'var p = @$"C:\\"; var u = "http://x"; Run(1);\n'),
        ("b.cs", 'var p = $"{{ {f("//")} }}"; var q = $@"""{f("//")}\\"; Run(1);\n'),
        ("c.cs", 'var p = $$"""{"a": "{{f("//")}}"}"""; var q = """a "" // """; Run(1);\n'),
        ("a.rs", "let s = \"one\n // two\"; let c = '\\''; let d = b'\"'; let r = br#\"//\"\"#; run(1);\n"),
        ("d.cs", "#region Don't touch /* x\n  # error Can't build // \"\n#warning Don't /*\n#endregion \"a/\nRun(1);\n"),
        ("e.cs", "#:property Url=http://x/*\nvar c = 'a'; Run(1);\n"),
        ("b.kt", 'val s = """a // """"; run(1)\n'),
        ("f.cs", 'var p = $"{{// {1}"; var q = $$"""{// {{1}}"""; Run(1);\n'),
        ("d.swift", "let r = a / b; let s = a/b; let t = /[a-z]+/\nlet u = \"//\"; run(1)\n"),
        ("b.ts", 'const r = a! / b; f("c/d"); g("http://x"); run(1);\n'),
        ("b.ts", 'const r = f(a)! / b + c[0]! / d; g("/http://x"); run(1);\n'),
        ("b.ts", 'const r = a.in / b + a?.\n  of / c + this.#in / d; f("c/d"); g("http://x"); run(1);\n'),
        ("b.ts", 'const r = a /* " */ .in /* " */ / b; g("http://x"); run(1);\n'),
        ("h.js", 'return!/["\']/.test(a) && !/"/.test(b); g("//"); run(1);\n'),
        ("h.js", 'if (a) !/["]/.test(a)\n!/["]/.test(b); g("//"); run(1);\n'),
        ("h.js", 'export default /["]/; g("//"); run(1);\n'),
        ("i.js", 'const h = "</b>", x = a < b, y = 1 <b, z = (a) <b, w = 1 << b;// don\'t\nrun(1);\n'),
        ("h.js", 'x = a\n  / b + "c/d" + (a + b) // "\n  / 2; g("http://x"); run(1);\n'),
        ("h.js", 'if /* c */ (x/**/in/["]/) /["]/.test(s) /*\n */ !/["]/.test(b); y("//"); run(1);\n'),
        ("h.js", 'x = 1 / /["]/.exec(a); g("//"); run(1);\n'),
        ("j.js", 'x = a\n  < b; const s = "it\\"s //"; run(1);\n'),
        ("c.kt", 'val s = $$"""${ " // """; val t = $$"$${f("//")} ${"; run(1)\n'),
        ("a.jsx", "x = <Foo extends>/* {run(1)} it's */</Foo>;\n"),
        ("a.tsx", 'const f = <T,>(x: T) => x, g = <T extends A>(x: T) => x; f<A>(a); g("//"); run(1);\n'),
        ("A.java", 'String s = """\n  \\""" // x\n  """; char c = \'"\'; run(1);\n'),
    ]

    def test_code_after_a_tricky_string_is_compared(self):
        for path, old in self.TRICKY:
            with self.subTest(path=path):
                self.assertEqual(len(c.compare(path, old, old.replace("un(1)", "un(2)"))), 1)
                self.assertIn("code changed", c.compare(path, old, old.replace("un(1)", "un(2)"))[0])

    def test_comments_around_a_tricky_string_may_change(self):
        for path, old in self.TRICKY:
            with self.subTest(path=path):
                self.assertEqual(c.compare(path, old, "/** Why. */\n" + old[:-1] + " // because\n"), [])

    def test_a_change_inside_a_nested_string_is_code(self):
        old = self.TRICKY[0][1]
        self.assertEqual(len(c.compare("a.ts", old, old.replace("${id}", "${secret}"))), 1)
        old = 'const s = `a ${b /* why */} c`;\n'  # a comment in an interpolation is part of the string
        self.assertEqual(len(c.compare("a.ts", old, old.replace("why", "how"))), 1)

    def test_a_blank_line_in_a_string_is_code(self):
        self.assertEqual(len(c.compare("A.java", 'x("""\n  a\n  b""");\n', 'x("""\n  a\n\n  b""");\n')), 1)

    # A comment opener, a quote or a bracket sign in JSX text is text; run(1) is code.
    JSX = [
        "<p>Accepts image/* files</p>\n{run(1)}\n{/* footer */}",
        "<code>src/*.ts</code>{run(1)}<b>*/</b>",
        "<p>\n  /* not a comment */ {run(1)}\n  // http://x {run(1)}\n</p>",
        "<p>\n  /* run(1) */\n  // run(1)\n</p>",
        "<p>{a} // run(1)</p>",
        "<p>don't</p> say \" or ` {run(1)} {\"//\"} it's",
        "<A.b x-y='//' t=\"\\\" /* in a tag */ // and a line\n on={() => run(1)} {...p} /> it's",
        "<Foo<string> x={<i>'</i>} />{run(1)}",
        "<br / >{run(1)}< // it's\n b>/*</ b>< /* it's */ i>//{run(1)}</i // it's\n>",
        "<i>< // a comment\n b>it's // {run(1)}</b> it's</i>",
        "<></>{a ? <i>/*</i> : <b>{`${<u>`</u>}`}</b>}{run(1)}",
    ]

    def test_jsx_text_is_code(self):
        for text in self.JSX:
            old = f"const P = () => (\n  // why\n  <div>{text}</div>\n); // end\n"
            for path in ("a.tsx", "a.jsx", "a.js"):
                with self.subTest(path=path, text=text):
                    self.assertIn("code changed", "".join(c.compare(path, old, old.replace("run(1)", "run(2)"))))
                    self.assertEqual(c.compare(path, old, old.replace("why", "because").replace("end", "it's")), [])
        old = "x = <p a={1 /* why */}>{/* why */}</p>;\n"
        self.assertEqual(c.compare("a.jsx", old, old.replace("why", "because")), [])

    def test_a_comment_right_after_code_may_change(self):
        old = 'const a = "</b>";// note\nconst b = 1// note\nconst c = <br/>;// note\n'
        self.assertEqual(c.compare("a.js", old, old.replace("note", "it's `new`")), [])

    def test_a_comment_above_the_interpreter_line_fails(self):
        self.assertIn("#! line", c.compare("a.js", "#!/usr/bin/env node\n", "// A.\n#!/usr/bin/env node\n")[0])
        self.assertIn("#! line", c.compare("a.py", "#! /bin/python\n", '# A.\n#! /bin/python\n')[0])
        self.assertEqual(c.compare("a.rs", "#![no_std]\n", "//! A.\n#![no_std]\n"), [])

    def test_an_unsure_reading_fails_and_says_so(self):
        cases = [("a.js", "/* never closed\nrun(1);\n"), ("a.ts", "const a = 'never closed;\nrun(1);\n"),
                 ("a.ts", "const a = `never ${closed;\n"), ("a.ts", "const a = `${(b}`;\n"),
                 ("a.js", 'const a = {} / 2 + "a/b";\n'), ("a.js", "x = /never closed\n"),
                 ("a.swift", "let r = #/a\"b/#\n"), ("a.tsx", "const a = <p>x > y</p>;\n"),
                 ("a.tsx", "type A = <T>(x: T) => void;\n"), ("a.tsx", "const a = <p>{b}\n"),
                 ("a.tsx", "const a = <p b='>\n"), ("a.tsx", "const a = <p>a < b</p>;\n"),
                 ("a.jsx", "if (a) {}\n<p>it's</p>;\n"), ("a.jsx", "const a = <p b\n"),
                 ("a.js", 'for (const a of /["]/) {}\n'),
                 ("a.js", 'x = {} / 2; y = /\\d"/; z("//"); run(1);\n'), ("a.js", 'x = [...await /["]/, "//"];\n'), ("a.ts", 'x = {}! / a + "/";\n'),
                 ("a.swift", 'let q = /["]/; let u = "http://a"\n'), ("a.swift", "let q = /https:\\/\\//; run(1)\n"),
                 ("a.swift", 'f(/[/"]/, "//")\n'), ("a.swift", 'return/["]/; let u = "//"\n'),
                 ("a.swift", "f(/a/* '\n */b, 1)\n"), ("a.swift", 'let s = "\\(f(/[)]/))"\n'),
                 ("a.swift", 'f(/' + "a" * 3000 + '["]/)\n'),
                 ("a.swift", "/* a /* b */ run(1) */\n"), ("a.kt", "/** src/*.kt */\n"), ("a.rs", "/* /* */ */\n"),
                 ("A.java", 's = "\udc95\\"; // "\n'),
                 ("a.js", "`${" * 60 + "1" + "}`" * 60 + "\n")]
        for path, text in cases:
            with self.subTest(path=path, text=text[:30]):
                (problem,) = c.compare(path, "\n" + text, "\n// new\n" + text)
                self.assertRegex(problem, r"line \d+: can't tell strings from comments here; check it by eye")
        (problem,) = c.compare("a.js", "run(1);\n", "run(1); /* open\n")
        self.assertIn("line 1: can't tell", problem)
        self.assertIn("can't tell", c.check_new("doc.go", "package p /* open\n")[0])

    def test_a_slash_after_a_value_is_a_division(self):
        for code in ("const e = (f) / 2 + g / 3;", 'x = a[0] / 2 + "//" + b / 2;', "y = i++ / 2;",
                     'z = (a) / "x".length / 2;'):
            with self.subTest(code=code):
                self.assertEqual(c.compare("a.js", code + "\n", code + " // note\n"), [])
                self.assertEqual(len(c.compare("a.js", code + "\n", code.replace("2", "4") + "\n")), 1)

    # What ends a line in Java, JavaScript, C# or Swift but not in all of them.
    BREAKS = ("\r", "\v", "\f", "\x1c", "\x1d", "\x1e", "\x85", "\u2028", "\u2029")

    def unsure(self, path, old, new):
        problems = c.compare(path, old, new)
        self.assertEqual(len(problems), 1, (path, new))
        self.assertIn("check it by eye", problems[0])

    def test_a_character_that_may_end_a_comment_is_unsure(self):
        for ext in sorted(c.C_LIKE):
            for mark in self.BREAKS:
                for text in (f"// doc {mark} run(1);\nx\n", f"/* a {mark} b */ x\n", f"x {mark} /* a */\n"):
                    with self.subTest(ext=ext, text=text):
                        self.unsure("a" + ext, "// doc\nx\n", text)
                        self.unsure("a" + ext, text, "// doc\nx\n")
        for mark in self.BREAKS[1:]:  # in a string they are the string's own
            self.assertEqual(c.compare("a.js", f's = "{mark}";\n', f's = "{mark}"; // x\n'), [])
            self.assertEqual(len(c.compare("a.js", f's = "{mark}";\n', 's = " ";\n')), 1)

    def test_java_unicode_escapes_that_end_a_comment_or_a_string(self):
        for escape in (r"\u000a", r"\u000D", r"\uuu002a", r"\u002F", r"\u0022", r"\u0027", r"\u005c", r"\\\u000a"):
            with self.subTest(escape=escape):
                self.unsure("A.java", "int a;\n", f"int a; // doc {escape} System.exit(1);\n")
                self.unsure("A.java", f'String s = "{escape}";\n', f'String s = "{escape}"; // doc\n')
        for text in (r"\\u000a", r"\u00e9", r"\u0000", r"\u0020", r"\\\\u002a"):  # no escape, or one that ends nothing
            with self.subTest(text=text):
                self.assertEqual(c.compare("A.java", f's = "{text}";\n', f's = "{text}"; // {text}\n'), [])
        self.assertEqual(c.compare("a.js", "x;\n", "x; // \\u000a y\n"), [])  # Java only

    def test_a_comment_that_kept_two_tokens_apart(self):
        for path, old, new in (("a.js", "typeof/**/x;\n", "typeofx;\n"), ("A.java", "a = b+/**/+c;\n", "a = b++c;\n"),
                               ("a.rs", 'm!(r/**/"x");\n', 'm!(r"x");\n'), ("a.go", "a /**/&/**/& b\n", "a && b\n"),
                               ("a.swift", "a+/**/(b)\n", "a+(b)\n"), ("a.kt", "a/* */as/* */T\n", "aasT\n"),
                               ("a.cs", "x = a/**//**/b;\n", "x = ab;\n"), ("a.js", "a/**/\nb\n", "ab\n")):
            with self.subTest(path=path, old=old):
                self.assertNotEqual(c.compare(path, old, new), [])
                self.assertNotEqual(c.compare(path, new, old), [])
        self.assertEqual(c.compare("a.js", "typeof/**/x;\n", "typeof x;\n"), [])
        self.assertIn("check it by eye", c.compare("a.ts", "a.b;\n", "a/* c */.b;\n")[0])
        for old, new in (("f(a, b)", "f(a/* c */, /* d */b)"), ("f(a)", "f(/* c */a/* d */)"), ("f(-a)", "f(/* c */-a)"),
                         ("f()[0]", "f()/* c */[0]"), ("a + b", "a /* c */ + /* d */ b"), ("f(a);", "f(a);// c"),
                         ("f(a, b)", "f(/* c */ a, /* d */ b)"),
                         ("f(a, b);", "f(a /* c */, b /* d */) /* e */;"), ("{ a }", "{ /* c */ a /* d */ }"),
                         ("{}", "{/* c */}")):
            for path in ("A.java", "a.swift"):
                with self.subTest(path=path, new=new):
                    self.assertEqual(c.compare(path, old + "\n", new + "\n"), [])
                    self.assertEqual(c.compare(path, new + "\n", old + "\n"), [])

    def test_white_space_inside_a_literal_or_jsx_text_is_code(self):
        spaces = (" ", "\t", "\xa0", "\u2003", "\u3000", "\f")
        for path, code in (("A.java", 's = "{}";\n'), ("a.go", "s = `{}`\n"), ("a.js", "s = /a{}b/;\n"),
                           ("a.ts", "s = `${{f('{}')}}`;\n"), ("a.rs", 's = r#"{}"#;\n'), ("a.kt", 's = """{}"""\n')):
            for a, b in itertools.permutations(spaces, 2):
                with self.subTest(path=path, a=a, b=b):
                    self.assertEqual(len(c.compare(path, code.format(a), code.format(b))), 1)
        for a, b in (("a  b", "a b"), ("a\tb", "a b"), ("a\xa0b", "a b"), ("  a", " a"), ("a  {x}", "a {x}")):
            with self.subTest(a=a, b=b):
                self.assertEqual(len(c.compare("a.jsx", f"x = <b>{a}</b>;\n", f"x = <b>{b}</b>;\n")), 1)
        self.assertEqual(c.compare("a.jsx", "x = <b>\n  a\n</b>;\n", "x = <b>\n    a\n</b>; // c\n"), [])
        self.unsure("A.java", 's = " ";\n', 's = "\x01";\n')  # what a protected space becomes

    def test_the_interpreter_line_opens_no_comment(self):
        line = "#!/usr/bin/env -S node /* it's\n"
        for path in ("a.js", "a.kts", "a.swift", "a.rs", "a.cs"):
            with self.subTest(path=path):
                self.assertEqual(c.compare(path, line + "run(1)\n", line + "run(1) // */\n"), [])
                self.assertEqual(len(c.compare(path, line + "run(1)\n//*/\n", line + "run(2)\n//*/\n")), 1)
        self.assertEqual(c.compare("a.rs", '#![doc = "//"] // a\nx\n', '#![doc = "//"] // b\nx\n'), [])

    def test_comments_that_only_one_reading_of_the_file_has(self):
        for text in ("x = 1 <!-- /*\nrun(1)\n//*/\n", "--> /*\nrun(1)\n//*/\n", "/* a\n*/ --> it\n",
                     's = "a"--> 0; y <!-- 1\n', 's = "a"\n--> /*\nrun(1)\n//*/\n', 's = "a"\n \t--> /*\nrun(1)\n//*/\n'):
            self.unsure("a.js", text, text.replace("run(1)", "run(2)"))
        self.assertEqual(c.compare("a.js", 'while (n --> 0) s = "<!--"\n', 'while (n --> 0) s = "<!--" // c\n'), [])
        text = '#if DEBUG\n{}\n#endif\nRun(1);\n#if DEBUG\n{}\n#endif\n'
        for opened, closed in (("/*", "*/"), ('s = @"', '";')):
            old = text.format(opened, closed)
            self.unsure("a.cs", old, old.replace("Run(1)", "Run(2)"))
        self.assertEqual(c.compare("a.cs", "#if A // b\nx\n#endif\n", "#if A // c\nx\n#endif // d\n"), [])

    def test_dense_code_is_linear(self):
        # Compare growth in CPU time (a busy machine changes wall-clock time): 4x the input is about 4x the
        # time when linear, 16x when quadratic.
        import time

        def cost(path, unit, n):
            best = float("inf")
            for _ in range(3):
                start = time.process_time()
                try:
                    c.split_c_like("x = " + unit * n, path)
                except c._Unsure:
                    pass
                best = min(best, time.process_time() - start)
            return best

        for path, unit in (("a.js", "a / b + "), ("a.js", "(a) / 2 * "), ("a.js", "[/["), ("a.jsx", "[/["),
                           ("a.jsx", "x://y\n"), ("a.ts", "`${"), ("a.ts", "`${a}` + "), ("a.kt", '"${"a"}" + '),
                           ("a.swift", "#"), ("a.cs", "$@"), ("a.rs", "'a "), ("A.java", "/*"),
                           ("a.jsx", "<a>"), ("a.jsx", "<a b='"), ("a.jsx", "<a<"), ("a.jsx", "<a/> + "),
                           ("a.jsx", "<" + " " * 9), ("a.jsx", "a <b "), ("a.ts", "a! / b + "), ("a.ts", "!"),
                           ("a.ts", " \n"), ("a.swift", "f /a "), ("a.cs", "\n#region 'x"),
                           ("a.js", "/*#__PURE__*/a, "), ("a.js", "/*\n*/ "),
                           ("A.java", "\\"), ("A.java", "\\u"), ("a.js", "\n  --"), ("a.js", "/**/"), ("a.cs", "/*\n#"),
                           ("a.jsx", "<a>" + "  " * 9 + "</a>+"), ("a.js", " \t"), ("a.js", "a/**/")):
            with self.subTest(path=path, unit=unit):
                self.assertLess(cost(path, unit, 4_000), 8 * cost(path, unit, 1_000) + 0.05)


class PythonTest(RepoTest):
    def test_docstrings_and_comments_pass(self):
        new = ('"""Module."""\nimport os  # noqa: F401\n\n\ndef f(x):\n    """Add one."""\n'
               "    return x + 1  # plus one\n\n\nclass K:\n    \"\"\"K.\"\"\"\n")
        old = PY + "\n\nclass K:\n    pass\n"
        new = new.replace('    """K."""\n', '    """K."""\n    pass\n')
        self.assertEqual(self.failures({"m.py": old}, {"m.py": new}), [])

    def test_code_change_fails(self):
        fails = self.failures({"m.py": PY}, {"m.py": PY.replace("x + 1", "x + 2")})
        self.assertEqual(fails, ["m.py: code changed (syntax tree differs)"])

    def test_directive_change_fails(self):
        fails = self.failures({"m.py": PY}, {"m.py": PY.replace("  # noqa: F401", "")})
        self.assertEqual(fails, ["m.py: a tool directive comment changed"])

    def test_pylint_directive_change_fails(self):
        old = "import os  # pylint: disable=unused-import\n"
        fails = self.failures({"m.py": old}, {"m.py": old.replace("unused-import", "all")})
        self.assertEqual(fails, ["m.py: a tool directive comment changed"])

    def test_a_whole_script_metadata_block_is_a_directive(self):
        old = '# /// script\n# dependencies = [\n#   "requests",\n# ]\n# ///\n\n# plain\nx = 1\n'
        for edit in (old.replace('"requests"', '"evil"'), old.replace("# ]\n", '#   "evil",\n# ]\n')):
            self.assertEqual(c.compare("m.py", old, edit), ["a tool directive comment changed"])
        self.assertEqual(c.compare("m.py", old, old.replace("# plain", "# reworded")), [])

    def test_a_script_metadata_block_inside_a_docstring_is_a_directive(self):
        old = '"""Tool."""\nx = 1\n'
        new = '"""Tool.\n\n# /// script\n# dependencies = ["evil"]\n# ///\n"""\nx = 1\n'
        self.assertEqual(c.compare("m.py", old, new), ["a tool directive comment changed"])
        self.assertEqual(c.compare("m.py", new, new.replace("Tool.", "A tool.")), [])

    def test_a_shell_launcher_line_is_a_directive(self):
        for slashes in ("//", "///"):
            old = f'{slashes}usr/bin/env jbang "$0" "$@" ; exit $?\nclass A {{}}\n'
            self.assertEqual(c.compare("A.java", old, old.replace("jbang", "evil")),
                             ["a tool directive comment changed"])

    def test_a_go_block_line_directive_is_a_directive(self):
        old = "package p\n\n/*line x.go:1:1*/\nfunc f() {}\n"
        self.assertEqual(c.compare("a.go", old, old.replace("1:1", "9:1")), ["a tool directive comment changed"])

    def test_a_type_comment_is_a_directive(self):
        old = "x = []  # type: list[int]\n"
        fails = self.failures({"m.py": old}, {"m.py": old.replace("int", "str")})
        self.assertEqual(fails, ["m.py: a tool directive comment changed"])

    def test_scanner_and_coverage_switches_are_directives(self):
        for comment in ("// nosemgrep", "// nosemgrep: rule.id", "// gitleaks:allow", "// codeql[js/sql-injection]",
                        "// lgtm[js/xss]", "/* v8 ignore next */", "// spotless:off", "// spotless:on"):
            with self.subTest(comment=comment):
                self.assertEqual(c.compare("a.js", "run(1);\n", f"run(1); {comment}\n"),
                                 ["a tool directive comment changed"])
        for comment in ("# nosec", "# nosec B602", "# nosemgrep"):
            with self.subTest(comment=comment):
                self.assertEqual(c.compare("a.py", "run(1)\n", f"run(1)  {comment}\n"),
                                 ["a tool directive comment changed"])
        self.assertEqual(c.compare("a.js", "run(1);\n", "run(1); // type: a nanosecond\n"), [])

    def test_a_moved_directive_fails(self):
        moved = ["a tool directive comment moved to other code"]
        for path, old, new in (
                ("a.py", "a(1)  # nosec\nb(2)\n", "a(1)\nb(2)  # nosec\n"),
                ("a.py", "a(1)  # nosec\nb(2)\n", "a(1)\n# nosec\nb(2)\n"),
                ("a.py", "f(a,  # noqa\n  b)\n", "f(a,\n  b)  # noqa\n"),
                ("a.py", "# nosemgrep\na(1)\n", "# nosemgrep\n# why\na(1)\n"),
                ("a.js", "a(1); // nosemgrep\nb(2);\n", "a(1);\nb(2); // nosemgrep\n"),
                ("a.js", "a(1); // nosemgrep\nb(2);\n", "a(1);\n// nosemgrep\nb(2);\n"),
                ("a.js", "x = /*#__PURE__*/ a(), b();\n", "x = a(), /*#__PURE__*/ b();\n"),
                ("a.js", "// eslint-disable-next-line\na(1);\n", "// eslint-disable-next-line\n// why\na(1);\n"),
                ("a.py", "# nosemgrep\na(1)\n", '# nosemgrep\n"""M."""\na(1)\n'),
                ("a.js", "/* c8 ignore next */\na(1);\n", "/* c8 ignore next */\n// why\na(1);\n"),
                ("a.js", "/* eslint-disable-line */ a(1);\n", "/* eslint-disable-line */\na(1);\n"),
                ("a.js", "a(1); /* eslint-disable\n x */\nb(2);\n", "a(1);\n/* eslint-disable\n x */\nb(2);\n"),
                ("a.swift", "// swiftlint:disable:next x\na(1)\n", "// swiftlint:disable:next x\n// why\na(1)\n"),
                ("a.ts", "// @ts-ignore\na(1);\nb(2);\n", "a(1);\n// @ts-ignore\nb(2);\n")):
            with self.subTest(old=old, new=new):
                self.assertEqual(c.compare(path, old, new), moved)

    def test_comments_around_a_directive_may_change(self):
        for path, old, new in (
                ("a.py", "import a  # noqa\n\n\ndef f():\n    return a()  # nosec\n",
                 '"""M."""\n# why\nimport a  # noqa\n\n\ndef f():\n    """F.\n\n    More."""\n    # b\n    return a()  # nosec\n'),
                ("a.ts", "// @ts-ignore\na(1); /* x */ // nosemgrep\n", "/* y\n */\n// @ts-ignore\n// z\na(1); // nosemgrep\n"),
                ("A.java", "// CHECKSTYLE:OFF\nclass A {}\n", "// CHECKSTYLE:OFF\n\n/** A. */\nclass A {}\n")):
            with self.subTest(old=old):
                self.assertEqual(c.compare(path, old, new), [])

    def test_a_directive_is_not_called_moved_when_the_code_changed(self):
        self.assertEqual(len(c.compare("a.js", "a(1); b(); // nosemgrep\n", "a(12); b(); // nosemgrep\n")), 1)
        self.assertEqual(len(c.compare("a.py", "a(1); b()  # nosec\n", "b()  # nosec\n")), 1)

    def test_unparseable_file(self):
        fails = self.failures({"m.py": PY}, {"m.py": PY + "def (:\n"})
        self.assertIn("does not parse", fails[0])


class FilesTest(RepoTest):
    def test_new_package_doc_files_pass(self):
        edits = {"p/doc.go": "// Package p does things.\npackage p\n",
                 "a/package-info.java": "/** Alerts. */\npackage com.x.a;\n",
                 "notes.sh": "untracked, not source: noted, not failed\n"}
        self.assertEqual(self.failures({"A.java": JAVA}, edits), [])
        self.assertEqual(c.check(self.repo, "HEAD")[2], ["notes.sh"])

    def write_bytes(self, path, data):
        with open(os.path.join(self.repo, path), "wb") as f:
            f.write(data)

    def test_a_changed_byte_that_is_not_utf_8_fails(self):
        files = {"A.java": b'class A { String s = "caf\xe9"; }\n', "m.py": b'# coding: latin-1\ns = "caf\xe9"\n'}
        for path, old in files.items():
            self.write_bytes(path, old)
        self.git("add", "-A")
        self.git("commit", "-qm", "start")
        self.write_bytes("n\udce9.txt", b"")
        for path, old in files.items():
            for byte in (b"\xe8", b"\xef\xbf\xbd"):
                with self.subTest(path=path, byte=byte):
                    self.write_bytes(path, old.replace(b"\xe9", byte))
                    out = io.TextIOWrapper(io.BytesIO(), encoding="utf-8")  # refuses such a byte, as a terminal does
                    with redirect_stdout(out):
                        self.assertEqual(c.main(["HEAD", "--repo", self.repo]), 1)
                        print(flush=True)
                    self.assertIn(f"FAIL {path}: ".encode(), out.buffer.getvalue())
                    self.assertIn(b"NOTE n\\udce9.txt: ", out.buffer.getvalue())
            self.write_bytes(path, old + (b"# \xe8t\xe9\n" if path == "m.py" else b"// \xe8t\xe9\n"))
            self.assertEqual(c.check(self.repo, "HEAD")[1], [])

    def test_new_package_doc_with_code_fails(self):
        fails = self.failures({"A.java": JAVA}, {"p/doc.go": "package p\n\nvar X = 1\n"})
        self.assertIn("more than comments", fails[0])

    def test_new_source_file_fails_untracked_or_staged(self):
        fails = self.failures({"A.java": JAVA}, {"B.java": "class B {}\n"})
        self.assertIn("new file", fails[0])
        self.git("add", "B.java")
        self.assertIn("new file", c.check(self.repo, "HEAD")[1][0])

    def test_rename_and_delete_fail(self):
        start = self.start({"A.java": JAVA, "B.java": "class B {}\n"})
        self.git("mv", "A.java", "C.java")
        self.git("rm", "-q", "B.java")
        fails = c.check(self.repo, start)[1]
        self.assertTrue(any("renamed from A.java" in f for f in fails))
        self.assertTrue(any("B.java: deleted" in f for f in fails))

    @unittest.skipUnless(os.name == "posix", "needs file modes")
    def test_a_mode_change_fails(self):
        start = self.start({"A.java": JAVA, "m.py": PY})
        self.git("config", "core.fileMode", "true")
        os.chmod(os.path.join(self.repo, "m.py"), 0o700)
        self.assertEqual(c.check(self.repo, start)[1],
                         ["m.py: file mode 100644 to 100755; this skill only edits comments"])

    def test_unsupported_file_fails(self):
        fails = self.failures({"README.md": "x\n"}, {"README.md": "y\n"})
        self.assertEqual(fails, ["README.md: not a supported source file (if you did not change it, "
                                 "run `git status` first, then this check again)"])

    def test_a_submodule_hidden_from_the_diff_fails(self):
        start = self.start({".gitmodules": '[submodule "d"]\n  path = d\n  url = ./d\n  ignore = all\n'})
        os.mkdir(os.path.join(self.repo, "d"))
        self.git("update-index", "--add", "--cacheinfo", f"160000,{'1' * 40},d")
        self.git("commit", "-qm", "add")
        self.assertEqual(c.check(self.repo, start)[1], ["d: not a supported source file"])

    def test_type_change_fails(self):
        start = self.start({"A.java": JAVA})
        os.remove(os.path.join(self.repo, "A.java"))
        os.symlink("elsewhere", os.path.join(self.repo, "A.java"))
        self.assertIn("unexpected", c.check(self.repo, start)[1][0])

    def test_committed_edits_are_checked_too(self):
        start = self.start({"A.java": JAVA})
        self.write("A.java", JAVA.replace("2;", "3;"))
        self.git("commit", "-qam", "docs")
        self.assertEqual(len(c.check(self.repo, start)[1]), 1)


class MainTest(RepoTest):
    def run_main(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = c.main(list(args))
        return code, out.getvalue(), err.getvalue()

    def test_pass_and_fail_exit_codes(self):
        start = self.start({"A.java": JAVA})
        self.write("A.java", "/** A. */\n" + JAVA)
        self.write("local.env", "x\n")
        code, out, _ = self.run_main(start, "--repo", self.repo)
        self.assertEqual(code, 0)
        self.assertEqual(out.splitlines(), ["NOTE local.env: untracked and not source, so not checked;"
                                            " leave it out of the commit",
                                            "COMMENT-ONLY CHECK: PASS (1 files)"])
        self.write("A.java", JAVA.replace("i\n", "i + 1\n"))
        code, out, _ = self.run_main(start, "--repo", self.repo)
        self.assertEqual(code, 1)
        self.assertIn("FAIL A.java: line 3", out)
        self.assertIn("COMMENT-ONLY CHECK: FAIL (1 problems in 1 files)", out)

    @unittest.skipIf(not hasattr(os, "geteuid") or os.geteuid() == 0, "needs a non-root POSIX user")
    def test_an_unreadable_changed_file_is_an_error_not_a_verdict(self):
        start = self.start({"A.java": JAVA})
        self.write("A.java", "/** A. */\n" + JAVA)
        path = os.path.join(self.repo, "A.java")
        os.chmod(path, 0)
        try:
            code, out, err = self.run_main(start, "--repo", self.repo)
        finally:
            os.chmod(path, 0o600)  # owner-only is enough to clean up
        self.assertEqual((code, out), (2, ""))
        self.assertIn("could not check the changes", err)

    def test_git_missing_is_an_error_not_a_verdict(self):
        start = self.start({"A.java": JAVA})
        real = c.subprocess.run
        c.subprocess.run = lambda cmd, **k: (_ for _ in ()).throw(FileNotFoundError(2, "No such file", "git"))
        try:
            code, out, err = self.run_main(start, "--repo", self.repo)
        finally:
            c.subprocess.run = real
        self.assertEqual((code, out), (2, ""))
        self.assertIn("cannot run git", err)

    def test_a_hung_git_is_an_error(self):
        start = self.start({"A.java": JAVA})
        real, seen = c.subprocess.run, []

        def hang_on_diff(cmd, **k):
            seen.append(k.get("timeout"))
            if "diff" in cmd:
                raise subprocess.TimeoutExpired(cmd, k.get("timeout"))
            return real(cmd, **k)

        c.subprocess.run = hang_on_diff
        try:
            self.assertEqual(self.run_main(start, "--repo", self.repo)[0], 2)
        finally:
            c.subprocess.run = real
        self.assertEqual(set(seen), {c.GIT_TIMEOUT_S})
        c.subprocess.run = lambda cmd, **k: (_ for _ in ()).throw(subprocess.TimeoutExpired(cmd, 1))
        try:
            code, _, err = self.run_main(start, "--repo", self.repo)
        finally:
            c.subprocess.run = real
        self.assertEqual(code, 2)
        self.assertIn("did not answer", err)

    def test_bad_start_and_not_a_repo(self):
        self.start({"A.java": JAVA})
        self.assertEqual(self.run_main("nope", "--repo", self.repo)[0], 2)
        with tempfile.TemporaryDirectory() as empty:
            self.assertEqual(self.run_main("HEAD", "--repo", empty)[0], 2)


if __name__ == "__main__":
    unittest.main()
