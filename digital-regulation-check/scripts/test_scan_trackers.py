"""Unit tests for scan_trackers.py. Run: python3 -I -m unittest discover -s <this dir> -p 'test_*.py'"""
import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import scan_trackers as t  # noqa: E402


def hits(text, path="a.html"):
    return [(h.kind, h.detail) for h in t.scan_text(path, text)]


class LineTest(unittest.TestCase):
    def test_third_party_script_without_sri(self):
        got = hits('<script src="https://cdn.example.com/x.js"></script>')
        self.assertIn(("third-party-script", "cdn.example.com"), got)
        self.assertIn(("no-sri", "cdn.example.com"), got)

    def test_third_party_script_with_sri(self):
        got = hits('<script src="//cdn.example.com/x.js" integrity="sha384-abc" crossorigin></script>')
        self.assertIn(("third-party-script", "cdn.example.com"), got)
        self.assertNotIn("no-sri", [k for k, _ in got])

    def test_unquoted_src(self):
        for src in ("https://cdn.example.com/x.js", "//cdn.example.com/x.js"):
            self.assertEqual(hits(f"<script async src={src}></script>"),
                             [("third-party-script", "cdn.example.com"), ("no-sri", "cdn.example.com")])
        self.assertEqual(hits("<script src=/js/app.js></script><script src=//localhost></script>"), [])

    def test_local_and_relative_scripts_ignored(self):
        self.assertEqual(hits('<script src="/js/app.js"></script>'), [])
        self.assertEqual(hits('<script src="http://localhost:8080/x.js"></script>'), [])

    def test_tracker_detected(self):
        got = hits('<script async src="https://www.googletagmanager.com/gtag/js?id=G-1"></script>')
        self.assertIn(("tracker", "Google Analytics/Tag Manager"), got)
        self.assertIn(("tracker", "Meta Pixel/SDK"), hits("fbq('track', 'Purchase');", "a.js"))

    def test_dynamic_script(self):
        self.assertIn(("third-party-script", "dynamic script load"), hits("const s = document.createElement('script');", "a.js"))

    def test_cookie_storage_fingerprint(self):
        self.assertEqual(hits("document.cookie = 'a=b';", "a.js"), [("cookie-write", "document.cookie =")])
        self.assertIn("cookie-write", [k for k, _ in hits("ResponseCookie.from(\"s\", v)", "A.java")])
        self.assertEqual(hits("localStorage.setItem('k', v)", "a.js"), [("client-storage", "localStorage.setItem")])
        self.assertEqual(hits("c.toDataURL()", "a.js"), [("fingerprinting", "toDataURL")])

    def test_good_signals(self):
        self.assertIn("gpc-signal", [k for k, _ in hits("if (navigator.globalPrivacyControl) {}", "a.js")])
        self.assertIn("consent-check", [k for k, _ in hits("window.__tcfapi('getTCData', 2, cb)", "a.js")])

    def test_more_cookie_apis(self):
        for line, path in (("http.SetCookie(w, c)", "a.go"), ("cookies().set('a', 'b')", "a.ts"),
                           ("res.setHeader('set-cookie', v)", "a.js")):
            self.assertIn("cookie-write", [k for k, _ in hits(line, path)], line)

    def test_multiline_script_tag(self):
        got = t.scan_text("a.html", '<p>x</p>\n<script\n  async\n  src="https://cdn.x.com/a.js">\n</script>')
        self.assertEqual([(h.line, h.kind) for h in got], [(2, "third-party-script"), (2, "no-sri")])

    def test_unclosed_script_tags_are_linear(self):
        # Compare growth, not wall-clock time (a fixed limit failed on busy machines): four times
        # the input takes about 4x as long when the scan is linear, about 16x when it is quadratic.
        # Time scan_scripts alone: the other scanners in scan_text are linear and would hide it.
        import time

        def cost(n):
            best = float("inf")
            for _ in range(3):
                start = time.perf_counter()
                self.assertEqual(list(t.scan_scripts("a.html", "<script " * n)), [])
                best = min(best, time.perf_counter() - start)
            return best

        small, big = cost(12_500), cost(50_000)
        self.assertLess(big, 8 * small + 0.05)

    def test_many_script_tags_stay_fast_with_right_lines(self):
        # Line numbers were counted from the file's start per tag: 24 s for a 1.8 MB file.
        import time
        start = time.monotonic()
        tags = list(t.scan_scripts("a.html", '<script src="//a.example/x.js"></script>\n' * 40_000))
        self.assertLess(time.monotonic() - start, 8)
        self.assertEqual((len(tags), tags[0].line, tags[-1].line), (80_000, 1, 40_000))

    def test_plain_code_no_hits(self):
        self.assertEqual(hits("const total = items.reduce((a, b) => a + b, 0);", "a.js"), [])


class FileTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        r = self.tmp.name
        os.makedirs(os.path.join(r, "node_modules"))
        files = {
            "index.html": '<script src="https://cdn.x.com/a.js"></script>\n',
            "lib.min.js": "fbq('init')\n",
            "notes.md": "fbq('init')\n",
            os.path.join("node_modules", "m.js"): "fbq('init')\n",
        }
        for name, body in files.items():
            with open(os.path.join(r, name), "w") as f:
                f.write(body)
        with open(os.path.join(r, "bin.js"), "wb") as f:
            f.write(b"\0fbq('init')")
        self.root = r

    def tearDown(self):
        self.tmp.cleanup()

    def run_main(self, *args, stdin=None):
        out, err = io.StringIO(), io.StringIO()
        old = sys.stdin
        if stdin is not None:
            sys.stdin = io.StringIO(stdin)
        try:
            with redirect_stdout(out), redirect_stderr(err):
                rc = t.main(list(args))
        finally:
            sys.stdin = old
        return rc, out.getvalue(), err.getvalue()

    def test_walk_scans_only_source_files(self):
        rc, out, err = self.run_main(self.root)
        self.assertEqual(rc, 0)
        self.assertEqual(len(out.strip().splitlines()), 2, out)  # third-party-script + no-sri
        self.assertIn("index.html", out)
        self.assertIn("# 2 lead(s)", err)

    def test_json_from_stdin(self):
        rc, out, _ = self.run_main("--json", "--files-from", "-", stdin=os.path.join(self.root, "index.html") + "\n")
        kinds = [json.loads(l)["kind"] for l in out.strip().splitlines()]
        self.assertEqual(kinds, ["third-party-script", "no-sri"])

    @unittest.skipUnless(hasattr(os, "mkfifo"), "needs FIFOs")
    def test_fifo_skipped(self):
        os.mkfifo(os.path.join(self.root, "pipe.js"))
        self.assertEqual(self.run_main(self.root)[0], 0)

    def test_oversized_file_skipped(self):
        big = os.path.join(self.root, "big.js")
        with open(big, "w") as f:
            f.write("fbq('init')\n" + "x" * t.MAX_FILE_BYTES)
        self.assertEqual(self.run_main(big)[1], "")

    def test_files_from_a_file_and_default_dir(self):
        listing = os.path.join(self.root, "list.txt")
        with open(listing, "w") as f:
            f.write(os.path.join(self.root, "index.html") + "\n")
        self.assertIn("index.html", self.run_main("--files-from", listing)[1])
        old = os.getcwd()
        os.chdir(self.root)
        try:
            self.assertIn("index.html", self.run_main()[1])
        finally:
            os.chdir(old)

    def test_empty_files_from_scans_nothing(self):
        old = os.getcwd()
        os.chdir(self.root)
        try:
            rc, out, err = self.run_main("--files-from", "-", stdin="")
        finally:
            os.chdir(old)
        self.assertEqual((rc, out), (0, ""))
        self.assertIn("# 0 lead(s)", err)

    def test_overlapping_roots_scanned_once(self):
        page = os.path.join(self.root, "index.html")
        out = self.run_main(self.root, page, page)[1]
        self.assertEqual(len(out.strip().splitlines()), 2, out)

    def test_a_missing_path_is_an_error_when_named_and_a_note_when_listed(self):
        nope = os.path.join(self.root, "nope.js")
        rc, out, err = self.run_main(nope)
        self.assertEqual((rc, out), (2, ""))
        self.assertIn("nope.js: not found\n", err)
        rc, _, err = self.run_main("--files-from", "-", stdin=nope + "\n")
        self.assertEqual(rc, 0)
        self.assertIn("nope.js: not found (deleted?)", err)

    def test_what_cannot_be_read_is_named(self):
        with open(os.path.join(self.root, "big.js"), "w") as f:
            f.write("x" * (t.MAX_FILE_BYTES + 1))
        err = self.run_main(self.root)[2]
        self.assertIn("big.js: larger than 2 MB", err)
        self.assertIn("bin.js: binary or UTF-16", err)
        self.assertIn("# 2 path(s) not scanned", err)

    def test_razor_astro_and_module_typescript_files_are_scanned(self):
        names = ["_Layout.cshtml", "App.razor", "page.astro", "a.mts", "b.cts"]
        for name in names:
            with open(os.path.join(self.root, name), "w") as f:
                f.write("const s = '<script src=\"https://www.googletagmanager.com/gtm.js\"></script>';\n")
        out = self.run_main(self.root)[1]
        for name in names:
            self.assertIn(f"{name}:1: tracker: Google Analytics/Tag Manager", out)


if __name__ == "__main__":
    unittest.main()
