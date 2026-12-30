import contextlib
import io
import pathlib
import sys
import tempfile
import unittest
from unittest import mock

import scheduled_run

WRITE = ("import pathlib,sys\n"
         "s = pathlib.Path(sys.argv[1])\n"
         "(s / 'reports').mkdir(exist_ok=True)\n"
         "for name in sys.argv[2:]:\n"
         "    (s / name).write_text('new')\n")


class ScheduledRunTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.state = pathlib.Path(tmp.name)
        self.notified = mock.patch.object(scheduled_run, "notify").start()
        self.addCleanup(mock.patch.stopall)

    def run_with(self, *command):
        with contextlib.redirect_stderr(io.StringIO()):
            return scheduled_run.main(["--state", str(self.state), "--", *command])

    def writes(self, *names):
        return self.run_with(sys.executable, "-c", WRITE, str(self.state), *names)

    def test_a_new_report_and_timestamp_is_success(self):
        self.assertEqual(0, self.writes("reports/latest.md", "last-run"))
        self.notified.assert_not_called()

    def test_exit_zero_without_a_new_report_fails_and_notifies(self):
        self.writes("reports/latest.md", "last-run")
        self.assertEqual(1, self.run_with(sys.executable, "-c", "print('I was refused')"))
        self.assertIn("latest.md or last-run", self.notified.call_args.args[0])
        self.assertEqual(1, self.writes("last-run"))

    def test_the_command_exit_code_is_kept(self):
        self.assertEqual(7, self.run_with(sys.executable, "-c", "raise SystemExit(7)"))
        self.notified.assert_called_once()

    def test_a_command_that_cannot_start_fails(self):
        self.assertEqual(1, self.run_with(str(self.state / "missing")))
        self.notified.assert_called_once()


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
        self.assertIn("notification failed", err.getvalue())


if __name__ == "__main__":
    unittest.main()
