import contextlib
import datetime
import io
import json
import os
import pathlib
import subprocess
import tempfile
import unittest
from unittest import mock

import deep_review_due as due


def pr(number, *files, author="me", title="change", branch="feature"):
    return {"number": number, "mergedAt": f"2026-01-01T{number:04d}Z", "author": {"login": author},
            "title": title, "headRefName": branch,
            "files": [{"path": p} for p in files or ("src/A.java",)]}


class DeepReviewDueTest(unittest.TestCase):
    def test_counts_only_code_prs_since_the_last_deep_review(self):
        prs = [pr(1), pr(2, branch="deep-review/2026-01-01"), pr(3),
               pr(4, "README.md", "docs/x.py"), pr(5, ".github/workflows/ci.yml"),
               pr(6, "pom.xml", author="app/dependabot"), pr(7, "a/SKILL.md"),
               pr(8, "templates/agents/x.md"), pr(9, "tools/requirements.txt")]
        self.assertEqual({"status": "not-due", "count": 4, "last": 2}, due.check(prs))

    def test_due_at_the_cadence_and_a_deferral_ends_at_the_ceiling(self):
        prs = [pr(n) for n in range(1, 30)]
        self.assertEqual("due", due.check(prs[:10])["status"])
        self.assertEqual("deferred", due.check(prs, deferred=True)["status"])
        self.assertEqual("due", due.check(prs + [pr(30)], deferred=True)["status"])

    def test_memory_can_name_a_later_review_and_a_title_marks_one(self):
        prs = [pr(1, title="Deep review: 2026-01-01"), pr(2), pr(3)]
        self.assertEqual(2, due.check(prs)["count"])
        self.assertEqual(1, due.check(prs, since=prs[1]["mergedAt"])["count"])

    def test_a_truncated_file_list_counts_as_code(self):
        self.assertTrue(due.changes_code(pr(1, *[f"docs/{i}.md" for i in range(100)])))

    def test_reads_every_merged_pr_and_prints_the_result(self):
        pages = [[pr(n) for n in range(1, 201)], [pr(n) for n in range(1, 202)]]
        replies = [subprocess.CompletedProcess([], 0, json.dumps(p), "") for p in pages]
        out = io.StringIO()
        with mock.patch.object(due.subprocess, "run", side_effect=replies) as run:
            with contextlib.redirect_stdout(out):
                due.main(["--base", "main"])
        self.assertEqual(201, json.loads(out.getvalue())["count"])
        self.assertIn("800", run.call_args.args[0])

    def run_since(self, since, prs):
        """(exit code, printed result or None, stderr) of a run with this --since."""
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(due, "merged_prs", return_value=prs), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                due.main(["--base", "main", "--since", since])
                code = 0
            except SystemExit as e:
                code = e.code
        return code, json.loads(out.getvalue()) if out.getvalue() else None, err.getvalue()

    def test_a_since_that_is_no_past_time_is_refused_and_never_not_due(self):
        prs = [pr(n) for n in range(1, 31)]
        future = (datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(days=2)).isoformat()
        for bad in ("PR #34", "unknown", "2026-13-01", future, "0001-01-01T00:00:00+14:00"):
            code, result, err = self.run_since(bad, prs)
            self.assertEqual((2, None), (code, result), bad)
            self.assertIn("--since", err)
        self.assertEqual("due", self.run_since("", prs)[1]["status"])

    def test_since_is_compared_in_utc(self):
        merged = dict(pr(1), mergedAt="2026-01-01T10:00:00Z")
        for since, count in (("2026-01-01T11:30:00+02:00", 1),  # 09:30 UTC, before the merge
                             ("2026-01-01T08:30:00-02:00", 0),  # 10:30 UTC, after it
                             ("2026-01-01T09:59:59", 1), ("2026-01-01T10:00:00Z", 0), ("2026-01-01", 1)):
            self.assertEqual(count, self.run_since(since, [merged])[1]["count"], since)

    def test_a_failed_gh_call_is_an_error_not_an_empty_list(self):
        with tempfile.TemporaryDirectory() as tmp:
            gh = pathlib.Path(tmp) / "gh"
            gh.write_text("#!/bin/sh\necho '[]'\nexit 1\n", encoding="utf-8")
            gh.chmod(0o700)
            with mock.patch.dict(os.environ, PATH=f"{tmp}{os.pathsep}{os.environ['PATH']}"):
                with self.assertRaises(subprocess.CalledProcessError):
                    due.merged_prs("main")


if __name__ == "__main__":
    unittest.main()
