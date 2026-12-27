# Lessons every agent applies

Copy to `docs/agent-lessons.md` and add a line each time an independent review finds a new class of defect in this project. Agents read it once, so the lead never repeats it in a brief. Starter items (from the lock-free handbook's reviews, general enough for any code):

1. **Every wait has a timeout.** A regression must fail with a named assertion, never hang. Helper threads are daemons and gates are released in `finally`.
2. **Errors cross threads.** Catch `Throwable` on helper threads and rethrow; a body still alive after `join` is a failure.
3. **Prove tests honest.** A test that claims to catch a bug is run against a mutant of that bug in a scratch copy; a mutant that hangs or errors is not "killed".
4. **Claims match what a test can see.** Never claim detection a test cannot give, and say when the platform hides the bug.
5. **No `System.exit` on a path a test runs.** Return a result and map it to an exit code in `main`.
6. **Examples and docs quote real code and real output**, verbatim, with the seed or version lines.
7. **PR text is measured:** the coverage the tool reports, the real test count, the mutants killed by a named assertion.
8. **Merge conflicts** in append-only files (deviation logs, README tables) keep both sides' rows.
9. **Never mutate the worktree;** mutate a scratch copy.

## Bug classes reviewers keep finding in agent and LLM code

From a dozen independent reviews in LearningAboutAgents. Put the list in the builder's brief as "avoid these" and in the reviewer's as "hunt for these"; a reviewer reproduces each finding with a failing test before fixing it.

1. **Fail-open parsing.** A marker matched loosely lets bad output through (`NEED_DOCS.`, `**NEED_DOCS**`, a refusal matched with `startsWith`). Match a label only at the start of a line, and make anything unreadable take the cautious path.
2. **Substring on the whole reply.** Deciding with `indexOf("FINAL:")` anywhere in a reply is wrong when the text says "before my FINAL: answer". The first line that starts with a label decides.
3. **A join that merges items.** Joining sentences with a space ran list items into one over-long sentence that passed the cap. Join so that splitting returns the same items; treat anything past a cap as unsupported instead of dropping it.
4. **A cap on one path only.** Put each cap in one place that every path goes through.
5. **A lookup that trusts the data.** A hit's id and trust label came from the hit itself. Take label and trust from the source, validate ids against a pattern, let the first source to return an id own it.
6. **Docs that promise more than the code.** Write what the code does, name the exceptions, and have the reviewer read each claim against the code.
7. **Doc numbers that do not match the run.** Run the sample, copy the numbers, and have the reviewer re-run it after their fixes.
8. **Work that continues after a deadline.** Check interruption and the deadline before every call; shut executors down on every path.
9. **Division and bounds.** Hold ratios as integers and compare by cross-multiplication; check zero and range.
10. **A test that passes without the behaviour.** Ask of each test: what breaks if I remove the fix?
11. **A local gate that is not CI's gate.** A builder's "gates clean" missed a Checkstyle rule on test sources, and CI failed twice. Run `scripts/ci-local.sh` (the exact commands CI's build and style jobs run) before every push, and name any CI job it cannot reproduce.
12. **A claim with no test behind it.** The most common review finding was a guide or Javadoc sentence no test could back ("no test can see it", "the CAS masks the bug", "oldest first", "a little CPU"). The builder keeps a claims table in the PR body (claim, test or mutant that backs it, or "unbacked: reworded"), and the reviewer starts from it.
13. **Numbers copied from a hand-back.** Subagents misreported test counts and coverage. The lead measures (`scripts/pr-facts.sh`: changed lines, `@Test` count, CI status) and never copies a figure from a report into a PR comment.
14. **A fix that adds logic and is never re-read.** A fix commit that adds production code (not only tests and wording) gets a delta review of that commit alone before merge. Its own first version may be wrong.
15. **Parallel PRs editing one shared table.** README and deviation tables conflict on every parallel PR. Use one file per unit plus a generated index, or `.gitattributes` `merge=union` for append-only tables.
