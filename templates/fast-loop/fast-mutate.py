#!/usr/bin/env python3
"""Run mutation checks in the fast inner loop (no Maven).

Usage: fast-mutate.py <worktree> <mutants.json> <TestClass> [<TestClass> ...]
mutants.json: [{"name": "...", "file": "src/main/java/.../X.java", "old": "exact text", "new": "mutated text"}, ...]
First runs the unmutated tests: unless at least one test runs and all pass, nothing is mutated.
For each mutant: apply it (the `old` text must occur exactly once), run fast-test.sh, restore the file from
a backup in a finally block, print `name: KILLED by <test names>` / `SURVIVED` / `UNPROVEN (why)` /
`COMPILE-FAIL` / `BAD-PATTERN` / `SETUP-ERROR`. Only a named assertion failure counts as KILLED: a crash,
another exception or a timeout is UNPROVEN. The worktree's files are restored after every mutant.
Exit: 0 every mutant killed, 1 any mutant not killed, 2 the baseline is not green (or no mutants).
"""
import json
import pathlib
import re
import subprocess
import sys

HERE = pathlib.Path(__file__).resolve().parent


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
    argv = sys.argv[1:] if argv is None else argv
    wt = pathlib.Path(argv[0]).resolve()
    with open(argv[1], encoding="utf-8") as f:
        mutants = json.load(f)
    tests = argv[2:]
    if not mutants:
        print("no mutants: nothing was checked")
        return 2
    code, out = run_tests(runner, wt, tests)
    if not is_green(code, out):
        state = "timed out" if code is None else f"exit {code}"
        print(f'BASELINE-NOT-GREEN ({state}): nothing mutated. {" ".join(out[:3])}'.rstrip())
        return 2
    killed = 0
    for m in mutants:
        path = wt / m["file"]
        original = path.read_text(encoding="utf-8")
        if original.count(m["old"]) != 1:
            print(f'{m["name"]}: BAD-PATTERN ({original.count(m["old"])} matches)')
            continue
        try:
            path.write_text(original.replace(m["old"], m["new"]), encoding="utf-8")
            code, out = run_tests(runner, wt, tests)
        finally:
            path.write_text(original, encoding="utf-8")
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
