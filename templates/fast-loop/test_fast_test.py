"""Tests for fast-test.sh with stub `javac` and `java` commands (no JDK needed)."""
import contextlib
import os
import pathlib
import shutil
import signal
import subprocess
import sys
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
exit "${JAVA_EXIT:-0}"
"""
CP = """#!/bin/bash
echo "cp $*" >> "$LOG"
"""
# Another run stores this worktree's baseline just before the old ones are deleted.
OTHER_RUN = """function [ {
  builtin [ "$@"
  local status=$?
  case "$1 $2 $3" in '! -d '*/base-*) mkdir -p "$3" && touch "$3/theirs" ;; esac
  return $status
}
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
        for name, text in (("javac", JAVAC), ("java", JAVA), ("cp", CP)):
            (bin_dir / name).write_text(text, encoding="utf-8")
            (bin_dir / name).chmod(0o700)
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

    def left_behind(self):
        names = {p.name for p in self.tools.iterdir()} - self.baselines()
        return names - {"fast-test.sh", "RunTests.java", "RunTests.class"}

    @contextlib.contextmanager
    def compiling(self, wt):
        """A run whose baseline compile waits until this block ends."""
        self.env["WAIT"] = str(self.root)
        with subprocess.Popen([str(self.tools / "fast-test.sh"), str(wt), "ATest"], env=self.env,
                              stdout=subprocess.PIPE, text=True) as slow:
            try:
                end = time.monotonic() + 30
                while not (self.root / "first").exists() and time.monotonic() < end:
                    time.sleep(0.02)
                self.assertTrue((self.root / "first").exists(), "the first baseline compile never started")
                yield slow
            finally:
                (self.root / "go").touch()
            self.out, _ = slow.communicate(timeout=60)

    def test_two_runs_that_build_the_same_baseline_both_pass(self):
        wt = self.worktree("w")
        with self.compiling(wt) as slow:
            self.assertEqual(0, self.run_script(wt, "ATest").returncode)
        self.assertEqual((0, "TESTS 1 FAILED 0\n"), (slow.returncode, self.out))
        base, = self.tools.glob("base-*")
        self.assertEqual({"A.class", "ATest.class", "B.class"}, {p.name for p in base.iterdir()})
        self.assertEqual(set(), self.left_behind())
        # Moved into place in one step: a copy could be used half done.
        self.assertNotIn("\ncp ", self.log.read_text())

    def test_a_run_stopped_during_the_baseline_compile_leaves_nothing_behind(self):
        wt = self.worktree("w")
        with self.compiling(wt) as slow:
            slow.send_signal(signal.SIGTERM)
        self.assertEqual((set(), set()), (self.baselines(), self.left_behind()))
        self.assertEqual(143, slow.returncode)

    @staticmethod
    def alive(pids):
        found = {}
        for pid in pids:
            with contextlib.suppress(OSError):  # a zombie has no command line
                if args := pathlib.Path(f"/proc/{pid}/cmdline").read_bytes():
                    found[pid] = args.replace(b"\0", b" ").decode()
        return found

    def test_a_stopped_mutation_run_leaves_no_process_and_no_folder_behind(self):
        shutil.copy(HERE / "fast-mutate.py", self.tools)
        for name, signum, tests in (("ends on TERM", signal.SIGTERM, "exec sleep 60"),
                                    ("ends on HUP", signal.SIGHUP, "exec sleep 60"),
                                    ("ignores TERM", signal.SIGTERM, "trap '' TERM; while :; do sleep 1; done")):
            with self.subTest(name):
                wt = self.worktree(name.replace(" ", "-"))
                source, up = wt / "src/main/java/A.java", self.root / f"up-{wt.name}"
                # A mutant's test run starts a process of its own, names all three and doesn't end by itself.
                (self.root / "bin" / "java").write_text(f"""#!/bin/bash
grep -q MUTANT '{source}' || {{ echo "TESTS 1 FAILED 0"; exit; }}
sleep 60 &
echo $PPID $$ $! > '{up}.new' && mv '{up}.new' '{up}'
{tests}
""", encoding="utf-8")
                mutants = self.root / "m.json"
                mutants.write_text('[{"name": "m", "file": "src/main/java/A.java", "old": "{}", "new": "{/*MUTANT*/}"}]')
                pids = []
                with subprocess.Popen([sys.executable, "-I", str(self.tools / "fast-mutate.py"), str(wt), str(mutants),
                                       "ATest"], env=self.env, stdout=subprocess.PIPE, text=True) as run:
                    try:
                        end = time.monotonic() + 60
                        while not up.exists() and run.poll() is None and time.monotonic() < end:
                            time.sleep(0.02)
                        self.assertTrue(up.exists(), "the mutant's test run never started")
                        pids = up.read_text().split()
                        self.assertEqual(3, len(self.alive(pids)))
                        run.send_signal(signum)
                        run.wait(timeout=60)
                        left = self.alive(pids)
                    finally:
                        run.kill()
                        for pid in self.alive(pids):  # this test leaves none behind either when it fails
                            os.kill(int(pid), signal.SIGKILL)
                self.assertEqual((128 + signum, {}), (run.returncode, left))
                self.assertEqual("class A {}", source.read_text())
                self.assertEqual(set(), self.left_behind() - {"fast-mutate.py"})

    def test_a_baseline_that_another_run_has_just_stored_is_kept(self):
        wt = self.worktree("w")
        (self.root / "other-run").write_text(OTHER_RUN, encoding="utf-8")
        self.env["BASH_ENV"] = str(self.root / "other-run")
        self.assertEqual(0, self.run_script(wt, "ATest").returncode)
        base, = self.tools.glob("base-*")
        self.assertEqual(["theirs"], [p.name for p in base.iterdir()])

    def test_edits_in_a_module_below_the_repository_root_and_non_ascii_names_compile(self):
        repo = self.root / "repo-root"
        wt = self.worktree("repo-root/module")
        shutil.rmtree(wt / ".git")
        accented = wt / "src/main/java/Caf\u00e9.java"
        accented.write_text("class Caf\u00e9 {}", encoding="utf-8")
        self.git(repo, "init", "-q")
        self.commit(repo)
        for text, code in (("class X { int x; }", 0), ("BROKEN", 3)):
            for edited in (wt / "src/main/java/A.java", accented, wt / "src/test/java/N\u00e9wTest.java"):
                before = edited.read_text(encoding="utf-8") if edited.exists() else None
                edited.write_text(text, encoding="utf-8")
                done = self.run_script(wt, "ATest")
                self.assertEqual(code, done.returncode, (edited.name, text, done.stdout))
                compiled = [line for line in self.log.read_text().splitlines() if line.startswith("javac ")][-1]
                self.assertTrue(compiled.endswith(f" {edited.relative_to(wt)}"), compiled)
                if before is None:
                    edited.unlink()
                else:
                    edited.write_text(before, encoding="utf-8")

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

    def test_the_exit_status_of_the_tests_is_passed_on(self):
        wt = self.worktree("w")
        for code in (1, 2):
            self.env["JAVA_EXIT"] = str(code)
            self.assertEqual(code, self.run_script(wt, "ATest").returncode)

    def test_edited_classes_come_before_the_baseline_on_the_class_path(self):
        wt = self.worktree("w")
        self.assertEqual(0, self.run_script(wt, "ATest").returncode)
        edited, baseline = self.java_class_path()[:2]
        self.assertEqual(("out", "base-"), (pathlib.Path(edited).name, pathlib.Path(baseline).name[:5]))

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
