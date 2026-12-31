"""Tests for templates/dependabot-automerge.yml: its conditions, and its scripts run against a stub `gh`."""

import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

import yaml

TEMPLATE = Path(__file__).resolve().parent.parent / "templates" / "dependabot-automerge.yml"


@unittest.skipUnless(shutil.which("jq") and shutil.which("bash"), "needs jq and bash")
class DependabotAutomergeTest(unittest.TestCase):
    def setUp(self):
        self.workflow = yaml.safe_load(TEMPLATE.read_text(encoding="utf-8"))
        self.steps = {step["name"]: step for step in self.workflow["jobs"]["automerge"]["steps"]}

    def run_step(self, name, gh_exit=0, **env):
        """(exit code, what the step wrote to GITHUB_OUTPUT, the gh calls it made)."""
        with tempfile.TemporaryDirectory() as tmp:
            gh = Path(tmp) / "gh"
            gh.write_text(f'#!/usr/bin/env bash\necho "$*" >> "$CALLS"\nexit {gh_exit}\n')
            gh.chmod(0o755)
            output, calls = Path(tmp) / "output", Path(tmp) / "calls"
            output.touch()
            calls.touch()
            done = subprocess.run(["bash", "-e", "-c", self.steps[name]["run"]], capture_output=True, text=True,
                                  timeout=60, env={**os.environ, "PATH": f"{tmp}:{os.environ['PATH']}",
                                                   "GITHUB_OUTPUT": str(output), "CALLS": str(calls), **env})
            return done.returncode, output.read_text(), calls.read_text().splitlines()

    def test_the_label_step_runs_when_an_earlier_step_failed_and_only_a_yes_merges(self):
        self.assertEqual("always() && steps.decide.outputs.safe != 'true'", self.steps["Label for a full review"]["if"])
        self.assertEqual("steps.decide.outputs.safe == 'true'", self.steps["Enable auto-merge (squash)"]["if"])

    def test_only_minor_and_patch_updates_are_safe(self):
        minor, patch, major = ({"updateType": f"version-update:semver-{t}"} for t in ("minor", "patch", "major"))
        for updates, answer in (([minor, patch], "safe=true\n"), ([minor, major], "safe=false\n"), ([{}], "safe=false\n"),
                                ([], "safe=false\n")):
            self.assertEqual((0, answer, []), self.run_step("Decide", UPDATES=json.dumps(updates)))
        for unreadable in ("", "not json"):
            self.assertEqual("safe=false\n", self.run_step("Decide", UPDATES=unreadable)[1])

    def test_the_label_is_created_before_it_is_added(self):
        code, _, calls = self.run_step("Label for a full review", PR_URL="https://github.com/o/r/pull/1")
        self.assertEqual(0, code)
        self.assertRegex(calls[0], r"^label create needs-full-review --force ")
        self.assertEqual(["pr edit https://github.com/o/r/pull/1 --add-label needs-full-review"], calls[1:])
        # No checkout, so gh learns the repository from GH_REPO.
        self.assertEqual("${{ github.repository }}", self.steps["Label for a full review"]["env"]["GH_REPO"])

    def test_the_permissions_stay_narrow(self):
        self.assertEqual({"contents": "write", "pull-requests": "write"}, self.workflow["permissions"])
        self.assertNotIn("permissions", self.workflow["jobs"]["automerge"])


if __name__ == "__main__":
    unittest.main()
