"""The same cases against the four lead scanners, which share their file handling by copy.

scan_sensitive.py, scan_trackers.py, scan_a11y.py and ui_scan.py each carry their own folder list, walk,
size check and --files-from reader (`python3 -I` drops the script's folder from the import path, so there
is no shared module). These tests run each one the way its skill does and keep the copies in line.
"""
import importlib.util
import os
import pathlib
import subprocess
import sys
import tempfile
import unittest

SKILLS = pathlib.Path(__file__).resolve().parents[2]
SCANNERS = [SKILLS / path for path in ("compliance-check/scripts/scan_sensitive.py",
                                       "digital-regulation-check/scripts/scan_trackers.py",
                                       "ada-compatibility/scripts/scan_a11y.py", "ui-optimizer/scripts/ui_scan.py")]
# One lead or more for every scanner.
PAGE = '<p>4539148803436467</p><img src=a.png><script src="https://cdn.example.com/x.js"></script>\n'


@unittest.skipUnless(all(path.is_file() for path in SCANNERS), "needs the four skills side by side")
class ScannerFamilyTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = pathlib.Path(tmp.name).resolve()

    def write(self, path, data=PAGE.encode()):
        full = os.path.join(os.fsencode(self.root), os.fsencode(path))
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "wb") as handle:
            handle.write(data)

    def run_scanner(self, script, *args, cwd=None, stdin=b""):
        """(exit status, the paths with leads, stderr)."""
        done = subprocess.run([sys.executable, "-I", str(script), *map(str, args)], cwd=cwd or self.root,
                              input=stdin, capture_output=True, timeout=60)
        out = done.stdout.decode()
        self.assertNotIn("Traceback", done.stderr.decode())
        leads = [line.split(":")[0] for line in out.splitlines() if not line.startswith("ui_scan: ")]
        return done.returncode, leads, done.stderr.decode()

    def git(self, *args):
        return subprocess.run(["git", "-C", str(self.root), "-c", "user.name=t", "-c", "user.email=t@example.invalid",
                               "-c", "commit.gpgsign=false", *args], check=True, capture_output=True).stdout

    def test_the_documented_diff_command(self):
        # Names that git quotes are read, and a file the diff deletes is a note that fails nothing.
        self.write("deleted.html")
        self.git("init", "-q")
        self.git("add", "-A")
        self.git("commit", "-qm", "one")
        os.remove(self.root / "deleted.html")
        for name in ("plain.html", "café.html", 'quo"te.html', "tab\there.html", "x y.html"):
            self.write(name)
        self.git("add", "-A")
        self.git("commit", "-qm", "two")
        listed = self.git("diff", "--no-renames", "--name-only", "HEAD~1...HEAD")
        self.assertIn(b"caf\\303\\251.html", listed)
        for script in SCANNERS:
            with self.subTest(scanner=script.name):
                code, leads, err = self.run_scanner(script, "--files-from", "-", stdin=listed)
                self.assertEqual(code, 0)
                self.assertEqual(set(leads), {"plain.html", "café.html", 'quo"te.html', "tab\there.html", "x y.html"})
                self.assertIn("# not scanned: deleted.html: not found (deleted?)", err)
                self.assertIn("# 1 path(s) not scanned", err)

    def test_a_missing_path_on_the_command_line(self):
        self.write("page.html")
        for script in SCANNERS:
            with self.subTest(scanner=script.name):
                code, leads, err = self.run_scanner(script, "no-such-folder")
                self.assertEqual((code, leads), (2, []))
                self.assertIn("# not scanned: no-such-folder: not found", err)
                code, leads, _ = self.run_scanner(script, "no-such-folder", "page.html")
                self.assertEqual((code, set(leads)), (2, {"page.html"}))

    def test_files_that_cannot_be_read_are_named(self):
        self.write("big.html", PAGE.encode() + b"x" * (2 * 1024 * 1024))
        self.write("wide.html", PAGE.encode("utf-16"))
        os.symlink("big.html", self.root / "link.html")
        for script in SCANNERS:
            with self.subTest(scanner=script.name):
                code, leads, err = self.run_scanner(script, ".")
                self.assertEqual((code, leads), (0, []))
                self.assertIn("big.html: larger than 2 MB", err)
                self.assertIn("wide.html: binary or UTF-16", err)
                self.assertIn("link.html: not a regular file", err)
                self.assertIn("# 3 path(s) not scanned", err)

    @unittest.skipIf(not hasattr(os, "geteuid") or os.geteuid() == 0, "needs a non-root POSIX user")
    def test_a_folder_that_cannot_be_read_is_named(self):
        self.write("web/page.html")
        self.write("web/closed/page.html")
        closed = self.root / "web" / "closed"
        os.chmod(closed, 0)
        try:
            for script in SCANNERS:
                with self.subTest(scanner=script.name):
                    code, leads, err = self.run_scanner(script, "web")
                    self.assertEqual((code, set(leads)), (0, {"web/page.html"}))
                    self.assertRegex(err, r"# not scanned: \S*web/closed: unreadable folder")
        finally:
            os.chmod(closed, 0o700)

    def test_many_files_that_cannot_be_read_are_counted_not_all_named(self):
        for n in range(300):
            self.write(f"many/b{n}.html", b"\0")
        self.write("many/big.html", PAGE.encode() + b"x" * (2 * 1024 * 1024))
        self.write("many/page.html")
        for script in SCANNERS:
            with self.subTest(scanner=script.name):
                code, leads, err = self.run_scanner(script, "many")
                self.assertEqual((code, set(leads)), (0, {"many/page.html"}))
                self.assertEqual(err.count("# not scanned: "), 50)
                self.assertIn("many/big.html: larger than 2 MB", err)  # one of a kind isn't lost in the crowd
                self.assertIn("# and 251 more, not named here", err)
                self.assertIn("# 301 path(s) not scanned: 300 binary or UTF-16, 1 larger than 2 MB\n", err)

    def test_a_file_of_a_type_that_is_not_read(self):
        # Asked for by name, so silence would read as a clean result.
        self.write("web/export.csv.gz")
        self.write("web/page.html")
        for script in SCANNERS:
            with self.subTest(scanner=script.name):
                for args in (["web/export.csv.gz", "web"], ["web", "web/export.csv.gz"]):
                    code, leads, err = self.run_scanner(script, *args)
                    self.assertEqual((code, set(leads)), (0, {"web/page.html"}))
                    self.assertIn("# not scanned: web/export.csv.gz: file type not read", err)
                    self.assertIn("# 1 path(s) not scanned", err)
                self.assertNotIn("not scanned", self.run_scanner(script, "web")[2])  # a folder walk leaves it out
                # In a diff's list it is an exception only for the scanner that reads every type.
                err = self.run_scanner(script, "--files-from", "-", stdin=b"web/export.csv.gz\nweb/page.html\n")[2]
                self.assertEqual("export.csv.gz: file type not read" in err, script.name == "scan_sensitive.py")

    def test_a_test_file_asked_for_by_name(self):
        self.write("src/__tests__/a.html")
        self.write("src/b.test.html")
        for script in SCANNERS[2:]:  # the two that leave test files out
            with self.subTest(scanner=script.name):
                code, leads, err = self.run_scanner(script, "src/__tests__/a.html", "src/b.test.html")
                self.assertEqual((code, leads), (0, []))
                self.assertIn("# not scanned: src/__tests__/a.html: test file", err)
                self.assertIn("# not scanned: src/b.test.html: test file", err)

    def test_a_tag_too_long_to_read_is_named(self):
        long = b"x" * 5000
        self.write("web/page.html", b'<p>\n<script src="https://cdn.example.com/x.js" data-x="' + long + b'"></script>\n')
        self.write("web/end.html", b"<p>\n<script " + b"x" * 100)  # the file ends first: no long tag
        self.write("web/edge.html", b'<script src="/x.js" defer data-x="' + b"x" * 4000 + b'"></script>\n' + long)
        for script in SCANNERS[1:]:
            with self.subTest(scanner=script.name):
                err = self.run_scanner(script, "web")[2]
                self.assertIn("# not scanned: web/page.html:2: tag longer than 4,096 characters", err)
                self.assertIn("# 1 path(s) not scanned: 1 tag longer than 4,096 characters\n", err)

    @unittest.skipUnless(sys.platform.startswith("linux"), "needs a file system that takes any bytes in a name")
    def test_a_file_name_that_is_not_utf_8(self):
        self.write(b"a\xff.html")
        self.write("b.html")
        for script in SCANNERS:
            with self.subTest(scanner=script.name):
                for args, stdin in ((["."], b""), (["--files-from", "-"], b"a\xff.html\nb.html\n")):
                    code, leads, _ = self.run_scanner(script, *args, stdin=stdin)
                    self.assertEqual(code, 0)
                    self.assertEqual({os.path.basename(p) for p in leads}, {"a\\udcff.html", "b.html"})

    def test_overlapping_roots_are_scanned_once(self):
        self.write("web/page.html")
        for script in SCANNERS:
            with self.subTest(scanner=script.name):
                once = self.run_scanner(script, "web")[1]
                self.assertTrue(once)
                self.assertEqual(self.run_scanner(script, "web", "web/page.html", self.root / "web")[1], once)

    def test_a_parent_folder_named_test_hides_nothing(self):
        self.write("test/app/page.html")
        self.write("elsewhere/x.txt", b"")
        for script in SCANNERS:
            with self.subTest(scanner=script.name):
                for root in (self.root / "test" / "app", "../test/app"):
                    self.assertTrue(self.run_scanner(script, root, cwd=self.root / "elsewhere")[1], root)

    def test_the_folder_and_suffix_lists_are_the_same(self):
        modules = []
        for script in SCANNERS:
            spec = importlib.util.spec_from_file_location(script.stem, script)
            modules.append(importlib.util.module_from_spec(spec))
            spec.loader.exec_module(modules[-1])
        sensitive, trackers, a11y, ui = modules
        for module in (trackers, a11y, ui):
            self.assertEqual(module.SKIP_DIRS, sensitive.SKIP_DIRS)
            self.assertEqual(module.MAX_FILE_BYTES, sensitive.MAX_FILE_BYTES)
        self.assertEqual(set(a11y.MARKUP_SUFFIXES), set(ui.MARKUP))
        self.assertEqual(set(a11y.STYLE_SUFFIXES), set(ui.STYLE))
        self.assertLessEqual(set(a11y.SCRIPT_SUFFIXES), set(ui.SCRIPT))
        self.assertLessEqual(set(a11y.MARKUP_SUFFIXES + a11y.SCRIPT_SUFFIXES), set(trackers.SCAN_SUFFIXES))


if __name__ == "__main__":
    unittest.main()
