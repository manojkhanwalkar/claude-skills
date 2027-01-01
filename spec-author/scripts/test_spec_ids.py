"""Tests for spec_ids.py: each kind of finding, history handling, the pattern check and the CLI."""
import io
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

import spec_ids

SPEC = """# Spec

## Requirements
- **FR-1: First.** Uses BR-2.
- **FR-3: Third.**
- **FR-2: Second.** Depends on FR-9.
**FR-4** The fourth, in a paragraph.
- **FR-4: Again.**
- **UI-5a: Sub-item.**
- **UI-5b: Sub-item.**
- **BR-2: Rule.**
- **G1, retry rule.** Applies everywhere.
- Plain text naming FR-1 and Q9.

## Appendix A: Changes
- **FR-99: Old history.** Mentions FR-77.
"""


class AuditTest(unittest.TestCase):
    def setUp(self):
        self.report = spec_ids.audit(SPEC)

    def test_definitions_in_document_order(self):
        self.assertEqual(self.report.order["FR"], ["1", "3", "2", "4", "4"])
        self.assertEqual(self.report.order["UI"], ["5a", "5b"])

    def test_only_ids_outside_the_longest_in_order_run_are_out_of_order(self):
        self.assertEqual(self.report.out_of_order, ["FR-3"])

    def test_duplicate_definitions(self):
        self.assertEqual(self.report.duplicates, ["FR-4"])

    def test_references_without_a_definition(self):
        self.assertEqual(self.report.undefined, ["FR-9"])

    def test_history_is_ignored(self):
        self.assertNotIn("99", self.report.order["FR"])
        self.assertNotIn("FR-77", self.report.undefined)

    def test_gaps(self):
        self.assertEqual(spec_ids.audit("- **FR-1: a**\n- **FR-4: b**\n").gaps, {"FR": [2, 3]})

    def test_a_long_gap_is_one_range_and_one_problem(self):
        # ids that embed a big number listed about 18,000 "missing" ids before
        report = spec_ids.audit("- **ISO-9001: a**\n- **ISO-27001: b**\n- **ISO-27003: c**\n")
        self.assertEqual(report.gaps, {"ISO": ["9002-27000", 27002]})
        self.assertEqual(report.problems(), 2)
        self.assertIn("ISO: 9002-27000, 27002", spec_ids.render(report))

    def test_gap_list_limit_is_the_boundary(self):
        limit = spec_ids.GAP_LIST_LIMIT
        self.assertEqual(spec_ids.missing_numbers({1, limit + 2}), list(range(2, limit + 2)))
        self.assertEqual(spec_ids.missing_numbers({1, limit + 3}), [f"2-{limit + 2}"])
        self.assertEqual(spec_ids.missing_numbers({7}), [])

    def test_families_filter(self):
        report = spec_ids.audit(SPEC, families={"BR"})
        self.assertEqual(dict(report.order), {"BR": ["2"]})
        self.assertEqual(report.undefined, [])

    def test_pattern_reports_rule_labels_it_does_not_match(self):
        report = spec_ids.audit(SPEC, pattern=r"\b(FR|UI|BR)-\d+[a-z]?\b")
        self.assertEqual(report.unmatched, ["G1"])

    def test_no_pattern_no_unmatched(self):
        self.assertEqual(self.report.unmatched, [])

    def test_custom_history_prefix(self):
        text = "- **FR-1: a**\n## Old notes\n- **FR-2: b**\n"
        self.assertEqual(spec_ids.audit(text, history=("Old",)).order["FR"], ["1"])

    def test_history_section_ends_at_the_next_heading_of_its_level(self):
        text = "# Spec\n## Change log\n- **FR-9: old**\n## Requirements\n- **FR-1: a**\n- **FR-2: b**\n"
        report = spec_ids.audit(text)
        self.assertEqual(report.order["FR"], ["1", "2"])
        self.assertEqual(report.problems(), 0)

    def test_an_appendix_that_is_not_history_is_audited(self):
        text = "- **FR-1: a**\n## Appendix A: Schemas\n- **FR-2: schema rule**\n"
        self.assertEqual(spec_ids.audit(text).order["FR"], ["1", "2"])

    def test_definitions_in_tables_headings_and_ordered_lists(self):
        text = ("| Id | Text |\n|---|---|\n| NFR-1 | fast |\n| **NFR-2** | small |\n"
                "### FR-5: Heading rule\n1. **FR-6** Numbered item\n+ **FR-7** Plus item\n")
        report = spec_ids.audit(text)
        self.assertEqual(report.order["NFR"], ["1", "2"])
        self.assertEqual(report.order["FR"], ["5", "6", "7"])

    def test_dotted_sub_ids_are_distinct(self):
        report = spec_ids.audit("- **FR-5.1: a**\n- **FR-5.2: b** uses FR-5.1\n")
        self.assertEqual(report.duplicates, [])
        self.assertEqual(report.order["FR"], ["5.1", "5.2"])
        self.assertEqual(report.undefined, [])

    def test_fenced_code_is_skipped(self):
        text = "- **FR-1: a**\n```bash\n# Appendix: change history\necho FR-42\n```\n- **FR-2: b**\n"
        report = spec_ids.audit(text)
        self.assertEqual(report.order["FR"], ["1", "2"])
        self.assertEqual(report.undefined, [])

    def test_a_longer_fence_is_not_closed_by_a_shorter_one(self):
        for inner in ("```", "```text\n- **FR-7: example**\n```"):
            report = spec_ids.audit(f"- **FR-1: a**\n````\n{inner}\n````\n- **FR-2: b** uses FR-9\n- **FR-2: c**\n")
            self.assertEqual(["1", "2", "2"], report.order["FR"], inner)
            self.assertEqual((["FR-2"], ["FR-9"], None), (report.duplicates, report.undefined, report.open_fence))

    def test_inline_code_on_one_line_does_not_open_a_fence(self):
        report = spec_ids.audit("- **FR-1: a**\n```code```\n- **FR-2: b** uses FR-9\n")
        self.assertEqual((["1", "2"], ["FR-9"]), (report.order["FR"], report.undefined))

    def test_an_info_string_or_another_character_does_not_close_a_fence(self):
        report = spec_ids.audit("```text\n```bash\n~~~\n- **FR-7: example**\n```\n- **FR-1: a**\n")
        self.assertEqual(["1"], report.order["FR"])

    def test_a_fence_never_closed_is_a_problem(self):
        report = spec_ids.audit("- **FR-1: a**\n\n  ~~~~\n~~~\n- **FR-2: b**\n")
        self.assertEqual((3, 1), (report.open_fence, report.problems()))
        self.assertIn("Code fence never closed, the rest was not read: line 3\n", spec_ids.render(report))

    def test_skipped_history_sections_are_listed(self):
        report = spec_ids.audit("# S\n## History view\n- **FR-3: rows**\n### History of X\n## Next\n- **FR-1: a**\n")
        self.assertIn('Skipped as history: "History view" (line 2)\n', spec_ids.render(report))
        self.assertEqual(0, report.problems())
        self.assertIn("Skipped as history: none", spec_ids.render(spec_ids.audit("# S\n")))

    def test_ties_move_the_id_that_jumped_ahead(self):
        self.assertEqual(spec_ids.audit("- **FR-1: a**\n- **FR-2: b**\n- **FR-4: c**\n- **FR-3: d**\n").out_of_order,
                         ["FR-4"])
        self.assertEqual(spec_ids.audit("- **FR-1: a**\n- **FR-3: b**\n- **FR-2: c**\n").out_of_order, ["FR-3"])

    def test_problem_count(self):
        # FR-3 out of order, FR-4 duplicate, FR-9 undefined; no gaps (FR 1-4 present).
        self.assertEqual(self.report.problems(), 3)

    def test_empty_spec(self):
        report = spec_ids.audit("# Nothing here\n")
        self.assertEqual(report.problems(), 0)
        self.assertEqual(spec_ids.longest_run([]), set())


class RenderAndCliTest(unittest.TestCase):
    def run_cli(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = spec_ids.main(list(args))
        return code, out.getvalue(), err.getvalue()

    def write(self, text):
        f = tempfile.NamedTemporaryFile("w", suffix=".md", delete=False, encoding="utf-8")
        f.write(text)
        f.close()
        self.addCleanup(Path(f.name).unlink)
        return f.name

    def test_render_lists_every_section(self):
        text = spec_ids.render(spec_ids.audit(SPEC))
        for heading in ("Defined, in document order:", "Out of numeric order: FR-3", "Duplicate definitions: FR-4",
                        "Referenced but not defined: FR-9", "Gaps (check for tombstones): none", "Problems: 3"):
            self.assertIn(heading, text)

    def test_cli_exit_1_on_problems(self):
        code, out, _ = self.run_cli(self.write(SPEC), "--pattern", r"\bFR-\d+\b")
        self.assertEqual(code, 1)
        self.assertIn("Rule labels the declared pattern doesn't match: BR-2, G1, UI-5a, UI-5b", out)

    def test_cli_exit_0_when_clean(self):
        code, out, _ = self.run_cli(self.write("- **FR-1: a**\n- **FR-2: b** uses FR-1\n"), "--families", "FR")
        self.assertEqual(code, 0)
        self.assertIn("Problems: 0", out)

    def test_cli_family_names_are_stripped_and_a_missing_family_is_a_problem(self):
        spec = self.write("- **FR-1: a**\n- **NFR-1: b** uses NFR-9\n")
        code, out, _ = self.run_cli(spec, "--families", "FR, NFR,")
        self.assertEqual(1, code)
        self.assertIn("Referenced but not defined: NFR-9", out)
        self.assertIn("Requested families with no definition: none", out)
        code, out, _ = self.run_cli(spec, "--families", "FR,BR")
        self.assertEqual(1, code)
        self.assertIn("Requested families with no definition: BR\n", out)
        for empty in ("", " ,"):
            with self.assertRaises(SystemExit) as stop:
                self.run_cli(spec, "--families", empty)
            self.assertEqual(2, stop.exception.code)

    def test_cli_unreadable_file(self):
        code, _, err = self.run_cli("/nonexistent/spec.md")
        self.assertEqual(code, 2)
        self.assertIn("cannot read", err)

    def test_cli_not_utf8(self):
        f = tempfile.NamedTemporaryFile("wb", suffix=".md", delete=False)
        f.write("- **FR-1: caf\u00e9**\n".encode("latin-1"))
        f.close()
        self.addCleanup(Path(f.name).unlink)
        code, _, err = self.run_cli(f.name)
        self.assertEqual(code, 2)
        self.assertIn("not UTF-8", err)

    def test_cli_history_flag_is_repeatable_and_keeps_the_spec_argument(self):
        spec = self.write("- **FR-1: a**\n## Old\n- **FR-9: x**\n## Older\n- **FR-8: y**\n")
        code, out, _ = self.run_cli("--history", "Old", "--history", "Older", spec)
        self.assertEqual(code, 0)
        self.assertIn("FR: 1\n", out)

    def test_cli_bad_pattern(self):
        code, _, err = self.run_cli(self.write(SPEC), "--pattern", "(")
        self.assertEqual(code, 2)
        self.assertIn("bad --pattern", err)


if __name__ == "__main__":
    unittest.main()
