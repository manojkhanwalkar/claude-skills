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
