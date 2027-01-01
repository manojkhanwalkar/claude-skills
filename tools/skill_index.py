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
  python3 tools/skill_index.py build-plugin CATEGORY OUT_DIR

`build-plugin` assembles one category as a self-contained plugin in OUT_DIR (which must be empty or
missing): .claude-plugin/plugin.json (the root manifest's metadata, the category's name and skills),
real copies of the category's skill folders and of any sibling skill folder their Markdown reads through
${CLAUDE_SKILL_DIR}/../<skill>/, the shared docs they read (CONVENTIONS.md, AUDIT-CONTRACT.md,
efficiency.md), LICENSE, NOTICE, the icon and a short README. CI publishes each category to its own
plugin/<category> branch, which marketplace.json lists as manoj-<category>.
"""

from __future__ import annotations

import argparse
import shutil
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
    found = check_index(index, skill_names(root))
    if required and not found:
        found = check_marketplace(root, index)
    return found


MARKETPLACE = Path(".claude-plugin/marketplace.json")


def check_marketplace(root: Path, index: dict) -> list[str]:
    """Problems: a category the marketplace doesn't list as manoj-<category> from its plugin/<category>
    branch, or a manoj-<name> branch entry for a category the index no longer has."""
    try:
        data = json.loads((root / MARKETPLACE).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return [f"{MARKETPLACE}: missing or not valid JSON, so the category plugins can't be listed"]
    plugins = data.get("plugins") if isinstance(data, dict) else None
    entries = {p.get("name"): p for p in (plugins if isinstance(plugins, list) else []) if isinstance(p, dict)}
    found = []
    for category in index["categories"]:
        name = plugin_name(category)
        want = {"source": "github", "repo": MARKETPLACE_REPO, "ref": f"plugin/{category}"}
        entry = entries.get(name)
        if entry is None:
            found.append(f"{MARKETPLACE}: no entry {name!r} for category {category!r} (source {json.dumps(want)})")
        elif entry.get("source") != want:
            found.append(f"{MARKETPLACE}: entry {name!r} should have \"source\": {json.dumps(want)}")
    for name, entry in entries.items():
        source = entry.get("source")
        if isinstance(source, dict) and str(source.get("ref", "")).startswith("plugin/") \
                and source["ref"][len("plugin/"):] not in index["categories"]:
            found.append(f"{MARKETPLACE}: entry {name!r} points at {source['ref']}, which is not a category")
    return found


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
    existing entry for an indexed skill is the user's and is kept (reported when it differs) unless
    `force`. An entry of the tool's for a skill no longer in the index stays recorded, so `reset` finds it.
    With `reset`, only the tool's entries are removed. Other keys and unindexed skills are untouched.
    """
    result = dict(settings)
    current = result.get("skillOverrides")
    if current is not None and not isinstance(current, dict):
        raise ValueError("skillOverrides in the settings file is not an object")
    merged = dict(current or {})
    owned, kept = {}, []
    for skill in dict.fromkeys([*wanted, *recorded]):
        value, existing = wanted.get(skill), merged.get(skill)
        mine = existing is not None and recorded.get(skill) == existing
        if reset:
            if mine:
                del merged[skill]
        elif value is None:
            if mine:
                owned[skill] = existing
        elif existing is None or mine or (force and existing != value):
            merged[skill] = value
            owned[skill] = value
        elif existing != value:
            kept.append(f"{skill}={existing}")
    if merged:
        result["skillOverrides"] = dict(sorted(merged.items()))
    elif current:
        del result["skillOverrides"]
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
    states = [v for s, v in owned.items() if s in wanted]
    hidden = sum(1 for v in states if v != "on")
    lines = [f"{path}: removed the entries this tool wrote" if reset
             else f"{path}: {len(states) - hidden} skills set on, {hidden} set to {mode}"]
    if kept:
        lines.append("kept your own settings (use --force to replace): " + ", ".join(kept))
    if dry_run:
        return "\n".join(lines) + " (dry run)\n" + json.dumps(updated, indent=2, ensure_ascii=False)
    if updated != settings:
        write_json(path, updated)
    if reset or not owned:
        record_file.unlink(missing_ok=True)
    else:
        write_json(record_file, owned)
    if not existed and path.exists() and not shared and git_ignored(project, path) is False:
        lines.append(f"note: git doesn't ignore {path.relative_to(project)}; add it to .gitignore or "
                     ".git/info/exclude so it isn't committed")
    return "\n".join(lines)


SHARED_DOCS = ("CONVENTIONS.md", "AUDIT-CONTRACT.md", "efficiency.md", "LICENSE", "NOTICE")
SHARED_DIRS = ("templates",)  # files skills tell the user to copy (javatopython-converter: artifact-cleanup.yml)
SKILL_DIR_PATH = re.compile(r"\$\{CLAUDE_SKILL_DIR\}/\.\./([A-Za-z0-9_./-]*[A-Za-z0-9_-])")
COPIED_FIELDS = ("version", "author", "homepage", "repository", "license", "documentationUrl", "supportUrl",
                 "privacyPolicyUrl", "icon")
MARKETPLACE_REPO = "manojkhanwalkar/claude-skills"
MARKETPLACE_NAME = "manoj-claude-skills"
SIBLING = re.compile(r"\$\{CLAUDE_SKILL_DIR\}/\.\./([a-z0-9-]+)/")
IGNORED = shutil.ignore_patterns("__pycache__", "*.pyc", ".coverage*")


def plugin_name(category: str) -> str:
    """The marketplace name of a category's plugin."""
    return f"manoj-{category}"


def siblings(root: Path, skill: str, skills: list[str]) -> list[str]:
    """Other skills whose files this skill's Markdown reads through ${CLAUDE_SKILL_DIR}/../<skill>/,
    followed transitively (a sibling's own siblings are needed too)."""
    found, todo = set(), [skill]
    while todo:
        current = todo.pop()
        for md in sorted((root / current).rglob("*.md")):
            for name in SIBLING.findall(md.read_text(encoding="utf-8")):
                if name in skills and name != skill and name not in found:
                    found.add(name)
                    todo.append(name)
    return sorted(found)


def unresolved(out: Path) -> list[str]:
    """${CLAUDE_SKILL_DIR}/../<path> references in a built plugin's skills that point at nothing in it."""
    missing = []
    for md in sorted(out.glob("*/**/*.md")):
        if md.relative_to(out).parts[0].startswith("."):
            continue
        for rel in SKILL_DIR_PATH.findall(md.read_text(encoding="utf-8")):
            if not (out / rel).exists():
                missing.append(f"{md.relative_to(out)}: ${{CLAUDE_SKILL_DIR}}/../{rel}")
    return sorted(set(missing))


def plugin_manifest(root: Path, index: dict, category: str) -> dict:
    """plugin.json for one category: the root manifest's metadata, its own name, description and skills."""
    base = json.loads((root / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8"))
    entry = index["categories"][category]
    manifest = {"name": plugin_name(category),
                "displayName": f"{base.get('displayName', base['name'])}: {category}",
                "description": f"{entry['description']}. The {category} part of {base['name']}; "
                               "install the categories a project needs."}
    manifest.update({k: base[k] for k in COPIED_FIELDS if k in base})
    manifest["skills"] = [f"./{s}" for s in entry["skills"]]
    return manifest


def build_plugin(root: Path, category: str, out: Path) -> list[str]:
    """Assemble one category as a self-contained plugin in `out`; returns the top-level entries written."""
    index = valid_index(root)
    if category not in index["categories"]:
        raise ValueError(f"unknown category: {category} (see: skill_index.py list)")
    if out.exists() and any(out.iterdir()):
        raise ValueError(f"{out}: not empty")
    out.mkdir(parents=True, exist_ok=True)
    skills = skill_names(root)
    listed = index["categories"][category]["skills"]
    folders = sorted(set(listed) | {d for s in listed for d in siblings(root, s, skills)})
    for name in folders:
        shutil.copytree(root / name, out / name, ignore=IGNORED)
    for name in SHARED_DOCS:
        if (root / name).is_file():
            shutil.copy2(root / name, out / name)
    for name in SHARED_DIRS:
        if (root / name).is_dir():
            shutil.copytree(root / name, out / name, ignore=IGNORED)
    manifest = plugin_manifest(root, index, category)
    (out / ".claude-plugin").mkdir()
    icon = manifest.get("icon")
    if isinstance(icon, str) and (root / icon).is_file():
        (out / icon).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(root / icon, out / icon)
    (out / ".claude-plugin" / "plugin.json").write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n",
                                                        encoding="utf-8")
    extra = [s for s in folders if s not in listed]
    readme = [f"# {manifest['name']}", "",
              f"{index['categories'][category]['description']}. Generated from "
              f"[{manifest.get('repository', 'the skills repository')}]({manifest.get('repository', '')}) "
              "by `tools/skill_index.py build-plugin`; change the skills there, not here.", "",
              "Skills: " + ", ".join(f"`{s}`" for s in listed) + ".", "",
              ("Install it from the marketplace that lists every category:" if category == "core" else
               "Install it beside `manoj-core` (pull request review, CI and merge upkeep), from the "
               "marketplace that lists every category:"), "", "```bash",
              f"claude plugin marketplace add {MARKETPLACE_REPO}",
              f"claude plugin install {manifest['name']}@{MARKETPLACE_NAME}", "```", "",
              "Or in a session: "
              f"`/plugin marketplace add {MARKETPLACE_REPO}`, then "
              f"`/plugin install {manifest['name']}@{MARKETPLACE_NAME}`. Its skills are run as "
              f"`/{manifest['name']}:<skill>`. "
              "Enable it per project with `enabledPlugins` in `.claude/settings.json` so each project lists "
              "only the skills it uses."]
    if extra:
        readme += ["", "Also included, as files those skills read (not listed as skills): "
                   + ", ".join(f"`{s}`" for s in extra) + "."]
    (out / "README.md").write_text("\n".join(readme) + "\n", encoding="utf-8")
    missing = unresolved(out)
    if missing:
        raise ValueError(f"{out}: paths its skills read are not in the plugin:\n" + "\n".join(missing))
    return sorted(p.name for p in out.iterdir())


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
    b = sub.add_parser("build-plugin", help="assemble one category as a self-contained plugin")
    b.add_argument("category")
    b.add_argument("out")
    args = parser.parse_args(argv)
    try:
        if args.command == "profile":
            chosen = [c.strip() for c in args.categories.split(",") if c.strip()]
            print(profile(root, Path(args.project).resolve(), chosen, args.mode, args.shared, args.reset,
                          args.dry_run, args.force, records))
            return 0
        if args.command == "build-plugin":
            print("\n".join(build_plugin(root, args.category, Path(args.out).resolve())))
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
