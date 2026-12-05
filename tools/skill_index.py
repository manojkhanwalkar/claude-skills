#!/usr/bin/env python3
"""The skill index (tools/skills-index.json): every skill in one category, so a project lists only
the categories it uses in full.

Claude Code lists every skill's name in every session and, within the listing's budget, its
description. For a clone in ~/.claude/skills, which every project loads, `profile` writes
`skillOverrides` into a project's .claude/settings.local.json (or settings.json with --shared): skills
in the chosen categories and the always-on ones are set to "on", and the rest to "name-only". Name-only
skills stay in the listing, so the model can still invoke them (pr-review and deep-review route to many
skills); only their descriptions leave it. `--mode off` hides them completely instead, which also stops
orchestrators from calling them, so use it only for categories a project never touches. Plugin skills
are not affected by skillOverrides.

Your own settings win. The tool records what it wrote in ~/.claude/skill-profiles/ (outside the
project), so it can tell its entries from yours: an entry you set yourself (for example through the
/skills menu) is kept and reported, unless you pass --force. `--reset` removes only the entries the tool
wrote that still hold the value it wrote. Every other settings key is left alone.

Usage:
  python3 tools/skill_index.py profile PROJECT [--categories security,agents] [--mode name-only|off]
                                       [--shared] [--force] [--reset] [--dry-run]
  python3 tools/skill_index.py list
  python3 tools/skill_index.py check        (exit 1 when a skill is in no category, or in two)
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import stat
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
INDEX = Path("tools/skills-index.json")
RECORDS = Path.home() / ".claude" / "skill-profiles"
MODES = ("name-only", "off")
CATEGORY = re.compile(r"[a-z0-9]+(-[a-z0-9]+)*")


def load_index(root: Path) -> dict:
    """The parsed index; raises ValueError when it is missing or malformed."""
    try:
        data = json.loads((root / INDEX).read_text(encoding="utf-8"))
    except FileNotFoundError as e:
        raise ValueError(f"{INDEX}: not found") from e
    except json.JSONDecodeError as e:
        raise ValueError(f"{INDEX}: not valid JSON: {e}") from e
    if not isinstance(data, dict) or not isinstance(data.get("categories"), dict) or not data["categories"]:
        raise ValueError(f"{INDEX}: needs a non-empty \"categories\" object")
    return data


def valid_index(root: Path) -> dict:
    """The index, refused (ValueError) when it doesn't put every skill in exactly one category."""
    index = load_index(root)
    found = check_index(index, skill_names(root))
    if found:
        raise ValueError("the skill index has problems:\n" + "\n".join(found))
    return index


def skill_names(root: Path) -> list[str]:
    """Top-level directories holding a SKILL.md, sorted."""
    return sorted(p.name for p in root.iterdir() if p.is_dir() and (p / "SKILL.md").is_file())


def check_index(index: dict, skills: list[str]) -> list[str]:
    """Problems with the index: every skill in exactly one category, nothing unknown, well-formed entries."""
    problems, seen = [], {}
    for category, entry in index["categories"].items():
        where = f"{INDEX}: category {category!r}"
        if not CATEGORY.fullmatch(category):
            problems.append(f"{where}: name must be lowercase letters, digits and hyphens")
        if not isinstance(entry, dict):
            problems.append(f"{where}: not an object")
            continue
        if not isinstance(entry.get("description"), str) or not entry["description"].strip():
            problems.append(f"{where}: no description")
        if "always" in entry and not isinstance(entry["always"], bool):
            problems.append(f"{where}: \"always\" must be true or false")
        listed = entry.get("skills")
        if not isinstance(listed, list) or not listed:
            problems.append(f"{where}: no skills list")
            continue
        for skill in listed:
            if skill not in skills:
                problems.append(f"{where}: {skill!r} is not a skill directory")
            elif skill in seen:
                problems.append(f"{INDEX}: skill {skill} is in both {seen[skill]!r} and {category!r}")
            else:
                seen[skill] = category
    problems += [f"{INDEX}: skill {s} is in no category (add it to one)" for s in skills if s not in seen]
    return problems


def problems(root: Path, required: bool = False) -> list[str]:
    """What the validator reports for the index. Without an index: nothing, unless `required`."""
    if not (root / INDEX).is_file():
        return [f"{INDEX}: not found (every skill must be in a category)"] if required else []
    try:
        index = load_index(root)
    except ValueError as e:
        return [str(e)]
    return check_index(index, skill_names(root))


def overrides(index: dict, chosen: list[str], mode: str) -> dict[str, str]:
    """Each indexed skill's state: "on" in a chosen or always-on category, else `mode`."""
    unknown = [c for c in chosen if c not in index["categories"]]
    if unknown:
        raise ValueError(f"unknown categories: {', '.join(unknown)} (see: skill_index.py list)")
    keep = {c for c, e in index["categories"].items() if e.get("always")} | set(chosen)
    return {s: ("on" if c in keep else mode) for c, e in index["categories"].items() for s in e["skills"]}


def apply_profile(settings: dict, wanted: dict[str, str], recorded: dict[str, str], reset: bool,
                  force: bool) -> tuple[dict, dict[str, str], list[str]]:
    """Merge the profile into the settings.

    Returns the new settings, what the tool now owns (to record), and the user's own entries it kept.
    An existing entry is the tool's when it still holds the value the tool recorded for it; any other
    existing entry for an indexed skill is the user's and is kept (reported) unless `force`.
    With `reset`, only the tool's entries are removed. Other keys and unindexed skills are untouched.
    """
    result = dict(settings)
    current = result.get("skillOverrides")
    if current is not None and not isinstance(current, dict):
        raise ValueError("skillOverrides in the settings file is not an object")
    merged = dict(current or {})
    owned, kept = {}, []
    for skill, value in wanted.items():
        existing = merged.get(skill)
        mine = existing is None or recorded.get(skill) == existing
        if reset:
            if existing is not None and recorded.get(skill) == existing:
                del merged[skill]
            continue
        if mine or force or existing == value:
            merged[skill] = value
            owned[skill] = value
        else:
            kept.append(f"{skill}={existing}")
    if merged:
        result["skillOverrides"] = dict(sorted(merged.items()))
    else:
        result.pop("skillOverrides", None)
    return result, owned, kept


def record_path(settings_path: Path, records: Path) -> Path:
    """Where the tool records what it wrote into one settings file (keyed by its absolute path)."""
    digest = hashlib.sha256(str(settings_path.resolve()).encode("utf-8")).hexdigest()[:16]
    return records / f"{digest}.json"


def read_json(path: Path, what: str) -> dict:
    """A JSON object from a file, {} when the file is missing; ValueError when it is not an object."""
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as e:
        raise ValueError(f"{path}: not valid JSON: {e}") from e
    if not isinstance(data, dict):
        raise ValueError(f"{path}: {what} is not a JSON object")
    return data


def write_json(path: Path, data: dict) -> None:
    """Write JSON atomically, through a symlink to its target. An existing file keeps its mode; a new
    one is private (0600, from mkstemp), as suits a settings file."""
    target = path.resolve() if path.is_symlink() else path
    target.parent.mkdir(parents=True, exist_ok=True)
    mode = stat.S_IMODE(target.stat().st_mode) if target.exists() else None
    fd, tmp = tempfile.mkstemp(dir=target.parent, prefix=f".{target.name}.")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(json.dumps(data, indent=2, ensure_ascii=False) + "\n")
        if mode is not None:
            os.chmod(tmp, mode)
        os.replace(tmp, target)
    except BaseException:
        os.unlink(tmp)
        raise


def git_ignored(project: Path, path: Path) -> bool | None:
    """Whether git ignores the path in the project: None when the project isn't a git work tree."""
    try:
        inside = subprocess.run(["git", "-C", str(project), "rev-parse", "--is-inside-work-tree"],
                                capture_output=True, text=True, timeout=10)
        if inside.returncode != 0:
            return None
        check = subprocess.run(["git", "-C", str(project), "check-ignore", "-q", "--", str(path)],
                               capture_output=True, timeout=10)
        return check.returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return None


def profile(root: Path, project: Path, chosen: list[str], mode: str, shared: bool, reset: bool,
            dry_run: bool, force: bool = False, records: Path = RECORDS) -> str:
    """Update the project's settings file; returns a summary (plus the JSON on a dry run)."""
    if not project.is_dir():
        raise ValueError(f"{project}: not a folder")
    wanted = overrides(valid_index(root), chosen, mode)
    path = project / ".claude" / ("settings.json" if shared else "settings.local.json")
    existed = path.exists()
    settings = read_json(path, "the settings file")
    record_file = record_path(path, records)
    recorded = read_json(record_file, "the profile record")
    updated, owned, kept = apply_profile(settings, wanted, recorded, reset, force)
    hidden = sum(1 for v in owned.values() if v != "on")
    lines = [f"{path}: removed the entries this tool wrote" if reset
             else f"{path}: {len(owned) - hidden} skills set on, {hidden} set to {mode}"]
    if kept:
        lines.append("kept your own settings (use --force to replace): " + ", ".join(kept))
    if dry_run:
        return "\n".join(lines) + " (dry run)\n" + json.dumps(updated, indent=2, ensure_ascii=False)
    write_json(path, updated)
    if reset or not owned:
        record_file.unlink(missing_ok=True)
    else:
        write_json(record_file, owned)
    if not existed and not shared and git_ignored(project, path) is False:
        lines.append(f"note: git doesn't ignore {path.relative_to(project)}; add it to .gitignore or "
                     ".git/info/exclude so it isn't committed")
    return "\n".join(lines)


def listing(root: Path) -> str:
    """The categories, one line each, with their skills."""
    index = valid_index(root)
    return "\n".join(f"{c}{' (always on)' if e.get('always') else ''}: {', '.join(e['skills'])}"
                     for c, e in index["categories"].items())


def main(argv: list[str], root: Path = ROOT, records: Path = RECORDS) -> int:
    """Command-line entry point; returns 0, 1 when `check` finds problems, 2 on an error."""
    parser = argparse.ArgumentParser(description="Skill index: per-project skill listing profiles")
    sub = parser.add_subparsers(dest="command", required=True)
    q = sub.add_parser("profile", help="write skillOverrides for a project")
    q.add_argument("project")
    q.add_argument("--categories", default="", help="comma-separated, besides the always-on ones")
    q.add_argument("--mode", choices=MODES, default="name-only")
    q.add_argument("--shared", action="store_true", help="write .claude/settings.json, not settings.local.json")
    q.add_argument("--force", action="store_true", help="replace your own entries for indexed skills too")
    q.add_argument("--reset", action="store_true", help="remove the entries this tool wrote")
    q.add_argument("--dry-run", action="store_true")
    sub.add_parser("list", help="print the categories")
    sub.add_parser("check", help="every skill in exactly one category")
    args = parser.parse_args(argv)
    try:
        if args.command == "profile":
            chosen = [c.strip() for c in args.categories.split(",") if c.strip()]
            print(profile(root, Path(args.project).resolve(), chosen, args.mode, args.shared, args.reset,
                          args.dry_run, args.force, records))
            return 0
        if args.command == "list":
            print(listing(root))
            return 0
        found = problems(root, required=True)
        print("\n".join(found) if found else "skill index covers every skill once")
        return 1 if found else 0
    except (ValueError, OSError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
