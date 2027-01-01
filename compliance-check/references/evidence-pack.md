# SOX evidence pack (--evidence)

Auditors test ITGCs on a sample drawn from a population (every production change in the period, every person with access). The script builds that population and its exceptions from the GitHub API, so the evidence is machine-generated, not screenshots:

```bash
python3 -I "${CLAUDE_SKILL_DIR}/scripts/sox_evidence.py" --since <YYYY-MM-DD> [--until <YYYY-MM-DD>] \
    [--repo OWNER/NAME] [--environment production] [--emergency-label hotfix] [--incident-label incident] \
    [--bot LOGIN] --out <folder>
```

- **Where:** pass `--out` by the report rule above: `security/sox-evidence/<since>_<until>/` in a private repo, `~/.claude/security-reports/<repo>/sox-evidence/<since>_<until>/` (the script's own default) for a public or unknown one. The pack names people by GitHub login (names and ids are dropped), so never commit it to a public repo.
- **What it gathers** (one JSON file per area, `summary.md`, `exceptions.json`, `MANIFEST.sha256`):
  - *access*: admins, maintainers and writers (the list to sign off in an access review), teams, deploy keys with write access, ruleset bypass actors (`SOX-AC3`, `AC7`);
  - *change*: branch protection and rulesets, every merged PR in the period with its approvers, whether the approval covered the merged commit, emergency changes and their retrospective reviews, and commits pushed to the default branch in the period with no PR into it (`SOX-CM1`–`CM3`, `CM7`, `CM8`; see "Direct pushes" and "PRs into other branches");
  - *deploy*: environments with their required reviewers, self-review and branch policy, and deployments in the period traced to a PR merged into the default branch (`SOX-CM4`, `CM9`, `SOD1`);
  - *operations*: workflow runs, with scheduled jobs whose latest run failed, and incident issues closed without a linked fix (`SOX-OPS1`, `OPS3`);
  - *evidence*: Actions log retention against the period (`SOX-EVD2`), and unsigned commits (`EVD3`, Info).
- **Gaps:** a call that needs a permission the token lacks (collaborators, classic branch protection and rulesets need admin; when protection can't be read the branch controls are reported as not assessed, not as missing, and a ruleset's bypass actors that GitHub doesn't show are listed as not visible), backups and restore tests (in the cloud account, not GitHub), and anything over the caps are listed under "Gaps", never silently skipped. Name each gap in the report with where its evidence lives instead.
- **Direct pushes:** the script walks the default branch from its head to the start of the period. A commit's date is set by whoever commits, so it doesn't prove when the commit was pushed:
  - A commit dated in the period with no PR merged into the default branch is an exception.
  - One with an older date is an exception too when it was clearly pushed in the period: a commit below it (among the next 100) is dated in or after the period and, for a period that has ended, one above it is dated in the period.
  - Otherwise an older-dated commit with no such PR is a gap that names it. At the bottom the walk stops there, so the gap also covers the direct pushes below it. A repository with direct pushes before the period gets this gap on every run.
  - For a period that has ended, commits on top that are dated after it are taken as pushed after it and are not listed. A push in the period with such a later date is therefore not seen; run the pack up to today to include it.

  For a commit named in a gap, the repository's activity page (`https://github.com/<owner>/<repo>/activity`) shows when it was pushed.
- **PRs into other branches:** a PR merged into another branch doesn't show that a change was reviewed for the default branch, and the pack checks approvals only for PRs into the default branch.
  - *Production branch:* the pack takes the default branch as the production branch. Where production is another branch, `SOX-CM8` doesn't look at direct pushes to it and every deployment of a PR into it is a `SOX-CM9` exception: check by hand that each commit on the production branch in the period came through a PR into it with an approval, trace each deployment to such a PR, and check that branch's protection.
  - *Commits:* a commit on the default branch whose only PR went into another branch is an exception that names that PR and its base. For a squash, rebase or merge commit GitHub names the PR that brought it to the default branch, so a feature branch that others were merged into passes when its own PR into the default branch lists the commit. What came in as the second parent of a merge is checked through that merge commit.
  - *Deployments:* the deployed commit must be in a PR merged into the default branch, directly or through the PR of the branch it was merged into. Otherwise it is an exception (`SOX-CM9`), also for a PR into a release branch: check that PR's approval and the branch's protection, then clear it. The check doesn't compare the time of the deployment with that of the merge.
  - *Limit, earlier PRs:* a deployment is "can't tell" rather than an exception when any merged PR from its base branch doesn't list the commit, even one merged before the change went into that branch.
  - *Limit, renamed base:* when the base branch was renamed to a branch other than the default one, PRs from its new name aren't looked up, so a change that did reach the default branch can show as an exception.
  - *Gaps, each naming the PR:* its base is a former name of the default branch (GitHub's record of a rename); its base is a name GitHub no longer knows and no PR into the default branch is known to be older, so it may be one; GitHub merged it as part of a stack onto the default branch; the PR of its base branch lists other commits, as after a rebase, or more than the API shows (for a commit on the default branch only the second applies); or a lookup failed.
  - *Not seen:* when a stack is merged with one merge commit, GitHub names only the lowest PR for its commits, so the approvals of the PRs above it aren't checked.
- **Approvals:** each reviewer's latest approval or change request before the merge counts, so a withdrawn approval is none. gh gives a reviewer's login only, so approvals from `[bot]` logins and well-known bots don't count; name any other approving app with `--bot`.
- **Exit status:** 2, and nothing written, when gh is missing, signed out or can't read the repository.
- **Reading the exceptions:** each one is a finding with the ID from `references/sox.md`; read the code or setting before rating it. A repository with one maintainer can't have independent GitHub approvals, so every PR shows as `SOX-CM8` (and the branch as `SOX-CM1/CM2`; see `SOD5`). Report the setting once (not once per PR), and name the compensating control an auditor would test instead, such as a review by a separate agent or person recorded on each PR, then check a sample of PRs for that record.
- **Tamper evidence:** the manifest holds a SHA-256 for every file. Tell the user to keep the folder in write-once storage for the retention period (`SOX-RET1`) and to check it with `sha256sum -c MANIFEST.sha256`.
- **Report:** add an "ITGC evidence" section to the compliance report: the period, the counts of exceptions by severity, the exceptions after review, the gaps, and where the pack is.
