"""Tests for fast-mutate.py with a fake fast-test.sh (no Java needed)."""
import contextlib
import importlib.util
import io
import json
import pathlib
import stat
import tempfile
import unittest

HERE = pathlib.Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("fast_mutate", HERE / "fast-mutate.py")
fast_mutate = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fast_mutate)


def fake_runner(directory: pathlib.Path, code: int, lines: str = "") -> pathlib.Path:
    script = directory / "fake.sh"
    script.write_text(f"#!/bin/bash\ncat <<'EOF'\n{lines}\nEOF\nexit {code}\n", encoding="utf-8")
    script.chmod(script.stat().st_mode | stat.S_IEXEC)
    return script


class FastMutateTest(unittest.TestCase):
    def run_main(self, code, lines="", old="x = 1", count=1):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            src = root / "A.java"
            src.write_text("class A { int x = 1; }\n" if old == "x = 1" else "other\n", encoding="utf-8")
            mutants = root / "m.json"
            mutants.write_text(json.dumps([{"name": "m1", "file": "A.java", "old": old, "new": "x = 2"}] * count))
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                result = fast_mutate.main([str(root), str(mutants), "T"], fake_runner(root, code, lines))
            self.assertEqual("class A { int x = 1; }\n" if old == "x = 1" else "other\n",
                             src.read_text(encoding="utf-8"), "the file must be restored")
            return result, out.getvalue()

    def test_failing_test_is_a_kill_and_names_the_test(self):
        _, out = self.run_main(1, "FAIL cappedInbox(Foo) :: expected 3")
        self.assertIn("m1: KILLED by cappedInbox", out)
        self.assertIn("1 of 1 killed", out)

    def test_passing_tests_mean_the_mutant_survived(self):
        _, out = self.run_main(0)
        self.assertIn("m1: SURVIVED", out)
        self.assertIn("0 of 1 killed", out)

    def test_compile_error_is_not_a_kill(self):
        _, out = self.run_main(3)
        self.assertIn("m1: COMPILE-FAIL", out)
        self.assertIn("0 of 1 killed", out)

    def test_setup_error_is_not_a_kill(self):
        _, out = self.run_main(2, "baseline compile failed")
        self.assertIn("m1: SETUP-ERROR baseline compile failed", out)
        self.assertIn("0 of 1 killed", out)

    def test_pattern_that_does_not_occur_exactly_once_is_rejected(self):
        _, out = self.run_main(1, "FAIL t(C)", old="missing")
        self.assertIn("m1: BAD-PATTERN (0 matches)", out)
        self.assertIn("0 of 1 killed", out)


if __name__ == "__main__":
    unittest.main()
