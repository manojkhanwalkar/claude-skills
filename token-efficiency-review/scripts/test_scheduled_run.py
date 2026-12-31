import contextlib
import datetime
import io
import os
import pathlib
import sys
import tempfile
import unittest
from unittest import mock

import scheduled_run

def block(stamp=None, body="# Report\n\ntotal 5", begin=None, end=None):
    stamp = stamp or datetime.datetime.now().astimezone().isoformat(timespec="seconds")
    begin = begin or f"=== TOKEN-EFFICIENCY REPORT BEGIN generated={stamp} ==="
    end = end or "=== TOKEN-EFFICIENCY REPORT END ==="
    return f"{begin}\n{body}\n{end}\n"


class ScheduledRunTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.state = pathlib.Path(tmp.name) / "state"
        self.notified = mock.patch.object(scheduled_run, "notify").start()
        self.addCleanup(mock.patch.stopall)

    def run_with(self, *command):
        self.out, self.err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(self.out), contextlib.redirect_stderr(self.err):
            return scheduled_run.main(["--state", str(self.state), "--", *command])

    def prints(self, text, code=0):
        script = "import sys; sys.stdout.write(sys.argv[1]); sys.exit(int(sys.argv[2]))"
        return self.run_with(sys.executable, "-c", script, text, str(code))

    def files(self):
        return {p.relative_to(self.state).as_posix(): p.read_text()
                for p in self.state.rglob("*") if p.is_file()}

    def seed(self):
        (self.state / "reports").mkdir(parents=True)
        for name in ("reports/latest.md", "last-run"):
            (self.state / name).write_text("old")
        return self.files()

    def rejects(self, text, why, code=0):
        before = self.files() if self.state.exists() else self.seed()
        self.notified.reset_mock()
        self.assertEqual(code or 1, self.prints(text, code))
        self.assertIn(why, self.notified.call_args.args[0])
        self.assertEqual(before, self.files())
        self.assertIn(text[:200], self.out.getvalue())

    def test_a_printed_report_is_saved_for_the_user_only(self):
        stamp = datetime.datetime.now().astimezone().isoformat(timespec="seconds")
        text = "Here it is.\n" + block(stamp) + "Done.\n"
        self.assertEqual(0, self.prints(text))
        report = "# Report\n\ntotal 5\n"
        self.assertEqual({f"reports/{stamp[:10]}.md": report, "reports/latest.md": report,
                          "last-run": stamp + "\n"}, self.files())
        for name in self.files():
            self.assertEqual(0o600, (self.state / name).stat().st_mode & 0o777, name)
        self.assertEqual(text, self.out.getvalue())
        self.notified.assert_called_once_with(
            f"Report saved to {self.state / 'reports' / 'latest.md'}", "Token-efficiency review")

    def test_output_without_a_report_fails_and_touches_nothing(self):
        self.rejects("I was refused\n", "no report was printed")

    def test_the_command_exit_code_is_kept_and_its_report_ignored(self):
        self.rejects(block(), "exit 7", code=7)

    def test_malformed_blocks_are_rejected(self):
        for text in (block() + block(),
                     block(body="=== TOKEN-EFFICIENCY REPORT END ==="),
                     block().replace("=== TOKEN-EFFICIENCY REPORT END ===\n", ""),
                     block(begin="=== TOKEN-EFFICIENCY REPORT END ===",
                           end="=== TOKEN-EFFICIENCY REPORT END ==="),
                     block(stamp="../../etc"),
                     block(stamp="2026-12-30")):
            with self.subTest(text=text):
                self.rejects(text, "malformed")
        self.rejects(block(body="  "), "empty")

    def test_a_timestamp_that_is_not_from_this_run_is_rejected(self):
        self.rejects(block(stamp="2001-01-01T00:00:00+00:00"), "not from this run")
        self.rejects(block(stamp="2999-01-01T00:00:00+00:00"), "not from this run")
        self.rejects(block(stamp="2026-13-45T00:00:00+00:00"), "nothing saved")

    def test_output_over_the_limit_is_rejected_but_echoed_whole(self):
        text = block()
        script = "import sys; sys.stdout.write(sys.argv[1] + 'x' * int(sys.argv[2]))"
        size = scheduled_run.MAX_OUTPUT_BYTES
        self.assertEqual(1, self.run_with(sys.executable, "-c", script, text, str(size)))
        self.assertIn("over 200000 bytes", self.notified.call_args.args[0])
        self.assertEqual(text + "x" * size, self.out.getvalue())
        self.assertFalse(self.state.exists())

    def test_a_failed_write_keeps_last_run_and_leaves_no_temporary_file(self):
        before = self.seed()
        with mock.patch.object(scheduled_run.os, "fsync", side_effect=OSError("disk full")):
            self.assertEqual(1, self.prints(block()))
        self.assertIn("disk full", self.notified.call_args.args[0])
        self.assertEqual(before, self.files())

    def test_the_clock_slack_is_about_a_minute_each_way(self):
        now = datetime.datetime.now().astimezone()
        for minutes in (-3, 3):
            stamp = (now + datetime.timedelta(minutes=minutes)).isoformat(timespec="seconds")
            self.rejects(block(stamp), "not from this run")

    def test_a_marker_with_trailing_text_is_rejected_but_trailing_spaces_are_not(self):
        self.rejects(block().replace(" ===\n", " === x\n", 1), "malformed")
        self.assertEqual(0, self.prints(block().replace("===\n", "===  \r\n")))

    def test_the_file_date_is_local_and_control_characters_are_dropped(self):
        now = datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0)
        far = datetime.timezone(-datetime.timedelta(hours=23, minutes=59))
        self.assertEqual(0, self.prints(block(now.astimezone(far).isoformat(),
                                              "a\tb\x1b]0;x\x07")))
        day = now.astimezone().date()
        self.assertEqual("a\tb]0;x\n", self.files()[f"reports/{day}.md"])

    def test_last_run_is_not_moved_when_a_replace_fails_part_way(self):
        self.seed()
        real = os.replace

        def replace(source, target):
            if target.name == "latest.md":
                raise OSError("no")
            real(source, target)

        with mock.patch.object(scheduled_run.os, "replace", replace):
            self.assertEqual(1, self.prints(block()))
        self.assertEqual("old", self.files()["last-run"])
        self.assertFalse([name for name in self.files() if ".tmp-" in name])

    def test_a_failing_echo_still_saves_the_report(self):
        class Full(io.StringIO):
            def write(self, _):
                raise OSError("full")

        err = io.StringIO()
        with contextlib.redirect_stdout(Full()), contextlib.redirect_stderr(err):
            code = scheduled_run.main(["--state", str(self.state), "--", sys.executable, "-c",
                                       "import sys; print(sys.argv[1])", block()])
        self.assertEqual(0, code)
        self.assertIn("could not echo", err.getvalue())
        self.assertIn("last-run", self.files())

    def test_a_capture_file_that_cannot_be_made_notifies(self):
        with mock.patch.object(scheduled_run.tempfile, "TemporaryFile", side_effect=OSError("ro")):
            self.assertEqual(1, self.run_with("unused"))
        self.assertIn("nothing saved: ro", self.notified.call_args.args[0])

    def test_a_timeout_fails_and_a_signal_is_a_failure_exit(self):
        expired = scheduled_run.subprocess.TimeoutExpired("claude", 1700)
        with mock.patch.object(scheduled_run.subprocess, "run", side_effect=expired) as run:
            self.assertEqual(1, self.run_with("unused"))
        self.assertEqual(1700, run.call_args.kwargs["timeout"])
        self.assertIn("did not finish", self.notified.call_args.args[0])
        self.assertEqual(1, self.run_with(sys.executable, "-c",
                                          "import os, signal; os.kill(os.getpid(), signal.SIGTERM)"))

    def test_a_command_that_cannot_start_fails(self):
        self.assertEqual(1, self.run_with(str(self.state / "missing")))
        self.assertIn("did not finish", self.notified.call_args.args[0])


class NotifyTest(unittest.TestCase):
    def test_sends_only_when_notify_send_exists_and_survives_its_failure(self):
        with mock.patch.object(scheduled_run.shutil, "which", return_value=None):
            with mock.patch.object(scheduled_run.subprocess, "run") as run:
                scheduled_run.notify("m")
                run.assert_not_called()
        with mock.patch.object(scheduled_run.shutil, "which", return_value="/bin/notify-send"):
            with mock.patch.object(scheduled_run.subprocess, "run", side_effect=OSError("x")) as run:
                with contextlib.redirect_stderr(io.StringIO()) as err:
                    scheduled_run.notify("m")
        self.assertEqual("m", run.call_args.args[0][-1])
        self.assertEqual(30, run.call_args.kwargs["timeout"])
        self.assertIn("notification failed", err.getvalue())


if __name__ == "__main__":
    unittest.main()
