# Subagent definitions (standard orchestrator structure)

Rule 15 in `~/.claude/CLAUDE.md`: every project, and every enhancement of an existing one, is built by a thin **lead** session dispatching **named subagents** defined as files. The design follows the "configured subagents" chapter of LearningAboutAgents (harness chapter 85): a definition is a file (name, description, tools, model, prompt), the subagent works in its own fresh context, and only a short summary returns, so the lead's window stays small.

## Set up a project (once, at its start or at its first enhancement)

1. Copy `task-builder.md`, `task-reviewer.md` and `task-fixer.md` to the project's `.claude/agents/`. Rename them to fit (for example `example-builder`) and name the project's acceptance list in step 3 of the builder.
2. Copy `agent-lessons.md` to `docs/agent-lessons.md`, and `ci-local.sh`, `pr-facts.sh` and `wait-ci.sh` to `scripts/` (fill in `ci-local.sh` from the project's CI workflows).
3. Add `AGENTS-section.md` to the project's `AGENTS.md`.
4. Ship it as one docs-only PR.

## Use it

- The lead dispatches with an id only: builder gets the task id, reviewer the PR number, fixer the PR number plus the findings table. No long briefs, no repeated lessons.
- Agent definitions load when a session starts. If a new definition is not selectable yet, start the agent as `general-purpose` with the model the file names and a brief that says: read `.claude/agents/<name>.md` and follow it exactly, task: `<id>`.
- The reviewer runs the routed audits and returns a row for each. The lead reads that table: a "not run" row is settled before merge. The lead also owes the two it does not run: `pr-walkthrough` before the review of a 250+ line PR, and `documenter` (by the builder or fixer) after the fixes.
- Models: builder and fixer on `sonnet` at medium effort, reviewer on the strongest model at high effort (the gating pass). Escalate a builder after two failures.
- A docs or readability-rewrite agent is dispatched with `model: sonnet` named in the call, so it doesn't inherit the lead's model. The independent review of its PR stays on the strongest model.
- Tools: the reviewer has no Edit or Write, so it reports and cannot patch. Bash can still change files, so the reviewer is told to use it read-only; this is a rule in the prompt, not a sandbox.
- Replies are summaries of 12 lines or fewer (the reviewer's findings and audit tables excepted). Detail goes in the PR, the findings comment or a scratch file.
- Depth is 1: no definition lists the Agent tool. About 3 agents at a time, one worktree each, Maven through `templates/fast-loop/mvnslot.sh`.
- The lead measures, never relays: changed lines, test count and CI come from `scripts/pr-facts.sh`, not from a hand-back.
- A fix commit that adds production logic gets a delta review of that commit alone (the fixer says whether it does).
- Parallel PRs must not edit one shared table: one file per unit plus a generated index, or `.gitattributes` `merge=union` for append-only tables.
- Mutation testing: where the stack has a tool (PIT for Java), run it nightly on the changed packages, report-only, as an extra CI job (rule 8); it does not replace the reviewer's mutants.
- Wait for CI with `scripts/wait-ci.sh <pr> --head <pushed sha>`, one call per PR, not a sleep plus `--watch` plus retries (E8). Exit 0 is green and `CLEAN`, 1 red, 2 still pending, 3 a watcher problem, 4 green but not `CLEAN`.
- After a usage-limit stop, resume the stopped agents once and start no new agent until the reset (E14).
- Run `post-merge-sync` after each merged batch on the cheapest tier (`haiku` at low effort), not by hand in the lead. That agent records the design doc and diagram as pending; the lead then runs `post-merge-sync --docs` once for the batch.
- Start a fresh lead session after each merged batch, after about 8 merged PRs, or after any compaction, with a `resume-here` memory (open PRs, running agents, next step); PRs, project memory and the design doc carry the state.

Nothing here relaxes a gate: the independent review, security pass, CI, coverage and style checks run exactly as before.
