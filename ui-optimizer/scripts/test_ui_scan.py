"""Unit tests for ui_scan.py. Run: python3 -I -m unittest discover -s <this dir> -p 'test_*.py'"""
import io
import json
import os
import struct
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ui_scan as u  # noqa: E402


def kinds(text, path="a.html"):
    return [h.kind for h in u.scan_text(path, text)]


def png(w, h):
    return b"\x89PNG\r\n\x1a\n" + b"\x00\x00\x00\rIHDR" + struct.pack(">II", w, h) + b"\x00" * 8


def jpeg(w, h):
    app0 = b"\xff\xe0" + struct.pack(">H", 16) + b"JFIF\x00" + b"\x00" * 9
    sof = b"\xff\xc0" + struct.pack(">H", 17) + b"\x08" + struct.pack(">HH", h, w) + b"\x00" * 10
    return b"\xff\xd8" + b"\xff" + app0 + sof


class MarkupTest(unittest.TestCase):
    def test_clean_markup_has_no_leads(self):
        html = ('<img src="a.avif" width="800" height="600" loading="lazy" alt="">'
                '<img src="h.avif" :width="w" [height]="h" loading="eager" fetchpriority="high" alt="">'
                '<iframe src="/v" loading="lazy"></iframe><script src="/a.js" defer></script>'
                '<script src="/b.js" async></script><script type="module" src="/c.js"></script><script>x()</script>')
        self.assertEqual(kinds(html), [])

    def test_each_markup_defect(self):
        self.assertEqual(kinds('<img src="a.png" loading="lazy">'), ["img-no-size"])
        self.assertEqual(kinds('<img src="a.png" width="1" height="1">'), ["img-loading-unset"])
        self.assertEqual(kinds('<img src="a" width=1 height=1 loading="lazy" fetchpriority="high">'), ["lazy-and-high"])
        self.assertEqual(kinds('<iframe src="/v"></iframe>'), ["iframe-eager"])
        self.assertEqual(kinds('<script src="/a.js"></script>'), ["script-blocking"])

    def test_line_numbers_and_jsx(self):
        hits = u.scan_text("C.tsx", "const a = 1;\n\n<img src={x} width={1} height={2} />")
        self.assertEqual([(h.line, h.kind) for h in hits], [(3, "img-loading-unset")])

    def test_framework_components_and_tricky_attributes(self):
        self.assertEqual(kinds('<Script src="/a.js" strategy="afterInteractive" />', "p.tsx"), [])
        self.assertEqual(kinds('<SCRIPT src="/a.js"></SCRIPT>', "p.html"), ["script-blocking"])
        self.assertEqual(kinds('<img onLoad={() => f()} width={1} height={1} loading="lazy" />', "c.jsx"), [])
        self.assertEqual(kinds('<img alt="a > b" width="1" height="1" loading="lazy">'), [])
        self.assertEqual(kinds('<img @load="onLoad width" src=a loading=lazy height=1>', "c.vue"), ["img-no-size"])
        self.assertEqual(kinds('<img (load)="x width" src=a loading=lazy height=1>'), ["img-no-size"])
        self.assertEqual(kinds('<img src=a width=1 height=1 loading=lazy fetchpriority=high/>'), ["lazy-and-high"])

    def test_many_hits_in_a_big_file_stay_fast_with_right_lines(self):
        # Line numbers were counted from the file's start per hit: 40 s for this 1.6 MB file.
        import time
        start = time.monotonic()
        hits = u.scan_markup("a.html", '<img src=a.png width=1 height=1>\n' * 50_000)
        self.assertLess(time.monotonic() - start, 8)
        self.assertEqual((len(hits), hits[0].line, hits[-1].line), (50_000, 1, 50_000))

    def test_unclosed_tags_are_linear(self):
        # Compare growth in CPU time (a busy machine changes wall-clock time): 4x the input is about 4x the
        # time when linear, 16x when quadratic.
        import time

        def cost(unit, n):
            best = float("inf")
            for _ in range(3):
                start = time.process_time()
                u.scan_markup("a.html", unit * n)
                best = min(best, time.process_time() - start)
            return best

        for unit in ("<img ", '<img ">" ', "<img ;base64,"):
            with self.subTest(unit=unit):
                self.assertLess(cost(unit, 4_000), 8 * cost(unit, 1_000) + 0.02)

    def test_an_embedded_image_does_not_hide_its_tag(self):
        data = "data:image/png;base64," + "iVBORw0KGgo/+" * 2000 + "=="
        for path, tag in (("a.html", f'<img src="{data}">'), ("a.html", f"<img src='{data}' alt='>'>"),
                          ("a.html", f"<img src={data} alt=x>"), ("c.tsx", f"<img src={{`{data}`}} />"),
                          ("a.html", f'<img style="background:url({data})" src=a.png>')):
            with self.subTest(tag=tag.replace(data, "…")):
                skipped = []
                hits = u.scan_text(path, f"<p>\n{tag}\n<img src=b.png loading=lazy>", skipped)
                self.assertEqual([(h.line, h.kind) for h in hits],
                                 [(2, "img-no-size"), (2, "img-loading-unset"), (3, "img-no-size")])
                self.assertEqual(skipped, [])
        sized = f'<img src="{data}" width=1 height=1 loading=lazy>'  # what follows the image is still read
        self.assertEqual(kinds(sized), [])

    def test_a_long_component_is_not_an_unread_tag(self):
        skipped = []
        u.scan_text("c.tsx", '<Script x="' + "x" * 5000 + '" />\n<img x="' + "x" * 5000 + '" />', skipped)
        self.assertEqual([path for path, _ in skipped], ["c.tsx:2"])

    def test_a_tag_with_an_unpaired_quote_or_brace_is_named_for_what_it_is(self):
        # In a short file and in one that goes on past the limit: neither tag is too long.
        for tag in ("<img alt=it's src=a.png>", "<img width={w src=a.png>"):
            for after in ("", "<p>text</p>\n" * 500):
                with self.subTest(tag=tag, after=bool(after)):
                    skipped = []
                    self.assertEqual(u.scan_text("a.tsx", f"<p>\n{tag}\n{after}", skipped), [])
                    self.assertEqual(skipped, [("a.tsx:2", "tag could not be read")])

    def test_a_tag_inside_an_attribute_is_not_a_tag(self):
        self.assertEqual(kinds('<iframe loading="lazy" srcdoc="<img src=a>"></iframe><img src=a loading=lazy>'),
                         ["img-no-size"])

    def test_markup_not_scanned_in_plain_scripts(self):
        self.assertEqual(kinds('const s = "<img src=a>";', "a.js"), [])


class StyleAndScriptTest(unittest.TestCase):
    def test_css(self):
        css = '@import "x.css";\n@font-face { font-family: A; src: url(a.woff2); }\n' \
              '@font-face { font-family: B; font-display: swap; }'
        self.assertEqual(kinds(css, "s.css"), ["css-import", "font-display"])

    def test_unclosed_font_faces_are_linear(self):
        # CPU time for 4x the input: about 4x when linear, 16x when quadratic.
        import time

        def cost(n):
            best = float("inf")
            for _ in range(3):
                start = time.process_time()
                u.scan_text("a.css", "@font-face {" * n)
                best = min(best, time.process_time() - start)
            return best

        self.assertLess(cost(4_000), 8 * cost(1_000) + 0.02)
        css = "@font-face { font-family: A;\n@font-face { font-family: B; }"  # the closed one is still read
        self.assertEqual([(h.line, h.kind) for h in u.scan_text("a.css", css)], [(2, "font-display")])

    def test_preprocessor_imports_are_build_time(self):
        scss = '@import "variables";\n@import url("https://fonts.example/a.css");\n@import "vendor/reset.css";\n@use "x";'
        self.assertEqual([h.line for h in u.scan_text("s.scss", scss)], [2, 3])
        self.assertEqual(kinds('@import "mixins";', "s.less"), [])

    def test_inline_style_in_html_only_checks_fonts(self):
        html = '<style>@import "x.css"; @font-face { font-family: A; }</style>'
        self.assertEqual(kinds(html, "i.html"), ["font-display"])

    def test_a_lead_names_the_import_line_not_the_blank_lines_above(self):
        for path, line in (("a.css", '@import "x.css";'), ("a.scss", '@import "x.css";'),
                           ("a.mts", "import _ from 'lodash';")):
            with self.subTest(path=path):
                self.assertEqual([h.line for h in u.scan_text(path, "/* c */\n\n\n\n  " + line + "\n")], [5])

    def test_whole_library_imports(self):
        js = ("import _ from 'lodash';\nimport * as fns from \"date-fns\";\nimport { map } from 'lodash-es';\n"
              "import debounce from 'lodash/debounce';\nconst m = require('moment');")
        hits = u.scan_text("a.ts", js)
        self.assertEqual([(h.line, h.kind) for h in hits], [(1, "whole-library"), (2, "whole-library"), (5, "whole-library")])
        self.assertIn("moment", hits[2].detail)


class ImageTest(unittest.TestCase):
    def test_sizes_from_headers(self):
        self.assertEqual(u.image_size(png(3000, 200)), (3000, 200))
        self.assertEqual(u.image_size(b"GIF89a" + struct.pack("<HH", 640, 480)), (640, 480))
        self.assertEqual(u.image_size(jpeg(4032, 3024)), (4032, 3024))
        vp8x = b"RIFF\x00\x00\x00\x00WEBPVP8X" + b"\x00" * 8 + (2999).to_bytes(3, "little") + (99).to_bytes(3, "little")
        self.assertEqual(u.image_size(vp8x), (3000, 100))
        bits = (1023) | (511 << 14)
        vp8l = b"RIFF\x00\x00\x00\x00WEBPVP8L" + b"\x00" * 5 + bits.to_bytes(4, "little") + b"\x00" * 5
        self.assertEqual(u.image_size(vp8l), (1024, 512))
        vp8 = b"RIFF\x00\x00\x00\x00WEBPVP8 " + b"\x00" * 10 + struct.pack("<HH", 800, 600)
        self.assertEqual(u.image_size(vp8), (800, 600))
        avif = b"\x00\x00\x00\x1cftypavif" + b"\x00" * 20 + b"\x00\x00\x00\x14ispe\x00\x00\x00\x00" + struct.pack(">II", 5000, 4000)
        self.assertEqual(u.image_size(avif), (5000, 4000))

    def test_unknown_or_truncated(self):
        self.assertIsNone(u.image_size(b"not an image"))
        self.assertIsNone(u.image_size(b"\xff\xd8\xff\xe0\x00"))
        self.assertIsNone(u.image_size(b"RIFF\x00\x00\x00\x00WEBPXXXX" + b"\x00" * 20))
        # JPEG with padding bytes and a restart marker before the frame header.
        self.assertEqual(u.image_size(b"\xff\xd8\x00\xff\xff\xd0" + jpeg(10, 20)[2:]), (10, 20))

    def test_scan_image_limits(self):
        hits = u.scan_image("big.gif", 300 * 1024, b"GIF89a" + struct.pack("<HH", 3000, 10), 200, 50, 2560)
        self.assertEqual([h.kind for h in hits], ["image-heavy", "gif-animation", "image-dimensions"])
        self.assertEqual([h.kind for h in u.scan_image("i.svg", 60 * 1024, b"<svg", 200, 50, 2560)], ["image-heavy"])
        self.assertEqual(u.scan_image("ok.png", 10 * 1024, png(800, 600), 200, 50, 2560), [])


class PathsAndCliTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.cwd = os.getcwd()
        os.chdir(self.tmp.name)
        self.addCleanup(os.chdir, self.cwd)
        os.makedirs("src/__tests__")
        os.makedirs("node_modules/x")
        with open("src/index.html", "w") as f:
            f.write('<script src="/a.js"></script>')
        with open("src/__tests__/a.html", "w") as f:
            f.write('<script src="/a.js"></script>')
        with open("node_modules/x/b.html", "w") as f:
            f.write('<script src="/a.js"></script>')
        with open("src/hero.png", "wb") as f:
            f.write(png(4000, 3000) + b"\x00" * (250 * 1024))
        with open("src/notes.txt", "w") as f:
            f.write("<script src=x>")
        os.symlink("src/index.html", "link.html")
        os.mkfifo("pipe.html") if hasattr(os, "mkfifo") else None

    def test_scan_paths_skips_tests_vendor_and_specials(self):
        hits = u.scan_paths(["."])
        got = sorted((h.path, h.kind) for h in hits)
        self.assertIn((os.path.join("src", "index.html"), "script-blocking"), got)
        self.assertIn((os.path.join("src", "hero.png"), "image-heavy"), got)
        self.assertIn((os.path.join("src", "hero.png"), "image-dimensions"), got)
        self.assertFalse(any("__tests__" in p or "node_modules" in p or "pipe" in p or "link" in p for p, _ in got))

    @unittest.skipIf(not hasattr(os, "geteuid") or os.geteuid() == 0, "needs a non-root POSIX user")
    def test_unreadable_file_is_skipped_not_fatal(self):
        os.chmod("src/hero.png", 0)
        self.addCleanup(os.chmod, "src/hero.png", 0o600)
        got = [(h.path, h.kind) for h in u.scan_paths(["src"])]
        self.assertIn((os.path.join("src", "index.html"), "script-blocking"), got)
        self.assertFalse(any("hero" in p for p, _ in got))

    def test_only_folders_below_the_root_make_a_test(self):
        app = os.path.join(self.tmp.name, "test", "app")
        for folder in ("tests", "sub"):
            os.makedirs(os.path.join(app, folder))
            with open(os.path.join(app, folder, "x.html"), "w") as f:
                f.write('<script src="/a.js"></script>')
        os.chdir("src")
        for root in (app, os.path.join("..", "test", "app")):
            hits = u.scan_paths([root, os.path.join(root, "sub", "x.html")])  # overlapping: one lead
            self.assertEqual([h.path for h in hits], [os.path.join("..", "test", "app", "sub", "x.html")], root)
            self.assertEqual(len(u.scan_paths([os.path.join(root, "sub", "x.html")])), 1)  # a file on its own
        os.chdir("..")
        self.assertEqual(u.scan_paths(["src/__tests__/a.html", "test/app/sub/x.html"]), [])  # as git lists them

    def test_what_cannot_be_read_is_named(self):
        with open("src/big.css", "w") as f:
            f.write("x" * (u.MAX_FILE_BYTES + 1))
        with open("src/wide.html", "w", encoding="utf-16") as f:
            f.write("<script src=/a.js></script>")
        os.symlink("hero.png", "src/link.png")
        code, _, err = self.run_all(["src"])
        self.assertEqual(code, 0)
        for text in ("big.css: larger than 2 MB", "wide.html: binary or UTF-16", "link.png: not a regular file",
                     "# 3 path(s) not scanned"):
            self.assertIn(text, err)

    def test_a_missing_path_is_an_error_when_named_and_a_note_when_listed(self):
        code, out, err = self.run_all(["src/index.html", "nope"])
        self.assertEqual(code, 2)
        self.assertIn("script-blocking", out)
        self.assertIn("nope: not found\n", err)
        self.assertEqual(self.run_all(["nope"])[0], 2)
        code, _, err = self.run_all(["--files-from", "-"], stdin="gone.html\nsrc/index.html\n")
        self.assertEqual(code, 0)
        self.assertIn("gone.html: not found (deleted?)", err)

    def test_single_file_and_missing_file(self):
        self.assertEqual([h.kind for h in u.scan_paths(["src/index.html"])], ["script-blocking"])
        self.assertEqual(u.scan_paths(["does-not-exist.html"]), [])

    def run_main(self, argv, stdin=None):
        return self.run_all(argv, stdin)[:2]

    def run_all(self, argv, stdin=None):
        out, err = io.StringIO(), io.StringIO()
        old = sys.stdin
        if stdin is not None:
            sys.stdin = io.StringIO(stdin)
        try:
            with redirect_stdout(out), redirect_stderr(err):
                code = u.main(argv)
        finally:
            sys.stdin = old
        return code, out.getvalue(), err.getvalue()

    def test_cli_text_json_and_files_from(self):
        code, out = self.run_main(["src"])
        self.assertEqual(code, 0)
        self.assertIn("script-blocking", out)
        self.assertIn("ui_scan: image-dimensions 1, image-heavy 1, script-blocking 1", out)
        code, out = self.run_main(["--json", "src/index.html"])
        self.assertEqual(json.loads(out)[0]["kind"], "script-blocking")
        code, out = self.run_main(["--files-from", "-"], stdin="src/index.html\n\ngone.html\n")
        self.assertIn("script-blocking", out)
        code, out = self.run_main(["--files-from", "-"], stdin="gone.html\n")
        self.assertIn("no existing files", out)
        with open("list.txt", "w") as f:
            f.write("src/notes.txt\n")
        code, out = self.run_main(["--files-from", "list.txt"])
        self.assertIn("no leads", out)


if __name__ == "__main__":
    unittest.main()
