#!/usr/bin/env python3
"""Run mutation checks in the fast inner loop (no Maven).

Usage: fast-mutate.py <worktree> <mutants.json> <TestClass> [<TestClass> ...]
mutants.json: [{"name": "...", "file": "src/main/java/.../X.java", "old": "exact text", "new": "mutated text"}, ...]
For each mutant: apply it (the `old` text must occur exactly once), run fast-test.sh, restore the file from
a backup in a finally block, print `name: KILLED by <test names>` / `SURVIVED` / `COMPILE-FAIL (rewrite it)`.
Only a named assertion failure counts as KILLED. The worktree's files are restored after every mutant.
"""
import json
import pathlib
import subprocess
import sys

HERE = pathlib.Path(__file__).resolve().parent


def main(argv=None, runner=HERE / "fast-test.sh") -> int:
    argv = sys.argv[1:] if argv is None else argv
    wt = pathlib.Path(argv[0]).resolve()
    with open(argv[1], encoding="utf-8") as f:
        mutants = json.load(f)
    tests = argv[2:]
    survived = 0
    for m in mutants:
        path = wt / m["file"]
        original = path.read_text(encoding="utf-8")
        if original.count(m["old"]) != 1:
            print(f'{m["name"]}: BAD-PATTERN ({original.count(m["old"])} matches)')
            survived += 1
            continue
        try:
            path.write_text(original.replace(m["old"], m["new"]), encoding="utf-8")
            r = subprocess.run([str(runner), str(wt), *tests],
                               capture_output=True, text=True, timeout=300)
        finally:
            path.write_text(original, encoding="utf-8")
        out = r.stdout.strip().splitlines()
        if r.returncode == 3:
            print(f'{m["name"]}: COMPILE-FAIL (rewrite it)')
            survived += 1
        elif r.returncode == 1:
            names = [l[5:].split("(")[0].split(" :: ")[0] for l in out if l.startswith("FAIL ")]
            print(f'{m["name"]}: KILLED by {", ".join(names[:3])}')
        elif r.returncode == 0:
            print(f'{m["name"]}: SURVIVED')
            survived += 1
        else:
            print(f'{m["name"]}: SETUP-ERROR {" ".join(out[:2])}')
            survived += 1
    print(f"{len(mutants) - survived} of {len(mutants)} killed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
