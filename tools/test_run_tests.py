"""Tests for run_tests.sh, run on a small scratch repository."""

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent / "run_tests.sh"
TESTED = "import unittest\nimport big\nclass T(unittest.TestCase):\n    def test_it(self):\n        self.assertEqual(1, big.x)\n"


@unittest.skipUnless(shutil.which("git") and shutil.which("bash"), "needs git and bash")
class RunTestsTest(unittest.TestCase):
    def run_script(self, **files):
        """Run over a repository with a 1000-statement tested big.py and these files beside it."""
        with tempfile.TemporaryDirectory() as tmp:
            scripts = Path(tmp) / "skill" / "scripts"
            scripts.mkdir(parents=True)
            for name, text in {"big": "x = 1\n" * 1000, "test_big": TESTED, **files}.items():
                (scripts / f"{name}.py").write_text(text)
            for args in (["init", "-q"], ["add", "-A"]):
                subprocess.run(["git", "-C", tmp, *args], check=True, timeout=60)
            env = {k: v for k, v in os.environ.items() if not k.startswith("COVERAGE")}
            return subprocess.run(["bash", str(SCRIPT)], cwd=tmp, env=env, capture_output=True, text=True, timeout=120)

    def test_covered_files_pass(self):
        done = self.run_script()
        self.assertEqual(0, done.returncode, done.stderr)

    def test_an_untested_script_fails_although_the_total_passes(self):
        done = self.run_script(new_tool="y = 1\n" * 20)
        self.assertRegex(done.stdout, r"TOTAL +1020 +20 +98%")
        self.assertEqual(1, done.returncode)
        self.assertIn("skill/scripts/new_tool.py: 0.0% covered, below the 95%", done.stderr)
        self.assertNotIn("big.py:", done.stderr)

    def test_a_total_below_the_gate_and_a_failing_test_fail(self):
        self.assertEqual(1, self.run_script(new_tool="y = 1\n" * 200).returncode)
        self.assertNotEqual(0, self.run_script(test_bad=TESTED.replace("1, big", "2, big")).returncode)


if __name__ == "__main__":
    unittest.main()
