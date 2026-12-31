"""Tests for templates/agents/wait-ci.sh, run against stub `gh` and `sleep` commands."""

import json
import os
import re
import shutil
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent.parent / "templates" / "agents" / "wait-ci.sh"

# Each `gh pr checks` or `gh pr view` read takes the next reply in its queue; the last one repeats.
# A reply file is the exit code on its first line, then the output (stderr when the code is not 0).
STUB = r"""#!/usr/bin/env bash
dir=$(dirname "$0")
args=$*
echo "${args//$'\n'/ }" >> "$dir/calls" # one line per call
case "$*" in
  *--watch*) [ -f "$dir/slow" ] && exec "$REAL_SLEEP" 20; exit 1 ;;
  "pr checks"*) queue=checks ;;
  "pr view"*) queue=view ;;
  "run list"*) queue=runs ;;
esac
n=$(cat "$dir/$queue.n" 2>/dev/null || echo 0)
echo $((n + 1)) > "$dir/$queue.n"
while [ ! -f "$dir/$queue.$n" ]; do n=$((n - 1)); done
code=$(head -n 1 "$dir/$queue.$n")
if [ "$code" = 0 ]; then tail -n +2 "$dir/$queue.$n"; else tail -n +2 "$dir/$queue.$n" >&2; fi
exit "$code"
"""

GREEN = (0, "pass\tbuild\nskipping\tdocs")
PENDING = (0, "pass\tbuild\npending\te2e")
NETWORK = (1, "error connecting to api.github.com")
NONE_YET = (1, "no checks reported on the 'x' branch")
NO_RUNS = (0, "runs")  # what the script's query prints when every run is finished
BUILD_RUN = (0, "runs\npending\tworkflow run: CI")
NOT_STARTED = (0, "runs\nfail\tworkflow run: CI (could not start)")
NOT_APPROVED = (0, "runs\npending\tworkflow run: CI (needs approval)")
OID = "abc1234" + "0" * 33
NEW = "def5678" + "0" * 33


def state(name, oid=OID):
    return (0, f"{name} {oid}")


CLEAN = state("CLEAN")
# Records its arguments, then behaves as the real command.
TIMEOUT = r"""#!/usr/bin/env bash
args=$*
echo "${args//$'\n'/ }" >> "$(dirname "$0")/timeouts"
exec "$REAL_TIMEOUT" "$@"
"""


class WaitCiTest(unittest.TestCase):
    def run_script(self, checks, view=(CLEAN,), args=("7",), slow=False, runs=(NO_RUNS,)):
        with tempfile.TemporaryDirectory() as tmp:
            bin_dir = Path(tmp)
            (bin_dir / "gh").write_text(STUB)
            (bin_dir / "sleep").write_text('#!/usr/bin/env bash\necho "$1" >> "$(dirname "$0")/sleeps"\n')
            (bin_dir / "timeout").write_text(TIMEOUT)
            if slow:
                (bin_dir / "slow").touch()
            for name in ("gh", "sleep", "timeout"):
                (bin_dir / name).chmod(0o755)
            for queue, replies in (("checks", checks), ("view", view), ("runs", runs)):
                for i, (code, text) in enumerate(replies):
                    (bin_dir / f"{queue}.{i}").write_text(f"{code}\n{text}\n")
            env = dict(os.environ, PATH=f"{tmp}{os.pathsep}{os.environ['PATH']}",
                       REAL_SLEEP=shutil.which("sleep"), REAL_TIMEOUT=shutil.which("timeout"))
            done = subprocess.run(["bash", str(SCRIPT), *args], env=env, capture_output=True,
                                  text=True, timeout=60)
            read = lambda f: f.read_text().splitlines() if f.exists() else []
            self.calls = read(bin_dir / "calls")
            self.sleeps = [int(s) for s in read(bin_dir / "sleeps")]
            self.timeouts = read(bin_dir / "timeouts")
            return done.returncode, done.stdout

    def test_green_and_clean(self):
        self.assertEqual((0, "CLEAN abc1234\n"), self.run_script([GREEN]))

    def test_red_check_is_named(self):
        for bucket in ("fail", "cancel"):
            code, out = self.run_script([(0, f"pass\tbuild\n{bucket}\te2e")])
            self.assertEqual(1, code)
            self.assertIn(f"{bucket}\te2e", out)

    def test_waits_while_pending_then_reports_green(self):
        self.assertEqual(0, self.run_script([PENDING, GREEN])[0])
        self.assertTrue(any("--watch" in c for c in self.calls))

    def test_still_pending_is_not_red(self):
        code, out = self.run_script([PENDING], args=("7", "0"))
        self.assertEqual(2, code)
        self.assertIn("still pending", out)
        self.assertIn("pending\te2e", out)

    def test_red_wins_over_pending_at_the_time_limit(self):
        self.assertEqual(1, self.run_script([(0, "fail\tbuild\npending\te2e")], args=("7", "0"))[0])

    def test_watcher_errors_are_retried(self):
        self.assertEqual(0, self.run_script([NETWORK, NETWORK, NETWORK, NETWORK, GREEN])[0])

    def test_lasting_watcher_error_is_neither_red_nor_green(self):
        code, out = self.run_script([NETWORK])
        self.assertEqual(3, code)
        self.assertIn("error connecting", out)
        self.assertEqual(5, sum(c.startswith("pr view") for c in self.calls))

    def test_checks_not_registered_yet_do_not_count_as_errors(self):
        self.assertEqual(0, self.run_script([NONE_YET] * 8 + [GREEN])[0])

    def test_no_checks_by_the_time_limit(self):
        self.assertEqual(3, self.run_script([NONE_YET], args=("7", "0"))[0])

    def test_merge_state_not_clean(self):
        self.assertEqual((4, "BEHIND abc1234\n"),
                         self.run_script([GREEN], view=[state("BEHIND")]))

    def test_unknown_merge_state_is_read_again(self):
        self.assertEqual(0, self.run_script([GREEN], view=[state("UNKNOWN"), state("UNKNOWN"), CLEAN])[0])

    def test_unreadable_merge_state(self):
        self.assertEqual(3, self.run_script([GREEN], view=[CLEAN, NETWORK])[0])

    def test_repository_is_named_in_every_call(self):
        self.assertEqual(0, self.run_script([PENDING, GREEN], args=("7", "-R", "o/r"))[0])
        self.assertEqual([], [c for c in self.calls if not c.endswith("-R o/r")])

    def test_bad_arguments_do_not_look_red(self):
        for args in ((), ("x",), ("7", "soon"), ("7", "-R"), ("7", "-R", ""), ("7", "-R", "o"),
                     ("7", "--head"), ("7", "--head", ""), ("7", "--fast"), ("7", "1", "2")):
            self.assertEqual(64, self.run_script([GREEN], args=args)[0], args)

    def test_pushed_head_must_be_the_one_judged(self):
        args = ("7", "--head", NEW)
        code, out = self.run_script([GREEN], view=[CLEAN, state("CLEAN", NEW)], args=args)
        self.assertEqual((0, "CLEAN def5678\n"), (code, out))
        code, out = self.run_script([GREEN], args=("7", "0", "--head", NEW))
        self.assertEqual(3, code)
        self.assertIn("not def5678", out)
        self.assertEqual(0, self.run_script([GREEN], args=("7", "--head", "abc1234"))[0])

    def test_head_moving_between_reads_is_read_again(self):
        code, out = self.run_script([GREEN, (0, "fail\tbuild")],
                                    view=[CLEAN, state("CLEAN", NEW)])
        self.assertEqual(1, code)
        self.assertIn("def5678", out)

    def test_unknown_bucket_is_never_green(self):
        self.assertEqual(3, self.run_script([(0, "pass\ta\nmystery\tb")])[0])

    def test_cancelled_beats_pending_at_the_time_limit(self):
        self.assertEqual(1, self.run_script([(0, "cancel\ta\npending\tb")], args=("7", "0"))[0])

    def test_scattered_watcher_errors_do_not_add_up(self):
        replies = [NETWORK, NETWORK, NETWORK, PENDING] * 3 + [GREEN]
        self.assertEqual(0, self.run_script(replies)[0])

    def test_backoff_grows_and_never_passes_the_deadline(self):
        self.run_script([NETWORK])
        self.assertEqual([2, 4, 6, 8], [s // 10 for s in self.sleeps])
        self.run_script([NETWORK], args=("7", "30"))
        self.assertTrue(all(0 < s <= 30 for s in self.sleeps), self.sleeps)

    def test_every_gh_read_has_a_timeout(self):
        self.run_script([GREEN])
        self.assertEqual(["60 gh"] * 4, [t[:5] for t in self.timeouts])

    def test_passing_checks_are_not_green_while_a_run_has_jobs_to_register(self):
        # `Build & test` needs the first job, so its check appears only when that job is done.
        late = (0, "pass\tcompile\nfail\tBuild & test")
        code, out = self.run_script([(0, "pass\tcompile"), late], runs=[BUILD_RUN, NO_RUNS])
        self.assertEqual(1, code)
        self.assertIn("fail\tBuild & test", out)
        self.assertEqual([10], self.sleeps)  # never a loop without a pause
        blocked = self.run_script([GREEN], view=[state("BLOCKED"), CLEAN], runs=[BUILD_RUN, NO_RUNS])
        self.assertEqual((0, "CLEAN abc1234\n"), blocked)

    def test_the_runs_of_the_head_are_read_before_the_checks(self):
        self.run_script([GREEN])
        kinds = [c.split(" -", 1)[0] for c in self.calls]
        self.assertLess(kinds.index("run list"), kinds.index("pr checks 7"))
        self.assertIn(f"--commit {OID} ", self.calls[kinds.index("run list")])

    def test_a_run_that_never_finishes_is_still_pending_and_named(self):
        code, out = self.run_script([GREEN], args=("7", "0"), runs=[BUILD_RUN])
        self.assertEqual(2, code)
        self.assertIn("pending\tworkflow run: CI\n", out)

    def test_a_red_check_does_not_wait_for_an_unfinished_run(self):
        self.assertEqual(1, self.run_script([(0, "fail\tbuild")], runs=[BUILD_RUN])[0])
        self.assertEqual([], self.sleeps)

    def test_an_unreadable_run_list_is_a_watcher_problem_never_green(self):
        for reply in (NETWORK, (0, ""), (0, "something else")):
            code, out = self.run_script([GREEN], runs=[reply])
            self.assertEqual(3, code, reply)
            self.assertIn("watcher problem", out)
        self.assertEqual(0, self.run_script([GREEN], runs=[NETWORK, NO_RUNS])[0])

    def test_a_workflow_that_could_not_start_is_red_and_named(self):
        for checks in (GREEN, NONE_YET):
            code, out = self.run_script([checks], runs=[NOT_STARTED])
            self.assertEqual((1, "CLEAN abc1234\nfail\tworkflow run: CI (could not start)\n"), (code, out))
        self.assertEqual(1, self.run_script([PENDING], args=("7", "0"), runs=[NOT_STARTED])[0])

    def test_a_run_that_needs_approval_is_pending_and_named(self):
        for checks in (GREEN, NONE_YET):
            code, out = self.run_script([checks], args=("7", "0"), runs=[NOT_APPROVED])
            self.assertEqual(2, code)
            self.assertIn("pending\tworkflow run: CI (needs approval)\n", out)
        self.assertEqual(0, self.run_script([GREEN], runs=[NOT_APPROVED, NO_RUNS])[0])

    def query(self, runs):
        """What the script's own query prints for these runs, given oldest first and read newest first."""
        text = re.search(r"-q '(\"runs\".*?)'\)", SCRIPT.read_text(), re.S).group(1)
        listed = [{"databaseId": i, "workflowDatabaseId": 1, "event": "pull_request", "status": "completed",
                   "conclusion": "", "workflowName": "CI", **run} for i, run in enumerate(runs)][::-1]
        done = subprocess.run(["jq", "-r", text], input=json.dumps(listed), capture_output=True, text=True, timeout=30)
        return done.stdout.splitlines()

    @unittest.skipUnless(shutil.which("jq"), "needs jq")
    def test_only_runs_the_push_or_the_pr_started_are_waited_for(self):
        waited = ("push", "pull_request", "pull_request_target", "dynamic")
        for event in (*waited, "workflow_dispatch", "deployment"):
            for status in ("completed", "queued", "waiting"):
                found = ["pending\tworkflow run: CI"] if event in waited and status != "completed" else []
                self.assertEqual(["runs", *found], self.query([{"event": event, "status": status}]), (event, status))

    @unittest.skipUnless(shutil.which("jq"), "needs jq")
    def test_only_the_newest_run_of_a_workflow_and_event_can_say_it_made_no_check(self):
        broken, held, good, cancelled = ({"conclusion": c} for c in (
            "startup_failure", "action_required", "success", "cancelled"))
        red, waits = "fail\tworkflow run: CI (could not start)", "pending\tworkflow run: CI (needs approval)"
        self.assertEqual(["runs", red], self.query([good, broken]))
        self.assertEqual(["runs", waits], self.query([good, held]))
        self.assertEqual(["runs"], self.query([broken, held, good]))
        self.assertEqual(["runs"], self.query([cancelled, good]))
        self.assertEqual(["runs"], self.query([good, cancelled]))
        self.assertEqual(["runs", "pending\tworkflow run: CI"], self.query([broken, {"status": "queued"}]))
        for other in ({"workflowDatabaseId": 2}, {"event": "push"}):
            self.assertEqual(["runs", red], self.query([broken, {**good, **other}]))
        self.assertEqual(["runs"], self.query([{**broken, "event": "schedule"}]))

    def test_a_hanging_watch_is_cut_at_the_limit(self):
        start = time.monotonic()
        self.assertEqual(2, self.run_script([PENDING], args=("7", "2"), slow=True)[0])
        self.assertLess(time.monotonic() - start, 10)

    def test_default_limit_ends_before_a_600_second_foreground_call(self):
        self.assertEqual(0, self.run_script([PENDING, GREEN])[0])
        watch = [int(t.split()[0]) for t in self.timeouts if "--watch" in t]
        self.assertEqual(1, len(watch))
        self.assertTrue(420 < watch[0] <= 480, watch)

    def test_leading_zero_limit_is_decimal(self):
        self.assertEqual(2, self.run_script([PENDING, PENDING, GREEN], args=("7", "0"))[0])
        self.assertEqual(0, self.run_script([PENDING, GREEN], args=("7", "0900"))[0])

    def test_merge_state_reads_stop_at_the_time_limit(self):
        self.assertEqual(4, self.run_script([GREEN], view=[state("UNKNOWN")], args=("7", "0"))[0])
        self.assertEqual(2, sum(c.startswith("pr view") for c in self.calls))

    def test_checks_not_registered_yet_resets_the_error_count(self):
        replies = [NETWORK] * 3 + [NONE_YET] + [NETWORK] * 3 + [GREEN]
        self.assertEqual(0, self.run_script(replies)[0])


if __name__ == "__main__":
    unittest.main()
