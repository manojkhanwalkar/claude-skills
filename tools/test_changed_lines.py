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

    def test_the_prs_attributes_hide_no_lines(self):
        marks = ("-diff", "binary", "-text", "linguist-generated", "diff=hide")
        self.git("config", "diff.hide.binary", "true")
        self.git("config", "diff.hide.textconv", "true")
        for mark in marks:
            with self.subTest(mark=mark):
                self.git("reset", "-q", "--hard", "origin/main")
                self.commit("Add Big", {"Big.java": java(200, name="Big"), ".gitattributes": f"*.java {mark}\n"})
                self.assert_count(603)
                self.assert_count(603, "--all")

    def test_the_users_git_settings_hide_no_lines(self):
        (self.repo / "sub").mkdir()
        self.commit("Add A", {"sub/keep": "", "A.java": java(100)})
        attributes = self.root / "attributes"
        attributes.write_text("*.java -diff\n", encoding="utf-8")
        for name, value in (("core.attributesFile", str(attributes)), ("core.bigFileThreshold", "10"),
                            ("color.diff", "always"), ("diff.external", "true"), ("diff.noprefix", "true"),
                            ("diff.relative", "true"), ("log.showSignature", "true")):
            with self.subTest(config=name):
                self.git("config", name, value)
                done = subprocess.run([str(SCRIPT), "origin/main"], cwd=self.repo / "sub", env=self.env,
                                      capture_output=True, text=True, timeout=60)
                self.assertEqual("302\n", done.stdout, done.stderr)
                self.git("config", "--unset", name)

    def test_a_replace_ref_hides_no_lines(self):
        self.commit("Add A", {"A.java": java(100)})
        empty = self.git("hash-object", "-w", "Old.java").strip()
        self.git("replace", self.git("rev-parse", "HEAD:A.java").strip(), empty)
        self.assert_count(302)

    def test_renames_and_mode_changes_count_as_github_counts_them(self):
        self.git("config", "diff.renames", "copies")
        (self.repo / "Old.java").chmod(0o700)
        self.commit("Mode", {})
        self.assert_count(0)
        self.git("mv", "Old.java", "New.java")
        self.commit("Rename", {})
        self.assert_count(0)
        self.set_base()
        self.commit("Copy", {"Copy.java": java(3, name="Old"), "New.java": java(3, name="Old") + "// more\n"})
        self.assert_count(12)  # a copy is all new lines, also where the user's git looks for copies

    def test_a_binary_file_counts_too_high_rather_than_not_at_all(self):
        self.commit("Add data", {"data.bin": "\0\n" * 300})
        self.assert_count(300)

    def add_submodule(self, message, commit):
        (self.repo / ".gitmodules").write_text(
            '[submodule "dep"]\n  path = dep\n  url = ./dep\n  ignore = all\n', encoding="utf-8")
        self.git("add", ".gitmodules")
        self.git("update-index", "--add", "--cacheinfo", f"160000,{commit},dep")
        self.git("commit", "-q", "--allow-empty", "-m", message)

    def test_a_submodule_that_the_pr_hides_counts_and_is_not_a_comment(self):
        (self.repo / "dep").mkdir()
        self.add_submodule("Add dep", "1" * 40)
        self.set_base()
        self.git("update-index", "--cacheinfo", f"160000,{'2' * 40},dep")
        self.git("commit", "-q", "-m", "Docs: comments")
        self.assert_count(2)
        self.assert_count(2, "--all")

    def test_an_attribute_that_rewrites_the_checkout_hides_no_code(self):
        self.commit("Attributes", {".gitattributes": "*.java ident\n"})
        self.set_base()
        self.commit("Add A", {"A.java": java(1)})
        # Checked out, ident turns everything between "$Id:" and the next "$" into a hash: the call would be gone.
        hidden = java(1).replace("    return 0;", "    /*$Id:*/System.exit(1);/*$*/\n    return 0;")
        # Stored as written: "git add" would clean it with the same attribute.
        (self.repo / "A.java").write_text(hidden, encoding="utf-8")
        blob = self.git("hash-object", "-w", "--no-filters", "A.java").strip()
        self.git("update-index", "--cacheinfo", f"100644,{blob},A.java")
        self.git("commit", "-q", "-m", "Docs: comment")
        self.assert_count(6)
        (self.repo / "sub").mkdir()
        self.git("config", "diff.relative", "true")
        done = subprocess.run([str(SCRIPT), "origin/main"], cwd=self.repo / "sub", env=self.env,
                              capture_output=True, text=True, timeout=60)
        self.assertEqual("6\n", done.stdout, done.stderr)

    def store(self, name, data):
        """Stage data as the file's blob, as written: "git add" would convert it by the attributes."""
        (self.repo / name).write_bytes(data)
        blob = self.git("hash-object", "-w", "--no-filters", name).strip()
        self.git("update-index", "--add", "--cacheinfo", f"100644,{blob},{name}")

    def test_a_working_tree_encoding_hides_no_code(self):
        code = java(200, name="Big")
        for on_base in (False, True):
            with self.subTest(attributes_on_base=on_base):
                self.git("reset", "-q", "--hard", "origin/main")
                self.commit("Attributes", {".gitattributes": "*.java working-tree-encoding=IBM037\n"})
                if on_base:
                    self.set_base()
                # No line feed in this text, and checked out it is the same bytes as the real class.
                self.store("Big.java", code.encode().decode("cp037").encode())
                self.git("commit", "-q", "-m", "Add Big")
                self.store("Big.java", code.encode())
                self.git("commit", "-q", "-m", "Docs: Big")
                done = self.run_script("origin/main")
                every = self.run_script("origin/main", "--all")
                self.assertEqual((0, every.stdout), (done.returncode, done.stdout), done.stderr)
                self.assertGreaterEqual(int(done.stdout), 602)  # the whole class, not its two lines
                self.git("update-ref", "refs/remotes/origin/main", self.git("rev-list", "--max-parents=0", "HEAD").strip())

    def test_an_ident_keyword_already_on_the_base_hides_no_code(self):
        old = "class A {\n  void f() {\n    /*$Id$*/\n  }\n}\n"
        self.commit("Attributes", {".gitattributes": "*.java ident\n", "A.java": old})
        self.set_base()
        self.store("A.java", old.replace("$Id$*/", "$Id:*/System.exit(1);/*$*/").encode())
        self.git("commit", "-q", "-m", "Docs: A")
        self.assert_count(2)

    def test_a_pr_that_touches_any_attributes_file_gets_nothing_left_out(self):
        (self.repo / "sub").mkdir()
        self.commit("Attributes", {".gitattributes": "*.txt text\n", "sub/.gitattributes": "*.md text\n"})
        self.set_base()
        start = self.git("rev-parse", "HEAD").strip()

        def honest():
            self.git("reset", "-q", "--hard", start)
            self.commit("Add A", {"A.java": java(85)})
            self.commit("Docs: first pass", {"A.java": java(85, "Returns its number.")})
            self.assert_count(257)

        with self.subTest("an unrelated line changes"):
            honest()
            self.commit("Text", {".gitattributes": "*.csv text\n"})
            self.assert_count(344)
        with self.subTest("a folder's file is deleted"):
            honest()
            self.git("rm", "-q", "sub/.gitattributes")
            self.commit("Drop", {})
            self.assert_count(343)
        with self.subTest("a later commit undoes the change"):
            honest()
            self.commit("Text", {".gitattributes": "*.csv text\n"})
            self.commit("Undo", {".gitattributes": "*.txt text\n"})
            self.assert_count(342)
        with self.subTest("only merge commits hold the change and its undoing"):
            honest()
            for side, attributes in (("one", "*.csv text\n"), ("two", "*.txt text\n")):
                self.git("checkout", "-q", "-B", side, start)
                self.commit(side, {f"{side}.txt": ""})
                self.git("checkout", "-q", "pr")
                self.git("merge", "-q", "--no-ff", "--no-commit", side)
                self.commit("Merge", {".gitattributes": attributes})
            self.assert_count(342)

    def test_work_on_the_base_that_the_pr_has_not_merged_is_not_counted(self):
        self.commit("Add A", {"A.java": java(60)})
        self.commit("Docs: first pass", {"A.java": java(60, "Returns its number.")})
        self.git("checkout", "-q", "-b", "base", "origin/main")
        self.commit("Base work", {"C.java": java(100, name="C")})
        self.set_base()
        self.git("checkout", "-q", "pr")
        self.assert_count(182)
        self.assert_count(242, "--all")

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
