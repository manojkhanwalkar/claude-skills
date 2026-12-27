# Token efficiency

Twenty rules cut the tokens spent on each change without relaxing any safety gate. They come from one long session (2026-11-21) in which full local builds, long review reports and an agent per small PR used most of the budget. They live in the owner's global rules (`~/.claude/CLAUDE.md`, rules 3, 4, 5, 7, 8, 9 and 10; [CONVENTIONS.md](CONVENTIONS.md) has the defaults the skills use for everyone else), in the skills below, and in each repo's `.github/dependabot.yml`.

## The rules

| # | Rule | Where it lives | Why it saves tokens |
|---|---|---|---|
| 1 | Locally, run only the tests for what changed: the changed modules and their dependents (`mvn -pl <module> -am`, `-Dtest=…`, `pytest <path>`). CI runs the full suite and the coverage gate; run everything locally only to reproduce what CI can't show | Rule 7; [pr-review](pr-review/SKILL.md), [fix-ci](fix-ci/SKILL.md), [test-gen](test-gen/SKILL.md) | Full builds took 3–15 minutes each, and their output came back into context |
| 2 | Reviewers return a findings table, one line per item, and a single "checked and fine" line | Rule 9; pr-review and every reviewer prompt | Review reports ran 1,500–3,000 words, each read in full |
| 3 | One security pass runs `security-review` plus whichever of `owasp-llm-top10`, `compliance-check`, `digital-regulation-check`, `crypto-review`, `logic-flaw-audit` and `ada-compatibility` apply; none of them for docs-only or CI-only diffs that can't trigger them | Rule 4; pr-review | Each separate check re-read the same diff |
| 4 | Dependabot groups minor and patch bumps per ecosystem into one weekly PR; a green group with clean release notes merges on a self-review | Rule 8; `dependabot.yml`; [pr-triage](pr-triage/SKILL.md) | Seven bumps took seven CI cycles and a review agent; grouped, two PRs |
| 5 | Only PRs that change code count toward the deep review: Dependabot, docs-only and CI-only PRs don't | Rule 5; [post-merge-sync](post-merge-sync/SKILL.md) | Fewer whole-codebase reviews, the costliest thing the skills do |
| 6 | No pr-walkthrough for small (under 250 changed lines), Dependabot or docs-only PRs | pr-review | It reads the whole diff and writes a long comment nobody needs on a version bump |
| 7 | One progress signal per background job: the agent's report or a watcher, not both; milestones only (filed, merged, failed) | Rule 9 | Duplicate notifications each cost a reply |
| 8 | Wait for CI with one background command that reports once, not repeated status checks. An orchestrator or watchdog that agent notifications will wake schedules one fallback wakeup of 20 minutes or more, never 7 to 10 minute polls | Rule 9; pr-review, fix-ci | Polling and logs added up across a dozen PRs; 510 polling commands in 20 days (2026-12-25 review) |
| 9 | Pick the cheapest model that does the job, by tier. **Haiku, low effort:** watchers, CI waits, cleanup, branch pruning, search. **Sonnet, medium effort (the default for every agent not listed under Opus):** implementation from a scoped brief, CI fixes, Dependabot reviews, tests (`test-gen`), docs, packaging and config, walkthroughs, and the quality audits that don't gate a merge (`design-patterns`, `perf-review`, `java-modernizer`, `ui-optimizer`, `dynamodb-optimizer`, `documenter`). **Opus, high effort:** the gating passes only: the independent review of a 250+ line PR, the security pass (`security-review`, `owasp-*`, `compliance-check`, `digital-regulation-check`), `concurrency-audit`, `api-audit`, and architecture or design decisions | Rule 9; [CONVENTIONS](CONVENTIONS.md), pr-review, deep-review, pr-triage, fix-ci | In 2026-11/12, 98% of agent tokens ran on the strongest model. About a third of that was building, docs and mechanical work |
| 10 | Batch small housekeeping (docs and wording fixes) into one PR per repo | Rule 9 | Every PR has a fixed cost: CI, a findings table, a merge |
| 11 | Read only what's needed: files over about 300 lines by range or after a grep; a long reference (a connector's guide such as the Docs `guide`, a skill's references) loaded once per session (see row 15); command output trimmed to its tail, docs by outline or changes since the last read; chapter and guide files of 300+ lines by heading range (grep `^## `), and coder and reviewer briefs say so | Rule 9 | Keeps large dumps out of context; ten whole-file Reads of 50 to 103K characters in 20 days |
| 12 | Start a fresh session for each major task, and an orchestrator session starts fresh after each merged batch; memory, PRs and docs carry the state | Rule 9 | A long session is compacted, and every later step re-reads a bigger context; 10 compactions in 8 sessions (2026-12-25 review) |
| 13 | One background agent per PR or task, with a scoped brief; never one agent working through a batch of PRs | Rule 9; pr-review, pr-triage, fix-ci | A batch agent re-reads every earlier PR's context; the largest one used about 110M tokens |
| 14 | Run at most about 3 background agents at a time, reviewers included: a 5-way review runs 3, then 2; queue the rest instead of starting them all | Rule 9; [pr-triage](pr-triage/SKILL.md) | A 2026-11 session hit 15 rate-limit errors running many Opus agents at once, and agents lost work when they were cut off; five parallel Opus reviewers hit the 5-hour limit on 2026-12-25 and three stopped mid-fix |
| 15 | Load a long reference once, naming the Docs connector `guide`, and only the topics needed; docs-connector writes stay in the main session, so agents never load the guide | Rule 9; [post-merge-sync](post-merge-sync/SKILL.md), CONVENTIONS | The same session loaded the 46k-character Docs guide 16 times, about 750k characters |
| 16 | Keep each skill description to 200 characters or less (trigger words, the main "Not for", the main Args; detail in the body) so Claude Code's skill listing fits its budget (about 1% of the context window, around 8,000 characters at 200k) | Rule 10 | 27 descriptions of about 1,000 characters each overflowed it, and seven skills showed with blank descriptions; at 34 skills the 300-character cap still took about 10,000 characters |
| 17 | Web pages: fetch once per session with a focused question, keep the URL and the sentence you need, and reuse that instead of fetching again | Rule 9; [emulator-fidelity](emulator-fidelity/SKILL.md) | Web fetches returned about 2.5M characters in two weeks (2026-12 review) |
| 18 | Escalate rather than start high: rerun a Sonnet or Haiku agent on Opus only after it fails twice (red CI or a Critical/High review finding) or when it says the task needs a design decision. Start the rerun's description with `Escalated:` so the usage report counts escalations; a rising count means a tier is set too low | Rule 9; [token-efficiency-review](token-efficiency-review/SKILL.md) | Cost goes down without guessing at effectiveness: escalations show where a cheaper model wasn't enough |
| 19 | Run routine main sessions on Sonnet (`/model sonnet`, or `"model": "sonnet"` in `~/.claude/settings.json`): building, fixes, docs, triage, merges. Switch to Opus (`/model opus`) for design work and whole-codebase reviews. A gating pass started from a Sonnet session (a small PR's self-review and security checks) runs in one subagent on the strongest model at high effort | Rule 9; [pr-review](pr-review/SKILL.md) | The main conversation used about 60% of all tokens in 2026-11/12, all of it on the strongest model |
| 20 | Run work through a thin lead session and named subagents defined as files (`templates/agents/`): the lead dispatches by id, each subagent reads the repo's files instead of a long brief, and only a summary of 12 lines or fewer returns; shared lessons live once in `docs/agent-lessons.md` | Rule 15; `templates/agents/` | The lead's briefs repeated the same lessons for every agent, and reports were long; file-defined agents keep the lead's window small (design from LearningAboutAgents chapter 85) |
| 21 | Measure instead of relaying, and sync in bulk: the lead takes changed lines, test counts and CI state from `scripts/pr-facts.sh`; `post-merge-sync` runs once per merged batch on `haiku` at low effort; a fix commit that adds production logic gets one short delta review instead of a full second review | Rules 3, 9, 16; `templates/agents/` | Copied figures were wrong twice; per-merge doc syncs competed with review work for the lead; full re-reviews of fixes cost more than a delta pass |

Already in place before these: PRs under 250 changed lines get a self-review instead of a separate review agent (rule 3, [#27](https://github.com/manojkhanwalkar/claude-skills/pull/27)).

## Keeping the rules current

[`token-efficiency-review`](token-efficiency-review/SKILL.md) measures token use from the local transcripts about every 10 days (a scheduled, report-only run) and proposes changes to these rules and the skills, backed by the numbers. Changes still go through a reviewed PR.

## Review history

| Date | Changes |
|---|---|
| 2026-11-21 | First `token-efficiency-review` run: about 31% of tokens went to background agents, all on the strongest model; about 97% of input was cache re-reads. Rows 9 and 11 sharpened, row 13 added |
| 2026-11-25 | Skills deep review (375M tokens in the session, 47% of them from 67 background agents): rows 14, 15 and 16 added, row 11 points to 15 |
| 2026-12-05 | Second run: main-session tokens down about 30%, the largest agent down from about 110M to about 20M, polling down about 40%. Still high: background agents about 40% of tokens (98% of it on the strongest model), the Docs guide reloaded about 40 times, web fetches, rate-limit errors, and a skill listing over its budget. Rows 9, 14, 15 and 16 sharpened (descriptions now 200 characters), row 17 added |
| 2026-12-05 | Model tiers: 98% of agent tokens were on the strongest model. Row 9 now sets a tier and effort for each kind of work, and row 18 adds escalation. The usage report shows agent tokens by model and counts escalations. Every gate keeps its model: PR reviews and security passes stay on Opus |
| 2026-12-05 | Row 19: routine main sessions on Sonnet. A small PR's self-review and security checks run in an Opus subagent when the session is on Sonnet |
| 2026-12-25 | Third run: strongest-model share fell from 98% to 64%, Docs guide loads and web fetches fell about 3x, but polling rose 4x (510), compactions rose to 10 and a 5-reviewer fan-out hit the limit. Rows 8, 11, 12 and 14 sharpened: fallback wakeups of 20 minutes or more, heading-range reads of long chapters, a fresh orchestrator session per merged batch, reviewers 3 at a time |
| 2026-12-26 | Row 20: orchestrator and file-defined subagents as the standard structure (`templates/agents/`) |

## What stays the same

None of these rules relaxes a gate; they only change how much work is spent reaching it.

- Every change still goes through a PR, and nothing merges with failing CI or an open Critical, High or Medium finding.
- CI still runs the full test suite and the coverage gate on every PR; only local runs are narrowed.
- The security checks still run whenever the diff can trigger them, and a security-looking finding is never waived by a self-review.
- A grouped Dependabot PR with a major version, a breaking change in its notes, a failing check or a security advisory gets a full review, as before.
- The gating passes keep the strongest model: the independent review of 250+ line PRs, the security pass, `concurrency-audit` and `api-audit`. Every change a cheaper model writes still goes through that review.

## Fast loops and parallel agents (rule 13)

- Iterate and mutation-check without Maven (`templates/fast-loop/`): `javac` on the changed files plus the JUnit launcher, seconds per run; Maven only for the gates. A coder runs 8 mutation checks on the riskiest rules, a mutant counts as killed only with a named assertion failure, and the independent reviewers run the rest.
- Run independent examples in parallel, one worktree per agent, about 3 agents at most, with every Maven call through `mvnslot.sh` (two slots). The orchestrator cherry-picks the finished branches onto the batch branch.
- Nothing is relaxed: CI still runs the full suite and the coverage gate on every PR, and the review, security and style gates are unchanged.
