"""Unit tests for scan_sensitive.py. Run: python3 -I -m unittest discover -s <this dir>"""
import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import scan_sensitive as s  # noqa: E402


def kinds(line, path="src/main/App.java"):
    return [h.kind for h in s.scan_line(path, 1, line)]


class LuhnAndPanTest(unittest.TestCase):
    def test_luhn(self):
        self.assertTrue(s.luhn_ok("4539148803436467"))
        self.assertFalse(s.luhn_ok("4539148803436468"))

    def test_real_looking_pan_with_separators(self):
        self.assertEqual(kinds('x = "4539 1488 0343 6467"'), ["pan"])
        self.assertEqual(kinds('x = "4539-1488-0343-6467"'), ["pan"])

    def test_known_test_pan(self):
        self.assertEqual(kinds('"4111111111111111"'), ["test-pan"])

    def test_maestro_prefixes(self):
        for number in ("6759649826438453", "6304000000000000", "6016607095058664"):
            digits = next(number[:-1] + d for d in "0123456789" if s.luhn_ok(number[:-1] + d))
            self.assertEqual(kinds(f'"{digits}"'), ["pan"], digits)

    def test_card_numbers_of_17_to_19_digits(self):
        for length in (17, 18, 19):
            body = "6212345678901234567"[:length - 1]
            digits = next(body + d for d in "0123456789" if s.luhn_ok(body + d))
            self.assertEqual([h.detail for h in s.scan_line("a", 1, digits)], [f"{length} digits …{digits[-4:]}"])

    def test_non_card_numbers_ignored(self):
        self.assertEqual(kinds("long ts = 1699999999999L;"), [])      # no brand prefix / Luhn
        self.assertEqual(kinds('"0000000000000000"'), [])             # repeated digit
        self.assertEqual(kinds("v = 1.4539148803436467"), [])        # part of a decimal
        self.assertEqual(kinds('"12345678901234567890123"'), [])     # too long

    def test_pan_at_end_of_sentence(self):
        self.assertEqual(kinds('log("Charged card 4539148803436467.")'), ["pan"])

    def test_pan_after_short_number(self):
        self.assertEqual(kinds("exp 12/25 4539148803436467"), ["pan"])
        self.assertEqual(kinds("qty 1 378282246310013"), ["pan"])
        self.assertEqual(kinds("qty 1 4539 1488 0343 6467 2"), ["pan"])

    def test_many_groups_reported_once_each(self):
        self.assertEqual(kinds("4539148803436467 4539148803436467"), ["pan", "pan"])

    def test_pan_never_printed_in_full(self):
        hit = next(s.scan_line("a", 1, "4539148803436467"))
        self.assertNotIn("453914880343", hit.detail)
        self.assertTrue(hit.detail.endswith("6467"))


class SsnTest(unittest.TestCase):
    def test_valid_ssn(self):
        self.assertEqual(kinds('"234-56-7890"'), ["ssn"])

    def test_invalid_ranges_ignored(self):
        for v in ("000-12-3456", "666-12-3456", "912-34-5678", "234-00-5678", "234-56-0000"):
            self.assertEqual(kinds(v), [], v)

    def test_placeholder(self):
        self.assertEqual(kinds('"123-45-6789"'), ["example-ssn"])

    def test_not_part_of_longer_number(self):
        self.assertEqual(kinds("1234-56-78901"), [])


class FieldAndLogTest(unittest.TestCase):
    def test_sad_field(self):
        self.assertIn("sad", kinds("private String cvv;"))
        self.assertIn("sad", kinds("track2_data = x", "a.py"))
        self.assertIn("sad", kinds("String cardCvv;"))
        self.assertIn("sad", kinds("CARD_SECURITY_CODE = 1"))
        for name in ("CVVCode", "CVVNumber", "cardCVVValue", "PINBlock",
                     "PINblock", "cardPINblock", "TRACKdata", "MAGstripe"):  # an acronym, then lower case
            self.assertIn("sad", kinds(f"String {name};"), name)
        self.assertEqual(kinds("int cvvx; Correlation cid; pinCode"), [])

    def test_log_with_sensitive_name(self):
        self.assertEqual(kinds('log.info("ssn {}", user.getSsn());'), ["log-pii"])
        self.assertEqual(kinds('System.out.println(cardNumber);'), ["log-pii"])

    def test_log_without_sensitive_name(self):
        self.assertEqual(kinds('logger.debug("span ok {}", span);'), [])

    def test_pan_beyond_column_10000_found(self):
        self.assertEqual(kinds('{"x":"' + "a" * 20000 + '","card":"4539148803436467"}'), ["pan"])

    def test_underscore_and_kotlin_loggers(self):
        self.assertEqual(kinds('self._logger.info("email %s", email)', "a.py"), ["log-pii"])
        self.assertEqual(kinds("_log.info(email)", "a.py"), ["log-pii"])
        self.assertEqual(kinds('logger.info { "email $email" }', "A.kt"), ["log-pii"])
        self.assertEqual(kinds("catalog.find(email)", "a.py"), [])

    def test_long_underscore_and_space_runs_scan_in_linear_time(self):
        # A separator line of underscores, or a logger name followed by padding, was quadratic.
        import time
        for line in ["_" * 60_000, "log" + " " * 60_000 + "x"]:
            start = time.monotonic()
            self.assertEqual(kinds(line), [])
            self.assertLess(time.monotonic() - start, 5)


class FileWalkTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = self.tmp.name
        os.makedirs(os.path.join(root, "src", "test"))
        os.makedirs(os.path.join(root, "node_modules"))
        with open(os.path.join(root, "src", "App.java"), "w") as f:
            f.write('String s = "234-56-7890";\n')
        with open(os.path.join(root, "src", "test", "AppTest.java"), "w") as f:
            f.write('String s = "234-56-7890";\n')
        with open(os.path.join(root, "node_modules", "x.js"), "w") as f:
            f.write('"234-56-7890"\n')
        with open(os.path.join(root, "blob.dat"), "wb") as f:
            f.write(b"\0" + b"234-56-7890")
        with open(os.path.join(root, "logo.png"), "w") as f:
            f.write("234-56-7890")
        self.root = root

    def tearDown(self):
        self.tmp.cleanup()

    def run_main(self, *args, stdin=None):
        out, err = io.StringIO(), io.StringIO()
        old = sys.stdin
        if stdin is not None:
            sys.stdin = io.StringIO(stdin)
        try:
            with redirect_stdout(out), redirect_stderr(err):
                rc = s.main(list(args))
        finally:
            sys.stdin = old
        return rc, out.getvalue(), err.getvalue()

    def test_walk_skips_vendor_binary_and_tags_tests(self):
        rc, out, err = self.run_main(self.root)
        self.assertEqual(rc, 0)
        lines = out.strip().splitlines()
        self.assertEqual(len(lines), 2, out)
        self.assertTrue(any(l.endswith("[test]") and "AppTest.java" in l for l in lines))
        self.assertTrue(any("App.java" in l and not l.endswith("[test]") for l in lines))
        self.assertIn("# 2 lead(s)", err)

    def test_json_and_files_from_stdin(self):
        path = os.path.join(self.root, "src", "App.java")
        rc, out, _ = self.run_main("--json", "--files-from", "-", stdin=path + "\n\n")
        rec = json.loads(out.strip())
        self.assertEqual(rec["kind"], "ssn")
        self.assertFalse(rec["in_test"])

    @unittest.skipUnless(hasattr(os, "mkfifo"), "needs FIFOs")
    def test_fifo_skipped(self):
        os.mkfifo(os.path.join(self.root, "src", "pipe.js"))
        rc, out, _ = self.run_main(self.root)  # would block forever if the FIFO were opened
        self.assertEqual(rc, 0)

    def test_oversized_file_skipped(self):
        big = os.path.join(self.root, "big.txt")
        with open(big, "w") as f:
            f.write("234-56-7890\n" + "x" * s.MAX_FILE_BYTES)
        self.assertEqual(self.run_main(big)[1], "")

    def test_files_from_a_file_and_default_dir(self):
        listing = os.path.join(self.root, "list.txt")
        with open(listing, "w") as f:
            f.write(os.path.join(self.root, "src", "App.java") + "\n")
        self.assertIn("App.java", self.run_main("--files-from", listing)[1])
        old = os.getcwd()
        os.chdir(self.root)
        try:
            self.assertEqual(len(self.run_main()[1].strip().splitlines()), 2)
        finally:
            os.chdir(old)

    def test_empty_files_from_scans_nothing(self):
        old = os.getcwd()
        os.chdir(self.root)  # the default "." would find two leads here
        try:
            rc, out, err = self.run_main("--files-from", "-", stdin="\n")
        finally:
            os.chdir(old)
        self.assertEqual((rc, out), (0, ""))
        self.assertIn("# 0 lead(s)", err)

    def test_overlapping_roots_scanned_once(self):
        path = os.path.join(self.root, "src", "App.java")
        twice = os.path.join(self.root, "src", ".", "App.java")
        out = self.run_main(path, twice, os.path.join(self.root, "src"))[1]
        self.assertEqual(sum("App.java:" in l for l in out.splitlines()), 1, out)

    @unittest.skipUnless(hasattr(os, "symlink"), "needs symlinks")
    def test_symlink_listed_first_does_not_hide_its_target(self):
        path = os.path.join(self.root, "src", "App.java")
        link = os.path.join(self.root, "link.java")
        os.symlink(path, link)
        out = self.run_main(link, path)[1]
        self.assertIn("App.java:1: ssn", out)

    def test_a_missing_path_is_an_error_when_named_and_a_note_when_listed(self):
        app, nope = os.path.join(self.root, "src", "App.java"), os.path.join(self.root, "nope.txt")
        rc, out, err = self.run_main(nope, app)
        self.assertEqual(rc, 2)
        self.assertIn("App.java:1: ssn", out)  # the rest is still scanned
        self.assertIn(f"# not scanned: {nope}: not found\n# 1 path(s) not scanned", err)
        rc, out, err = self.run_main("--files-from", "-", stdin=f"{nope}\n{app}\n")
        self.assertEqual(rc, 0)
        self.assertIn("App.java:1: ssn", out)
        self.assertIn("not found (deleted?)", err)

    def test_what_cannot_be_read_is_named(self):
        with open(os.path.join(self.root, "dump.sql"), "w") as f:
            f.write("4539148803436467\n" + "x" * s.MAX_FILE_BYTES)
        with open(os.path.join(self.root, "wide.csv"), "w", encoding="utf-16") as f:
            f.write("card\n4539148803436467\n")
        rc, _, err = self.run_main(self.root)
        self.assertEqual(rc, 0)
        self.assertRegex(err, r"dump\.sql: larger than 2 MB")
        self.assertRegex(err, r"wide\.csv: binary or UTF-16")
        self.assertRegex(err, r"blob\.dat: binary or UTF-16")
        self.assertIn("# 3 path(s) not scanned", err)
        self.assertNotIn("453914880343", err)

    def test_a_folder_walk_names_databases_but_not_images_and_compiled_files(self):
        for name in ("a.webp", "b.avif", "c.pyc", "cards.db", "cards.xlsx"):
            with open(os.path.join(self.root, "src", name), "wb") as f:
                f.write(b"\0")
        err = self.run_main(os.path.join(self.root, "src"))[2]
        self.assertIn("cards.db: binary or UTF-16", err)
        self.assertIn("cards.xlsx: binary or UTF-16", err)
        self.assertIn("# 2 path(s) not scanned: 2 binary or UTF-16", err)

    @unittest.skipIf(not hasattr(os, "geteuid") or os.geteuid() == 0, "needs a non-root POSIX user")
    def test_unreadable_files_and_folders_are_named(self):
        closed = [os.path.join(self.root, "src", name) for name in ("App.java", "test")]
        try:
            for path in closed:
                os.chmod(path, 0)
            err = self.run_main(self.root)[2]
        finally:
            for path in closed:
                os.chmod(path, 0o700)  # owner-only is enough to clean up
        self.assertIn("App.java: unreadable (Permission denied)", err)
        self.assertIn("test: unreadable folder", err)

    def test_a_personal_value_in_a_file_name_is_masked(self):
        for name in ("ssn 234-56-7890.csv", "card-4539148803436467.dat"):
            with open(os.path.join(self.root, name), "w") as f:
                f.write("234-56-7890\n" if name.endswith("csv") else "\0")
        for args in ((self.root,), ("--json", self.root)):
            _, out, err = self.run_main(*args)
            self.assertNotIn("234-56", out + err)
            self.assertNotIn("453914880343", out + err)
            self.assertIn("7890.csv", out)
            self.assertIn("card-…6467.dat: binary or UTF-16", err)
        _, out, err = self.run_main(os.path.join(self.root, "card-4539148803436467.gz"))  # doesn't exist
        self.assertIn("card-…6467.gz: not found", err)
        os.rename(os.path.join(self.root, "card-4539148803436467.dat"), os.path.join(self.root, "4539148803436467.gz"))
        _, out, err = self.run_main(os.path.join(self.root, "4539148803436467.gz"))
        self.assertIn("…6467.gz: file type not read", err)
        self.assertNotIn("453914880343", out + err)

    def test_a_parent_folder_named_test_does_not_tag_leads(self):
        app = os.path.join(self.root, "test", "app")
        os.makedirs(os.path.join(app, "tests"))
        for name in ("a.txt", os.path.join("tests", "b.txt")):
            with open(os.path.join(app, name), "w") as f:
                f.write("234-56-7890\n")
        old = os.getcwd()
        self.addCleanup(os.chdir, old)
        os.chdir(os.path.join(self.root, "src"))
        for root in (app, os.path.join("..", "test", "app")):
            tags = {os.path.basename(line.split(":")[0]): line.endswith("[test]")
                    for line in self.run_main(root)[1].splitlines()}
            self.assertEqual(tags, {"a.txt": False, "b.txt": True}, root)
        os.chdir(self.root)
        self.assertEqual(self.run_main(os.path.join("test", "app"))[1].count("[test]"), 2)

    def tags(self, *args):
        """Each lead's file name and whether it is tagged [test]."""
        return {os.path.basename(line.split(":")[0]): line.endswith("[test]")
                for line in self.run_main(*args)[1].splitlines()}

    def test_a_test_is_told_by_the_path_below_the_repository(self):
        repo = os.path.join(self.root, "test", "repo")  # the folder above the repository says nothing
        java, main = os.path.join(repo, "src", "test", "java"), os.path.join(repo, "src", "main")
        inner = os.path.join(repo, "test", "inner")  # a repository inside a test folder of another one
        for folder, name in ((java, "Data.java"), (main, "Foo.java"), (inner, "Bar.java")):
            os.makedirs(folder)
            with open(os.path.join(folder, name), "w") as f:
                f.write("4539148803436467\n")
        os.mkdir(os.path.join(repo, ".git"))
        with open(os.path.join(inner, ".git"), "w") as f:  # a worktree or submodule has a file
            f.write("gitdir: elsewhere\n")
        data, foo, bar = {"Data.java": True}, {"Foo.java": False}, {"Bar.java": False}
        old = os.getcwd()
        self.addCleanup(os.chdir, old)
        for cwd in (old, self.root, repo, main, java):
            os.chdir(cwd)
            for shape in (os.path.abspath, os.path.relpath):
                with self.subTest(cwd=cwd, shape=shape.__name__):
                    self.assertEqual(self.tags(shape(java)), data)
                    self.assertEqual(self.tags(shape(os.path.join(java, "Data.java"))), data)
                    self.assertEqual(self.tags(shape(main)), foo)
                    self.assertEqual(self.tags(shape(os.path.join(main, "Foo.java"))), foo)
                    self.assertEqual(self.tags(shape(repo)), {**data, **foo, **bar})

    def test_a_file_outside_a_repository_is_not_tagged_for_its_parent_folders(self):
        app = os.path.join(self.root, "test", "app")
        os.makedirs(app)
        for name in ("Foo.java", "FooTest.java"):
            with open(os.path.join(app, name), "w") as f:
                f.write("4539148803436467\n")
        old = os.getcwd()
        self.addCleanup(os.chdir, old)
        os.chdir(os.path.join(self.root, "src"))
        for folder in (app, os.path.join("..", "test", "app")):
            self.assertEqual(self.tags(os.path.join(folder, "Foo.java")), {"Foo.java": False})
            self.assertEqual(self.tags(os.path.join(folder, "FooTest.java")), {"FooTest.java": True})

    def test_test_path_patterns(self):
        for p in ("src/test/java/A.java", "tests/a.py", "a/FooTest.java", "a/foo.spec.ts", "a/test_foo.py", "a/foo_test.go"):
            self.assertTrue(s.TEST_PATH.search(p), p)
        for p in ("src/main/java/A.java", "app/contest.py", "latest/x.js", "exports/CREDIT.csv",
                  "data/DEBIT.json", "reports/AUDIT.txt", "data/latest_cards.csv", "contest_results.py",
                  "attest_signing.py", "src/main/java/TransactionSpec.java", "testimonials/a.txt"):
            self.assertFalse(s.TEST_PATH.search(p), p)


if __name__ == "__main__":
    unittest.main()
