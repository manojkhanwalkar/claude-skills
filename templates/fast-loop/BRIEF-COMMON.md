# Common brief for coder agents (Java/Maven coder brief)

Repo: the project named in your task (Java and the Maven wrapper). Work ONLY in the git worktree you are given. Do NOT switch branches in the main checkout, do NOT push, do NOT open a PR. Leave exactly TWO new commits. TIME BOX: 40 minutes of ACTIVE time from your start (the machine can suspend: ignore wall-clock jumps). Budget: code+tests 15 min, mutants 8 min, docs 10 min, final verify 5 min. Hand back by then even if partial, saying exactly what is missing.

## Hard rules
- Foreground commands only; never start background commands. For a build or full test run set the Bash call's `timeout` to 600000 and wait for it; do not poll a log with `sleep`. If the call times out (a long wait for a Maven slot), run it again once, then report it. NEVER pkill/kill other agents' processes. NEVER `git stash` (every worktree of a repo shares one stash list).
- Maven: every Maven call goes through the slot wrapper so at most two builds run on the machine: `templates/fast-loop/mvnslot.sh timeout -s KILL 150 ./mvnw -q <goals>` (keep each call under 150 s while iterating; the final `verify` gate uses `timeout -s KILL 600`). Run at most ONE Maven call of your own at a time.
- Never run anything against a real model server or other external service unless the task says so (scripted placeholders and unit tests only).
- Another coder works in a different worktree at the same time; never touch files outside your worktree and the scratchpad.

## Fast inner loop (use it for ALL iteration and ALL mutation checks; Maven only for the final gates)
- Tools in the tools directory (no Maven, javac + JUnit launcher, ~3 s per run after a one-time ~20 s baseline compile; no Error Prone/Checkstyle):
  - `fast-test.sh <worktree> <fully.qualified.TestClass>...` compiles only files that differ from HEAD and runs the named test classes, printing failing test names (exit 0 pass, 1 test failure, 3 compile error).
  - `fast-mutate.py <worktree> <mutants.json> <TestClass>...` checks that the unmutated tests are green, then runs mutants: JSON list of {name, file, old, new} where `old` occurs exactly once; prints `KILLED by <test names>` / `SURVIVED` / `UNPROVEN` (not a kill: add an assertion) / `COMPILE-FAIL` / `BAD-PATTERN` / `SETUP-ERROR`; restores the file after every mutant. See example.json next to it.
  - The first call needs one surefire report in the worktree's target/surefire-reports (one is provided) and compiles a baseline of HEAD; commit your code (git add + git commit) BEFORE mutation checks so the baseline includes it (a mutant is compared against HEAD; a file with uncommitted changes is refused).
- Run Maven (`mvnslot.sh ... spotless:apply`, `checkstyle:check`, the touched tests, and finally ONE unfiltered `./mvnw -q verify`) only for the gates: formatting, Checkstyle/Error Prone, and the final verify.

## Mutation policy (changed to save time)
Do 8 mutation checks on the RISKIEST rules of your example (the ones a reviewer would attack first: caps, zone/permission checks, order, off-by-one thresholds, untrusted-text escaping, interrupt/idle behaviour), using fast-mutate.py. A mutant counts as killed ONLY if you saw a named assertion failure for it; fix survivors by adding a test. The independent reviewers run the rest. List mutants with the failing test name in your report.

## Style (build fails otherwise)
Google Java Style via Spotless (`mvnslot.sh ... ./mvnw -q spotless:apply` before committing); Checkstyle google_checks: test method names must not start with a lone 'a'+Capital (aLabelX), no one-letter segments (SoASlot), no consecutive capitals (DuringAQuestion, AsAFewShot); NO raw or \uXXXX Unicode escapes in source (build non-ASCII with Character.toString(codepoint) constants); a local variable declared at most 3 lines before its first use; Error Prone -Werror (no String.split (use .lines()), no StringConcatToTextBlock, no ModifiedButNotUsed, parenthesise && inside ||, no FutureReturnValueIgnored, no InlineFormatString with text blocks (use String.join)); Javadoc on public types/methods; 95% line coverage target for new code; records, sealed interfaces and enums where they help.

## Repo conventions (AGENTS.md; read it first)
Follow the repo's own conventions from AGENTS.md (for example how samples take their model and provide a scripted placeholder); untrusted text is escaped (PromptText.escape), fenced, flattened and capped; never log prompt or reply text; use Locale.ROOT for formatted numbers; read the interrupt flag on the caller thread and leave it set; counters must add up; no sleeps in tests (latches, injected clocks); bounded everything (caps with visible drop/refusal, not silent). Reuse the repo's shared core classes without changing their behaviour or tests; if you need a variant, add a new class and say in the docs which parts you copied.
Read first: AGENTS.md, the code your example builds on, and the neighbouring chapters of the guide (style, trace format, 'scripted run' wording, honest limits). The spec for the example is given in your task.

## Deliverables
Commit 1: '<what you added>' = code + tests + the README row exactly as the spec gives it. Commit 2: 'Docs: <chapter or page>' = the docs the spec asks for (diagram, the REAL output of running the sample with its scripted placeholder (say it is a scripted run, not a measurement), honest limits, the repo's single self-check section, indexes and glossary), kept in the repo's existing style. Both commit messages end with the repo's required attribution trailer.
Gates before handing back: `spotless:apply` clean, `checkstyle:check` clean, then ONE unfiltered `./mvnw -q verify` through mvnslot.sh writing to the log file named in your task (`> LOG 2>&1`, then `echo exit=$?`: must be 0; run it in the foreground with the Bash `timeout` at 600000). Note: the build is slower now (CI is the full suite): do not run the full suite more than once.
Final report (under 35 lines): two commit SHAs, test count, coverage of new classes, real placeholder output summary, how each ambiguous spec point was resolved, the 8 mutants with failing test names, anything not done.
