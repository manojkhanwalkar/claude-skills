"""Tests for skill_index.py: index coverage, per-project skillOverrides and the command line."""

import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

import skill_index as si

INDEX = {
    "categories": {
        "core": {"description": "PR flow", "always": True, "skills": ["pr-review"]},
        "security": {"description": "Audits", "skills": ["owasp-top10", "crypto-review"]},
        "agents": {"description": "Agents", "skills": ["agent-evals"]},
    }
}


class Repo:
    """A throwaway skills repository with an index and a project folder beside it."""

    def __init__(self, skills=("pr-review", "owasp-top10", "crypto-review", "agent-evals"), index=INDEX):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name) / "skills"
        self.project = Path(self._tmp.name) / "project"
        self.project.mkdir(parents=True)
        for name in skills:
            (self.root / name).mkdir(parents=True)
            (self.root / name / "SKILL.md").write_text("---\nname: x\n---\n", encoding="utf-8")
        (self.root / "tools").mkdir(parents=True, exist_ok=True)
        (self.root / "not-a-skill").mkdir()
        if index is not None:
            self.write_index(index)

    def write_index(self, index, raw=None):
        (self.root / si.INDEX).write_text(raw if raw is not None else json.dumps(index), encoding="utf-8")

    def settings(self, name="settings.local.json"):
        return json.loads((self.project / ".claude" / name).read_text(encoding="utf-8"))

    def close(self):
        self._tmp.cleanup()


class IndexChecks(unittest.TestCase):
    def setUp(self):
        self.repo = Repo()
        self.addCleanup(self.repo.close)

    def test_good_index_has_no_problems(self):
        self.assertEqual(si.problems(self.repo.root), [])

    def test_no_index_means_nothing_to_check(self):
        (self.repo.root / si.INDEX).unlink()
        self.assertEqual(si.problems(self.repo.root), [])

    def test_skill_names_skips_folders_without_skill_md(self):
        self.assertNotIn("not-a-skill", si.skill_names(self.repo.root))

    def test_missing_skill_is_reported(self):
        (self.repo.root / "new-skill").mkdir()
        (self.repo.root / "new-skill" / "SKILL.md").write_text("x", encoding="utf-8")
        self.assertIn(f"{si.INDEX}: skill new-skill is in no category (add it to one)", si.problems(self.repo.root))

    def test_duplicate_and_unknown_skills(self):
        index = json.loads(json.dumps(INDEX))
        index["categories"]["agents"]["skills"] += ["pr-review", "ghost"]
        found = si.check_index(index, si.skill_names(self.repo.root))
        self.assertIn(f"{si.INDEX}: skill pr-review is in both 'core' and 'agents'", found)
        self.assertIn(f"{si.INDEX}: category 'agents': 'ghost' is not a skill directory", found)

    def test_malformed_entries(self):
        index = {"categories": {
            "Bad Name": {"description": "x", "skills": ["pr-review"]},
            "notobj": [],
            "nodesc": {"skills": ["owasp-top10"], "always": "yes"},
            "noskills": {"description": "x", "skills": []},
        }}
        found = si.check_index(index, ["pr-review", "owasp-top10"])
        self.assertTrue(any("name must be lowercase" in p for p in found))
        self.assertTrue(any("'notobj': not an object" in p for p in found))
        self.assertTrue(any("'nodesc': no description" in p for p in found))
        self.assertTrue(any("\"always\" must be true or false" in p for p in found))
        self.assertTrue(any("'noskills': no skills list" in p for p in found))

    def test_unreadable_index(self):
        self.repo.write_index(None, raw="{not json")
        self.assertTrue(si.problems(self.repo.root)[0].startswith(f"{si.INDEX}: not valid JSON"))
        self.repo.write_index({"categories": {}})
        self.assertEqual(si.problems(self.repo.root), [f"{si.INDEX}: needs a non-empty \"categories\" object"])

    def test_load_index_missing(self):
        (self.repo.root / si.INDEX).unlink()
        with self.assertRaisesRegex(ValueError, "not found"):
            si.load_index(self.repo.root)

    def test_real_index_covers_this_repository(self):
        root = Path(__file__).resolve().parent.parent
        self.assertEqual(si.problems(root), [])


class Overrides(unittest.TestCase):
    def test_chosen_and_always_on_stay_on(self):
        got = si.overrides(INDEX, ["security"], "name-only")
        self.assertEqual(got, {"pr-review": "on", "owasp-top10": "on", "crypto-review": "on",
                               "agent-evals": "name-only"})

    def test_unknown_category(self):
        with self.assertRaisesRegex(ValueError, "unknown categories: nope"):
            si.overrides(INDEX, ["nope"], "off")

    def test_apply_keeps_other_keys_and_unindexed_skills(self):
        settings = {"model": "x", "skillOverrides": {"my-own-skill": "off", "agent-evals": "on"}}
        wanted = si.overrides(INDEX, [], "off")
        got = si.apply_profile(settings, wanted, reset=False)
        self.assertEqual(got["model"], "x")
        self.assertEqual(got["skillOverrides"], {"agent-evals": "off", "crypto-review": "off",
                                                 "my-own-skill": "off", "owasp-top10": "off"})
        self.assertEqual(settings["skillOverrides"]["agent-evals"], "on", "input is not mutated")

    def test_reset_removes_only_managed_entries(self):
        wanted = si.overrides(INDEX, [], "name-only")
        settings = si.apply_profile({"skillOverrides": {"mine": "off"}}, wanted, reset=False)
        self.assertEqual(si.apply_profile(settings, wanted, reset=True), {"skillOverrides": {"mine": "off"}})
        self.assertEqual(si.apply_profile({"skillOverrides": {"agent-evals": "off"}}, wanted, reset=True), {})

    def test_all_on_writes_no_overrides(self):
        wanted = si.overrides(INDEX, ["security", "agents"], "off")
        self.assertEqual(si.apply_profile({}, wanted, reset=False), {})

    def test_bad_existing_overrides(self):
        with self.assertRaisesRegex(ValueError, "not an object"):
            si.apply_profile({"skillOverrides": []}, {}, reset=False)


class Profile(unittest.TestCase):
    def setUp(self):
        self.repo = Repo()
        self.addCleanup(self.repo.close)

    def test_writes_local_settings(self):
        out = si.profile(self.repo.root, self.repo.project, ["agents"], "name-only", False, False, False)
        self.assertIn("2 skills listed in full, 2 set to name-only", out)
        self.assertEqual(self.repo.settings()["skillOverrides"],
                         {"crypto-review": "name-only", "owasp-top10": "name-only"})

    def test_shared_and_existing_file_merge(self):
        path = self.repo.project / ".claude" / "settings.json"
        path.parent.mkdir()
        path.write_text(json.dumps({"permissions": {"allow": ["Bash(ls)"]}}), encoding="utf-8")
        si.profile(self.repo.root, self.repo.project, [], "off", True, False, False)
        got = self.repo.settings("settings.json")
        self.assertEqual(got["permissions"], {"allow": ["Bash(ls)"]})
        self.assertEqual(got["skillOverrides"]["agent-evals"], "off")

    def test_dry_run_writes_nothing(self):
        out = si.profile(self.repo.root, self.repo.project, [], "name-only", False, False, True)
        self.assertIn("(dry run)", out)
        self.assertIn('"agent-evals": "name-only"', out)
        self.assertFalse((self.repo.project / ".claude").exists())

    def test_reset(self):
        si.profile(self.repo.root, self.repo.project, [], "name-only", False, False, False)
        out = si.profile(self.repo.root, self.repo.project, [], "name-only", False, True, False)
        self.assertIn("removed this tool's skillOverrides", out)
        self.assertEqual(self.repo.settings(), {})

    def test_bad_settings_file(self):
        path = self.repo.project / ".claude" / "settings.local.json"
        path.parent.mkdir()
        path.write_text("{oops", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "not valid JSON"):
            si.profile(self.repo.root, self.repo.project, [], "off", False, False, False)
        path.write_text("[]", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "not a JSON object"):
            si.profile(self.repo.root, self.repo.project, [], "off", False, False, False)

    def test_missing_project(self):
        with self.assertRaisesRegex(ValueError, "not a folder"):
            si.profile(self.repo.root, self.repo.project / "nope", [], "off", False, False, False)

    def test_write_failure_leaves_no_temp_file(self):
        target = self.repo.project / "out.json"
        with patch("skill_index.os.replace", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                si.write_json(target, {"a": 1})
        self.assertEqual(list(self.repo.project.iterdir()), [])


class CommandLine(unittest.TestCase):
    def setUp(self):
        self.repo = Repo()
        self.addCleanup(self.repo.close)

    def run_main(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = si.main(list(argv), root=self.repo.root)
        return code, out.getvalue(), err.getvalue()

    def test_list(self):
        code, out, _ = self.run_main("list")
        self.assertEqual(code, 0)
        self.assertIn("core (always on): pr-review", out)
        self.assertIn("security: owasp-top10, crypto-review", out)

    def test_check_ok_and_failing(self):
        self.assertEqual(self.run_main("check")[0], 0)
        (self.repo.root / "stray").mkdir()
        (self.repo.root / "stray" / "SKILL.md").write_text("x", encoding="utf-8")
        code, out, _ = self.run_main("check")
        self.assertEqual(code, 1)
        self.assertIn("skill stray is in no category", out)

    def test_profile(self):
        code, out, _ = self.run_main("profile", str(self.repo.project), "--categories", "security, agents",
                                     "--dry-run")
        self.assertEqual(code, 0)
        self.assertIn("4 skills listed in full, 0 set to name-only", out)

    def test_error_exit_code(self):
        code, _, err = self.run_main("profile", str(self.repo.project), "--categories", "nope")
        self.assertEqual(code, 2)
        self.assertIn("unknown categories", err)


if __name__ == "__main__":
    unittest.main()
