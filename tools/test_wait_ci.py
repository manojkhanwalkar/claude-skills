"""Tests for templates/agents/wait-ci.sh, run against stub `gh` and `sleep` commands."""

import os
import subprocess
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent.parent / "templates" / "agents" / "wait-ci.sh"

# Each `gh pr checks` or `gh pr view` read takes the next reply in its queue; the last one repeats.
# A reply file is the exit code on its first line, then the output (stderr when the code is not 0).
STUB = r"""#!/usr/bin/env bash
dir=$(dirname "$0")
echo "$*" >> "$dir/calls"
case "$*" in
  *--watch*) exit 1 ;;
  "pr checks"*) queue=checks ;;
  "pr view"*) queue=view ;;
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
CLEAN = (0, "CLEAN abc1234")


class WaitCiTest(unittest.TestCase):
    def run_script(self, checks, view=(CLEAN,), args=("7",)):
        with tempfile.TemporaryDirectory() as tmp:
            bin_dir = Path(tmp)
            (bin_dir / "gh").write_text(STUB)
            (bin_dir / "sleep").write_text("#!/usr/bin/env bash\nexit 0\n")
            for name in ("gh", "sleep"):
                (bin_dir / name).chmod(0o755)
            for queue, replies in (("checks", checks), ("view", view)):
                for i, (code, text) in enumerate(replies):
                    (bin_dir / f"{queue}.{i}").write_text(f"{code}\n{text}\n")
            env = dict(os.environ, PATH=f"{tmp}{os.pathsep}{os.environ['PATH']}")
            done = subprocess.run(["bash", str(SCRIPT), *args], env=env, capture_output=True,
                                  text=True, timeout=60)
            calls = bin_dir / "calls"
            self.calls = calls.read_text().splitlines() if calls.exists() else []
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
        self.assertEqual(5, len(self.calls))

    def test_checks_not_registered_yet_do_not_count_as_errors(self):
        self.assertEqual(0, self.run_script([NONE_YET] * 8 + [GREEN])[0])

    def test_no_checks_by_the_time_limit(self):
        self.assertEqual(3, self.run_script([NONE_YET], args=("7", "0"))[0])

    def test_merge_state_not_clean(self):
        self.assertEqual((4, "BEHIND abc1234\n"),
                         self.run_script([GREEN], view=[(0, "BEHIND abc1234")]))

    def test_unknown_merge_state_is_read_again(self):
        self.assertEqual(0, self.run_script([GREEN], view=[(0, "UNKNOWN abc1234"), CLEAN])[0])

    def test_unreadable_merge_state(self):
        self.assertEqual(3, self.run_script([GREEN], view=[NETWORK])[0])

    def test_repository_is_named_in_every_call(self):
        self.assertEqual(0, self.run_script([PENDING, GREEN], args=("7", "-R", "o/r"))[0])
        self.assertEqual([], [c for c in self.calls if not c.endswith("-R o/r")])

    def test_bad_arguments_do_not_look_red(self):
        for args in ((), ("x",), ("7", "soon"), ("7", "-R"), ("7", "--fast"), ("7", "1", "2")):
            self.assertEqual(64, self.run_script([GREEN], args=args)[0], args)


if __name__ == "__main__":
    unittest.main()
