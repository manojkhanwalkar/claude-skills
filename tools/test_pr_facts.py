"""Tests for templates/agents/pr-facts.sh, run against stub `gh` and `timeout` commands."""

import os
import subprocess
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent.parent / "templates" / "agents" / "pr-facts.sh"
GH = """#!/usr/bin/env bash
case "$*" in
  "pr view"*) echo "changed lines: 3 (+2 -1)" ;;
  "pr checks"*) printf 'pass\\tbuild\\n'; exit ${CHECKS_EXIT:-0} ;;
esac
"""
# Notes the limit, then runs the command.
TIMEOUT = '#!/usr/bin/env bash\necho "$1 $2" >> "$LOG"\nshift\nexec "$@"\n'
JAVA = """@TestInstance(PER_CLASS)
@Testcontainers
@TestMethodOrder(X.class)
class ATest {
  @Test
  void one() {}
  @Test void two() {}
  @ParameterizedTest(name = "x")
  @RepeatedTest(3) @TestFactory
}
"""


class PrFactsTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        for name, text in (("gh", GH), ("timeout", TIMEOUT)):
            (self.root / name).write_text(text)
            (self.root / name).chmod(0o700)
        self.tests = self.root / "src" / "test" / "java"
        self.tests.mkdir(parents=True)

    def run_script(self, *args, **env):
        return subprocess.run(["bash", str(SCRIPT), *args], capture_output=True, text=True, timeout=60, env={
            **os.environ, "PATH": f"{self.root}{os.pathsep}{os.environ['PATH']}",
            "LOG": str(self.root / "log"), **env})

    def test_only_test_methods_are_counted(self):
        (self.tests / "ATest.java").write_text(JAVA)
        done = self.run_script("7", str(self.root))
        self.assertEqual(0, done.returncode, done.stderr)
        self.assertIn("@Test methods: 4\n", done.stdout)
        self.assertIn("changed lines: 3", done.stdout)
        self.assertIn("1 pass\tbuild", done.stdout)

    def test_no_tests_is_zero_but_a_missing_folder_is_an_error(self):
        done = self.run_script("7", str(self.root))
        self.assertEqual(0, done.returncode)
        self.assertIn("@Test methods: 0\n", done.stdout)
        done = self.run_script("7", str(self.root), "app/src/test/java")
        self.assertEqual((2, ""), (done.returncode, done.stdout))
        self.assertIn("no test folder", done.stderr)

    def test_every_gh_call_has_a_limit_and_a_failed_one_is_reported(self):
        self.run_script("7", str(self.root))
        self.assertEqual(["60 gh", "60 gh"], (self.root / "log").read_text().splitlines())
        self.assertEqual(124, self.run_script("7", str(self.root), CHECKS_EXIT="124").returncode)


if __name__ == "__main__":
    unittest.main()
