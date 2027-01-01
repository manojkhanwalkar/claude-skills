# Subagent definitions (standard orchestrator structure)

Rule 15 in `~/.claude/CLAUDE.md`: a thin **main session** dispatches one **task lead** per PR or task, and the task lead dispatches the **helpers** (builder, reviewer, fixer). All are subagents defined as files. The design follows the "configured subagents" chapter of LearningAboutAgents (harness chapter 85): a definition is a file (name, description, tools, model, prompt), the subagent works in its own fresh context, and only a short summary returns, so the callers' windows stay small.

| Layer | Who | Does | Never |
|---|---|---|---|
| 0 | main session | writes the brief, dispatches the task lead, verifies its claim with `gh` and `git` | builds, reviews, reads long |
| 1 | `task-lead` | dispatches helpers, measures, merges, syncs, cleans up, keeps `resume-here.md` | builds, reviews, drops or lowers a finding |
| 2 | builder, reviewer, fixer | one job each in a fresh context | start an agent |

**Nesting.** A file-defined subagent can start others when its `tools` list names `Agent` (or it has no `tools` list) and the depth limit allows: [Claude Code's subagent docs](https://code.claude.com/docs/en/sub-agents) give a default of three layers below the main session, and this design uses two (checked on Claude Code 2.1.358). With `CLAUDE_CODE_MAX_SUBAGENT_SPAWN_DEPTH=1`, or a version without nesting, the task lead gets no `Agent` tool: it must stop and return `BLOCKED`, never build or review by itself. Fix the setting or version; don't let it carry on.

## Set up a project (once, at its start or at its first enhancement)

1. Copy `task-lead.md`, `task-builder.md`, `task-reviewer.md` and `task-fixer.md` to the project's `.claude/agents/`. Rename them to fit (for example `example-builder`), including the names the task lead dispatches and name the project's acceptance list in step 3 of the builder.
2. Copy `agent-lessons.md` to `docs/agent-lessons.md`, and `ci-local.sh`, `pr-facts.sh` and `wait-ci.sh` to `scripts/` (fill in `ci-local.sh` from the project's CI workflows).
3. Add `AGENTS-section.md` to the project's `AGENTS.md`.
4. Ship it as one docs-only PR.

## Use it

- The main session sends the task lead a self-contained brief: goal, spec path, memory files to read, rules, stop conditions and the one-line return. When it comes back, verify with `gh pr view`, the runs on the default branch and `git worktree list` before the next dispatch.
- The task lead dispatches with an id only: builder gets the task id, the reviewer the PR number, the fixer the PR number and the review comment URLs. No long briefs, no repeated lessons, and nothing that could steer the reviewer.
- Agent definitions are picked up while a session runs; if one is not selectable, start the agent as `general-purpose` with the model the file names and a brief that says: read `.claude/agents/<name>.md` and follow it exactly, task: `<id>`, start no agents.
- The reviewer posts its own findings table and audit rows on the PR; that comment and its findings log (outside the repo) are its only writes. The task lead reads the table: a "not run" row is settled before merge. A disputed finding goes to a second reviewer or the user.
- Trust: a review counts only at the URL the reviewer returned (or logged) and under the owner's login; other comments are ignored, and fork or unknown-author PRs are never built or run. All agents share that login, so this stops outsiders, not a misbehaving builder or fixer.
- The task lead also arranges the two the reviewer does not run, through helpers: `pr-walkthrough` before the review of a 250+ line PR, and `documenter` after the fixes. Every PR it merges has had a `task-reviewer`, small ones too, since the lead never self-reviews.
- Models: task lead, builder and fixer on `sonnet` at medium effort, reviewer on the strongest model at high effort (the gating pass). Escalate a builder after two failures.
- A docs or readability-rewrite agent is dispatched with `model: sonnet` named in the call, so it doesn't inherit the caller's model. The independent review of its PR stays on the strongest model.
- Tools: only the task lead lists the Agent tool. The reviewer has no Edit or Write, so it cannot patch. Bash can still change files and `general-purpose` helpers still have the Agent tool, so "read-only" and "start no agents" for them are rules in the prompt, not a sandbox.
- State: if a task lead can't write the memory store, it returns the state and ledger lines and the main session writes them.
- Replies are short (task lead one line, reviewer 3 lines, builder and fixer 12 or fewer). Detail goes in the PR, the findings comment or a scratch file.
- At most 3 agents at once, the task lead included (so 2 helpers), one worktree each, Maven through `templates/fast-loop/mvnslot.sh`.
- The task lead measures, never relays: changed lines, test count and CI come from `scripts/pr-facts.sh`, not from a hand-back.
- A fix commit that adds production logic gets a delta review of that commit alone (the fixer says whether it does, and the task lead checks the diff).
- Parallel PRs must not edit one shared table: one file per unit plus a generated index, or `.gitattributes` `merge=union` for append-only tables.
- Mutation testing: where the stack has a tool (PIT for Java), run it nightly on the changed packages, report-only, as an extra CI job (rule 8); it does not replace the reviewer's mutants.
- Wait for CI with `scripts/wait-ci.sh <pr> --head <pushed sha>`, one call per PR, not a sleep plus `--watch` plus retries (E8). It waits 480 seconds by default, so a foreground Bash call with `timeout: 600000` outlives it. Exit 0 is green and `CLEAN` with every workflow run of the push or PR finished (a job with `needs:` registers late), 1 red (also a workflow that could not start), 2 still pending (run it again; one that "needs approval" waits for a person), 3 a watcher problem, 4 green but not `CLEAN`.
- After a usage-limit stop, resume the stopped agents once and start no new agent until the reset (E14).
- The task lead has `post-merge-sync` run by a helper on the cheapest tier (`haiku` at low effort). That agent records the design doc and diagram as pending; the main session then runs `post-merge-sync --docs` once for the batch.
- Start a fresh main session after each merged batch, after about 8 merged PRs, or after any compaction; `resume-here.md` (done, next, PR and head, open questions), the PRs and the design doc carry the state.

Nothing here relaxes a gate: the independent review, security pass, CI, coverage and style checks run exactly as before.
