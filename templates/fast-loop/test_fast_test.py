"""Tests for fast-test.sh with stub `javac` and `java` commands (no JDK needed)."""
import os
import pathlib
import shutil
import subprocess
import tempfile
import time
import unittest

HERE = pathlib.Path(__file__).resolve().parent

# Fails on a source file that is missing or holds "BROKEN", else writes one class into the -d folder.
# With $WAIT set, the first baseline compile waits for the file "go".
JAVAC = r"""#!/bin/bash
echo "javac $*" >> "$LOG"
baseline=
while [ $# -gt 0 ]; do
  case $1 in
    -d) out=$2; shift ;;
    -cp) shift ;;
    -*) ;;
    @*) baseline=1; files+=($(cat "${1#@}")) ;;
    *) files+=("$1") ;;
  esac
  shift
done
if [ -n "$baseline" ] && [ -n "$WAIT" ] && mkdir "$WAIT/first" 2>/dev/null; then
  for _ in $(seq 600); do [ -f "$WAIT/go" ] && break; sleep 0.05; done
fi
for f in "${files[@]}"; do
  { [ -f "$f" ] && ! grep -q BROKEN "$f"; } || { echo "error: file not found or broken: $f"; exit 2; }
  touch "$out/$(basename "$f" .java).class"
done
"""
JAVA = """#!/bin/bash
echo "java $*" >> "$LOG"
echo "TESTS 1 FAILED 0"
"""


class FastTestScriptTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = pathlib.Path(tmp.name).resolve()
        self.tools, self.log = self.root / "tools", self.root / "log"
        self.tools.mkdir()
        for name in ("fast-test.sh", "RunTests.java"):
            shutil.copy(HERE / name, self.tools)
        bin_dir = self.root / "bin"
        bin_dir.mkdir()
        for name, text in (("javac", JAVAC), ("java", JAVA)):
            (bin_dir / name).write_text(text, encoding="utf-8")
            (bin_dir / name).chmod(0o755)
        self.jars = self.root / "repo" / "org" / "junit" / "platform"
        self.engine = self.jar("junit-platform-engine", "1.13.4")
        self.launcher = self.jar("junit-platform-launcher", "1.13.4")
        self.env = dict(os.environ, PATH=f"{bin_dir}{os.pathsep}{os.environ['PATH']}", LOG=str(self.log),
                        HOME=str(self.root), WAIT="")

    def jar(self, name, version):
        jar = self.jars / name / version / f"{name}-{version}.jar"
        jar.parent.mkdir(parents=True)
        jar.touch()
        return jar

    def git(self, wt, *args):
        subprocess.run(["git", "-C", str(wt), "-c", "user.name=t", "-c", "user.email=t@example.com",
                        "-c", "commit.gpgsign=false", *args], check=True, timeout=60, capture_output=True)

    def worktree(self, name):
        wt = self.root / name
        for file, text in (("src/main/java/A.java", "class A {}"), ("src/main/java/B.java", "class B {}"),
                           ("src/test/java/ATest.java", "class ATest {}"), (".gitignore", "target/\n"),
                           ("target/surefire-reports/TEST-ATest.xml",
                            f'<property name="surefire.test.class.path" value="{wt}/target/classes:{self.engine}:"/>')):
            path = wt / file
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
        self.git(wt, "init", "-q")
        self.commit(wt)
        return wt

    def commit(self, wt):
        self.git(wt, "add", "-A")
        self.git(wt, "commit", "-q", "--allow-empty", "-m", "x")

    def run_script(self, *args, cwd=None):
        return subprocess.run([str(self.tools / "fast-test.sh"), *map(str, args)], env=self.env, cwd=cwd,
                              capture_output=True, text=True, timeout=60)

    def baselines(self):
        return {p.name for p in self.tools.glob("base-*")}

    def java_class_path(self):
        last = [line for line in self.log.read_text().splitlines() if line.startswith("java ")][-1].split()
        return last[last.index("-cp") + 1].split(":")

    def test_a_commit_in_one_worktree_keeps_the_baseline_of_another_with_a_longer_name(self):
        first, second = self.worktree("w"), self.worktree("w-2")
        self.assertEqual(0, self.run_script(second, "ATest").returncode)
        kept = self.baselines()
        self.assertEqual(0, self.run_script(first, "ATest").returncode)
        old = self.baselines() - kept
        self.commit(first)
        self.assertEqual(0, self.run_script(first, "ATest").returncode)
        now = self.baselines()
        self.assertLessEqual(kept, now)
        self.assertEqual(2, len(now))
        self.assertFalse(old & now, "the worktree's own old baseline is removed")

    def test_two_runs_that_build_the_same_baseline_both_pass(self):
        wt = self.worktree("w")
        self.env["WAIT"] = str(self.root)
        with subprocess.Popen([str(self.tools / "fast-test.sh"), str(wt), "ATest"], env=self.env,
                              stdout=subprocess.PIPE, text=True) as slow:
            try:
                end = time.monotonic() + 30
                while not (self.root / "first").exists() and time.monotonic() < end:
                    time.sleep(0.02)
                self.assertTrue((self.root / "first").exists(), "the first baseline compile never started")
                self.assertEqual(0, self.run_script(wt, "ATest").returncode)
            finally:
                (self.root / "go").touch()
            out, _ = slow.communicate(timeout=60)
        self.assertEqual((0, "TESTS 1 FAILED 0\n"), (slow.returncode, out))
        base, = self.tools.glob("base-*")
        self.assertEqual({"A.class", "ATest.class", "B.class"}, {p.name for p in base.iterdir()})
        self.assertEqual([], [p.name for p in self.tools.iterdir() if p.name.startswith(("tmp", "src", "out"))])

    def test_a_deleted_source_file_is_not_compiled(self):
        wt = self.worktree("w")
        (wt / "src/main/java/B.java").unlink()
        (wt / "src/main/java/A.java").write_text("class A { int x; }")
        done = self.run_script(wt, "ATest")
        self.assertEqual((0, "TESTS 1 FAILED 0\n"), (done.returncode, done.stdout))
        (wt / "src/main/java/A.java").write_text("BROKEN")
        self.assertEqual(3, self.run_script(wt, "ATest").returncode)

    def test_a_relative_worktree_path_finds_the_resources(self):
        wt = self.worktree("w")
        self.assertEqual(0, self.run_script("w", "ATest", cwd=self.root).returncode)
        self.assertIn(f"{wt}/src/test/resources", self.java_class_path())
        self.assertIn(f"{wt}/src/main/resources", self.java_class_path())

    def test_no_test_class_is_a_usage_error(self):
        done = self.run_script(self.worktree("w"))
        self.assertEqual(2, done.returncode)
        self.assertIn("usage:", done.stdout)

    def test_the_launcher_matches_the_class_path(self):
        self.jar("junit-platform-launcher", "6.1.3")
        wt = self.worktree("w")
        self.assertEqual(0, self.run_script(wt, "ATest").returncode)
        self.assertIn(str(self.launcher), self.java_class_path())
        self.launcher.unlink()
        done = self.run_script(wt, "ATest")
        self.assertEqual(2, done.returncode)
        self.assertIn("no JUnit launcher jar", done.stdout)


if __name__ == "__main__":
    unittest.main()
