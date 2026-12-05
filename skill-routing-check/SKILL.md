---
name: skill-routing-check
description: Test that prompts reach the right skill - prompts and near-misses per skill, a routing matrix, overlaps, tighter wording via a PR. Not for format (validate_skills.py). Args - [skill ...] [--diff]
license: Apache-2.0
---

# Skill routing check

Checks that each skill's description sends prompts to that skill and not to its neighbours. It reports misroutes, prompts that trigger nothing and overlapping descriptions, and proposes tighter wording in a reviewed PR.

Many skills come in close pairs (`owasp-top10` and `owasp-llm-top10`, `document` and `documenter`, `pr-review` and `deep-review`, `perf-review` and `resiliency`, `test-gen` and `agent-evals`). `tools/validate_skills.py` checks format only, so nothing else tests whether a prompt reaches the skill it was meant for. Run it after adding or changing a skill.

Branch prefix: `routing/`. It works on the skills repository (a clone the user maintains); elsewhere it stops and says so.

## Arguments

- Skill names → check those skills and their neighbours (default: every skill).
- `--diff [base]` → the skills whose `SKILL.md` changed since `base` (default `origin/<default>`), plus their neighbours.
- `--prompts N` → prompts per skill (default 4: three that should trigger it, one phrased the way a user would type it in a hurry), plus one near-miss per "Not for" line.
- `--report-only` → the matrix and proposals only; no edits, no PR.

**Neighbours** of a skill: every skill its description or body names in a "Not for" line, every skill whose "Not for" line names it, and every skill sharing two or more trigger words with it (Phase 1).

## Phase 1 – Read the descriptions

For every skill, read the frontmatter `description`: its trigger phrases ("Use for", "Use when", the quoted asks), its "Not for X (skill)" clauses, and its `Args` part. Build:

- a **neighbour list** per skill (above);
- a **trigger-word table**: content words in each description (drop stop words and the shared words every description uses: skill, code, args, fix, review), and the skills that share each;
- **one-way pointers**: a "Not for X (skill-b)" in skill-a whose skill-b does not point back to skill-a in its own description. One-way pointers are where misroutes usually start.

## Phase 2 – The prompt set

Read `tools/routing-prompts.yaml` if it exists and reuse it; add prompts only for new skills or new "Not for" lines. Each entry: `prompt`, `expect` (a skill name, or `none` for a prompt no skill should take), `kind` (`hit` or `near-miss`), and `source` (the description phrase or "Not for" line it tests). Write prompts the way a user types them, never by copying the description's own words (a copied phrase tests string matching, not routing). Prompts are synthetic: no private project names, people or data.

## Phase 3 – Run them

Routing is the model's choice from the skill listing, so each prompt runs in a fresh, non-interactive, locked-down Claude Code session, and only its **first tool call of any kind** is recorded (a Skill call names the pick; any other first call, or none, counts as no skill). Each session:

- loads the **working tree's** descriptions, not an older install: the clone itself when it is the user's skills folder, otherwise `--plugin-dir <clone>`; check the session's listing shows the edited text, and record which source was used;
- runs from an empty scratch directory with only the Skill tool available, no MCP or connector tools, no saved session, a spend cap, and no prompts for permission;
- gets the prompt on **stdin from a file**, never inside a shell string, so backticks or `$(...)` in a prompt are never run:

```bash
cd "$SCRATCH_EMPTY_DIR" && claude -p --max-turns 1 --output-format stream-json --verbose \
  --tools Skill --strict-mcp-config --permission-mode dontAsk \
  --no-session-persistence --max-budget-usd 0.05 < "$PROMPT_FILE"
```

Read the first tool call from the stream. The user's global `CLAUDE.md` and memory still load and can bias the pick: say so in the matrix, with the setup used. Before the first run, state the number of sessions and an estimated token cost and **ask the user**; a full run is a few hundred short sessions. Run sessions one at a time or a few in parallel, never more than the agent-concurrency convention allows. Record the model the sessions ran on: routing can differ between models, so a matrix is valid for that model only.

## Phase 4 – The routing matrix

Report:

- **Hit rate per skill**: prompts expecting it that reached it ÷ prompts expecting it. Target 100% on `hit` prompts; any miss is a finding.
- **Misroutes**: expected → picked, with the prompt. A near-miss routed to the skill its "Not for" line excludes is Medium; a `hit` prompt routed elsewhere is Medium; a prompt that triggered nothing when a skill was expected is Low (users can still invoke by name).
- **Overlaps**: pairs with misroutes in either direction, with the shared trigger words.
- **One-way pointers** from Phase 1 (Low).

## Phase 5 – Fix the wording

For each misroute, propose a description edit on the skills involved: a sharper trigger phrase on the intended skill, or a "Not for X (skill)" on the one that took it, or both. Rules:

- **No description gets longer than it was**, and every one stays at 200 characters or less (the skills-repo upkeep convention): trade a weaker phrase for the sharper one.
- Change wording only, never what a skill does.
- Re-run the affected prompts (only those, with the user's same approval) and keep an edit only when it fixes its misroute without breaking another prompt.

Run alone without `--report-only`, ship the edits and the updated prompt set as one PR through `pr-review`, with the README change log row the skills-repo upkeep convention asks for. A CI job may run the stored prompts with `--report-only` on a schedule, with the same locked-down setup, a model key from the repository's secrets and a spend cap; it never runs on `pull_request` from forks. Adding that job is the user's decision (it spends on their key), and the README's privacy section discloses it.

**Not for:** skill format or frontmatter (`tools/validate_skills.py`), Claude Code token spend (`token-efficiency-review`), or changing what a skill does.
