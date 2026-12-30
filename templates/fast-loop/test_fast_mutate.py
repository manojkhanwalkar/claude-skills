"""Tests for fast-mutate.py with a fake fast-test.sh (no Java needed)."""
import contextlib
import importlib.util
import io
import json
import pathlib
import shutil
import stat
import subprocess
import tempfile
import unittest
from unittest import mock

HERE = pathlib.Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("fast_mutate", HERE / "fast-mutate.py")
fast_mutate = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fast_mutate)


GREEN = "TESTS 2 FAILED 0"


def fake_runner(directory: pathlib.Path, code: int, lines: str = "",
                baseline=(0, GREEN)) -> pathlib.Path:
    """A fake fast-test.sh: `baseline` for the unmutated A.java, `code`/`lines` for a mutant."""
    script = directory / "fake.sh"
    script.write_text(
        "#!/bin/bash\n"
        'if grep -q "x = 2" "$1/A.java"; then\n'
        f"cat <<'EOF'\n{lines}\nEOF\nexit {code}\nfi\n"
        f"cat <<'EOF'\n{baseline[1]}\nEOF\nexit {baseline[0]}\n",
        encoding="utf-8")
    script.chmod(script.stat().st_mode | stat.S_IEXEC)
    return script


class FastMutateTest(unittest.TestCase):
    def run_main(self, code, lines="", old="x = 1", count=1, baseline=(0, GREEN), runner=None):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            src = root / "A.java"
            text = "class A { int x = 1; }\n"
            src.write_text(text, encoding="utf-8")
            mutants = root / "m.json"
            mutants.write_text(json.dumps([{"name": "m1", "file": "A.java", "old": old, "new": "x = 2"}] * count))
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                result = fast_mutate.main([str(root), str(mutants), "T"],
                                          runner or fake_runner(root, code, lines, baseline))
            self.assertEqual(text, src.read_text(encoding="utf-8"), "the file must be restored")
            return result, out.getvalue()

    def test_assertion_failure_is_a_kill_and_names_the_test(self):
        result, out = self.run_main(1, "TESTS 2 FAILED 1\nFAIL cappedInbox() :: expected 3")
        self.assertIn("m1: KILLED by cappedInbox\n", out)
        self.assertIn("1 of 1 killed", out)
        self.assertEqual(0, result)

    def test_exit_one_without_a_named_assertion_failure_is_unproven(self):
        for lines in ("", "TESTS 2 FAILED 1\nERROR cappedInbox() :: NullPointerException",
                      "FAIL () :: unnamed"):
            result, out = self.run_main(1, lines)
            self.assertIn("m1: UNPROVEN", out, lines)
            self.assertIn("0 of 1 killed", out)
            self.assertEqual(1, result)

    def test_killed_runner_is_unproven(self):
        result, out = self.run_main(137)
        self.assertIn("m1: UNPROVEN (exit 137", out)
        self.assertEqual(1, result)

    def test_timeout_is_unproven_and_fails_the_baseline(self):
        expired = subprocess.TimeoutExpired("fast-test.sh", 300)
        green = subprocess.CompletedProcess([], 0, GREEN, "")
        with mock.patch.object(fast_mutate.subprocess, "run", side_effect=[green, expired]):
            result, out = self.run_main(0, runner="unused")
        self.assertIn("m1: UNPROVEN (timed out)", out)
        self.assertEqual(1, result)
        with mock.patch.object(fast_mutate.subprocess, "run", side_effect=expired):
            result, out = self.run_main(0, runner="unused")
        self.assertIn("BASELINE-NOT-GREEN (timed out)", out)
        self.assertEqual(2, result)

    def test_nothing_is_mutated_unless_the_baseline_is_green(self):
        for baseline in ((1, "TESTS 2 FAILED 1\nFAIL t() :: boom"), (2, "no surefire report"),
                         (0, "TESTS 0 FAILED 0"), (0, "")):
            result, out = self.run_main(1, "FAIL t() :: x", baseline=baseline)
            self.assertIn("BASELINE-NOT-GREEN", out, baseline)
            self.assertNotIn("KILLED", out)
            self.assertEqual(2, result)

    def test_passing_tests_mean_the_mutant_survived(self):
        result, out = self.run_main(0, GREEN)
        self.assertIn("m1: SURVIVED", out)
        self.assertIn("0 of 1 killed", out)
        self.assertEqual(1, result)

    def test_compile_error_is_not_a_kill(self):
        _, out = self.run_main(3)
        self.assertIn("m1: COMPILE-FAIL", out)
        self.assertIn("0 of 1 killed", out)

    def test_setup_error_is_not_a_kill(self):
        _, out = self.run_main(2, "baseline compile failed")
        self.assertIn("m1: SETUP-ERROR baseline compile failed", out)
        self.assertIn("0 of 1 killed", out)

    def test_pattern_that_does_not_occur_exactly_once_is_rejected(self):
        result, out = self.run_main(1, "FAIL t() :: x", old="missing")
        self.assertIn("m1: BAD-PATTERN (0 matches)", out)
        self.assertIn("0 of 1 killed", out)
        self.assertEqual(1, result)

    def test_an_empty_mutant_list_is_an_error(self):
        result, out = self.run_main(0, count=0)
        self.assertIn("no mutants", out)
        self.assertEqual(2, result)


def jupiter_jars():
    """One JUnit 6 or 5 class path from the local Maven cache, or None."""
    repo = pathlib.Path.home() / ".m2" / "repository"
    for jupiter, platform in (("6.1.3", "6.1.3"), ("6.0.3", "6.0.3"), ("5.13.4", "1.13.4")):
        jars = [repo / "org/junit/jupiter" / a / jupiter / f"{a}-{jupiter}.jar"
                for a in ("junit-jupiter-api", "junit-jupiter-engine")]
        jars += [repo / "org/junit/platform" / a / platform / f"{a}-{platform}.jar"
                 for a in ("junit-platform-commons", "junit-platform-engine", "junit-platform-launcher")]
        jars += [repo / "org/opentest4j/opentest4j/1.3.0/opentest4j-1.3.0.jar",
                 repo / "org/apiguardian/apiguardian-api/1.1.2/apiguardian-api-1.1.2.jar"]
        if all(j.is_file() for j in jars):
            return ":".join(map(str, jars))
    return None


SAMPLE = """
import static org.junit.jupiter.api.Assertions.assertEquals;
import org.junit.jupiter.api.Test;

class SampleTest {
  @Test void asserts() { assertEquals(1, 2); }
  @Test void wrapped() { throw new RuntimeException(new AssertionError("worker")); }
  @Test void crashes() { throw new IllegalStateException("boom"); }
}
"""


@unittest.skipUnless(shutil.which("javac") and jupiter_jars(), "needs a JDK and JUnit jars in ~/.m2")
class RunTestsTest(unittest.TestCase):
    def test_only_assertion_failures_are_printed_as_fail(self):
        with tempfile.TemporaryDirectory() as tmp:
            (pathlib.Path(tmp) / "SampleTest.java").write_text(SAMPLE, encoding="utf-8")
            cp = jupiter_jars()
            subprocess.run(["javac", "-proc:none", "-d", tmp, "-cp", cp,
                            str(HERE / "RunTests.java"), f"{tmp}/SampleTest.java"], check=True)
            r = subprocess.run(["java", "-cp", f"{tmp}:{cp}", "RunTests", "SampleTest"],
                               capture_output=True, text=True, timeout=60)
        lines = r.stdout.splitlines()
        self.assertEqual(1, r.returncode)
        self.assertEqual("TESTS 3 FAILED 3", lines[0])
        self.assertEqual({"FAIL asserts()", "FAIL wrapped()", "ERROR crashes()"},
                         {line.split(" :: ")[0] for line in lines[1:]})


if __name__ == "__main__":
    unittest.main()
