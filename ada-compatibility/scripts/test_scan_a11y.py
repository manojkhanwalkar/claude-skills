"""Unit tests for scan_a11y.py. Run: python3 -I -m unittest discover -s <this dir> -p 'test_*.py'"""
import io
import json
import os
import sys
import tempfile
import time
import unittest
from contextlib import redirect_stderr, redirect_stdout

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import scan_a11y as a  # noqa: E402

PAGE = '<!doctype html><html lang="en"><head><title>T</title></head><body>{}</body></html>'


def kinds(body, path="a.html", page=True):
    text = PAGE.format(body) if page else body
    return [h.kind for h in a.scan_text(path, text)]


class MarkupTest(unittest.TestCase):
    def test_clean_page_has_no_leads(self):
        body = ('<h1>T</h1><h2>S</h2><img src="x.png" alt="Logo"><img src="d.png" alt="">'
                '<label for="e">Email</label><input id="e" type="email">'
                '<label>Name <input name="n"></label><input aria-label="Search" type="search">'
                '<input type="hidden" name="csrf"><button>Save</button>'
                '<button aria-label="Close"><svg aria-hidden="true"></svg></button>'
                '<a href="/help">Help</a><a href="/home"><img src="h.png" alt="Home"></a>'
                '<div role="button" tabindex="0" onclick="go()">Go</div>')
        self.assertEqual(kinds(body), [])

    def test_each_defect(self):
        cases = {
            '<img src="x.png">': "img-alt",
            '<input id="q" type="text">': "input-label",
            '<select name="s"></select>': "input-label",
            '<button><svg></svg></button>': "button-name",
            '<a href="/x"><i class="icon"></i></a>': "link-name",
            '<input type="text" aria-label="q" tabindex="3">': "positive-tabindex",
            '<div onclick="go()">Go</div>': "click-no-key",
            '<span @click="go">Go</span>': "click-no-key",
            '<a href="#" onclick="go()">Go</a>': "anchor-no-href",
            '<a onClick={go}>Go</a>': "anchor-no-href",
            '<button aria-hidden="true">X</button>': "aria-hidden-focus",
            '<video src="v.mp4" autoplay></video>': "autoplay",
            '<h1>A</h1><h3>B</h3>': "heading-skip",
            '<input type="password" aria-label="p" onpaste="return false">': "paste-blocked",
        }
        for body, kind in cases.items():
            self.assertIn(kind, kinds(body), body)

    def test_page_level_defects(self):
        self.assertEqual(kinds("<html><head><title>x</title></head></html>", page=False), ["html-lang"])
        self.assertEqual(kinds('<html lang="en"><head><title> </title></head></html>', page=False), ["page-title"])
        self.assertIn("no-zoom", kinds('<meta name="viewport" content="width=device-width, user-scalable=no">'))
        self.assertIn("no-zoom", kinds('<meta name="viewport" content="width=device-width, maximum-scale=1">'))
        self.assertNotIn("no-zoom", kinds('<meta name="viewport" content="width=device-width, initial-scale=1">'))

    def test_jsx_names_and_labels(self):
        jsx = ('export const F = () => (<form><label htmlFor="z">ZIP</label><input id="z" />'
               '<button onClick={() => save({a: 1 > 0})}>Save</button><img src={logo} alt="" /></form>);')
        self.assertEqual(kinds(jsx, "F.jsx", page=False), [])
        self.assertEqual(kinds('const x = () => <img src={logo} />;', "F.tsx", page=False), ["img-alt"])

    def test_fragments_and_templates_are_not_pages(self):
        self.assertEqual(kinds('<div><img src="a" alt="a"></div>', "part.vue", page=False), [])

    def test_unknown_inner_text_is_not_guessed(self):
        self.assertEqual(kinds("<button>" + "x" * 5000, page=False), [])


class ReviewRegressionTest(unittest.TestCase):
    """Cases from the independent review of the first version."""

    def test_angular_bindings(self):
        self.assertIn("click-no-key", kinds('<div (click)="go()">Go</div>', "a.component.html", page=False))
        self.assertIn("anchor-no-href", kinds('<a (click)="go()">Go</a>', "a.component.html", page=False))
        self.assertEqual(kinds('<button [attr.aria-label]="label"><i></i></button>', "a.component.html", page=False), [])
        self.assertEqual(kinds('<label [for]="id">X</label><input [id]="id">', "a.component.html", page=False), [])

    def test_components_are_not_html_elements(self):
        jsx = 'const F = () => (<><Button label="Save" onClick={s} /><Input label="Email" /><Select label="C" /></>);'
        self.assertEqual(kinds(jsx, "F.jsx", page=False), [])
        self.assertIn("img-alt", kinds('<IMG SRC="x.png">'))  # plain HTML is case-insensitive

    def test_unquoted_and_bound_label_targets(self):
        self.assertEqual(kinds("<label for=e>E</label><input id=e>"), [])
        self.assertEqual(kinds('<label :for="id">E</label><input :id="id">', "a.vue", page=False), [])

    def test_comments_are_ignored_and_lines_kept(self):
        hits = a.scan_text("a.html", PAGE.format('<!-- <img src="x"> -->\n<!--\n-->\n<img src="y">'))
        self.assertEqual([(h.kind, h.line) for h in hits], [("img-alt", 4)])
        self.assertEqual(kinds("<!-- unclosed <img src=x>", page=False), [])

    def test_bad_viewport_value_does_not_crash(self):
        self.assertEqual(kinds('<meta name="viewport" content="maximum-scale=1..0">'), ["no-zoom"])  # read as 1, like browsers

    def test_border_none_is_not_a_focus_style_and_0px_counts_as_removed(self):
        self.assertEqual(kinds("button:focus { outline: none; border: none; }", "a.css", page=False), ["outline-none"])
        self.assertEqual(kinds("a:focus { outline: 0px }", "a.css", page=False), ["outline-none"])
        self.assertEqual(kinds("a { outline: 0 } a:focus-visible { border-bottom: 2px solid #000; }", "a.css", page=False), [])

    def test_hostile_braces_and_many_labels_stay_linear(self):
        for text, path in (("<a{>" * 20_000, "a.jsx"), ("if (i<n){ x => { y } }\n" * 20_000, "a.js"),
                           ("<label>A</label><input>\n" * 20_000, "a.html"), ("<style>" * 20_000, "a.html")):
            start = time.monotonic()
            a.scan_text(path, text)
            self.assertLess(time.monotonic() - start, 10, path)


class FrameworkBindingTest(unittest.TestCase):
    """Skill review (2026-11-25): bindings, modifiers, render-time content and test files."""

    def test_vue_event_modifiers_still_count_as_clicks(self):
        self.assertIn("click-no-key", kinds('<div @click.stop="go">Go</div>', "a.vue", page=False))
        self.assertIn("anchor-no-href", kinds('<a v-on:click.prevent="go">Go</a>', "a.vue", page=False))

    def test_bound_names_count(self):
        self.assertEqual(kinds('<img v-bind:alt="d" src="x"><button :aria-label="l"></button>', "a.vue", page=False), [])
        self.assertEqual(kinds('<html th:lang="${l}"><head><title>T</title></head></html>', "a.html", page=False), [])
        self.assertEqual(kinds('<label th:for="e">E</label><input th:id="e">'), [])

    def test_render_time_content_is_a_name(self):
        self.assertEqual(kinds('<button th:text="#{save}"></button><a href="/h" th:text="#{help}"></a>'), [])
        self.assertEqual(kinds('<button v-text="label"></button>', "a.vue", page=False), [])
        self.assertEqual(kinds('<button [innerHTML]="label"></button>', "a.component.html", page=False), [])

    def test_button_value_is_not_a_name(self):
        self.assertIn("button-name", kinds('<button value="x"></button>'))

    def test_paste_blocking_in_each_framework(self):
        for body, path in (('<input aria-label="p" @paste.prevent>', "a.vue"),
                           ('<input aria-label="p" (paste)="$event.preventDefault()">', "a.component.html"),
                           ('<input aria-label="p" on:paste|preventDefault>', "a.svelte"),
                           ("el.addEventListener('paste', (e) => e.preventDefault());", "a.js")):
            self.assertIn("paste-blocked", kinds(body, path, page=False), body)

    def test_an_embedded_image_does_not_hide_its_tag(self):
        data = "data:image/png;base64," + "iVBORw0KGgo/+" * 2000 + "=="
        skipped = []
        hits = a.scan_text("a.vue", f'<p>\n<img src="{data}">\n<button><img src="{data}" alt="">\n</button>'
                                    f'<img src={data} alt=x>', skipped)
        self.assertEqual([(h.line, h.kind) for h in hits], [(2, "img-alt"), (3, "button-name")])
        self.assertEqual(skipped, [])

    def test_a_tag_too_long_to_read_is_noted(self):
        long = "x" * 5000
        skipped = []
        text = (f'<Card t="{long}" />\n<img t="{long}" />\n<input onChange={{() => {{ f(1); {long} }}}} aria-label="q" />\n'
                "if (i <n) {}")  # a component, an <img>, a tag cut at its first ">", and no tag at all
        a.scan_text("c.tsx", text, skipped)
        self.assertEqual(skipped, [("c.tsx:2", a.LONG_TAG), ("c.tsx:3", a.LONG_TAG)])

    def test_script_files_are_not_checked_for_a_title(self):
        layout = 'export default function L({ children }) { return <html lang="en"><body>{children}</body></html>; }'
        self.assertEqual(kinds(layout, "app/layout.tsx", page=False), [])

    def test_test_files_are_skipped(self):
        for path in ("src/test/js/pages.test.js", "a.spec.tsx", "web/__tests__/x.html", "tests/page.html"):
            self.assertTrue(a.is_test_path(path), path)
        self.assertFalse(a.is_test_path(os.path.join(os.sep, "home", "test", "app", "index.html")))
        self.assertFalse(a.is_test_path(os.path.join("..", "test", "app", "index.html")))
        self.assertFalse(a.is_test_path("src/contest/index.html"))


class StyleTest(unittest.TestCase):
    def test_outline_removed_without_replacement(self):
        self.assertEqual(kinds("button:focus { outline: none; }", "a.css", page=False), ["outline-none"])

    def test_outline_removed_with_focus_visible_style(self):
        css = "button { outline: 0 } button:focus-visible { outline: 2px solid #005fcc; }"
        self.assertEqual(kinds(css, "a.css", page=False), [])

    def test_style_block_in_html_reports_its_line(self):
        hits = a.scan_text("a.html", PAGE.format("") + "\n<style>\n a { outline: none }\n</style>")
        self.assertEqual([(h.kind, h.line) for h in hits], [("outline-none", 3)])


    def test_style_blocks_are_found_whatever_the_text_before_them(self):
        # "İ".lower() is two characters, so offsets found in a lower-cased copy were wrong.
        page = '<html lang="tr"><title>x</title>\n' + "İ" * 60 + "<STYLE>\na{outline:none}\n</Style>\n"
        hits = a.scan_text("a.html", page + "<style>\n\na{outline:0}</style>")
        self.assertEqual([(h.kind, h.line) for h in hits], [("outline-none", 3), ("outline-none", 7)])


class PerformanceTest(unittest.TestCase):
    def test_many_style_blocks_are_linear(self):
        def cost(n):
            best = float("inf")
            for _ in range(3):
                start = time.process_time()
                self.assertEqual(len(a.scan_text("a.vue", "<style>\na{outline:0}</style>\n" * n)), n)
                best = min(best, time.process_time() - start)
            return best

        self.assertLess(cost(20_000), 8 * cost(5_000) + 0.05)

    def test_large_and_hostile_input_stays_fast(self):
        start = time.monotonic()
        a.scan_text("a.html", "<div " * 100_000)
        a.scan_text("a.html", '<img alt="x">\n' * 50_000)
        a.scan_text("a.jsx", "<a onClick={" + "{" * 50_000)
        self.assertLess(time.monotonic() - start, 15)


class FileTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        r = self.tmp.name
        os.makedirs(os.path.join(r, "node_modules"))
        os.makedirs(os.path.join(r, "test"))
        files = {"index.html": PAGE.format('<img src="x">'), "x.min.js": "<img src=x>", "README.md": "<img src=x>",
                 os.path.join("node_modules", "m.html"): "<img src=x>", "app.js": "const n = 1 < 2;",
                 os.path.join("test", "t.html"): "<img src=x>", "p.test.js": "const s = '<img src=x>';"}
        for name, body in files.items():
            with open(os.path.join(r, name), "w") as f:
                f.write(body)
        with open(os.path.join(r, "bin.html"), "wb") as f:
            f.write(b"\0<img src=x>")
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
                rc = a.main(list(args))
        finally:
            sys.stdin = old
        return rc, out.getvalue(), err.getvalue()

    def test_walk_scans_ui_files_only(self):
        rc, out, err = self.run_main(self.root)
        self.assertEqual(rc, 0)
        self.assertEqual(out.strip().splitlines(), [os.path.join(self.root, "index.html") + ":1: img-alt: <img> without alt (use alt=\"\" if decorative)"])
        self.assertIn("# 1 lead(s)", err)

    def test_json_files_from_and_default_dir(self):
        rc, out, _ = self.run_main("--json", "--files-from", "-", stdin=os.path.join(self.root, "index.html") + "\n")
        self.assertEqual(json.loads(out)["kind"], "img-alt")
        listing = os.path.join(self.root, "list.txt")
        with open(listing, "w") as f:
            f.write(os.path.join(self.root, "index.html") + "\n")
        self.assertIn("img-alt", self.run_main("--files-from", listing)[1])
        old = os.getcwd()
        os.chdir(self.root)
        try:
            self.assertIn("img-alt", self.run_main()[1])
        finally:
            os.chdir(old)

    def test_empty_files_from_scans_nothing(self):
        # A diff with no changed files must not fall back to the whole tree (old leads reported as new).
        old = os.getcwd()
        os.chdir(self.root)  # the default "." would find a lead here
        try:
            rc, out, err = self.run_main("--files-from", "-", stdin="\n")
        finally:
            os.chdir(old)
        self.assertEqual((rc, out), (0, ""))
        self.assertIn("# 0 lead(s)", err)

    @unittest.skipUnless(hasattr(os, "mkfifo"), "needs FIFOs")
    def test_fifo_and_oversized_files_skipped(self):
        os.mkfifo(os.path.join(self.root, "pipe.html"))
        big = os.path.join(self.root, "big.html")
        with open(big, "w") as f:
            f.write("<img src=x>" + "x" * a.MAX_FILE_BYTES)
        self.assertEqual(self.run_main(self.root)[1].count("img-alt"), 1)

    def test_a_missing_path_is_an_error_when_named_and_a_note_when_listed(self):
        nope = os.path.join(self.root, "nope.html")
        rc, out, err = self.run_main(nope)
        self.assertEqual((rc, out), (2, ""))
        self.assertIn("nope.html: not found\n", err)
        rc, _, err = self.run_main("--files-from", "-", stdin=nope + "\n")
        self.assertEqual(rc, 0)
        self.assertIn("nope.html: not found (deleted?)", err)

    def test_what_cannot_be_read_is_named(self):
        with open(os.path.join(self.root, "big.html"), "w") as f:
            f.write("x" * (a.MAX_FILE_BYTES + 1))
        err = self.run_main(self.root)[2]
        self.assertIn("big.html: larger than 2 MB", err)
        self.assertIn("bin.html: binary or UTF-16", err)
        self.assertIn("# 2 path(s) not scanned", err)

    def test_listed_test_files_are_left_out(self):
        old = os.getcwd()
        self.addCleanup(os.chdir, old)
        os.chdir(self.root)
        out = self.run_main("--files-from", "-", stdin="test/t.html\np.test.js\nindex.html\n")[1]
        self.assertEqual([line.split(":")[0] for line in out.splitlines()], ["index.html"])


if __name__ == "__main__":
    unittest.main()
