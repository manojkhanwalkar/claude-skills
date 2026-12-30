---
name: token-efficiency-review
description: Measure Claude Code token use from transcripts; propose rule and skill PRs every ~10 days. Not for app model spend (llm-cost-optimizer). Args - [--since T] [--project=X] [--report-only] [--print]
license: Apache-2.0
---

# Token Efficiency Review

The rules in `efficiency.md` (in this repo) and any efficiency rules in the user's `~/.claude/CLAUDE.md` came from one session's experience. Usage changes as projects and habits change, so this skill measures it again about every 10 days, checks whether the rules are followed and still aimed at the biggest costs, and proposes changes backed by the numbers.

## Arguments

- **`--since TIME`**: the start of the period, an ISO date or time. Default: the timestamp in `~/.claude/token-efficiency/last-run`, or 10 days ago when there is none.
- **`--project=TEXT`**: only the projects whose transcript folder name contains TEXT (the project's path with dashes; write the `=`, since such names start with a dash), for a review of one piece of work, such as the end of a long build. The default is every project. Such a review is saved only as `reports/<date>-project.md`: it leaves `latest.md` and `last-run` alone, and cannot be combined with `--print`.
- **`--report-only`**: Phases 1–3 only: write the report and the proposals, change nothing.
- **`--print`**: for unattended runs, which have no write access. Implies `--report-only`, writes no file, and prints the report between marker lines (Phase 3) for `scripts/scheduled_run.py` to save. The scheduled run uses this.

## Rules that always apply

- **Transcripts are private.** They hold prompts, code, keys and personal data. Read them only through `scripts/usage_report.py`, which prints numbers, tool, skill and model names, a command's program name (plus a short subcommand for a few known programs), and agent descriptions (written by the model when it started each agent). Never open, quote or summarise a transcript's content, and never put it in a report, PR, issue or doc.
- **The report stays local.** It goes to `~/.claude/token-efficiency/reports/<date>.md` (with `--print`, through the job's output, which the user's local journal also keeps). It names agents by their model-written descriptions, so it is never committed or published. What reaches the public repo is only the resulting rule text, with rounded numbers ("about 30% of tokens went to background agents"), never project names.
- **Never relax a gate.** A proposal may cut the work spent reaching a gate, never the gate: no fewer PRs, no skipped security checks where they apply, no merging on red CI, no lower coverage gate. Proposals that would are dropped.
- **Changes go through a PR.** Skill and `efficiency.md` changes go to the skills repo through `pr-review` when the user maintains a clone of it; otherwise they stay proposals in the report. Edits to `~/.claude/CLAUDE.md` need the user's yes in this session; the scheduled run never edits it.

## Phase 1 – Measure

1. Work out the period (Arguments). Then run the script once (add `--json` only if you need the raw numbers; `--context 1000000` when the sessions ran with a 1M-token context window):
   ```bash
   python3 -I ${CLAUDE_SKILL_DIR}/scripts/usage_report.py --since <time> --top 10
   ```
   For a `--project` review add `--project=<text>` to this command.
   Pass `<time>` as a literal value. When it comes from `last-run`, read that file with the Read tool first. Never put `$(...)`, backticks or a variable in this command: a permission rule can't check a substitution, so an unattended run is refused.
2. Note the headline numbers: total tokens, the share spent by background agents, cache reads (re-reading a long conversation) and writes, output tokens, compactions, API errors (rate limits), polling commands (sleeps and checks calls that don't wait by themselves; one background `--watch` is the recommended pattern and isn't counted), the tools whose results took the most characters, results repeated with the same size (the **Times** column: usually the same guide or file loaded again), the skills and slash commands used, and the **Skill listing** section: how many characters the installed skills' descriptions take against Claude Code's listing budget (1% of the context window by default, or `skillListingBudgetFraction` from `~/.claude/settings.json` (`--settings` names another file), at about 4 characters per token, shared with built-in and plugin skills; over it, some skills are listed without a description and trigger worse).
3. **Compare by work done, not by day alone** (skip with `--print`: the scheduled run may run only the report script). For a build of many PRs, count the merged PRs and changed lines (`gh pr list -R <owner/repo> --state merged --limit 1000 --json additions,deletions,mergedAt`) and give tokens per PR and per changed line. To split at the date the workflow changed, run the script twice with two `--since` values and subtract (there is no `--until`); `--json` with a large `--top` lists every agent with its description, to total builders, reviewers and coordinators apart. Say that such before-and-after figures are not a controlled comparison.
4. Read the previous report, `~/.claude/token-efficiency/reports/latest.md`, if it exists, before Phase 3 overwrites it, to see the trend. A `--project` review compares only with an earlier `reports/*-project.md` of the same project, or gives no trend.

**If the script is refused or fails**, stop: write no report (with `--print`, no marker lines), leave `last-run` alone, and say which command was refused. Never read the transcripts another way. A report without numbers would pass for a real one.

## Phase 2 – Compare with the rules

Read `efficiency.md` (`${CLAUDE_SKILL_DIR}/../efficiency.md`), the conventions in `${CLAUDE_SKILL_DIR}/../CONVENTIONS.md`, and the efficiency rules in `~/.claude/CLAUDE.md` if it has any, and check what the numbers show against each rule. Below, **E***n* is row *n* of `efficiency.md`'s table:

| Signal in the report | Points at |
|---|---|
| Cache reads are most of the tokens; compactions above 0 | Long sessions: E12 (fresh sessions), and reading less per turn (E11) |
| Background agents take a large share; the top agents are reviews of small or version-only PRs | The review threshold's small-PR self-review and E4's Dependabot path not being used; E9's smaller model for mechanical agents |
| A top agent ran on the strongest model for mechanical work; the strongest model's share of agent tokens (Agent tokens by model) is above about 50% | E9 tiers: which agents ran on Opus outside the gating passes? |
| Escalated agents rising | E18: a tier is set too low for that kind of work; move it up one tier |
| Many polling commands | E8 (one background wait). Check what the briefs and templates tell agents to do with a long build: "poll the log" wording produces polls |
| Coordinator (task lead) agents near or above the reviewers' total | E20: the lead builds and reviews nothing and runs on the middle tier |
| Bash results dominate; the largest results are builds or test runs | E1 (targeted tests), and trimming output (E11) |
| Read, docs or web results dominate | E11 (read by range, outline or delta) |
| A large result repeated many times (Times column) | E11 (load a long reference once per session) |
| Many rate-limit errors | Too many background agents at once: E13's one agent per task still holds, but start fewer at a time |
| A skill appears often and its runs are costly | That skill's own steps: where does it read or run more than it needs? |
| Skill listing over its budget, or descriptions over the target | Shorter descriptions: what the skill does, when to use it, when not, and its args, with detail moved to the body. For what each skill costs in context, the user can run the built-in `/skill-doctor` in an interactive session |

For each finding, say whether an existing rule covers it (and is being ignored, or needs sharper wording) or whether a new rule is needed. Look up the skill text before proposing a change to it.

## Phase 3 – Report

Write `~/.claude/token-efficiency/reports/<YYYY-MM-DD>.md`, and write the same text to `~/.claude/token-efficiency/reports/latest.md` (with `--project`, only `reports/<YYYY-MM-DD>-project.md`; Write creates the folder; with `--print`, print it instead, below). It holds:
- the period and the headline numbers, with the change since the previous report;
- the top findings, each with its evidence (numbers only);
- the proposals, as a table: rule or skill, the change in one line, the evidence, the expected saving (rough), and whether it relaxes any gate (it must not).

With `--report-only` and without `--print`, stop here and tell the user where the report is, in one line.

With `--print`, create and edit no file. Your last message is the report between these two lines, with no tool call after it (`claude -p` prints only that message). Write each line plain (no indent or bold) and exactly once, with the script's **Generated** timestamp copied as it is (never invent a time):

```
=== TOKEN-EFFICIENCY REPORT BEGIN generated=2026-12-01T10:00:00-05:00 ===
<the report>
=== TOKEN-EFFICIENCY REPORT END ===
```

Print neither line if the script was refused or failed, or if nothing was measured (no tokens in the period): say why instead. The job then fails and the next run covers the same period. Send no notification yourself: `scheduled_run.py` does, after it has saved the report or failed to.

## Phase 4 – Apply (not with --report-only or --print)

1. Show the user the proposals and ask which to apply.
2. **Skills and `efficiency.md`** (only with a clone of the skills repo the user maintains): one branch there, the accepted changes, a row per change in `efficiency.md`'s table, and the README's change log; open the PR and take it through `pr-review`. Under the review threshold it is a self-review.
3. **`~/.claude/CLAUDE.md`:** apply only the rule edits the user accepted, after their yes.
4. **Docs:** update a token-efficiency doc and a skills catalogue doc only if the project memory names them.

## Phase 5 – Record

Skip this phase for a `--project` review. Write the report's **Generated** timestamp (the script's clock, with its zone, for example `2026-12-01T10:00:00-05:00`) to `~/.claude/token-efficiency/last-run`, also after `--report-only` (not with `--print`: `scheduled_run.py` records it), so the next run starts exactly where this one's data ended. Never invent a time.

## Scheduling

The review is meant to run about every 10 days. It reads local files, so it runs on the user's machine, not as a cloud routine: a systemd user timer (Linux) or launchd agent (macOS) runs it headless in print mode, for example on the 1st, 11th and 21st of each month:

```bash
python3 -I ${CLAUDE_SKILL_DIR}/scripts/scheduled_run.py -- \
  claude -p "/token-efficiency-review --print" --allowedTools \
  "Skill" "Read(<skills root>/**)" "Read(~/.claude/token-efficiency/**)" "Read(~/.claude/CLAUDE.md)" \
  "Bash(python3 -I ${CLAUDE_SKILL_DIR}/scripts/usage_report.py *)"
```

`<skills root>` is the folder that holds this skill's folder, written as an absolute path: `~/.claude/skills` for a clone, the parent of `${CLAUDE_SKILL_DIR}` for a plugin install. The run needs no write access (Claude Code treats `~/.claude` files as sensitive and refuses unattended writes there even with an `Edit` allow rule): `scripts/scheduled_run.py` saves the printed report to `reports/<date>.md` and `reports/latest.md` and the timestamp to `last-run`, readable by the user only. It sends a desktop notification when `notify-send` exists, and fails the job, leaving `last-run` alone, unless the run exited 0 with exactly one well-formed block stamped during that run, since `claude -p` exits 0 even when a tool was refused. **Write the script path in the `Bash(...)` rule out in full:** `~` is not expanded there as it is in `Read` and `Edit` rules, so a rule with `~` refuses the absolute command the skill runs (in a systemd unit, `%h` is expanded by systemd and works). After setting up or changing the schedule, start the job once by hand and check that `latest.md` is new. These permissions let it run only the report script (typed with exactly the path Phase 1 uses), and read the skills and its own reports; it cannot write files, read transcripts directly, run other code or touch the user's rules. The user then reads `latest.md` and runs `/token-efficiency-review` in a normal session to apply what they accept.
