#!/usr/bin/env python3
"""Run the scheduled review and fail loudly when it produced no report.

Usage: scheduled_run.py [--state DIR] -- <claude command and its arguments>
`claude -p` exits 0 even when the run was refused a tool and measured nothing, so success here means
exit 0 and both `reports/latest.md` and `last-run` rewritten. Otherwise: a desktop notification (when
`notify-send` exists), a line on stderr and a nonzero exit. It grants no permissions of its own.
"""
import argparse
import pathlib
import shutil
import subprocess
import sys


def stamp(path):
    """Modification time of a non-empty file, else None."""
    try:
        info = path.stat()
    except FileNotFoundError:
        return None
    return info.st_mtime_ns if info.st_size else None


def notify(message):
    if not shutil.which("notify-send"):
        return
    try:
        subprocess.run(["notify-send", "Token-efficiency review failed", message],
                       check=False, timeout=30)
    except (OSError, subprocess.TimeoutExpired) as error:
        print(f"notification failed: {error}", file=sys.stderr)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--state", default="~/.claude/token-efficiency")
    parser.add_argument("command", nargs="+")
    args = parser.parse_args(argv)
    state = pathlib.Path(args.state).expanduser()
    outputs = [state / "reports" / "latest.md", state / "last-run"]
    before = [stamp(p) for p in outputs]
    try:
        code = subprocess.run(args.command, check=False, timeout=1700).returncode
    except (OSError, subprocess.TimeoutExpired) as error:
        code, reason = 1, f"the run did not finish: {error}"
    else:
        stale = [p.name for p, old in zip(outputs, before) if stamp(p) in (None, old)]
        if code == 0 and not stale:
            return 0
        reason = (f"exit {code}" if code else
                  f"no new {' or '.join(stale)}: was a tool refused?")
    message = f"{reason}. See: journalctl --user -u token-efficiency-review"
    print(message, file=sys.stderr)
    notify(message)
    return code if code > 0 else 1


if __name__ == "__main__":
    sys.exit(main())
