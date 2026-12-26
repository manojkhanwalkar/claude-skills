# Subagent definitions (standard orchestrator structure)

Rule 15 in `~/.claude/CLAUDE.md`: every project, and every enhancement of an existing one, is built by a thin **lead** session dispatching **named subagents** defined as files. The design follows the "configured subagents" chapter of LearningAboutAgents (harness chapter 85): a definition is a file (name, description, tools, model, prompt), the subagent works in its own fresh context, and only a short summary returns, so the lead's window stays small.

## Set up a project (once, at its start or at its first enhancement)

1. Copy `task-builder.md`, `task-reviewer.md` and `task-fixer.md` to the project's `.claude/agents/`. Rename them to fit (for example `example-builder`) and name the project's acceptance list in step 3 of the builder.
2. Copy `agent-lessons.md` to `docs/agent-lessons.md`.
3. Add `AGENTS-section.md` to the project's `AGENTS.md`.
4. Ship it as one docs-only PR.

## Use it

- The lead dispatches with an id only: builder gets the task id, reviewer the PR number, fixer the PR number plus the findings table. No long briefs, no repeated lessons.
- Agent definitions load when a session starts. If a new definition is not selectable yet, start the agent as `general-purpose` with the model the file names and a brief that says: read `.claude/agents/<name>.md` and follow it exactly, task: `<id>`.
- Models: builder and fixer on `sonnet` at medium effort, reviewer on the strongest model at high effort (the gating pass). Escalate a builder after two failures.
- Tools: the reviewer has no Edit or Write, so it reports and cannot patch. Bash can still change files, so the reviewer is told to use it read-only; this is a rule in the prompt, not a sandbox.
- Replies are summaries of 12 lines or fewer. Detail goes in the PR, the findings comment or a scratch file.
- Depth is 1: no definition lists the Agent tool. About 3 agents at a time, one worktree each, Maven through `templates/fast-loop/mvnslot.sh`.
- Start a fresh lead session after each merged batch; PRs, project memory and the design doc carry the state.

Nothing here relaxes a gate: the independent review, security pass, CI, coverage and style checks run exactly as before.
