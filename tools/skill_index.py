#!/usr/bin/env python3
"""The skill index (tools/skills-index.json): every skill in one category, so a project lists only
the categories it uses in full.

Claude Code lists every installed skill's description in every session. For a clone in
~/.claude/skills, which every project loads, `profile` writes `skillOverrides` into a project's
.claude/settings.local.json (or settings.json with --shared): skills in the chosen categories and the
always-on ones stay listed in full, and the rest are listed by name only. Name-only skills stay in the
listing, so the model can still invoke them (pr-review and deep-review route to many skills); only their
descriptions leave it. `--mode off` hides them completely instead, which also stops orchestrators from
calling them, so use it only for categories a project never touches. `--reset` removes the overrides
this tool manages and leaves every other key and skill alone. Plugin skills are not affected by
skillOverrides.

Usage:
  python3 tools/skill_index.py profile PROJECT [--categories security,agents] [--mode name-only|off]
                                       [--shared] [--reset] [--dry-run]
  python3 tools/skill_index.py list
  python3 tools/skill_index.py check        (exit 1 when a skill is in no category, or in two)
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
INDEX = Path("tools/skills-index.json")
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


def problems(root: Path) -> list[str]:
    """What the validator reports for the index; none when the repository has no index."""
    if not (root / INDEX).is_file():
        return []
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


def apply_profile(settings: dict, wanted: dict[str, str], reset: bool) -> dict:
    """The settings with this tool's overrides set (or, with reset, removed); every other key and every
    skill the index doesn't name are left as they were. "on" is the default, so it is not written."""
    result = dict(settings)
    current = result.get("skillOverrides")
    if current is not None and not isinstance(current, dict):
        raise ValueError("skillOverrides in the settings file is not an object")
    merged = {k: v for k, v in (current or {}).items() if k not in wanted}
    if not reset:
        merged.update({k: v for k, v in wanted.items() if v != "on"})
    if merged:
        result["skillOverrides"] = dict(sorted(merged.items()))
    else:
        result.pop("skillOverrides", None)
    return result


def write_json(path: Path, data: dict) -> None:
    """Write JSON atomically: a temp file in the same folder, then a rename."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(json.dumps(data, indent=2, ensure_ascii=False) + "\n")
        os.replace(tmp, path)
    except BaseException:
        os.unlink(tmp)
        raise


def profile(root: Path, project: Path, chosen: list[str], mode: str, shared: bool, reset: bool,
            dry_run: bool) -> str:
    """Update the project's settings file; returns a one-line summary (plus the JSON on a dry run)."""
    if not project.is_dir():
        raise ValueError(f"{project}: not a folder")
    wanted = overrides(load_index(root), chosen, mode)
    path = project / ".claude" / ("settings.json" if shared else "settings.local.json")
    try:
        settings = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
    except json.JSONDecodeError as e:
        raise ValueError(f"{path}: not valid JSON: {e}") from e
    if not isinstance(settings, dict):
        raise ValueError(f"{path}: not a JSON object")
    updated = apply_profile(settings, wanted, reset)
    hidden = sum(1 for v in wanted.values() if v != "on")
    summary = (f"{path}: removed this tool's skillOverrides" if reset
               else f"{path}: {len(wanted) - hidden} skills listed in full, {hidden} set to {mode}")
    if dry_run:
        return summary + " (dry run)\n" + json.dumps(updated, indent=2, ensure_ascii=False)
    write_json(path, updated)
    return summary


def listing(root: Path) -> str:
    """The categories, one line each, with their skills."""
    index = load_index(root)
    return "\n".join(f"{c}{' (always on)' if e.get('always') else ''}: {', '.join(e['skills'])}"
                     for c, e in index["categories"].items())


def main(argv: list[str], root: Path = ROOT) -> int:
    """Command-line entry point; returns the exit code."""
    parser = argparse.ArgumentParser(description="Skill index: per-project skill listing profiles")
    sub = parser.add_subparsers(dest="command", required=True)
    q = sub.add_parser("profile", help="write skillOverrides for a project")
    q.add_argument("project")
    q.add_argument("--categories", default="", help="comma-separated, besides the always-on ones")
    q.add_argument("--mode", choices=MODES, default="name-only")
    q.add_argument("--shared", action="store_true", help="write .claude/settings.json, not settings.local.json")
    q.add_argument("--reset", action="store_true", help="remove the overrides this tool manages")
    q.add_argument("--dry-run", action="store_true")
    sub.add_parser("list", help="print the categories")
    sub.add_parser("check", help="every skill in exactly one category")
    args = parser.parse_args(argv)
    try:
        if args.command == "profile":
            chosen = [c.strip() for c in args.categories.split(",") if c.strip()]
            print(profile(root, Path(args.project).resolve(), chosen, args.mode, args.shared, args.reset,
                          args.dry_run))
            return 0
        if args.command == "list":
            print(listing(root))
            return 0
        found = problems(root)
        print("\n".join(found) if found else "skill index covers every skill once")
        return 1 if found else 0
    except ValueError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
