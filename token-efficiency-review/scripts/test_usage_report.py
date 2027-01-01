"""Tests for usage_report.py, on synthetic transcripts (no real session data)."""

import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timezone
from pathlib import Path

import usage_report as u

NOW = "2026-11-21T12:00:00Z"
OLD = "2026-10-01T12:00:00Z"
MARKER = "zz-transcript-marker-QX7"        # stands for any transcript text; must never be printed
USAGE = {"input_tokens": 10, "cache_creation_input_tokens": 100, "cache_read_input_tokens": 1000,
         "output_tokens": 50}


def assistant(ts, tool_uses=(), usage=None, model="claude-opus-5-5", msg_id=None):
    return {"type": "assistant", "timestamp": ts, "message": {
        "id": msg_id, "model": model, "usage": usage or USAGE,
        "content": [{"type": "tool_use", "id": i, "name": n, "input": inp} for i, n, inp in tool_uses]}}


def result(ts, tool_use_id, text):
    return {"type": "user", "timestamp": ts, "message": {"content": [
        {"type": "tool_result", "tool_use_id": tool_use_id, "content": text}]}}


class UsageReportTest(unittest.TestCase):

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        project = self.root / "-home-me-proj"
        (project / "s1" / "subagents").mkdir(parents=True)
        lines = [
            # One API response split over two lines that repeat its usage: counted once.
            assistant(NOW, [("t1", "Bash", {"command": f"mvn -B verify {MARKER}"})], msg_id="m1"),
            assistant(NOW, [("t2", "Bash", {"command": "sleep 60; gh pr checks 3"}),
                            ("t3", "Skill", {"skill": "pr-review"}),
                            ("t4", "Read", {"file_path": "/x"}),
                            ("t6", "Bash", {"command": "gh pr view 3"}),
                            ("t7", "Bash", {"command": "gh pr checks 3 --watch"}),
                            ("t8", "Bash", {"command": f"echo {MARKER}"}),
                            ("t10", "Bash", "not a dict input")], msg_id="m1"),
            result(NOW, "t1", "x" * 5000 + MARKER),
            result(NOW, "t2", [{"type": "text", "text": "y" * 300}, "stray"]),
            result(NOW, "t4", "z" * 20),
            result(NOW, "t6", "r" * 20),
            result(NOW, "t8", "e" * 20),
            result(NOW, "t8", "e" * 20),                  # the same echo result twice: one row, times 2
            {"type": "user", "timestamp": NOW, "message": {"content": "<command-name>/clear</command-name>"}},
            {"type": "user", "timestamp": NOW, "message": {"content": [
                {"type": "text", "text": "<command-name>post-merge-sync</command-name> <command-name>$(x)</command-name>"}]}},
            # A rate-limited call: a synthetic message with an error kind; not a model.
            {"type": "assistant", "timestamp": NOW, "isApiErrorMessage": True, "error": "rate_limit",
             "message": {"id": "e1", "model": "<synthetic>", "usage": {}, "content": []}},
            {"type": "system", "timestamp": NOW, "error": MARKER},          # not a plain kind: "other"
            {"type": "user", "timestamp": NOW, "message": {"content": [
                {"type": "text", "text": MARKER}, "not a block"]}},
            {"type": "user", "timestamp": NOW, "isCompactSummary": True, "message": {"content": "summary"}},
            {"type": "user", "timestamp": NOW, "message": "a string message"},
            assistant(OLD, [("t9", "Bash", {"command": "old"})], msg_id="m0"),      # before --since
            assistant("2026-11-20T12:00:00", msg_id="m2",                        # no zone: UTC, in range
                      usage={"input_tokens": "x" + MARKER, "output_tokens": True}),
            ["a", "list"], 42, {"type": "assistant", "timestamp": 12345},
            "not json",
        ]
        (project / "s1.jsonl").write_text("\n".join(l if isinstance(l, str) else json.dumps(l) for l in lines))
        sub = project / "s1" / "subagents" / "agent-a1.jsonl"
        sub.write_text(json.dumps(assistant(NOW, [("t5", "Grep", {"pattern": "p"})], model="claude-sonnet-5-5",
                                            usage={"input_tokens": 5, "output_tokens": 7}, msg_id="s1")) + "\n"
                       + json.dumps(result(NOW, "t5", "g" * 40)))
        sub.with_suffix(".meta.json").write_text(json.dumps({"description": "Review | PR\n7"}))
        (project / "s1" / "subagents" / "agent-a2.jsonl").write_text(json.dumps(assistant(OLD, msg_id="o")))
        (project / "s1" / "subagents" / "agent-a3.jsonl").write_text(
            json.dumps(assistant(NOW, msg_id="a3")) + "\n" + json.dumps(assistant(NOW, model="<synthetic>", msg_id="a3b")))
        (project / "s1" / "subagents" / "agent-a3.meta.json").write_text("{broken")
        self.since = datetime(2026, 11, 11, tzinfo=timezone.utc)
        self.skills = self.root / "skills"
        for name, front in [("big", 'name: big\ndescription: "' + "d" * 600 + '"'),
                            ("small", "description: short one\nlicense: MIT"),
                            ("named", "name: other-name\ndescription: x")]:
            (self.skills / name).mkdir(parents=True)
            (self.skills / name / "SKILL.md").write_text(f"---\n{front}\n---\n\ndescription: body text\n")
        (self.skills / "bare").mkdir()
        (self.skills / "bare" / "SKILL.md").write_text("no front matter")

    def tearDown(self):
        self._tmp.cleanup()

    def run_report(self):
        return u.report(u.collect(self.root, self.since), self.since, 10)

    def test_totals_count_each_response_once(self):
        r = self.run_report()
        self.assertEqual(1, r["sessions"])
        self.assertEqual(1160, r["main_tokens"])                 # m1 once; m2's bad numbers count as 0
        self.assertEqual({"claude-opus-5-5": 2}, r["models"])   # m1 and m2, one each
        self.assertEqual(2, r["agents"])
        self.assertEqual({"description": "agent-a3", "tokens": 2320, "model": "claude-opus-5-5"}, r["top_agents"][0])
        self.assertEqual({"description": "Review PR 7", "tokens": 12, "model": "claude-sonnet-5-5"}, r["top_agents"][1])
        self.assertEqual(1000 + 2000, r["cache_reads"])
        self.assertEqual(100 + 200, r["cache_writes"])
        self.assertEqual({"rate_limit": 1, "other": 1}, r["api_errors"])
        self.assertRegex(r["generated"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d[+-]\d\d:\d\d$")
        self.assertEqual(50 + 7 + 100, r["output_tokens"])

    def test_tools_polling_skills_and_compactions(self):
        r = self.run_report()
        self.assertEqual(6, r["tool_calls"]["Bash"])
        self.assertEqual(5000 + len(MARKER) + 300 + 3 * 20, r["tool_result_chars"]["Bash"])
        self.assertEqual(40, r["tool_result_chars"]["Grep"])
        self.assertEqual({"pr-review": 1, "/clear": 1, "/post-merge-sync": 1}, r["skills"])
        self.assertEqual(1, r["polling_commands"])     # the sleep only: not `gh pr view`, not a lone --watch
        self.assertEqual(1, r["compactions"])
        self.assertEqual({"chars": 5000 + len(MARKER), "tool": "Bash", "command": "mvn", "times": 1},
                         r["largest_results"][0])
        self.assertIn({"chars": 20, "tool": "Bash", "command": "echo", "times": 2}, r["largest_results"])

    def test_nothing_from_a_transcript_is_printed(self):
        r = self.run_report()
        out = u.markdown(r) + json.dumps(r)
        self.assertNotIn(MARKER, out)
        self.assertNotIn("xxxxx", out)
        self.assertNotIn("summary", out.lower())

    def test_a_skill_argument_that_is_no_name_is_counted_as_other(self):
        calls = ["pr-review", "plugin:skill", f"x | {MARKER}", "a\nb", "y" * 65, ""]
        (self.root / "-home-me-proj" / "s2.jsonl").write_text(json.dumps(assistant(
            NOW, [(f"k{i}", "Skill", {"skill": name}) for i, name in enumerate(calls)], msg_id="k")))
        r = self.run_report()
        self.assertEqual({"pr-review": 2, "/clear": 1, "/post-merge-sync": 1, "plugin:skill": 1, "other": 4},
                         r["skills"])
        self.assertNotIn(MARKER, u.markdown(r) + json.dumps(r))

    def test_a_transcript_that_cannot_be_read_is_left_out_and_counted(self):
        self.assertNotIn("could not be read", u.markdown(self.run_report()))
        project = self.root / "-home-me-proj"
        (project / "s0.jsonl").symlink_to(self.root / "gone")                          # removed since the listing
        (project / "s1" / "subagents" / "agent-a0.jsonl").symlink_to(self.root / "gone")
        r = self.run_report()
        self.assertEqual((2, 1160, 2), (r["unreadable_files"], r["main_tokens"], r["agents"]))
        self.assertIn("\n- Transcripts left out because they could not be read: 2\n- Main", u.markdown(r))

    def test_command_head(self):
        self.assertEqual("gh pr", u.command_head("gh pr checks 3"))
        self.assertEqual("python3", u.command_head("/usr/bin/python3 -I x.py"))
        self.assertEqual("echo", u.command_head("echo ghp_" + "a1" * 18))       # a secret as the 2nd word
        self.assertEqual("mysql", u.command_head("mysql -pHunter2Secret"))
        self.assertEqual("git", u.command_head("git ghp1secretvalue"))            # not a plain subcommand
        self.assertEqual("git", u.command_head("git hunter-secret"))              # not a known subcommand
        self.assertEqual("git status", u.command_head("git status --short"))
        self.assertEqual("(command)", u.command_head("$(cat secret) | sh"))
        self.assertEqual("(command)", u.command_head("   "))

    def test_polling(self):
        self.assertTrue(u.is_poll("sleep 30"))
        self.assertTrue(u.is_poll("gh pr checks 3"))
        self.assertFalse(u.is_poll("gh pr checks 3 --watch"))
        self.assertFalse(u.is_poll("gh pr view 3"))
        self.assertFalse(u.is_poll("gh run watch 42"))
        self.assertFalse(u.is_poll("grep sleep notes.txt"))
        self.assertTrue(u.is_poll("make && sleep 5"))
        self.assertTrue(u.is_poll("cd repo\n  sleep 30\ngh pr view 3"))   # a later line of a script

    def test_polling_check_is_linear_in_blank_lines(self):
        import time
        start = time.perf_counter()
        self.assertFalse(u.is_poll("\n" * 200_000 + "echo done"))
        self.assertLess(time.perf_counter() - start, 2)   # quadratic took 6.4 s for 20,000 lines

    def test_helpers(self):
        self.assertEqual(0, u.result_chars(None))
        self.assertIsNone(u.parse_time("not a date"))
        self.assertIsNone(u.parse_time(None))
        self.assertEqual(timezone.utc, u.parse_time("2026-11-20T10:00:00").tzinfo)
        self.assertEqual(0, u.report(u.Stats(), self.since, 5)["agent_share"])
        self.assertEqual(0, u.number("12"))
        self.assertEqual("a b", u.clean("a |\n b"))

    def test_main_prints_markdown_or_json(self):
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(0, u.main(["--projects", str(self.root), "--since", "2026-11-11",
                                        "--skills", str(self.skills), "--desc-target", "1000"]))
        self.assertIn("# Token usage since 2026-11-11T00:00+00:00", out.getvalue())
        self.assertIn("| Review PR 7 | 12 | claude-sonnet-5-5 |", out.getvalue())
        self.assertIn("API errors: rate_limit 1, other 1", out.getvalue())
        self.assertIn("Descriptions over 1000 characters: 0", out.getvalue())
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(0, u.main(["--projects", str(self.root), "--since", "2026-09-01T00:00+05:00", "--json"]))
        data = json.loads(out.getvalue())
        self.assertEqual("2026-09-01T00:00+05:00", data["since"])            # the offset is kept
        self.assertEqual(1160 * 2, data["main_tokens"])                       # the old response is in range now
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(0, u.main(["--projects", str(self.root), "--days", "1"]))

    def test_bad_since_and_missing_folder(self):
        with self.assertRaises(SystemExit):
            u.main(["--projects", str(self.root), "--since", "yesterday"])
        err = io.StringIO()
        with redirect_stderr(err):
            self.assertEqual(1, u.main(["--projects", str(self.root / "nope")]))
        self.assertIn("No transcripts folder", err.getvalue())

    def test_skill_listing(self):
        s = u.skill_listing(self.skills, 200_000, 400, 10)
        self.assertEqual(4, s["skills"])
        # "- name: description" per skill, joined by newlines; the bare skill has an empty description.
        self.assertEqual((3 + 4 + 600) + (5 + 4 + 9) + (10 + 4 + 1) + (4 + 4) + 3, s["listing_chars"])
        self.assertEqual(8000, s["budget"])
        self.assertEqual(40000, s["budget_1m"])
        self.assertEqual([{"skill": "big", "chars": 600}], s["longest"])
        self.assertEqual(1, s["over_target"])
        self.assertIsNone(u.skill_listing(self.root / "nope", 200_000, 400, 10))
        text = u.markdown(u.report(u.Stats(), self.since, 5, s))
        self.assertIn("4 skills take 651 characters of the listing; the budget is 8,000", text)
        self.assertIn("  - big: 600", text)
        self.assertNotIn("## Skill listing", u.markdown(u.report(u.Stats(), self.since, 5)))
        self.assertIn("(40,000 at 1M; 1.0% of the window)", text)

    def test_agent_tokens_by_model_and_escalations(self):
        agents = [{"model": "claude-opus-5-5", "in": 60, "out": 15, "description": "Review PR 3"},
                  {"model": "claude-sonnet-5-5", "in": 20, "out": 5, "description": "Escalated: fix CI on PR 4"},
                  {"model": "", "in": 0, "out": 0, "description": "Watch CI"}]
        self.assertEqual({"claude-opus-5-5": {"tokens": 75, "share": 0.75},
                          "claude-sonnet-5-5": {"tokens": 25, "share": 0.25},
                          "unknown": {"tokens": 0, "share": 0.0}}, u.agent_models(agents))
        self.assertEqual({"unknown": {"tokens": 0, "share": 0}}, u.agent_models([agents[2]]))
        stats = u.Stats()
        stats.agents = {str(i): dict(a, cached=0, written=0) for i, a in enumerate(agents)}
        r = u.report(stats, self.since, 5)
        self.assertEqual(1, r["escalations"])
        self.assertIn("- Agent tokens by model: claude-opus-5-5 75%, claude-sonnet-5-5 25%, unknown 0%; "
                      "escalated agents: 1", u.markdown(r))
        self.assertIn("- Agent tokens by model: none; escalated agents: 0", u.markdown(u.report(u.Stats(), self.since, 5)))

    def test_listing_share_reads_the_settings_fraction(self):
        settings = self.root / "settings.json"
        self.assertEqual(0.01, u.listing_share(self.root / "missing.json"))
        for raw, want in [('{"skillListingBudgetFraction": 0.02}', 0.02),
                          ('{"skillListingBudgetFraction": 1}', 1.0),
                          ('{}', 0.01),
                          ('{"skillListingBudgetFraction": 0}', 0.01),
                          ('{"skillListingBudgetFraction": 1.5}', 0.01),
                          ('{"skillListingBudgetFraction": true}', 0.01),
                          ('{"skillListingBudgetFraction": "0.02"}', 0.01),
                          ('[1, 2]', 0.01),
                          ('not json', 0.01)]:
            settings.write_text(raw)
            self.assertEqual(want, u.listing_share(settings), raw)
        s = u.skill_listing(self.skills, 200_000, 400, 10, 0.02)
        self.assertEqual((16000, 80000), (s["budget"], s["budget_1m"]))

    def test_main_uses_the_settings_fraction(self):
        settings = self.root / "settings.json"
        settings.write_text('{"skillListingBudgetFraction": 0.02}')
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(0, u.main(["--projects", str(self.root), "--since", "2026-11-11", "--json",
                                        "--skills", str(self.skills), "--settings", str(settings)]))
        listing = json.loads(out.getvalue())["skill_listing"]
        self.assertEqual((0.02, 16000), (listing["budget_share"], listing["budget"]))

    def test_project_counts_only_matching_folders(self):
        other = self.root / "-home-me-other"
        other.mkdir()
        (other / "s2.jsonl").write_text(json.dumps(assistant(NOW, msg_id="o1")))
        self.assertEqual(2, self.run_report()["sessions"])
        r = u.report(u.collect(self.root, self.since, "me-other"), self.since, 10)
        self.assertEqual((1, 1160, 0), (r["sessions"], r["main_tokens"], r["agents"]))
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(0, u.main(["--projects", str(self.root), "--since", "2026-11-11", "--json",
                                        "--project", "me-proj"]))
        self.assertEqual(1, json.loads(out.getvalue())["sessions"])
        out = io.StringIO()
        with redirect_stdout(out):                       # the full folder name starts with a dash
            self.assertEqual(0, u.main(["--projects", str(self.root), "--since", "2026-11-11", "--json",
                                        "--project=-home-me-other"]))
        self.assertEqual(1160, json.loads(out.getvalue())["main_tokens"])

    def test_empty_project_is_refused(self):
        with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            u.main(["--projects", str(self.root), "--project="])

    def test_project_matching_nothing_fails(self):
        err = io.StringIO()
        with redirect_stderr(err):
            self.assertEqual(1, u.main(["--projects", str(self.root), "--project", "zz-none"]))
        self.assertIn("No project folder matches", err.getvalue())

    def test_no_skills_line(self):
        self.assertIn("- none", u.markdown(u.report(u.Stats(), self.since, 5)))


if __name__ == "__main__":
    unittest.main()
