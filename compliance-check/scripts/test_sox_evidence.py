"""Tests for sox_evidence.py: the pure checks, the gh wrapper and a full run against a fake gh."""
import datetime as dt
import hashlib
import io
import itertools
import json
import os
import pathlib
import re
import subprocess
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest import mock

import sox_evidence as sx

REPO = "acme/ledger"
SINCE, UNTIL = "2026-01-01", "2026-03-31"
TODAY = dt.date(2026, 4, 10)


def ids(pack):
    return sorted((e["id"], e["severity"], e["item"]) for e in pack.exceptions)


class FakeGh(sx.Gh):
    """Answers gh calls from a dict keyed by a substring of the path; unknown paths raise HTTP 404."""

    def __init__(self, api=None, cli=None):
        super().__init__(runner=None)
        self.api_map, self.cli_map, self.calls = api or {}, cli or {}, []

    def api(self, path, paginate=False):
        self.calls.append(path)
        for key, value in self.api_map.items():
            # The paths of the repository and the branch match only themselves; other keys match as substrings.
            if key == path or (key not in (f"repos/{REPO}", f"repos/{REPO}/branches/main") and key in path):
                if isinstance(value, Exception):
                    raise value
                return value
        raise sx.GhError("HTTP 404: Not Found")

    def cli(self, args):
        self.calls.append(args)
        for key, value in self.cli_map.items():
            if key in args:
                if isinstance(value, Exception):
                    raise value
                return value
        raise sx.GhError("unknown command")


def pr(number, author="dev", reviews=(), merged_at="2026-02-01T10:00:00Z", labels=(), head="h1", merge="m1"):
    # The shape `gh pr list --json` returns: people carry login and name (no type or is_bot).
    return {"number": number, "author": {"login": author, "name": "Dev Person", "id": "U1"},
            "reviews": list(reviews), "mergedBy": {"login": author, "name": "Dev Person"},
            "mergedAt": merged_at, "mergeCommit": {"oid": merge} if merge else None,
            "labels": [{"name": n} for n in labels], "headRefOid": head}


def review(login, at="2026-02-01T09:00:00Z", state="APPROVED", commit="h1"):
    return {"author": {"login": login}, "state": state, "submittedAt": at,
            "commit": {"oid": commit} if commit else None}


def commit(sha, parents=(), verified=False, day="2026-02-01"):
    # The commits API shape, including the author's name and email that the pack must drop.
    return {"sha": sha, "parents": [{"sha": p} for p in parents], "author": {"login": "dev"},
            "commit": {"verification": {"verified": verified}, "committer": {"date": f"{day}T00:00:00Z"},
                       "author": {"name": "Dev Person", "email": "dev@example.com"}}}


class BranchControlsTest(unittest.TestCase):
    STRONG = {
        "required_pull_request_reviews": {"required_approving_review_count": 1, "dismiss_stale_reviews": True},
        "required_status_checks": {"contexts": ["build"]},
        "enforce_admins": {"enabled": True},
        "allow_force_pushes": {"enabled": False}, "allow_deletions": {"enabled": False},
    }

    def check(self, protection, rules):
        pack = sx.Pack()
        sx.check_branch_controls(pack, "main", sx.branch_controls(protection, rules))
        return pack

    def test_strong_classic_protection_has_no_exceptions(self):
        self.assertEqual(self.check(self.STRONG, []).exceptions, [])

    def test_admins_bypass_flagged_only_under_classic_protection(self):
        weak = dict(self.STRONG, enforce_admins={"enabled": False})
        self.assertEqual(ids(self.check(weak, [])), [("SOX-AC7", "Medium", "branch main")])

    def test_no_protection_flags_the_change_controls(self):
        self.assertEqual([e["id"] for e in self.check(None, None).exceptions],
                         ["SOX-CM1/CM2", "SOX-CM3", "SOX-CM1"])

    def test_rulesets_alone_supply_the_controls(self):
        rules = [
            {"type": "pull_request", "parameters": {"required_approving_review_count": 2,
                                                    "require_last_push_approval": True,
                                                    "require_code_owner_review": True}},
            {"type": "required_status_checks"}, {"type": "non_fast_forward"}, {"type": "deletion"},
        ]
        c = sx.branch_controls(None, rules)
        self.assertEqual((c["approvals"], c["last_push_approval"], c["code_owners"]), (2, True, True))
        self.assertEqual(self.check(None, rules).exceptions, [])  # no AC7: rulesets bind admins

    def test_approval_without_stale_dismissal_is_medium(self):
        weak = dict(self.STRONG, required_pull_request_reviews={"required_approving_review_count": 1})
        self.assertEqual(ids(self.check(weak, [])), [("SOX-CM2", "Medium", "branch main")])

    def test_code_owner_reviews_under_classic_protection(self):
        for value in (True, False):
            p = dict(self.STRONG, required_pull_request_reviews={"require_code_owner_reviews": value})
            self.assertIs(sx.branch_controls(p, [])["code_owners"], value)

    def test_status_checks_by_checks_list(self):
        p = dict(self.STRONG, required_status_checks={"checks": [{"context": "ci"}]})
        self.assertTrue(sx.branch_controls(p, [])["status_checks"])


class AccessTest(unittest.TestCase):
    def test_listing_by_highest_role(self):
        collabs = [
            {"login": "boss", "permissions": {"admin": True, "maintain": True, "push": True}},
            {"login": "lead", "permissions": {"maintain": True, "push": True}},
            {"login": "dev", "permissions": {"push": True}},
            {"login": "reader", "permissions": {"pull": True}},
        ]
        self.assertEqual(sx.access_listing(collabs), {"admin": ["boss"], "maintain": ["lead"], "write": ["dev"]})
        self.assertEqual(sx.access_listing(None), {"admin": [], "maintain": [], "write": []})


class ChangeTest(unittest.TestCase):
    def run_check(self, prs, emergency=frozenset({"hotfix"}), bots=sx.KNOWN_BOTS):
        pack = sx.Pack()
        rows = sx.check_change(pack, prs, set(emergency), bots)
        return pack, rows

    def test_independent_approval_on_final_commit_passes(self):
        pack, rows = self.run_check([pr(1, reviews=[review("rev")])])
        self.assertEqual(pack.exceptions, [])
        self.assertEqual(rows[0]["approvers"], ["rev"])

    def test_self_approval_bots_and_comments_do_not_count(self):
        reviews = [review("dev"), review("copilot-pull-request-reviewer"), review("GitHub-Actions"),
                   review("dependabot[bot]"), review("rev", state="COMMENTED")]
        pack, _ = self.run_check([pr(2, reviews=reviews)])
        self.assertEqual(ids(pack), [("SOX-CM8", "High", "PR #2")])

    def test_a_later_change_request_withdraws_the_approval(self):
        approve = review("rev", at="2026-02-01T08:00:00Z")
        refuse = review("rev", at="2026-02-01T09:00:00Z", state="CHANGES_REQUESTED")
        for reviews in ([approve, refuse], [refuse, approve]):  # gh's order isn't relied on
            pack, rows = self.run_check([pr(2, reviews=reviews)])
            self.assertEqual(ids(pack), [("SOX-CM8", "High", "PR #2")])
            self.assertEqual(rows[0]["approvers"], [])
        for extra in (review("rev", at="2026-02-01T09:30:00Z"), review("other", at="2026-02-01T08:30:00Z")):
            self.assertEqual(self.run_check([pr(2, reviews=[approve, refuse, extra])])[0].exceptions, [])
        # A comment, or a change request after the merge, takes nothing back.
        for state, at in (("COMMENTED", "2026-02-01T09:00:00Z"), ("CHANGES_REQUESTED", "2026-02-02T00:00:00Z")):
            later = review("rev", at=at, state=state)
            self.assertEqual(self.run_check([pr(2, reviews=[approve, later])])[0].exceptions, [])

    def test_extra_bot_logins(self):
        pack, _ = self.run_check([pr(2, reviews=[review("approve-app")])], bots=sx.KNOWN_BOTS | {"approve-app"})
        self.assertEqual(ids(pack), [("SOX-CM8", "High", "PR #2")])
        self.assertTrue(sx.is_bot("Some-App[bot]", set()))
        self.assertFalse(sx.is_bot(None, set()))

    def test_approval_on_an_older_commit_is_medium(self):
        pack, _ = self.run_check([pr(3, reviews=[review("rev", commit="h0")])])
        self.assertEqual(ids(pack), [("SOX-CM8", "Medium", "PR #3")])

    def test_review_without_commit_oid_counts_as_final(self):
        pack, _ = self.run_check([pr(4, reviews=[review("rev", commit=None)])])
        self.assertEqual(pack.exceptions, [])

    def test_approval_after_merge_is_not_approval_for_normal_change(self):
        pack, rows = self.run_check([pr(5, reviews=[review("rev", at="2026-02-02T00:00:00Z")])])
        self.assertEqual(ids(pack), [("SOX-CM8", "High", "PR #5")])
        self.assertEqual(rows[0]["retro_approvers"], ["rev"])

    def test_emergency_change_needs_retrospective_review(self):
        pack, rows = self.run_check([pr(6, labels=["Hotfix"])])
        self.assertEqual(ids(pack), [("SOX-CM7", "High", "PR #6")])
        self.assertTrue(rows[0]["emergency"])
        pack, _ = self.run_check([pr(7, labels=["hotfix"], reviews=[review("rev", at="2026-02-03T00:00:00Z")])])
        self.assertEqual(pack.exceptions, [])

    def test_minimise_pr_keeps_only_logins(self):
        slim = sx.minimise_pr(pr(8, reviews=[review("rev")]))
        self.assertEqual(slim["author"], {"login": "dev"})
        self.assertEqual(slim["mergedBy"], {"login": "dev"})
        self.assertEqual(slim["reviews"][0]["author"], {"login": "rev"})
        self.assertNotIn("Dev Person", json.dumps(slim))
        self.assertEqual(sx.minimise_pr({"number": 1})["author"], {"login": None})


class EnvironmentTest(unittest.TestCase):
    def test_protected_environment_passes(self):
        env = {"name": "production", "deployment_branch_policy": {"protected_branches": True},
               "protection_rules": [{"type": "required_reviewers", "prevent_self_review": True,
                                     "reviewers": [{"reviewer": {"login": "ops"}}, {"reviewer": {"slug": "sre"}}]}]}
        pack = sx.Pack()
        row = sx.check_environment(pack, env)
        self.assertEqual(pack.exceptions, [])
        self.assertEqual(row["reviewers"], ["ops", "sre"])

    def test_unprotected_and_self_review_environments(self):
        pack = sx.Pack()
        sx.check_environment(pack, {"name": "prod"})
        self.assertEqual(ids(pack), [("SOX-CM4", "Medium", "environment prod"),
                                     ("SOX-CM4/SOD1", "Medium", "environment prod")])
        pack = sx.Pack()
        sx.check_environment(pack, {"name": "prod", "deployment_branch_policy": {"x": 1},
                                    "protection_rules": [{"type": "required_reviewers",
                                                          "reviewers": [{"reviewer": {"login": "a"}}]}]})
        self.assertEqual(ids(pack), [("SOX-SOD1", "Medium", "environment prod")])


class OperationsTest(unittest.TestCase):
    def test_scheduled_workflow_whose_last_run_failed(self):
        runs = [
            {"name": "nightly", "event": "schedule", "conclusion": "success", "created_at": "2026-01-01"},
            {"name": "nightly", "event": "schedule", "conclusion": "failure", "created_at": "2026-01-02"},
            {"name": "recover", "event": "schedule", "conclusion": "failure", "created_at": "2026-01-01"},
            {"name": "recover", "event": "schedule", "conclusion": "success", "created_at": "2026-01-02"},
            {"name": "ci", "event": "pull_request", "conclusion": "failure", "created_at": "2026-01-03"},
        ]
        pack = sx.Pack()
        rows = sx.check_runs(pack, runs)
        self.assertEqual(ids(pack), [("SOX-OPS1", "Medium", "workflow nightly")])
        self.assertEqual({r["workflow"]: r["failures"] for r in rows}, {"ci": 1, "nightly": 1, "recover": 1})

    def test_every_failing_conclusion_counts(self):
        for conclusion in ("failure", "timed_out", "startup_failure"):
            pack = sx.Pack()
            rows = sx.check_runs(pack, [{"name": "nightly", "event": "schedule", "conclusion": conclusion}])
            self.assertEqual((ids(pack), rows[0]["failures"]), ([("SOX-OPS1", "Medium", "workflow nightly")], 1))

    def test_a_run_in_progress_does_not_hide_the_failure_before_it(self):
        runs = [{"name": "nightly", "event": "schedule", "conclusion": "failure", "created_at": "2026-01-01"},
                {"name": "nightly", "event": "schedule", "conclusion": None, "created_at": "2026-01-02"}]
        pack = sx.Pack()
        sx.check_runs(pack, runs)
        self.assertEqual(ids(pack), [("SOX-OPS1", "Medium", "workflow nightly")])

    def test_retention_gap(self):
        since = dt.date(2026, 1, 1)
        self.assertEqual(sx.retention_gap(90, since, dt.date(2026, 3, 1)), 0)
        self.assertEqual(sx.retention_gap(90, since, dt.date(2026, 4, 10)), 9)
        self.assertEqual(sx.retention_gap(None, since, dt.date(2027, 1, 1)), 0)


class GhWrapperTest(unittest.TestCase):
    def runner(self, code=0, out="", err="", exc=None):
        def run(cmd, **kw):
            self.cmd, self.kw = cmd, kw
            if exc:
                raise exc
            return subprocess.CompletedProcess(cmd, code, out, err)
        return run

    def test_api_get_with_timeout(self):
        gh = sx.Gh(self.runner(out='{"a": 1}'))
        self.assertEqual(gh.api("repos/x/y"), {"a": 1})
        self.assertEqual(self.cmd, ["gh", "api", "-X", "GET", "repos/x/y"])
        self.assertEqual(self.kw["timeout"], sx.GH_TIMEOUT_S)

    def test_paginate_flattens_lists_and_wrapped_pages_with_longer_timeout(self):
        gh = sx.Gh(self.runner(out=json.dumps([[1, 2], [3], {"total_count": 2, "workflow_runs": [4, 5]}, "x"])))
        self.assertEqual(gh.api("p", paginate=True), [1, 2, 3, 4, 5])
        self.assertIn("--slurp", self.cmd)
        self.assertEqual(self.kw["timeout"], sx.GH_PAGINATED_TIMEOUT_S)
        self.assertEqual(sx.Gh(self.runner(out="")).api("p", paginate=True), [])

    def test_errors(self):
        with self.assertRaisesRegex(sx.GhError, "HTTP 403"):
            sx.Gh(self.runner(code=1, err="warn\ngh: Forbidden (HTTP 403)\n")).api("p")
        with self.assertRaisesRegex(sx.GhError, "gh failed"):
            sx.Gh(self.runner(code=1)).cli(["x"])
        with self.assertRaisesRegex(sx.GhError, "gh failed"):
            sx.Gh(self.runner(code=1, err="\n  \n")).cli(["x"])
        with self.assertRaisesRegex(sx.GhError, "timed out"):
            sx.Gh(self.runner(exc=subprocess.TimeoutExpired("gh", 1))).api("p")
        with self.assertRaisesRegex(sx.GhError, "not installed"):
            sx.Gh(self.runner(exc=FileNotFoundError("gh"))).api("p")
        with self.assertRaisesRegex(sx.GhError, "not JSON"):
            sx.Gh(self.runner(out="<html>")).api("p")


L1, M1, D1, R1, F1, E1 = ("l1" * 20, "m1" * 20, "d1" * 20, "r1" * 20, "f1" * 20, "e1" * 20)


def full_fake(api=None, cli=None):
    base_api = {
        f"repos/{REPO}/collaborators": [{"login": "boss", "permissions": {"admin": True}},
                                        {"login": "dev", "permissions": {"push": True}}],
        f"repos/{REPO}/keys": [{"id": 9, "title": "deployer", "read_only": False}, {"id": 8, "read_only": True}],
        f"repos/{REPO}/teams": [],
        f"repos/{REPO}/branches/main/protection": BranchControlsTest.STRONG,
        f"repos/{REPO}/rules/branches/main": [{"type": "pull_request", "ruleset_id": 77, "parameters": {}}],
        f"repos/{REPO}/rulesets/77": {"name": "main rules",
                                      "bypass_actors": [{"actor_type": "RepositoryRole", "actor_id": 5,
                                                         "bypass_mode": "always"}]},
        # Mainline: L1 (a local merge, no PR) -> M1 (PR 11's squash) -> D1 (direct push) -> R1 (rebased PR 12).
        # F1 came in as L1's second parent and is never looked up.
        f"repos/{REPO}/branches/main": {"commit": {"sha": L1}},
        f"repos/{REPO}/commits?sha=main": [commit(L1, [M1, F1]), commit(F1, [R1]), commit(M1, [D1], True),
                                           commit(D1, [R1]), commit(R1, [])],
        f"commits/{L1}/pulls": [],
        f"commits/{D1}/pulls": [],
        f"commits/{R1}/pulls": [{"number": 12, "merged_at": "2026-02-01", "base": {"ref": "main"}}],
        f"commits/{E1}/pulls": sx.GhError("HTTP 500"),
        f"repos/{REPO}/environments": [{"name": "Production EU", "deployment_branch_policy": {"p": 1},
                                        "protection_rules": [{"type": "required_reviewers", "prevent_self_review": True,
                                                              "reviewers": [{"reviewer": {"login": "ops"}}]}]},
                                       {"name": "staging"}],
        f"repos/{REPO}/deployments?environment=Production%20EU": [
            {"id": 1, "sha": M1, "created_at": "2026-02-01T00:00:00Z"},
            {"id": 2, "sha": D1, "created_at": "2026-02-02T00:00:00Z"},
            {"id": 3, "sha": E1, "created_at": "2026-02-03T00:00:00Z"},
            {"id": 4, "sha": "zz" * 20, "created_at": "2025-12-01T00:00:00Z"},
            {"id": 5, "sha": D1, "created_at": "2026-04-01T00:00:00Z"},
        ],
        f"repos/{REPO}/releases": [],
        f"repos/{REPO}/actions/runs": [
            {"name": "billing-close", "event": "schedule", "conclusion": "failure", "created_at": "2026-03-01",
             "actor": {"login": "dev"}, "head_commit": {"author": {"name": "Dev Person", "email": "dev@example.com"}}}],
        "artifact-and-log-retention": {"days": 90},
    }
    # FakeGh matches by substring in insertion order, so overrides go first.
    merged_api = {**(api or {}), **{k: v for k, v in base_api.items() if k not in (api or {})},
                  f"repos/{REPO}": {"default_branch": "main"}}
    base_cli = {
        "pr": [pr(11, reviews=[review("rev")], merge=M1), pr(13, merge=None)],
        "issue": [{"number": 40, "state": "CLOSED", "closedByPullRequestsReferences": []},
                  {"number": 41, "state": "CLOSED", "closedByPullRequestsReferences": [{"number": 11}]}],
        "repo": {"nameWithOwner": REPO},
    }
    return FakeGh(merged_api, {**base_cli, **(cli or {})})


class GatherAllTest(unittest.TestCase):
    def gather(self, gh, environment="Production EU", max_lookups=200):
        return sx.gather_all(gh, REPO, SINCE, UNTIL, environment, {"hotfix"}, ["incident"], max_lookups, TODAY)

    def test_full_run_flags_each_area(self):
        gh = full_fake()
        pack = self.gather(gh)
        got = ids(pack)
        for expected in [
            ("SOX-AC7", "Medium", "deploy key deployer"),
            ("SOX-AC7", "Medium", "ruleset main rules"),
            ("SOX-CM8", "High", "PR #13"),
            ("SOX-CM8", "High", f"commit {D1[:12]}"),
            ("SOX-CM8", "High", f"commit {L1[:12]}"),  # a local merge pushed to main
            ("SOX-CM9", "High", "deployment 2 to Production EU"),
            ("SOX-EVD3", "Info", "branch main"),
            ("SOX-OPS1", "Medium", "workflow billing-close"),
            ("SOX-OPS3", "Low", "incident #40"),
            ("SOX-EVD2", "Medium", "workflow logs"),
        ]:
            self.assertIn(expected, got)
        self.assertNotIn(("SOX-CM8", "High", f"commit {R1[:12]}"), got)  # rebase-merged via PR 12
        self.assertFalse(any(F1 in str(c) for c in gh.calls))  # branch commit reached main via L1
        for outside in ("deployment 4", "deployment 5"):  # before and after the period
            self.assertFalse(any(outside in e["item"] for e in pack.exceptions))
        self.assertFalse(any("staging" in e["item"] for e in pack.exceptions))  # filtered by --environment
        self.assertTrue(any(f"{E1[:12]}: PR lookup failed" in g for g in pack.gaps))
        self.assertEqual(pack.evidence["access"]["listing"]["admin"], ["boss"])
        self.assertEqual(pack.evidence["change"]["unsigned_commits"], 4)
        pr_call = next(c for c in gh.calls if isinstance(c, list) and c[0] == "pr")
        self.assertEqual(pr_call[pr_call.index("--base") + 1], "main")
        self.assertNotIn("Dev Person", json.dumps(pack.evidence))
        self.assertNotIn("dev@example.com", json.dumps(pack.evidence))

    def test_hidden_bypass_actors_are_a_gap(self):
        def gaps(ruleset):
            pack = self.gather(full_fake(api={f"repos/{REPO}/rulesets/77": ruleset}))
            return [g for g in pack.gaps if "ruleset_77" in g]
        self.assertEqual(gaps({"name": "main rules"}),
                         ["change/ruleset_77: bypass actors not visible (needs admin)"])
        self.assertEqual(gaps({"name": "main rules", "bypass_actors": []}), [])
        self.assertEqual(len(gaps(sx.GhError("HTTP 403"))), 1)

    def test_the_clone_token_is_not_kept(self):
        gh = full_fake()
        gh.api_map[f"repos/{REPO}"] = {"default_branch": "main", "visibility": "private", "temp_clone_token": "SENTINEL"}
        pack = self.gather(gh)
        self.assertNotIn("SENTINEL", json.dumps(pack.evidence))
        self.assertEqual(pack.evidence["repo"]["meta"], {"default_branch": "main", "visibility": "private"})

    def test_unreadable_protection_is_a_gap_not_a_finding(self):
        gh = full_fake(api={f"repos/{REPO}/branches/main/protection": sx.GhError("HTTP 403: Must have admin"),
                            f"repos/{REPO}/rules/branches/main": sx.GhError("HTTP 403")})
        pack = self.gather(gh)
        self.assertFalse(any(e["item"] == "branch main" and e["id"] != "SOX-EVD3" for e in pack.exceptions))
        self.assertTrue(any("branch controls not assessed" in g for g in pack.gaps))

    def test_unprotected_branch_is_assessed(self):
        gh = full_fake(api={f"repos/{REPO}/branches/main/protection": sx.GhError("HTTP 404: Branch not protected"),
                            f"repos/{REPO}/rules/branches/main": []})
        self.assertIn(("SOX-CM3", "High", "branch main"), ids(self.gather(gh)))

    def test_missing_permissions_become_gaps_not_crashes(self):
        pack = self.gather(FakeGh(api={f"repos/{REPO}": {}}), environment=None)
        self.assertTrue(any(g.startswith("access/collaborators: not gathered (HTTP 404") for g in pack.gaps))
        self.assertTrue(any("no matching GitHub environment" in g for g in pack.gaps))

    def test_repository_unreadable_raises(self):
        with self.assertRaises(sx.GhError):
            self.gather(FakeGh())

    def test_caps_are_reported(self):
        gh = full_fake(cli={"pr": [pr(n, reviews=[review("rev")], merge=f"q{n}") for n in range(sx.PRS_CAP)],
                            "issue": [{"number": n, "state": "OPEN"} for n in range(sx.INCIDENTS_CAP)]},
                       api={f"repos/{REPO}/actions/runs": [{"name": "ci", "conclusion": "success"}] * sx.RUNS_CAP})
        pack = self.gather(gh, max_lookups=0)
        for text in ("1000 PRs listed", "stopped PR lookups at 0", "at most 1000 runs", "500 issues listed"):
            self.assertTrue(any(text in g for g in pack.gaps), text)
        self.assertFalse(any(e["item"].startswith("commit ") for e in pack.exceptions))


class HistoryGh(FakeGh):
    """A default branch given as pushes, newest first: (sha, committer date, merged PRs, second parent).

    It lists commits as GitHub does (seen on two public repositories): newest first by committer date, and
    with `since` it stops at an older commit, so what lies below that one is missing even when it is newer.
    """

    def __init__(self, pushes, side=()):
        base = full_fake()
        super().__init__({k: v for k, v in base.api_map.items() if "commits" not in k and "deployments" not in k},
                         {**base.cli_map, "pr": []})
        self.history = {sha: commit(sha, parents, day=day) for sha, day, parents in side}
        self.pulls = {}
        for i, (sha, day, prs, *second) in enumerate(pushes):
            below = [pushes[i + 1][0]] if i + 1 < len(pushes) else []
            self.history[sha] = commit(sha, below + second, day=day)
            self.pulls[sha] = [{"number": n, "merged_at": f"{at}T00:00:00Z", "base": {"ref": ref}} for n, at, ref in prs]
        self.head = pushes[0][0]

    def api(self, path, paginate=False):
        listing = re.fullmatch(rf"repos/{REPO}/commits\?sha=(\w+)(?:&since=([\d-]+)T00:00:00Z)?&per_page=(\d+)", path)
        pulls = re.fullmatch(rf"repos/{REPO}/commits/(\w+)/pulls", path)
        if not listing and not pulls and path != f"repos/{REPO}/branches/main":
            return super().api(path, paginate)
        self.calls.append(path)
        if pulls:
            return self.pulls[pulls[1]]
        if not listing:
            return {"commit": {"sha": self.head}}
        def date(sha):
            return self.history[sha]["commit"]["committer"]["date"]
        found, todo, seen = [], [self.head if listing[1] == "main" else listing[1]], set()
        while todo:
            sha = max(todo, key=date)
            todo.remove(sha)
            if sha in seen or date(sha) < (listing[2] or ""):
                continue
            seen.add(sha)
            found.append(self.history[sha])
            todo += [p["sha"] for p in self.history[sha]["parents"]]
        return found if paginate else found[:int(listing[3])]


OLD_DAY = "2025-06-01"  # what a backdated push carries


class PushedInThePeriodTest(unittest.TestCase):
    def gather(self, gh, until=UNTIL, max_lookups=200):
        return sx.gather_all(gh, REPO, SINCE, until, "none", set(), [], max_lookups, TODAY)

    def result(self, pack):
        """The commits flagged, and the gaps about commits."""
        return ([e["item"].removeprefix("commit ") for e in pack.exceptions if e["item"].startswith("commit ")],
                [g for g in pack.gaps if g.startswith("change/")])

    def test_a_backdated_push_is_flagged_or_named_in_a_gap_wherever_it_lies(self):
        # Every mix of pushes: before the period, in it and after it. The day each was really pushed is known.
        def push(sha, really, how):
            merged = [(7, really, "main")] if how == "pr" else []
            return (sha, OLD_DAY if how == "backdated" else really, merged)
        ways = ("pr", "direct", "backdated")
        for until, after in ((TODAY.isoformat(), [()]), (UNTIL, [(), ("pr",), ("backdated",), ("pr", "backdated"),
                                                                 ("backdated", "pr")])):
            for later, now, before in itertools.product(after, itertools.product(ways, repeat=3),
                                                        itertools.product(("pr", "direct"), repeat=2)):
                pushes = ([push(f"later{i}", "2026-04-05", how) for i, how in enumerate(later)]
                          + [push(f"now{i}", f"2026-02-{9 - i:02}", how) for i, how in enumerate(now)]
                          + [push(f"before{i}", f"2025-12-{9 - i:02}", how) for i, how in enumerate(before)])
                with self.subTest(until=until, later=later, now=now, before=before):
                    flagged, gaps = self.result(self.gather(HistoryGh(pushes), until))
                    order = [p[0] for p in pushes]
                    stopped = [order.index(m[1]) for g in gaps if (m := re.search(r"stopped at (\w+), dated", g))]
                    named = {m[1] for g in gaps if (m := re.search(r"commits: (\w+), dated", g))}
                    for i, how in enumerate(now):
                        if how == "pr":
                            continue
                        told = f"now{i}" in flagged or f"now{i}" in named or any(
                            order.index(f"now{i}") >= at for at in stopped)
                        self.assertTrue(told, f"now{i}: {flagged} {gaps}")
                        if how == "direct" and not stopped:
                            self.assertIn(f"now{i}", flagged)
                    self.assertFalse([sha for sha in flagged if not sha.startswith("now")])
                    if "backdated" not in now + later and before[0] == "pr":
                        self.assertEqual(gaps, [])

    def test_one_backdated_push_at_each_position(self):
        today, pr1, pr2, old = TODAY.isoformat(), (1, "2026-02-09", "main"), (2, "2026-02-05", "main"), (3, "2025-12-01", "main")
        n, p, o = ("n", "2026-02-09", [pr1]), ("p", "2026-02-05", [pr2]), ("o", "2025-12-01", [old])
        x, y = ("x", OLD_DAY, []), ("y", OLD_DAY, [])
        d = ("d", "2026-02-03", [])
        self.assertEqual(self.result(self.gather(HistoryGh([x, n, p, o]), today)), (["x"], []))  # the tip
        self.assertEqual(self.result(self.gather(HistoryGh([n, x, y, p, d, o]), today)), (["x", "y", "d"], []))
        for pushes in ([n, p, x, o], [x, o], [x, y, o]):  # the bottom, or every push of the period
            flagged, gaps = self.result(self.gather(HistoryGh(pushes), today))
            self.assertEqual((flagged, len(gaps)), ([], 1))
            self.assertIn(f"stopped at x, dated {OLD_DAY}, with no pull request merged into main", gaps[0])
        # A period that has ended: what lies on top may have been pushed after it.
        flagged, gaps = self.result(self.gather(HistoryGh([x, n, p, o])))
        self.assertEqual((flagged, len(gaps)), ([], 1))
        self.assertIn(f"x, dated {OLD_DAY}, has no pull request merged into main and was pushed in the period or after it", gaps[0])
        later = ("z", "2026-04-05", [(9, "2026-04-05", "main")])
        self.assertEqual(self.result(self.gather(HistoryGh([x, later, n, p, o]))), ([], []))

    def test_the_first_day_of_the_period_is_in_it(self):
        today = TODAY.isoformat()
        # Merged on the first day, whatever date the commit carries: the walk goes on below it.
        merged = HistoryGh([("a", OLD_DAY, [(1, SINCE, "main")]), ("x", OLD_DAY, [])])
        flagged, gaps = self.result(self.gather(merged, today))
        self.assertEqual((flagged, len(gaps)), ([], 1))
        self.assertIn("stopped at x,", gaps[0])
        # A commit below dated the first day places the older-dated push above it in the period.
        dated = HistoryGh([("x", OLD_DAY, []), ("p", SINCE, [(2, "2025-12-01", "release")]),
                           ("o", "2025-12-01", [(3, "2025-12-01", "main")])])
        flagged, gaps = self.result(self.gather(dated, today))
        self.assertIn("x", flagged)
        self.assertEqual([g for g in gaps if "stopped at x," in g], [])

    def test_an_old_date_with_a_pull_request(self):
        today = TODAY.isoformat()
        o = ("o", "2025-12-01", [(3, "2025-12-01", "main")])
        d = ("d", OLD_DAY, [])
        merged_now = ("m", OLD_DAY, [(4, "2026-02-01", "main")])  # goes on below it, to d
        flagged, gaps = self.result(self.gather(HistoryGh([merged_now, d, o]), today))
        self.assertEqual((flagged, len(gaps)), ([], 1))
        self.assertIn("stopped at d,", gaps[0])
        elsewhere = ("e", OLD_DAY, [(5, "2025-06-01", "develop")])  # says nothing about when main got it
        self.assertIn("stopped at e,", self.result(self.gather(HistoryGh([elsewhere, o]), today))[1][0])
        twice = ("t", OLD_DAY, [(6, "2026-02-01", "main"), (5, "2025-06-01", "main")])  # the first one brought it
        self.assertEqual(self.result(self.gather(HistoryGh([twice, d]), today)), ([], []))
        gh = HistoryGh([merged_now, o])
        gh.cli_map = {**gh.cli_map, "pr": [pr(4, reviews=[review("rev")], merge="m")]}  # known from the PR list
        self.assertEqual(self.result(self.gather(gh, today)), ([], []))
        self.assertFalse([c for c in gh.calls if "commits/m/pulls" in c])

    def test_evidence_of_commits_hidden_by_an_older_date(self):
        pushes = [("n", "2026-02-09", []), ("x", OLD_DAY, []), ("d", "2026-02-03", []),
                  ("o", "2025-12-01", [(3, "2025-12-01", "main")])]
        pack = self.gather(HistoryGh([("late", "2026-04-05", [(9, "2026-04-05", "main")]), *pushes]))
        change = pack.evidence["change"]
        self.assertEqual([c["sha"] for c in change["default_branch_commits"]], ["n", "d"])
        self.assertEqual([c["sha"] for c in change["commits_dated_outside_the_period"]], ["x"])
        self.assertEqual(change["unsigned_commits"], 2)
        self.assertNotIn("dev@example.com", json.dumps(pack.evidence))
        self.assertNotIn("commits_dated_outside_the_period",
                         self.gather(HistoryGh([pushes[0], pushes[3]])).evidence["change"])

    def test_a_period_ending_between_a_branch_commit_and_its_merge(self):
        # f is the newest commit dated in the period, and not on the mainline: the walk can't start there.
        gh = HistoryGh([("m", "2026-04-02", [(1, "2026-04-02", "main")], "f"), ("d", "2026-02-03", []),
                        ("o", "2025-12-01", [(3, "2025-12-01", "main")])], side=[("f", "2026-03-31", ["o"])])
        self.assertEqual(self.result(self.gather(gh)), (["d"], []))

    def test_what_cannot_be_followed_is_a_gap(self):
        today = TODAY.isoformat()
        pushes = [("n", "2026-02-09", []), ("x", OLD_DAY, []), ("d", "2026-02-03", []), ("o", "2025-12-01", [])]
        for allowed in range(12):  # the cap covers every call, and never ends in silence
            gh = HistoryGh(pushes)
            flagged, gaps = self.result(self.gather(gh, today, allowed))
            calls = [c for c in gh.calls if re.search(r"/pulls$|commits\?sha=(?!main)", str(c))]
            self.assertLessEqual(len(calls), allowed)
            if set(flagged) != {"n", "x", "d"}:
                self.assertTrue(any("raise --max-lookups" in g for g in gaps), allowed)
        self.assertEqual(flagged, ["n", "x", "d"])

        class Broken(HistoryGh):
            broken = "commits?sha=x"

            def api(self, path, paginate=False):
                if self.broken in path:
                    raise sx.GhError("HTTP 500")
                return super().api(path, paginate)

        flagged, gaps = self.result(self.gather(Broken(pushes), today))
        self.assertEqual(flagged, ["n"])
        self.assertIn("change/commits: not followed past x, so no push from there down is checked (HTTP 500)", gaps)
        for broken in ("/branches/main", f"commits?sha=main&since={SINCE}"):
            gh = Broken(pushes)
            gh.broken = broken
            flagged, gaps = self.result(self.gather(gh, today))
            self.assertEqual(flagged, ["n", "x", "d"], broken)  # the walk goes on without it
            self.assertTrue(any("HTTP 500" in g for g in gaps), broken)
        gh = HistoryGh(pushes)
        gh.head = "gone"
        gh.history["gone"] = commit("other")
        self.assertIn("not followed past gone", self.result(self.gather(gh, today))[1][0])

    def test_the_walk_costs_few_calls_and_ends_in_a_cycle(self):
        many = [(f"c{i}", "2026-02-09", [(i, "2026-02-09", "main")]) for i in range(300)]
        gh = HistoryGh([*many, ("o", "2025-12-01", [(3, "2025-12-01", "main")])])
        self.gather(gh, max_lookups=1000)
        self.assertLess(len(gh.calls), 330)  # one for each commit's PR, and few for the walk
        gh = HistoryGh([("a", "2026-02-09", []), ("b", "2026-02-09", [])])
        gh.history["b"]["parents"] = [{"sha": "a"}]
        self.assertEqual(self.result(self.gather(gh))[0], ["a", "b"])


def pull(number, base, at="2026-02-02", merge=None, stack=None):
    """A merged pull request as the pulls endpoints return it."""
    out = {"number": number, "merged_at": f"{at}T00:00:00Z", "base": {"ref": base}, "merge_commit_sha": merge or f"m{number}"}
    return {**out, "stack": {"base": {"ref": stack}}} if stack else out


class RoutesGh(HistoryGh):
    """HistoryGh with one commit, c, pushed to main above PR 1's, and PRs merged into other branches.

    pulls are c's PRs, heads the PRs from each branch, held the commits each PR lists, and branches what
    GitHub answers for a branch name (another name once it was renamed)."""

    def __init__(self, pulls, heads=None, held=None, branches=None, deployed=None, first="2026-02-01"):
        super().__init__([("c", "2026-02-03", []), ("o", first, [(1, first, "main")])])
        self.pulls["c"], self.heads, self.held = pulls, heads or {}, held or {}
        if deployed:  # a commit that is on no push to main
            self.pulls = {deployed: pulls, "c": [pull(2, "main")], "o": self.pulls["o"]}
        self.branches, self.deployed = branches or {}, deployed

    def api(self, path, paginate=False):
        if path == f"repos/{REPO}/environments?per_page=100" and self.deployed:
            return [{"name": "prod"}]
        if "/deployments?" in path:
            return [{"id": 1, "sha": self.deployed, "created_at": "2026-02-04T00:00:00Z"}] if self.deployed else []
        for pattern, answers in ((r"pulls\?state=closed&head=[\w-]+:(\S+)&per_page=100", self.heads),
                                 (r"pulls/(\d+)/commits\?per_page=100", self.held), (r"branches/(\S+)", self.branches)):
            m = re.fullmatch(f"repos/{REPO}/{pattern}", path)
            if m and m[1] != "main" and "/protection" not in path:
                self.calls.append(path)
                answer = answers.get(m[1], sx.GhError("HTTP 404: Branch not found") if answers is self.branches else [])
                if isinstance(answer, Exception):
                    raise answer
                return {"name": answer} if answers is self.branches else answer
        return super().api(path, paginate)


def shas(*names):
    return [{"sha": name} for name in names]


class PullRequestIntoAnotherBranchTest(unittest.TestCase):
    def told(self, max_lookups=200, **routes):
        """(the exceptions' details, the gaps) about commits, PRs and deployments."""
        pack = sx.gather_all(RoutesGh(**routes), REPO, SINCE, UNTIL, None, set(), [], max_lookups, TODAY)
        return ([e["detail"] for e in pack.exceptions if e["item"].startswith(("commit ", "deployment "))],
                [g for g in pack.gaps if g.startswith(("change/", "deploy/deployment"))])

    def test_a_direct_push_of_commits_from_a_pr_into_another_branch(self):
        why = "on main with no pull request merged into main (PR #5 was merged into sandbox)"
        five = pull(5, "sandbox")
        self.assertEqual(self.told(pulls=[five], branches={"sandbox": "sandbox"}), ([why], []))
        # Deleting the branch afterwards hides nothing: main already had its name, as PR 1 shows.
        self.assertEqual(self.told(pulls=[five]), ([why], []))
        # A later PR from sandbox that does not list the commit did not bring it to main.
        self.assertEqual(self.told(pulls=[five], heads={"sandbox": [pull(6, "main")]}, held={"6": shas("later")}),
                         ([why], []))
        # Nor did one that brought the same change as a squash commit.
        self.assertEqual(self.told(pulls=[five], heads={"sandbox": [pull(6, "main")]}, held={"6": shas("m5")}),
                         ([why], []))
        self.assertEqual(self.told(pulls=[five, pull(7, "main")]), ([], []))  # its other PR did

    def test_a_deployed_commit_of_a_pr_into_another_branch(self):
        why = "deployed commit x has no pull request merged into main (PR #5 was merged into release/1)"
        self.assertEqual(self.told(pulls=[pull(5, "release/1")], branches={"release%2F1": "release/1"}, deployed="x"),
                         ([why], []))
        self.assertEqual(self.told(pulls=[], deployed="x"), (["deployed commit x has no pull request merged into main"], []))
        self.assertEqual(self.told(pulls=[pull(7, "main")], deployed="x"), ([], []))

    def test_a_base_branch_that_reached_main_through_its_own_pr(self):
        # 5 went into "a", which went into "b" by PR 6, which went into main by PR 7: squash or merge commits.
        chain = {"heads": {"a": [pull(6, "b")], "b": [pull(7, "main")]}, "held": {"6": shas("m5"), "7": shas("m6")}}
        self.assertEqual(self.told(pulls=[pull(5, "a")], deployed="x", **chain), ([], []))
        one = {"heads": {"a": [pull(6, "main")]}, "held": {"6": shas("c")}}
        self.assertEqual(self.told(pulls=[pull(5, "a")], **one), ([], []))
        # Rebased or squashed onto other shas: can't tell for a deployment.
        flagged, gaps = self.told(pulls=[pull(5, "a")], deployed="x", heads=one["heads"], held={"6": shas("other")})
        self.assertEqual((flagged, len(gaps)), ([], 1))
        self.assertIn("deployed commit x: PR #5 was merged into a; can't tell whether that change was merged into main",
                      gaps[0])
        # The whole way counts: "b" never reached main.
        flagged, _ = self.told(pulls=[pull(5, "a")], deployed="x", heads={"a": [pull(6, "b")], "b": [pull(5, "a")]},
                               held={"6": shas("m5"), "5": shas("m6")})
        self.assertEqual(len(flagged), 1)

    def test_a_list_that_is_cut_off_is_a_gap(self):
        for heads, held in (({"a": [pull(6, "main")]}, {"6": shas(*map(str, range(sx.PR_COMMITS_CAP)))}),
                            ({"a": [{"number": n, "merged_at": None} for n in range(sx.PAGE)]}, {})):
            flagged, gaps = self.told(pulls=[pull(5, "a")], heads=heads, held=held)
            self.assertEqual((flagged, len(gaps)), ([], 1))
            self.assertIn("change/commit c: PR #5 was merged into a; can't tell how it reached main", gaps[0])

    def test_a_former_name_of_the_default_branch_is_a_gap(self):
        five = pull(5, "master")
        for deployed in (None, "x"):
            flagged, gaps = self.told(pulls=[five], branches={"master": "main"}, deployed=deployed)
            self.assertEqual(flagged, [])
            self.assertEqual(gaps, ["change/merged_prs: #5 merged into master, a former name of main, so not in the "
                                    "list of merged PRs; check their approvals by hand"])
        # GitHub no longer knows the name, and no PR into main is older: it may have been the default branch.
        flagged, gaps = self.told(pulls=[five], first="2026-02-03")
        self.assertEqual((flagged, len(gaps)), ([], 1))
        self.assertIn("PR #5 was merged into master; can't tell", gaps[0])
        for broken in (sx.GhError("HTTP 500"), sx.GhError("timed out after 60s")):
            flagged, gaps = self.told(pulls=[five], branches={"master": broken})
            self.assertEqual((flagged, len(gaps)), ([], 1), broken)
        # A branch renamed on the way: "a" went into main under its former name.
        flagged, gaps = self.told(pulls=[pull(5, "a")], heads={"a": [pull(6, "master")]}, held={"6": shas("c")},
                                  branches={"master": "main"})
        self.assertEqual(flagged, [])
        self.assertIn("#6 merged into master, a former name of main", gaps[0])

    def test_the_period_starts_at_a_pr_into_a_former_name(self):
        gh = RoutesGh([], branches={"master": "main"}, first="2025-12-01")
        gh.pulls = {"c": [pull(2, "main")], "o": [pull(1, "master", "2025-12-01")]}
        pack = sx.gather_all(gh, REPO, SINCE, UNTIL, "none", set(), [], 200, TODAY)
        self.assertFalse([g for g in pack.gaps if g.startswith("change/")])

    def test_a_pr_merged_as_part_of_a_stack_is_a_gap(self):
        # GitHub merges a stack onto main at once, and each PR keeps the PR below it as its base.
        flagged, gaps = self.told(pulls=[pull(5, "a", merge="c", stack="main")])
        self.assertEqual(flagged, [])
        self.assertIn("#5 merged as part of a stack on main, so not in the list", gaps[0])
        self.assertEqual(len(self.told(pulls=[pull(5, "a", stack="develop")])[0]), 1)

    def test_running_out_of_lookups_is_never_silent(self):
        chain = {"heads": {"a": [pull(6, "main")]}, "held": {"6": shas("other")}}
        for deployed in (None, "x"):
            for allowed in range(12):
                flagged, gaps = self.told(allowed, pulls=[pull(5, "a")], deployed=deployed, **chain)
                self.assertTrue(flagged or gaps, (deployed, allowed))


class OutputAndMainTest(unittest.TestCase):
    @unittest.skipUnless(hasattr(os, "O_NOFOLLOW"), "needs O_NOFOLLOW")
    def test_write_private_refuses_a_planted_symlink(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = pathlib.Path(tmp) / "elsewhere.txt"
            target.write_text("keep me", encoding="utf-8")
            link = pathlib.Path(tmp) / "summary.md"
            link.symlink_to(target)
            with self.assertRaises(OSError):
                sx.write_private(link, "pack")
            self.assertEqual(target.read_text(encoding="utf-8"), "keep me")

    def test_summary_and_manifest(self):
        pack = sx.Pack()
        pack.flag("SOX-OPS3", "Low", "incident #1", "x")
        pack.flag("SOX-CM8", "High", "PR #2", "y")
        pack.evidence = {"access": {"listing": {"admin": ["a"], "write": []}}}
        text = sx.render_summary(pack, REPO, SINCE, UNTIL, "now")
        self.assertLess(text.index("PR #2"), text.index("incident #1"))
        self.assertIn("| write | – |", text)
        self.assertIn("High 1 · Medium 0 · Low 1 · Info 0", text)
        self.assertIn("| – | – | none | – |", sx.render_summary(sx.Pack(), REPO, SINCE, UNTIL, "now"))
        with tempfile.TemporaryDirectory() as tmp:
            out = pathlib.Path(tmp) / "pack"
            sx.write_pack(pack, out, text)
            manifest = (out / "MANIFEST.sha256").read_text().splitlines()
            self.assertEqual([m.split()[1] for m in manifest], ["access.json", "exceptions.json", "summary.md"])
            digest = hashlib.sha256((out / "summary.md").read_bytes()).hexdigest()
            self.assertIn(f"{digest}  summary.md", manifest)
            if os.name == "posix":  # the pack names people and maps control gaps: owner-only
                self.assertEqual(out.stat().st_mode & 0o777, 0o700)
                (out / "summary.md").chmod(0o644)  # a file left readable by an older run is tightened
                sx.write_pack(pack, out, text)
                for name in ("access.json", "exceptions.json", "summary.md", "MANIFEST.sha256"):
                    self.assertEqual((out / name).stat().st_mode & 0o777, 0o600, name)

    def test_a_title_cannot_break_a_summary_row(self):
        pack = sx.Pack()
        pack.flag("SOX-AC7", "Medium", "deploy key a|b\r\n# c", "x")
        text = sx.render_summary(pack, REPO, SINCE, UNTIL, "now")
        self.assertIn("| Medium | SOX-AC7 | deploy key a\\|b # c | x |\n", text)

    def test_main_writes_pack(self):
        with tempfile.TemporaryDirectory() as tmp, redirect_stdout(io.StringIO()) as out:
            code = sx.main(["--since", SINCE, "--until", UNTIL, "--out", tmp, "--environment", "Production EU",
                            "--bot", "approve-app"], gh=full_fake(), today=TODAY)
            self.assertEqual(code, 0)
            self.assertIn("SOX-CM9", (pathlib.Path(tmp) / "summary.md").read_text())
        self.assertIn("exceptions High:", out.getvalue())

    def test_main_default_out_is_outside_the_working_tree(self):
        with tempfile.TemporaryDirectory() as tmp, redirect_stdout(io.StringIO()), \
                mock.patch.object(sx.pathlib.Path, "home", return_value=pathlib.Path(tmp)):
            self.assertEqual(sx.main(["--since", SINCE, "--until", UNTIL], gh=full_fake(), today=TODAY), 0)
            self.assertTrue((pathlib.Path(tmp) / ".claude/security-reports/ledger/sox-evidence"
                             / f"{SINCE}_{UNTIL}" / "summary.md").exists())

    def test_main_exits_2_when_gh_cannot_read(self):
        with redirect_stderr(io.StringIO()) as err:
            self.assertEqual(sx.main(["--since", SINCE], gh=FakeGh(cli={"repo": sx.GhError("not a repo")})), 2)
        self.assertIn("cannot find the repository", err.getvalue())
        with redirect_stderr(io.StringIO()) as err:
            self.assertEqual(sx.main(["--since", SINCE], gh=FakeGh(cli={"repo": {"nameWithOwner": "../x"}})), 2)
        self.assertIn("not OWNER/NAME", err.getvalue())
        with redirect_stderr(io.StringIO()) as err:
            self.assertEqual(sx.main(["--since", SINCE, "--repo", REPO], gh=FakeGh()), 2)
        self.assertIn("gh auth status", err.getvalue())

    def test_bad_arguments(self):
        for argv in (["--since", "2026/01/01"], ["--since", "2026-02-30"], ["--since", "2026-05-01", "--until", "2026-04-01"],
                     ["--since", SINCE, "--repo", "bad repo"], ["--since", SINCE, "--environment", "x;y"],
                     ["--since", SINCE, "--incident-label", "a$b"], ["--since", SINCE, "--bot", "a&b"],
                     ["--since", SINCE, "--max-lookups", "-1"], []):
            with self.subTest(argv=argv), redirect_stderr(io.StringIO()):
                self.assertEqual(sx.main(argv, gh=FakeGh()), 2)
        for repo in ("../..", "owner/..", "./name"):  # would be an API path and a folder outside the reports
            with redirect_stderr(io.StringIO()) as err:
                self.assertEqual(sx.main(["--since", SINCE, "--repo", repo], gh=FakeGh()), 2)
            self.assertIn("not OWNER/NAME", err.getvalue())
        with redirect_stdout(io.StringIO()):
            self.assertEqual(sx.main(["--help"]), 0)


if __name__ == "__main__":
    unittest.main()
