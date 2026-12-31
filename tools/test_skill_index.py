"""Tests for skill_index.py: index coverage, per-project skillOverrides and the command line."""

import io
import json
import os
import stat
import subprocess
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
    """A throwaway skills repository with an index, a project folder and a records folder."""

    def __init__(self, skills=("pr-review", "owasp-top10", "crypto-review", "agent-evals"), index=INDEX):
        self._tmp = tempfile.TemporaryDirectory()
        base = Path(self._tmp.name)
        self.root, self.project, self.records = base / "skills", base / "project", base / "records"
        self.project.mkdir(parents=True)
        for name in skills:
            (self.root / name).mkdir(parents=True)
            (self.root / name / "SKILL.md").write_text("---\nname: x\n---\n", encoding="utf-8")
        (self.root / "tools").mkdir(parents=True, exist_ok=True)
        (self.root / "not-a-skill").mkdir()
        if index is not None:
            self.write_index(index)
            self.write_marketplace(index)

    def write_marketplace(self, index, raw=None, extra=()):
        plugins = [{"name": si.plugin_name(c),
                    "source": {"source": "github", "repo": si.MARKETPLACE_REPO, "ref": f"plugin/{c}"}}
                   for c in index["categories"]] + list(extra)
        (self.root / ".claude-plugin").mkdir(exist_ok=True)
        (self.root / si.MARKETPLACE).write_text(raw if raw is not None else json.dumps({"plugins": plugins}),
                                               encoding="utf-8")

    def write_index(self, index, raw=None):
        (self.root / si.INDEX).write_text(raw if raw is not None else json.dumps(index), encoding="utf-8")

    def settings_path(self, name="settings.local.json"):
        return self.project / ".claude" / name

    def settings(self, name="settings.local.json"):
        return json.loads(self.settings_path(name).read_text(encoding="utf-8"))

    def write_settings(self, data, name="settings.local.json"):
        path = self.settings_path(name)
        path.parent.mkdir(exist_ok=True)
        path.write_text(json.dumps(data), encoding="utf-8")
        return path

    def run(self, categories=(), mode="name-only", shared=False, reset=False, dry_run=False, force=False):
        return si.profile(self.root, self.project, list(categories), mode, shared, reset, dry_run, force,
                          records=self.records)

    def close(self):
        self._tmp.cleanup()


class IndexChecks(unittest.TestCase):
    def setUp(self):
        self.repo = Repo()
        self.addCleanup(self.repo.close)

    def test_good_index_has_no_problems(self):
        self.assertEqual(si.problems(self.repo.root), [])

    def test_no_index_is_fine_unless_required(self):
        (self.repo.root / si.INDEX).unlink()
        self.assertEqual(si.problems(self.repo.root), [])
        self.assertEqual(si.problems(self.repo.root, required=True),
                         [f"{si.INDEX}: not found (every skill must be in a category)"])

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

    def test_profile_refuses_a_broken_index(self):
        index = {"categories": {"core": {"description": "x", "always": True}}}
        self.repo.write_index(index)
        with self.assertRaisesRegex(ValueError, "the skill index has problems"):
            self.repo.run()

    def test_real_index_covers_this_repository(self):
        root = Path(__file__).resolve().parent.parent
        self.assertEqual(si.problems(root, required=True), [])


class Marketplace(unittest.TestCase):
    def setUp(self):
        self.repo = Repo()
        self.addCleanup(self.repo.close)

    def test_good_marketplace(self):
        self.assertEqual(si.problems(self.repo.root, required=True), [])

    def test_missing_wrong_and_stale_entries(self):
        index = json.loads(json.dumps(INDEX))
        self.repo.write_marketplace({"categories": {"core": {}}}, extra=[
            {"name": "manoj-agents", "source": "./"},
            {"name": "manoj-old", "source": {"source": "github", "repo": si.MARKETPLACE_REPO, "ref": "plugin/old"}}])
        found = si.check_marketplace(self.repo.root, index)
        self.assertTrue(any("no entry 'manoj-security'" in p for p in found))
        self.assertTrue(any("entry 'manoj-agents' should have" in p for p in found))
        self.assertTrue(any("'manoj-old' points at plugin/old, which is not a category" in p for p in found))

    def test_plugins_not_a_list(self):
        self.repo.write_marketplace(INDEX, raw='{"plugins": null}')
        self.assertTrue(any("no entry 'manoj-core'" in p for p in si.check_marketplace(self.repo.root, INDEX)))

    def test_unreadable_marketplace(self):
        self.repo.write_marketplace(INDEX, raw="{nope")
        self.assertEqual(si.check_marketplace(self.repo.root, INDEX),
                         [f"{si.MARKETPLACE}: missing or not valid JSON, so the category plugins can't be listed"])
        self.repo.write_marketplace(INDEX, raw="[]")
        self.assertTrue(any("no entry 'manoj-core'" in p for p in si.check_marketplace(self.repo.root, INDEX)))


class BuildPlugin(unittest.TestCase):
    def setUp(self):
        self.repo = Repo()
        self.addCleanup(self.repo.close)
        root = self.repo.root
        (root / ".claude-plugin" / "plugin.json").write_text(json.dumps({
            "name": "manoj-skills", "displayName": "Manoj Skills", "version": "1.2.3", "license": "Apache-2.0",
            "repository": "https://example.com/repo", "icon": "./.claude-plugin/icon.png",
            "skills": ["./pr-review"]}), encoding="utf-8")
        (root / ".claude-plugin" / "icon.png").write_bytes(b"png")
        for doc in ("CONVENTIONS.md", "AUDIT-CONTRACT.md", "LICENSE"):
            (root / doc).write_text(doc, encoding="utf-8")
        (root / "crypto-review" / "SKILL.md").write_text(
            "Run ${CLAUDE_SKILL_DIR}/../agent-evals/scripts/x.py; ghost/ is not a skill: ../ghost/y.\n"
            "Read ${CLAUDE_SKILL_DIR}/../CONVENTIONS.md.\n", encoding="utf-8")
        (root / "agent-evals" / "scripts").mkdir()
        (root / "agent-evals" / "scripts" / "x.py").write_text("", encoding="utf-8")
        (root / "crypto-review" / "__pycache__").mkdir()
        (root / "crypto-review" / "__pycache__" / "x.pyc").write_bytes(b"")
        self.out = self.repo.project / "built"

    def test_builds_a_self_contained_plugin(self):
        names = si.build_plugin(self.repo.root, "security", self.out)
        self.assertEqual(names, [".claude-plugin", "AUDIT-CONTRACT.md", "CONVENTIONS.md", "LICENSE", "README.md",
                                 "agent-evals", "crypto-review", "owasp-top10"])
        manifest = json.loads((self.out / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["name"], "manoj-security")
        self.assertEqual(manifest["version"], "1.2.3")
        self.assertEqual(manifest["displayName"], "Manoj Skills: security")
        self.assertEqual(manifest["skills"], ["./owasp-top10", "./crypto-review"])
        self.assertTrue((self.out / ".claude-plugin" / "icon.png").is_file())
        self.assertFalse((self.out / "crypto-review" / "__pycache__").exists())
        readme = (self.out / "README.md").read_text(encoding="utf-8")
        self.assertIn("claude plugin install manoj-security@manoj-claude-skills", readme)
        self.assertIn("Also included, as files those skills read (not listed as skills): `agent-evals`", readme)
        self.assertGreaterEqual(len(readme.split()), 40, "the plugin directory needs 40 words")

    def test_copies_templates_and_icon_outside_claude_plugin(self):
        root = self.repo.root
        (root / "templates").mkdir()
        (root / "templates" / "artifact-cleanup.yml").write_text("x", encoding="utf-8")
        manifest = json.loads((root / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8"))
        manifest["icon"] = "./assets/icon.png"
        (root / ".claude-plugin" / "plugin.json").write_text(json.dumps(manifest), encoding="utf-8")
        (root / "assets").mkdir()
        (root / "assets" / "icon.png").write_bytes(b"png")
        si.build_plugin(root, "core", self.out)
        self.assertTrue((self.out / "templates" / "artifact-cleanup.yml").is_file())
        self.assertTrue((self.out / "assets" / "icon.png").is_file())
        readme = (self.out / "README.md").read_text(encoding="utf-8")
        self.assertNotIn("beside `manoj-core`", readme)
        self.assertIn("/plugin install manoj-core@manoj-claude-skills", readme)

    def test_refuses_a_plugin_whose_skills_read_missing_paths(self):
        (self.repo.root / "owasp-top10" / "SKILL.md").write_text(
            "Read ${CLAUDE_SKILL_DIR}/../efficiency.md first.\n", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "owasp-top10/SKILL.md: \\$\\{CLAUDE_SKILL_DIR\\}/../efficiency.md"):
            si.build_plugin(self.repo.root, "security", self.out)

    def test_siblings_are_followed_transitively(self):
        (self.repo.root / "agent-evals" / "SKILL.md").write_text(
            "Uses ${CLAUDE_SKILL_DIR}/../pr-review/references/x.md\n", encoding="utf-8")
        self.assertEqual(si.siblings(self.repo.root, "crypto-review", si.skill_names(self.repo.root)),
                         ["agent-evals", "pr-review"])

    def test_siblings_only_names_real_other_skills(self):
        self.assertEqual(si.siblings(self.repo.root, "crypto-review", si.skill_names(self.repo.root)),
                         ["agent-evals"])

    def test_refuses_non_empty_output_and_unknown_category(self):
        self.out.mkdir()
        (self.out / "x").write_text("x", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "not empty"):
            si.build_plugin(self.repo.root, "security", self.out)
        with self.assertRaisesRegex(ValueError, "unknown category: nope"):
            si.build_plugin(self.repo.root, "nope", self.repo.project / "other")

    def test_command_line(self):
        out = io.StringIO()
        with redirect_stdout(out):
            code = si.main(["build-plugin", "core", str(self.out)], root=self.repo.root, records=self.repo.records)
        self.assertEqual(code, 0)
        self.assertIn("pr-review", out.getvalue())


class Overrides(unittest.TestCase):
    def test_chosen_and_always_on_stay_on(self):
        got = si.overrides(INDEX, ["security"], "name-only")
        self.assertEqual(got, {"pr-review": "on", "owasp-top10": "on", "crypto-review": "on",
                               "agent-evals": "name-only"})

    def test_unknown_category(self):
        with self.assertRaisesRegex(ValueError, "unknown categories: nope"):
            si.overrides(INDEX, ["nope"], "off")

    def test_writes_on_explicitly_and_keeps_other_keys(self):
        wanted = si.overrides(INDEX, ["security"], "off")
        settings = {"model": "x", "skillOverrides": {"unindexed": "off"}}
        got, owned, kept = si.apply_profile(settings, wanted, {}, reset=False, force=False)
        self.assertEqual(got["model"], "x")
        self.assertEqual(got["skillOverrides"], {"agent-evals": "off", "crypto-review": "on", "owasp-top10": "on",
                                                 "pr-review": "on", "unindexed": "off"})
        self.assertEqual(owned, wanted)
        self.assertEqual(kept, [])
        self.assertEqual(settings["skillOverrides"], {"unindexed": "off"}, "input is not mutated")

    def test_user_entries_are_kept_unless_forced(self):
        wanted = si.overrides(INDEX, ["security"], "name-only")
        settings = {"skillOverrides": {"owasp-top10": "off", "agent-evals": "user-invocable-only"}}
        got, owned, kept = si.apply_profile(settings, wanted, {}, reset=False, force=False)
        self.assertEqual(got["skillOverrides"]["owasp-top10"], "off")
        self.assertEqual(got["skillOverrides"]["agent-evals"], "user-invocable-only")
        self.assertEqual(sorted(kept), ["agent-evals=user-invocable-only", "owasp-top10=off"])
        self.assertNotIn("owasp-top10", owned)
        got, owned, kept = si.apply_profile(settings, wanted, {}, reset=False, force=True)
        self.assertEqual(got["skillOverrides"]["owasp-top10"], "on")
        self.assertEqual(kept, [])

    def test_entry_the_tool_wrote_is_updated(self):
        wanted = si.overrides(INDEX, ["agents"], "name-only")
        settings = {"skillOverrides": {"agent-evals": "name-only"}}
        got, owned, kept = si.apply_profile(settings, wanted, {"agent-evals": "name-only"}, False, False)
        self.assertEqual(got["skillOverrides"]["agent-evals"], "on")
        self.assertEqual(kept, [])

    def test_entry_changed_by_the_user_after_the_tool_is_theirs(self):
        wanted = si.overrides(INDEX, ["agents"], "name-only")
        settings = {"skillOverrides": {"agent-evals": "off"}}
        got, _, kept = si.apply_profile(settings, wanted, {"agent-evals": "name-only"}, False, False)
        self.assertEqual(got["skillOverrides"]["agent-evals"], "off")
        self.assertEqual(kept, ["agent-evals=off"])

    def test_reset_removes_only_recorded_entries(self):
        wanted = si.overrides(INDEX, [], "name-only")
        settings = {"skillOverrides": {"agent-evals": "name-only", "owasp-top10": "off", "mine": "off"}}
        recorded = {"agent-evals": "name-only", "owasp-top10": "name-only"}
        got, owned, _ = si.apply_profile(settings, wanted, recorded, reset=True, force=False)
        self.assertEqual(got["skillOverrides"], {"mine": "off", "owasp-top10": "off"})
        self.assertEqual(owned, {})
        got, _, _ = si.apply_profile({"skillOverrides": {"agent-evals": "name-only"}}, wanted,
                                     {"agent-evals": "name-only"}, reset=True, force=False)
        self.assertEqual(got, {})

    def test_bad_existing_overrides(self):
        with self.assertRaisesRegex(ValueError, "not an object"):
            si.apply_profile({"skillOverrides": []}, {}, {}, reset=False, force=False)


class Profile(unittest.TestCase):
    def setUp(self):
        self.repo = Repo()
        self.addCleanup(self.repo.close)

    def test_writes_local_settings_and_record(self):
        out = self.repo.run(["agents"])
        self.assertIn("2 skills set on, 2 set to name-only", out)
        self.assertEqual(self.repo.settings()["skillOverrides"],
                         {"agent-evals": "on", "crypto-review": "name-only", "owasp-top10": "name-only",
                          "pr-review": "on"})
        record = si.record_path(self.repo.settings_path(), self.repo.records)
        self.assertEqual(json.loads(record.read_text(encoding="utf-8"))["owasp-top10"], "name-only")

    def test_rerun_with_other_categories_updates_own_entries(self):
        self.repo.run(["agents"])
        self.repo.run(["security"])
        got = self.repo.settings()["skillOverrides"]
        self.assertEqual(got["owasp-top10"], "on")
        self.assertEqual(got["agent-evals"], "name-only")

    def test_manual_entry_is_kept_and_reported(self):
        self.repo.write_settings({"skillOverrides": {"owasp-top10": "off"}})
        out = self.repo.run(["security"])
        self.assertIn("kept your own settings (use --force to replace): owasp-top10=off", out)
        self.assertEqual(self.repo.settings()["skillOverrides"]["owasp-top10"], "off")
        self.repo.run(["security"], force=True)
        self.assertEqual(self.repo.settings()["skillOverrides"]["owasp-top10"], "on")

    def test_shared_and_existing_file_merge(self):
        self.repo.write_settings({"permissions": {"allow": ["Bash(ls)"]}}, name="settings.json")
        self.repo.run([], mode="off", shared=True)
        got = self.repo.settings("settings.json")
        self.assertEqual(got["permissions"], {"allow": ["Bash(ls)"]})
        self.assertEqual(got["skillOverrides"]["agent-evals"], "off")

    def test_dry_run_writes_nothing(self):
        out = self.repo.run(dry_run=True)
        self.assertIn("(dry run)", out)
        self.assertIn('"agent-evals": "name-only"', out)
        self.assertFalse((self.repo.project / ".claude").exists())
        self.assertFalse(self.repo.records.exists())

    def test_reset_removes_own_entries_and_record(self):
        self.repo.write_settings({"skillOverrides": {"mine": "off"}})
        self.repo.run()
        out = self.repo.run(reset=True)
        self.assertIn("removed the entries this tool wrote", out)
        self.assertEqual(self.repo.settings(), {"skillOverrides": {"mine": "off"}})
        self.assertFalse(si.record_path(self.repo.settings_path(), self.repo.records).exists())

    def test_reset_keeps_an_entry_the_user_had_set_to_the_same_value(self):
        self.repo.write_settings({"skillOverrides": {"owasp-top10": "on"}})
        for force in (False, True):
            self.repo.run(["security"], force=force)
            self.assertEqual("on", self.repo.settings()["skillOverrides"]["crypto-review"])
            self.repo.run(reset=True)
            self.assertEqual({"skillOverrides": {"owasp-top10": "on"}}, self.repo.settings())

    def test_reset_removes_the_entry_of_a_skill_that_left_the_index(self):
        self.repo.run(["agents"])
        renamed = json.loads(json.dumps(INDEX).replace("crypto-review", "crypto-audit"))
        self.repo.write_index(renamed)
        (self.repo.root / "crypto-review").rename(self.repo.root / "crypto-audit")
        for _ in range(2):  # the record survives a second rerun too
            self.assertIn("2 skills set on, 2 set to name-only", self.repo.run(["agents"]))
        self.assertEqual("name-only", self.repo.settings()["skillOverrides"]["crypto-review"])
        self.repo.run(reset=True)
        self.assertEqual({}, self.repo.settings())

    def test_nothing_is_written_when_nothing_changes(self):
        with patch.object(si, "git_ignored", return_value=False):
            self.assertNotIn("note:", self.repo.run(reset=True))
        self.assertFalse(self.repo.settings_path().exists())
        path = self.repo.write_settings({})
        path.write_text('{"skillOverrides": {},\n\n"model": "x"}', encoding="utf-8")
        self.repo.run(reset=True)
        self.assertEqual('{"skillOverrides": {},\n\n"model": "x"}', path.read_text(encoding="utf-8"))

    def test_bad_settings_and_record_files(self):
        path = self.repo.write_settings({})
        path.write_text("{oops", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "not valid JSON"):
            self.repo.run()
        path.write_text("[]", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "the settings file is not a JSON object"):
            self.repo.run()
        path.write_text("{}", encoding="utf-8")
        record = si.record_path(path, self.repo.records)
        record.parent.mkdir(parents=True)
        record.write_text("[]", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "the profile record is not a JSON object"):
            self.repo.run()

    def test_missing_project(self):
        self.repo.project.rmdir()
        with self.assertRaisesRegex(ValueError, "not a folder"):
            self.repo.run()

    def test_symlinked_settings_file_is_written_through(self):
        real = self.repo.project / "dotfiles" / "settings.local.json"
        real.parent.mkdir()
        real.write_text("{\"model\": \"x\"}", encoding="utf-8")
        os.chmod(real, 0o400)
        link = self.repo.settings_path()
        link.parent.mkdir()
        link.symlink_to(real)
        self.repo.run()
        self.assertTrue(link.is_symlink())
        self.assertEqual(json.loads(real.read_text(encoding="utf-8"))["model"], "x")
        self.assertIn("skillOverrides", json.loads(real.read_text(encoding="utf-8")))
        self.assertEqual(stat.S_IMODE(real.stat().st_mode), 0o400)

    def test_new_file_is_private(self):
        self.repo.run()
        self.assertEqual(stat.S_IMODE(self.repo.settings_path().stat().st_mode), 0o600)

    def test_write_failure_leaves_no_temp_file(self):
        target = self.repo.project / "out.json"
        with patch("skill_index.os.replace", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                si.write_json(target, {"a": 1})
        self.assertEqual(list(self.repo.project.iterdir()), [])

    def test_git_hint_when_the_new_file_is_not_ignored(self):
        # Isolate from the machine's git config and default excludes file (~/.config/git/ignore).
        env = {"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1",
               "XDG_CONFIG_HOME": str(self.repo.records.parent / "xdg"), "HOME": str(self.repo.records.parent)}
        patcher = patch.dict(os.environ, env)
        patcher.start()
        self.addCleanup(patcher.stop)
        subprocess.run(["git", "init", "-q", str(self.repo.project)], check=True)
        out = self.repo.run()
        self.assertIn("note: git doesn't ignore .claude/settings.local.json", out)
        (self.repo.project / ".gitignore").write_text(".claude/settings.local.json\n", encoding="utf-8")
        self.repo.settings_path().unlink()
        self.assertNotIn("note:", self.repo.run())

    def test_git_ignored_outside_git_and_on_errors(self):
        self.assertIsNone(si.git_ignored(self.repo.project, self.repo.settings_path()))
        with patch("skill_index.subprocess.run", side_effect=OSError("no git")):
            self.assertIsNone(si.git_ignored(self.repo.project, self.repo.settings_path()))


class CommandLine(unittest.TestCase):
    def setUp(self):
        self.repo = Repo()
        self.addCleanup(self.repo.close)

    def run_main(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = si.main(list(argv), root=self.repo.root, records=self.repo.records)
        return code, out.getvalue(), err.getvalue()

    def test_list(self):
        code, out, _ = self.run_main("list")
        self.assertEqual(code, 0)
        self.assertIn("core (always on): pr-review", out)
        self.assertIn("security: owasp-top10, crypto-review", out)

    def test_check_ok_failing_and_missing(self):
        self.assertEqual(self.run_main("check")[0], 0)
        (self.repo.root / "stray").mkdir()
        (self.repo.root / "stray" / "SKILL.md").write_text("x", encoding="utf-8")
        code, out, _ = self.run_main("check")
        self.assertEqual(code, 1)
        self.assertIn("skill stray is in no category", out)
        (self.repo.root / si.INDEX).unlink()
        code, out, _ = self.run_main("check")
        self.assertEqual(code, 1)
        self.assertIn("not found", out)

    def test_profile(self):
        code, out, _ = self.run_main("profile", str(self.repo.project), "--categories", "security, agents",
                                     "--dry-run")
        self.assertEqual(code, 0)
        self.assertIn("4 skills set on, 0 set to name-only", out)

    def test_value_error_exit_code(self):
        code, _, err = self.run_main("profile", str(self.repo.project), "--categories", "nope")
        self.assertEqual(code, 2)
        self.assertIn("unknown categories", err)

    def test_os_error_exit_code(self):
        with patch("skill_index.write_json", side_effect=PermissionError("read-only")):
            code, _, err = self.run_main("profile", str(self.repo.project))
        self.assertEqual(code, 2)
        self.assertIn("read-only", err)


if __name__ == "__main__":
    unittest.main()
