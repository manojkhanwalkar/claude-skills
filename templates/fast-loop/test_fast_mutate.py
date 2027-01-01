"""Tests for fast-mutate.py with a fake fast-test.sh (no Java needed)."""
import contextlib
import importlib.util
import io
import json
import pathlib
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import time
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


def commit_all(root: pathlib.Path) -> None:
    for args in (["init", "-q"], ["add", "-A"],
                 ["-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-q", "-m", "x"]):
        subprocess.run(["git", "-C", str(root), "-c", "core.autocrlf=false", "-c", "commit.gpgsign=false", *args],
                       check=True, timeout=60)


def no_run(*_args):
    raise AssertionError("the tests must not run")


REAL_COMMUNICATE = subprocess.Popen.communicate


def limit_reached_in_run(n):
    """The n-th test run reaches its time limit at once; git still runs."""
    runs = []

    def communicate(process, *args, **kwargs):
        if process.args[0] != "git":
            runs.append(kwargs["timeout"])
            if len(runs) == n:
                raise subprocess.TimeoutExpired(process.args, kwargs["timeout"])
        return REAL_COMMUNICATE(process, *args, **kwargs)
    return mock.patch.object(subprocess.Popen, "communicate", communicate), runs


class FastMutateTest(unittest.TestCase):
    def setUp(self):
        for s in fast_mutate.SIGNALS:  # main() installs its own handlers
            self.addCleanup(signal.signal, s, signal.getsignal(s))

    def run_main(self, code, lines="", old="x = 1", count=1, baseline=(0, GREEN), runner=None,
                 text="class A { int x = 1; }\n", uncommitted=""):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            src = root / "A.java"
            src.write_bytes(text.encode("utf-8"))
            commit_all(root)
            text += uncommitted
            src.write_bytes(text.encode("utf-8"))
            mutants = root / "m.json"
            mutants.write_text(json.dumps([{"name": "m1", "file": "A.java", "old": old, "new": "x = 2"}] * count))
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                result = fast_mutate.main([str(root), str(mutants), "T"],
                                          runner or fake_runner(root, code, lines, baseline))
            self.assertEqual(text.encode("utf-8"), src.read_bytes(), "the file must be restored")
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
        limit, runs = limit_reached_in_run(2)
        with limit:
            result, out = self.run_main(0)
        self.assertEqual([300, 300], runs)
        self.assertIn("m1: UNPROVEN (timed out)", out)
        self.assertEqual(1, result)
        with limit_reached_in_run(1)[0]:
            result, out = self.run_main(0)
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

    def test_a_pattern_that_occurs_twice_is_rejected(self):
        result, out = self.run_main(1, "FAIL t() :: x", text="class A { int x = 1; int x = 1; }\n")
        self.assertIn("m1: BAD-PATTERN (2 matches)", out)
        self.assertEqual(1, result)

    def test_an_empty_mutant_list_is_an_error(self):
        result, out = self.run_main(0, count=0)
        self.assertIn("no mutants", out)
        self.assertEqual(2, result)

    def test_a_crlf_file_is_restored_byte_for_byte(self):
        text = "class A {\r\n  int y;\r\n  int x = 1;\r\n}\r\n"
        for old in ("x = 1", "int y;\n  int x = 1"):  # run_main compares the bytes
            result, out = self.run_main(1, "FAIL t() :: x", old=old, text=text)
            self.assertIn("m1: KILLED by t", out)
            self.assertEqual(0, result)

    def test_a_file_that_differs_from_head_is_refused(self):
        with mock.patch.object(fast_mutate, "run_tests", no_run):
            result, out = self.run_main(1, runner="unused", uncommitted="// left over\n")
        self.assertEqual(2, result)
        self.assertIn("NOT-AS-COMMITTED", out)
        self.assertIn("A.java", out)
        with mock.patch.object(fast_mutate, "run_tests", no_run):
            with mock.patch.dict("os.environ", GIT_DIR="/nonexistent"):  # git cannot tell: refused too
                self.assertIn("nothing mutated", self.check_only())

    def check_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            mutants = pathlib.Path(tmp) / "m.json"
            mutants.write_text(json.dumps([{"name": "m1", "file": "A.java", "old": "a", "new": "b"}]))
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                self.assertEqual(2, fast_mutate.main([tmp, str(mutants), "T"], "unused"))
        return out.getvalue()

    def test_the_first_signal_exits_and_makes_the_others_ignored(self):
        with self.assertRaises(SystemExit) as stopped:
            fast_mutate.stop(signal.SIGTERM, None)
        self.assertEqual(143, stopped.exception.code)
        self.assertEqual({signal.SIG_IGN}, {signal.getsignal(s) for s in fast_mutate.SIGNALS})

    def test_a_signal_that_was_ignored_stays_ignored(self):
        signal.signal(signal.SIGHUP, signal.SIG_IGN)  # as under nohup
        self.run_main(0, GREEN)
        self.assertEqual(signal.SIG_IGN, signal.getsignal(signal.SIGHUP))
        self.assertIs(fast_mutate.stop, signal.getsignal(signal.SIGTERM))

    def test_signals_wait_only_while_the_file_is_written(self):
        blocked, write, run_tests = [], pathlib.Path.write_bytes, fast_mutate.run_tests

        def note(step, real):
            def call(*args):
                waiting = signal.pthread_sigmask(signal.SIG_BLOCK, []) & set(fast_mutate.SIGNALS)
                blocked.append((step, len(waiting)))
                return real(*args)
            return call
        with mock.patch.object(fast_mutate, "run_tests", note("run", run_tests)):
            with mock.patch.object(pathlib.Path, "write_bytes", note("write", write)):
                self.run_main(0, GREEN)
        # First run_main's own two writes, then the baseline, the mutant, its run and the restore.
        self.assertEqual([("run", 0), ("write", 3), ("run", 0), ("write", 3)], blocked[2:])

    def runner(self, tmp, text):
        script = pathlib.Path(tmp) / "run.sh"
        script.write_text(f"#!/bin/bash\n{text}\n", encoding="utf-8")
        script.chmod(0o700)
        return script

    def test_a_cut_short_run_is_ended_after_the_file_is_restored(self):
        with tempfile.TemporaryDirectory() as tmp:
            source, seen = pathlib.Path(tmp) / "A.java", pathlib.Path(tmp) / "seen"
            source.write_text("mutant")
            # On TERM it notes what the file holds. It says so when it is ready, and the limit is reached then.
            run = self.runner(tmp, f"trap 'cat {source} > {seen}; exit' TERM; echo $FAST_TEST_TMP; "
                                   "while :; do sleep 0.05; done")
            work = []

            def ready(process, timeout):
                work.append(pathlib.Path(process.stdout.readline().strip()))
                self.assertEqual(0o700, stat.S_IMODE(work[0].stat().st_mode))
                raise subprocess.TimeoutExpired("run.sh", timeout)
            with mock.patch.object(subprocess.Popen, "communicate", ready):
                self.assertEqual((None, []),
                                 fast_mutate.run_tests(run, tmp, ["T"], lambda: source.write_text("original")))
            self.assertEqual("original", seen.read_text())
            self.assertEqual(HERE, work[0].parent)
            self.assertFalse(work[0].exists())

    def test_what_a_dead_runner_left_is_ended_too(self):
        # The runner is gone, and its child still holds the output open.
        with tempfile.TemporaryDirectory() as tmp:
            pids = []

            def dead(process, timeout):
                pids.append(int(process.stdout.readline()))
                process.wait(timeout=30)
                raise subprocess.TimeoutExpired("run.sh", timeout)
            with mock.patch.object(subprocess.Popen, "communicate", dead):
                fast_mutate.run_tests(self.runner(tmp, "sleep 60 & echo $!"), tmp, ["T"])
        self.assertFalse(pathlib.Path(f"/proc/{pids[0]}/cmdline").exists()
                         and pathlib.Path(f"/proc/{pids[0]}/cmdline").read_bytes())

    def test_a_signal_while_the_run_starts_ends_it_too(self):
        started, popen = [], subprocess.Popen

        def start(*args, **kwargs):
            fast_mutate.stop(signal.SIGTERM, None)  # before the process is known: it must wait
            self.assertNotEqual(signal.SIG_IGN, signal.getsignal(signal.SIGTERM), "the run would ignore it too")
            started.append(popen(*args, **kwargs))
            return started[0]
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(subprocess, "Popen", start):
            with self.assertRaises(SystemExit) as stopped:
                fast_mutate.run_tests(self.runner(tmp, "exec sleep 60"), tmp, ["T"])
        self.assertEqual(143, stopped.exception.code)
        self.assertEqual(-signal.SIGTERM, started[0].returncode)
        self.assertEqual([], list(HERE.glob("tmp.*")))

    def test_a_runner_that_cannot_start_leaves_no_folder(self):
        with self.assertRaises(FileNotFoundError):
            fast_mutate.run_tests("/nonexistent/run.sh", ".", ["T"])
        self.assertEqual([], list(HERE.glob("tmp.*")))
        self.assertIsNone(fast_mutate.held)

    def test_a_process_that_outlives_kill_is_reported(self):
        def gone(pid, signum):
            raise ProcessLookupError
        err = io.StringIO()
        with mock.patch.object(fast_mutate, "session_processes", lambda sid: [sid]), \
                mock.patch.object(fast_mutate, "GRACE_S", 0.01), \
                mock.patch.object(fast_mutate.os, "kill", gone), contextlib.redirect_stderr(err):
            fast_mutate.end_session(mock.Mock(pid=7))
        self.assertEqual("still running after KILL: [7]\n", err.getvalue())

    def test_a_signal_during_a_mutant_restores_the_file(self):
        for signum in (signal.SIGTERM, signal.SIGHUP):
            with self.subTest(signum), tempfile.TemporaryDirectory() as tmp:
                tools, root = pathlib.Path(tmp) / "tools", pathlib.Path(tmp) / "wt"
                tools.mkdir()
                root.mkdir()
                shutil.copy(HERE / "fast-mutate.py", tools)
                fake = fake_runner(tools, 0)
                started = tools / "started"
                fake.write_text(fake.read_text().replace(
                    "cat <<", f"touch '{started}'; exec sleep 60\ncat <<", 1))
                fake.rename(tools / "fast-test.sh")
                (root / "A.java").write_text("class A { int x = 1; }\n")
                commit_all(root)
                mutants = tools / "m.json"
                mutants.write_text(json.dumps([{"name": "m1", "file": "A.java", "old": "x = 1", "new": "x = 2"}]))
                run = subprocess.Popen([sys.executable, str(tools / "fast-mutate.py"), str(root), str(mutants), "T"],
                                       stdout=subprocess.DEVNULL)
                try:
                    end = time.monotonic() + 30
                    while not started.exists() and run.poll() is None and time.monotonic() < end:
                        time.sleep(0.02)
                    self.assertTrue(started.exists(), "the mutant's test run never started")
                    self.assertIn("x = 2", (root / "A.java").read_text())
                    run.send_signal(signum)
                    run.send_signal(signum)  # a second one must not stop the restore
                    self.assertEqual(128 + signum, run.wait(timeout=30))
                finally:
                    run.kill()
                    run.wait(timeout=30)
                self.assertEqual("class A { int x = 1; }\n", (root / "A.java").read_text())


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

DISABLED = """
import org.junit.jupiter.api.Disabled;
import org.junit.jupiter.api.Test;

class OffTest {
  @Disabled @Test void off() {}
}
"""


@unittest.skipUnless(shutil.which("javac") and jupiter_jars(), "needs a JDK and JUnit jars in ~/.m2")
class RunTestsTest(unittest.TestCase):
    def run_tests(self, name, source):
        with tempfile.TemporaryDirectory() as tmp:
            (pathlib.Path(tmp) / f"{name}.java").write_text(source, encoding="utf-8")
            cp = jupiter_jars()
            subprocess.run(["javac", "-proc:none", "-d", tmp, "-cp", cp,
                            str(HERE / "RunTests.java"), f"{tmp}/{name}.java"], check=True)
            return subprocess.run(["java", "-cp", f"{tmp}:{cp}", "RunTests", name],
                                  capture_output=True, text=True, timeout=60)

    def test_only_disabled_tests_is_not_a_pass(self):
        r = self.run_tests("OffTest", DISABLED)
        self.assertEqual((2, "TESTS 0 FAILED 0\n"), (r.returncode, r.stdout))

    def test_only_assertion_failures_are_printed_as_fail(self):
        r = self.run_tests("SampleTest", SAMPLE)
        lines = r.stdout.splitlines()
        self.assertEqual(1, r.returncode)
        self.assertEqual("TESTS 3 FAILED 3", lines[0])
        self.assertEqual({"FAIL asserts()", "FAIL wrapped()", "ERROR crashes()"},
                         {line.split(" :: ")[0] for line in lines[1:]})


if __name__ == "__main__":
    unittest.main()
