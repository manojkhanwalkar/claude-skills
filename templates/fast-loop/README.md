# Fast loop and parallel agents (Java and Maven)

Backs rule 13 in `~/.claude/CLAUDE.md`. Copy this directory next to the work (for example into the session scratchpad) and run it in place.

| File | What it does |
|---|---|
| `fast-test.sh <worktree> <TestClass>...` | Compiles only the sources that differ from `HEAD` with `javac` (no Error Prone, no Checkstyle) against a cached baseline of `HEAD`, runs the named JUnit classes with the launcher, prints failing test names (`FAIL` for an assertion failure, `ERROR` for anything else). About 3 s per run after a one-time baseline compile of about 20 s. Exit 0 passed, 1 tests failed, 2 setup problem or no test started, 3 compile error. Writes only under this directory, with one baseline per worktree path, so several worktrees can use one copy at once. A deleted source's class stays in the baseline until the deletion is committed. |
| `RunTests.java` | The small JUnit launcher `fast-test.sh` compiles and runs. |
| `fast-mutate.py <worktree> <mutants.json> <TestClass>...` | Stops when a file to mutate differs from `HEAD` (it may be a mutant that a killed run left behind), then runs the unmutated tests and stops unless at least one runs and all pass. Then applies each mutant in turn (JSON list of `name`, `file`, `old`, `new`; `old` must occur exactly once), runs `fast-test.sh`, restores the file byte for byte (also when stopped with SIGINT, SIGTERM or SIGHUP, which then end the test run with all its processes and remove its temporary folder; after a SIGKILL the next run reports the leftover), prints `KILLED by <test names>` (a named assertion failure), `SURVIVED`, `UNPROVEN` (another exception, a crash or a timeout), `COMPILE-FAIL`, `BAD-PATTERN` or `SETUP-ERROR`. Exit 0 every mutant killed, 1 any not killed, 2 the baseline is not green or a file is not committed, 128 + the signal when stopped. See `example.json`. |
| `mvnslot.sh <command...>` | Runs the command while holding one of two `flock` slots, so at most two Maven builds run at once (a third caused out-of-memory kills, exit 137, on 8 cores and 30 GB). The slots are per user: every copy of the script uses the lock folder `mvnslot-<uid>` in `$XDG_RUNTIME_DIR`, `/run/user/<uid>` or `/tmp`. (A copy from before 2026-12-31 keeps its own two slots beside it: replace it.) Waits up to 20 minutes for a slot. Stopped by TERM, INT or HUP, it stops the command and keeps the slot until it has ended. Exits with the command's code, 75 when no slot came free, 77 when the lock folder is not private to you, 130 when interrupted (INT) while still waiting for a slot. |
| `BRIEF-COMMON.md` | The shared part of a coder agent's prompt: hard rules, the fast loop, the 8-mutant policy, style, deliverables and the report format. |

## Rules these tools serve

- A coder runs 8 mutation checks on the riskiest rules; a mutant counts as killed only with a named assertion failure; independent reviewers run the rest.
- Iteration and mutation checks use the fast loop; Maven runs only for the gates: formatter, Checkstyle and Error Prone, the touched tests and one full `verify` per example or batch.
- Independent examples run in parallel, one worktree per agent (up to about 3 agents), every Maven call through `mvnslot.sh`. The orchestrator cherry-picks the finished branches onto the batch branch and resolves the docs conflicts.
- CI is unchanged: the full suite and the coverage gate run on every pull request.

## Needs

- A Maven project with JUnit 5/6 and one earlier Maven build in the worktree (`fast-test.sh` reads the dependency jars from a surefire report in `target/surefire-reports`).
- Commit the code before running mutants: the baseline is `HEAD`, and `fast-mutate.py` refuses a file with uncommitted changes.
- The class-path layout is Maven's: `src/main/java`, `src/test/java`. Other build tools need their own version of the inner loop.
