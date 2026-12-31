#!/usr/bin/env python3
"""Run mutation checks in the fast inner loop (no Maven).

Usage: fast-mutate.py <worktree> <mutants.json> <TestClass> [<TestClass> ...]
mutants.json: [{"name": "...", "file": "src/main/java/.../X.java", "old": "exact text", "new": "mutated text"}, ...]
Every file to mutate must match HEAD: a difference may be a mutant that a killed run left behind.
Then runs the unmutated tests: unless at least one test runs and all pass, nothing is mutated.
For each mutant: apply it (the `old` text must occur exactly once), run fast-test.sh, restore the file's
bytes in a finally block (also on SIGINT, SIGTERM and SIGHUP; SIGKILL cannot be caught), print `name: KILLED by <test names>` / `SURVIVED` / `UNPROVEN (why)` /
`COMPILE-FAIL` / `BAD-PATTERN` / `SETUP-ERROR`. Only a named assertion failure counts as KILLED: a crash,
another exception or a timeout is UNPROVEN. The worktree's files are restored after every mutant.
Exit: 0 every mutant killed, 1 any mutant not killed, 2 the baseline is not green (or no mutants,
or a file differs from HEAD), 128 + the signal number when stopped by a signal.
"""
import json
import pathlib
import re
import signal
import subprocess
import sys

HERE = pathlib.Path(__file__).resolve().parent
SIGNALS = (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)


def stop(signum, _frame):
    """Exit through the finally blocks; a second signal must not interrupt the restore."""
    for s in SIGNALS:
        signal.signal(s, signal.SIG_IGN)
    raise SystemExit(128 + signum)


def differs_from_head(wt, files):
    """What git says about these files when they are not as committed ("" when they are)."""
    r = subprocess.run(["git", "--literal-pathspecs", "-C", str(wt), "status", "--porcelain", "--", *files],
                       capture_output=True, text=True, timeout=60)
    return (r.stdout if r.returncode == 0 else r.stderr or "git status failed").strip()


def mutate(text, old, new):
    """(matches of `old`, the mutated text); a line break in `old` or `new` follows the file's."""
    if "\r\n" in text:
        old, new = (re.sub(r"\r?\n", "\r\n", s) for s in (old, new))
    return text.count(old), text.replace(old, new)


def run_tests(runner, wt, tests):
    """Return (exit code, output lines); the code is None when the run timed out."""
    try:
        r = subprocess.run([str(runner), str(wt), *tests],
                           capture_output=True, text=True, timeout=300)
    except subprocess.TimeoutExpired:
        return None, []
    return r.returncode, r.stdout.strip().splitlines()


def is_green(code, out):
    """Exit 0 alone is not enough: the summary must show that tests ran and none failed."""
    return code == 0 and any(re.fullmatch(r"TESTS [1-9]\d* FAILED 0", line) for line in out)


def main(argv=None, runner=HERE / "fast-test.sh") -> int:
    """Check each mutant against a green baseline and return the exit status listed above (0, 1 or 2).

    `argv` is the command line without the program name; `runner` runs the tests as fast-test.sh does.
    """
    argv = sys.argv[1:] if argv is None else argv
    wt = pathlib.Path(argv[0]).resolve()
    with open(argv[1], encoding="utf-8") as f:
        mutants = json.load(f)
    tests = argv[2:]
    if not mutants:
        print("no mutants: nothing was checked")
        return 2
    changed = differs_from_head(wt, sorted({m["file"] for m in mutants}))
    if changed:
        print("NOT-AS-COMMITTED: nothing mutated. Commit the work, or restore a mutant that a killed run "
              f"left behind:\n{changed}")
        return 2
    for s in SIGNALS:
        if signal.getsignal(s) != signal.SIG_IGN:  # nohup and background jobs ignore some of them
            signal.signal(s, stop)
    code, out = run_tests(runner, wt, tests)
    if not is_green(code, out):
        state = "timed out" if code is None else f"exit {code}"
        print(f'BASELINE-NOT-GREEN ({state}): nothing mutated. {" ".join(out[:3])}'.rstrip())
        return 2
    killed = 0
    for m in mutants:
        path = wt / m["file"]
        original = path.read_bytes()
        matches, mutated = mutate(original.decode("utf-8"), m["old"], m["new"])
        if matches != 1:
            print(f'{m["name"]}: BAD-PATTERN ({matches} matches)')
            continue
        # Signals wait while the file is written, so they can stop only the test run.
        signal.pthread_sigmask(signal.SIG_BLOCK, SIGNALS)
        try:
            path.write_bytes(mutated.encode("utf-8"))
            signal.pthread_sigmask(signal.SIG_UNBLOCK, SIGNALS)
            code, out = run_tests(runner, wt, tests)
            signal.pthread_sigmask(signal.SIG_BLOCK, SIGNALS)
        finally:
            path.write_bytes(original)
            signal.pthread_sigmask(signal.SIG_UNBLOCK, SIGNALS)
        # RunTests prints FAIL for assertion failures and ERROR for everything else.
        names = [line[5:].split(" :: ")[0].removesuffix("()").strip()
                 for line in out if line.startswith("FAIL ")]
        names = [n for n in names if n]
        if code == 1 and names:
            print(f'{m["name"]}: KILLED by {", ".join(names[:3])}')
            killed += 1
        elif code == 0:
            print(f'{m["name"]}: SURVIVED')
        elif code == 3:
            print(f'{m["name"]}: COMPILE-FAIL (rewrite it)')
        elif code == 2:
            print(f'{m["name"]}: SETUP-ERROR {" ".join(out[:2])}')
        else:
            why = ("timed out" if code is None else
                   f'exit {code}, no named assertion failure. {" ".join(out[:2])}'.rstrip())
            print(f'{m["name"]}: UNPROVEN ({why})')
    print(f"{killed} of {len(mutants)} killed")
    return 0 if killed == len(mutants) else 1


if __name__ == "__main__":
    sys.exit(main())
