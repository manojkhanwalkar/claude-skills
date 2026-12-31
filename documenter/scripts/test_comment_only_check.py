"""Unit tests for comment_only_check.py. Run: python3 -I -m unittest discover -s <this dir> -p 'test_*.py'"""
import io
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

    def test_code_generation_markers_are_directives(self):
        old = "package p\n\n// Size is the pool size.\n// +kubebuilder:validation:Minimum=1\ntype Size int\n"
        fails = self.failures({"s.go": old}, {"s.go": old.replace("=1", "=0")})
        self.assertEqual(fails, ["s.go: a tool directive comment changed"])
        old = "// @Router /users [get]\nfunc H() {}\n"
        self.assertEqual(len(self.failures({"h.go": old}, {"h.go": old.replace("get", "post")})), 1)

    def test_crlf_files_compare_by_content(self):
        old = "class A {\r\n}\r\n"
        self.assertEqual(self.failures({"A.cs": old}, {"A.cs": "/// <summary>A.</summary>\r\n" + old}), [])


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

    def test_an_unsure_reading_fails_and_says_so(self):
        cases = [("a.js", "/* never closed\nrun(1);\n"), ("a.ts", "const a = 'never closed;\nrun(1);\n"),
                 ("a.ts", "const a = `never ${closed;\n"), ("a.ts", "const a = `${(b}`;\n"),
                 ("a.js", 'const a = {} / 2 + "a/b";\n'), ("a.js", "x = /never closed\n"),
                 ("a.swift", "let r = #/a\"b/#\n"), ("a.tsx", "const a = <p>x://y `</p>;\n"),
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
                           ("a.swift", "#"), ("a.cs", "$@"), ("a.rs", "'a "), ("A.java", "/*")):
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
        self.assertEqual(fails, ["README.md: not a supported source file"])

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
