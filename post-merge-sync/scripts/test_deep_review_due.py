import contextlib
import io
import json
import subprocess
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


if __name__ == "__main__":
    unittest.main()
