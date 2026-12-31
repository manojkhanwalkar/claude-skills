"""Tests for pr-review/scripts/changed-lines.sh, run in scratch repositories."""

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent.parent / "pr-review" / "scripts" / "changed-lines.sh"


def java(methods, comment="", name="A"):
    """A class of 2 + 3 lines per method, plus one line per method when it has a comment."""
    doc = f"  /** {comment} */\n" if comment else ""
    return f"class {name} {{\n" + "".join(f"{doc}  int m{i}() {{\n    return {i};\n  }}\n"
                                         for i in range(methods)) + "}\n"


class ChangedLinesTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.repo = self.root / "repo"
        self.repo.mkdir()
        self.env = {**os.environ, "GIT_CONFIG_GLOBAL": "/dev/null", "TMPDIR": str(self.root / "tmp")}
        (self.root / "tmp").mkdir()
        self.git("init", "-q", "-b", "pr")
        self.commit("start", {"Old.java": java(3, name="Old")})
        self.set_base()

    def git(self, *args):
        return subprocess.run(["git", "-C", str(self.repo), "-c", "user.name=t", "-c", "user.email=t@example.com",
                               *args], env=self.env, check=True, timeout=60, capture_output=True, text=True).stdout

    def set_base(self):
        self.git("update-ref", "refs/remotes/origin/main", "HEAD")

    def commit(self, message, files):
        for name, text in files.items():
            (self.repo / name).write_text(text, encoding="utf-8")
        self.git("add", "-A")
        self.git("commit", "-q", "--allow-empty", "-m", message)

    def run_script(self, *args, script=SCRIPT):
        return subprocess.run([str(script), *args], cwd=self.repo, env=self.env,
                              capture_output=True, text=True, timeout=60)

    def assert_count(self, lines, *options, script=SCRIPT):
        done = self.run_script("origin/main", *options, script=script)
        self.assertEqual((0, f"{lines}\n"), (done.returncode, done.stdout), done.stderr)
        # Nothing stays behind: no worktree, no temporary folder.
        self.assertEqual(1, len(self.git("worktree", "list").splitlines()))
        self.assertEqual([], list((self.root / "tmp").iterdir()))

    def test_a_comment_reworded_by_a_second_pass_is_left_out_once(self):
        self.commit("Add A", {"A.java": java(85)})
        self.commit("Docs: first pass", {"A.java": java(85, "Method.")})
        self.assert_count(257)
        self.commit("Docs: second pass", {"A.java": java(85, "Returns its number.")})
        self.assert_count(257)
        self.assert_count(342, "--all")

    def test_the_prs_own_comments_count_when_documenter_rewords_them(self):
        self.commit("Add A", {"A.java": java(80, "x")})
        self.commit("Docs: reword", {"A.java": java(80, "Returns its number.")})
        self.assert_count(322)

    def test_only_a_comment_only_commit_with_a_docs_subject_is_left_out(self):
        self.commit("Docs: add A", {"A.java": java(100)})
        self.assert_count(302)
        self.commit("Add B\n\nDocs: also in the body", {"B.java": java(66, name="B")})
        self.assert_count(502)
        self.commit("Comment A", {"A.java": java(100, "Returns its number.")})
        self.assert_count(602)
        self.commit("Docs: comment Old", {"Old.java": java(3, "Returns its number.", "Old")})
        self.assert_count(602)

    def test_comments_that_a_later_commit_deletes_are_not_taken_off_the_code(self):
        self.commit("Add A", {"A.java": java(85)})
        self.commit("Docs: first pass", {"A.java": java(85, "Returns its number.")})
        self.commit("Drop the comments", {"A.java": java(85)})
        self.assert_count(257)
        self.commit("Add B", {"B.java": java(27, name="B")})
        self.assert_count(340)

    def test_a_fix_after_documenter_adds_its_own_lines_only(self):
        self.commit("Add A", {"A.java": java(60)})
        self.commit("Docs: first pass", {"A.java": java(60, "Returns its number.")})
        self.commit("Fix", {"B.java": java(1, name="B")})  # committed, never pushed anywhere
        self.assert_count(187)
        self.commit("Fix more", {"B.java": java(23, name="B")})
        self.assert_count(253)

    def test_a_merge_of_the_base_is_not_counted_as_the_prs_work(self):
        self.commit("Add A", {"A.java": java(60)})
        self.commit("Docs: first pass", {"A.java": java(60, "Returns its number.")})
        self.git("checkout", "-q", "-b", "base", "origin/main")
        self.commit("Base work", {"C.java": java(100, name="C")})
        self.set_base()
        self.git("checkout", "-q", "pr")
        self.git("merge", "-q", "--no-ff", "-m", "Docs: merge", "base")
        self.assert_count(242)  # the merge can't be split from the PR's work: the whole diff

    def test_without_the_comment_check_everything_counts(self):
        alone = self.root / "alone" / "pr-review" / "scripts" / SCRIPT.name
        alone.parent.mkdir(parents=True)
        shutil.copy(SCRIPT, alone)
        self.commit("Add A", {"A.java": java(80)})
        self.commit("Docs: first pass", {"A.java": java(80, "Returns its number.")})
        self.assert_count(322, script=alone)

    def test_a_deletion_counts_and_an_empty_pr_is_zero(self):
        self.assert_count(0)
        self.git("rm", "-q", "Old.java")
        self.commit("Remove Old", {})
        self.assert_count(11)

    def test_no_count_is_printed_when_git_cannot_tell(self):
        for args in (("origin/nope",), ("origin/main", "--al"), ("a", "b", "c")):
            done = self.run_script(*args)
            self.assertEqual("", done.stdout, args)
            self.assertNotEqual(0, done.returncode, args)


if __name__ == "__main__":
    unittest.main()
