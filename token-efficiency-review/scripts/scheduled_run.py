#!/usr/bin/env python3
"""Run the scheduled review, save the report it prints, and fail loudly when there is none.

Usage: scheduled_run.py [--state DIR] -- <claude command and its arguments>
The review runs unattended with no write access, so it prints its report between the marker lines
below (the skill's `--print`). On exit 0 with exactly one well-formed block, this writes
`reports/<date>.md`, `reports/latest.md` and `last-run` under the state folder. `claude -p` exits 0
even when a tool was refused, so anything else is a failure: a desktop notification (when
`notify-send` exists), a line on stderr, a nonzero exit, and `last-run` left alone. Success is
notified too, after the files are saved. The paths are fixed here; nothing in the output chooses
them. It grants no permissions of its own.
"""
import argparse
import datetime
import io
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile

MARKER = "=== TOKEN-EFFICIENCY REPORT "
BEGIN = re.compile(MARKER + r"BEGIN generated="
                   r"(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d[+-]\d\d:\d\d) ===")
END = MARKER + "END ==="
MAX_OUTPUT_BYTES = 200_000  # reports are a few thousand characters
CLOCK_SLACK = datetime.timedelta(minutes=1)
CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]")  # terminal escapes; tab and newline stay


def parse(output, started, now):
    """(time, timestamp text, report) from the one marked block, else ValueError saying what is wrong."""
    lines = [line.rstrip() for line in output.split("\n")]
    marks = [i for i, line in enumerate(lines) if line.startswith(MARKER)]
    if not marks:
        raise ValueError("no report was printed: was a tool refused?")
    begin = BEGIN.fullmatch(lines[marks[0]])
    if len(marks) != 2 or not begin or lines[marks[1]] != END:
        raise ValueError("the report markers are malformed or repeated")
    report = CONTROL.sub("", "\n".join(lines[marks[0] + 1:marks[1]])).strip()
    if not report:
        raise ValueError("the printed report is empty")
    stamp = begin.group(1)
    generated = datetime.datetime.fromisoformat(stamp)  # ValueError on an impossible date
    # The usage script's clock is read during this run; any other time was not measured.
    if not started - CLOCK_SLACK <= generated <= now + CLOCK_SLACK:
        raise ValueError(f"the report's timestamp {stamp} is not from this run")
    return generated, stamp, report + "\n"


def save(state, generated, stamp, report):
    """Write the report and `last-run`, each atomically and readable by the user only."""
    reports = state / "reports"
    reports.mkdir(mode=0o700, parents=True, exist_ok=True)
    day = generated.astimezone().date()  # this machine's date, not the offset the output chose
    targets = [(reports / f"{day}.md", report),
               (reports / "latest.md", report),
               (state / "last-run", stamp + "\n")]  # last: it moves only once the report is saved
    staged = []
    try:
        for path, text in targets:
            handle, temp = tempfile.mkstemp(dir=path.parent, prefix=".tmp-")  # mode 0600
            staged.append((temp, path))
            with os.fdopen(handle, "w", encoding="utf-8") as out:
                out.write(text)
                out.flush()
                os.fsync(out.fileno())
        for temp, path in staged:
            os.replace(temp, path)
    finally:
        for temp, _ in staged:
            pathlib.Path(temp).unlink(missing_ok=True)


def echo(text):
    """Copy the output to the journal; failing to must not lose the report."""
    encoding = sys.stdout.encoding or "utf-8"
    try:
        sys.stdout.write(text.encode(encoding, "replace").decode(encoding))
        sys.stdout.flush()
    except OSError as error:
        print(f"could not echo the output: {error}", file=sys.stderr)


def run(command):
    """Run the command and echo its stdout. Returns (exit code, stdout or None, failure)."""
    with tempfile.TemporaryFile() as captured:
        try:
            code, reason = subprocess.run(command, check=False, timeout=1700,
                                          stdout=captured).returncode, None
        except (OSError, subprocess.TimeoutExpired) as error:
            code, reason = 1, f"the run did not finish: {error}"
        size = captured.seek(0, os.SEEK_END)
        captured.seek(0)
        text = io.TextIOWrapper(captured, encoding="utf-8", errors="replace")
        output = text.read(MAX_OUTPUT_BYTES)
        echo(output)
        for chunk in iter(lambda: text.read(65536), ""):
            echo(chunk)
    if not reason and code:
        reason = f"exit {code}"
    if not reason and size > MAX_OUTPUT_BYTES:
        reason = f"the output is over {MAX_OUTPUT_BYTES} bytes"
    return code, output, reason


def notify(message, title="Token-efficiency review failed"):
    if not shutil.which("notify-send"):
        return
    try:
        subprocess.run(["notify-send", title, message], check=False, timeout=30)
    except (OSError, subprocess.TimeoutExpired) as error:
        print(f"notification failed: {error}", file=sys.stderr)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--state", default="~/.claude/token-efficiency")
    parser.add_argument("command", nargs="+")
    args = parser.parse_args(argv)
    state = pathlib.Path(args.state).expanduser()
    started = datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0)
    code = 1
    try:
        code, output, reason = run(args.command)
        if not reason:
            save(state, *parse(output, started, datetime.datetime.now(datetime.timezone.utc)))
            notify(f"Report saved to {state / 'reports' / 'latest.md'}",
                   "Token-efficiency review")
            return 0
    except (ValueError, OSError) as error:
        reason = f"nothing saved: {error}"
    message = f"{reason}. See: journalctl --user -u token-efficiency-review"
    print(message, file=sys.stderr)
    notify(message)
    return code if code > 0 else 1


if __name__ == "__main__":
    sys.exit(main())
