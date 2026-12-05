# Lint checks

Each check: what it finds, how to detect it, and the fix. Read the whole spec once before checking; several checks need the full picture (contradictions, missing rules).

## Contents

- Draft leftovers
- Numbering
- Testability
- Status
- Missing rules
- Contradictions
- Stale text
- Decision record, not spec
- Completeness

## Draft leftovers

- **Detect:** `TODO`, `TBD`, `FIXME`, `XXX`, `??`, `(confirm)`, `(check)`, `(?)`; lines that aren't sentences or list items of the spec (stray "- yes", "- no this…", "Another option:"); pasted chat or prompts; placeholders (`<name>`, "lorem"); duplicate headings. In a Claude Doc, also unaccepted suggestions and open comment threads (the docs connector lists them): count them and say whose they are.
- **Fix:** delete fragments whose meaning is captured elsewhere; turn a fragment that carries a decision into a `D-n` or `Q-n`; never accept or reject someone's suggestion on their behalf.

## Numbering

- **Detect:** run `scripts/spec_ids.py` (SKILL.md, Phase 3), with the spec's own id pattern if it declares one, then read each reported id in context: a stated order, a tombstone or a deliberate exclusion settles it. Report duplicates, ids cited but never defined, gaps without a tombstone, items without an id, and ids out of numeric order inside a section (any status: a stated reason, such as an execution order, makes the order intentional).
- **Fix:** while the one Draft renumbering is still allowed (`format.md`, "Ids": Draft or no status, no `Renumbered:` line, an empty citation search), renumber, updating every reference. Otherwise move the text into id order or add an id index; add tombstones for gaps and new ids for unnumbered items. Never renumber a cited id.

## Testability

- **Detect:** an FR or NFR with no acceptance criterion; criteria with no observable outcome ("works correctly"); vague words (fast, quick, easy, intuitive, user-friendly, robust, scalable, secure, appropriate, reasonable, etc., where possible, as needed, and/or); an NFR without number, unit and condition; one item with several "and"-joined behaviours.
- **Fix:** write the Given/When/Then; split bundled items (new ids for the parts, a tombstone or rewrite for the original); give NFRs a number from the user, or a `Q-n` asking for one. Never invent a target.

## Status

- **Detect:** items with no status (waived on a spec whose document-level status and resolved-questions table cover them, SKILL.md Phase 1; the other checks here still run on it); Confirmed with no source; Proposed items that code, tasks or other Confirmed items depend on; a header saying Approved (or Final, which counts as Approved) while Must items are Proposed or blocked by a question with no default.
- **Fix:** mark unstatused items Proposed; ask for sources; fix the header.

## Missing rules

Each concept a requirement relies on must be defined once. Walk every requirement and ask:

- **Thresholds and bands:** is every band produced by a rule? Are boundaries inclusive or exclusive? Are ordering constraints between thresholds stated (fraud below pass)? Are there defaults, or explicitly none?
- **States:** is every state reachable, and does every non-final state have a way out (and a timeout, where waiting is involved)?
- **Inputs:** does every input have validation and an error behaviour (status, code, message, side effects)?
- **Roles and tenancy:** who may do it, and what does everyone else get?
- **Limits:** sizes, rates, retention periods, retries.
- **Fix:** add a `BR-n` (Proposed) with the obvious candidate rule and a `Q-n` to confirm it, or just the `Q-n` when there's no obvious candidate.

## Contradictions

- **Detect:** compare every number, default, code, state name and owner that appears more than once, including in tables, diagrams (their labels), examples and the glossary. Compare FRs with NFRs (an FR requiring a synchronous call vs an NFR latency that rules it out). Compare with the decision log.
- **Fix:** never pick a side. Write a `Q-n` with both versions and their locations; mark the affected items Proposed until it's answered.

## Stale text

- **Detect:** "currently", "for now", "at the moment", "will", "planned", "new" about things already built; version numbers, endpoints, names and libraries the code or a later decision contradicts (with `--check`, the code is evidence); passages a later `D-n` supersedes; dates in the past presented as future.
- **Fix:** rewrite to what is true now and cite the decision; move the history to the log.

## Decision record, not spec

- **Detect:** requirements that narrate ("we decided", "originally", "after discussion", "changed from … to …", "agreed"); sections organised by meeting or date rather than by feature; decisions with no requirement stating their effect.
- **Fix:** for each decision, one `D-n` row, and the requirement it affects rewritten as current behaviour citing it. A document that is wholly a decision record becomes the Decisions section of a new spec written in Phase 2.
- **History in a build spec:** change history that takes a large share of a spec an implementer reads in full (roughly 15% or more) moves to its own change-log file, with a pointer in the header: in a repository, in the PR; in a Claude Doc, proposed as a suggestion (a History tab or doc), never removed directly; for a file outside a repository, in the improved copy. Before moving it, check that names the history says were removed or renamed no longer appear in the body.

## Contracts and deliverables

- **Detect:** list every payload, type, file and resource the spec names (schemas, messages, config files, documents to deliver). Each needs a definition: a schema file, a field list or a section. Compare the deliverables checklist with the body both ways.
- **Fix:** a Proposed definition (the file name and where it lives) with a question, and the checklist item added or removed.

## Build-spec process

- **Detect:** in a spec written for an implementer (phases, checkpoints, working rules), a step with an external side effect (creating a repository, the first push to a remote, enabling a real data source, spending money) without a stop for the user; rules (named sub-rules such as `G1`, working rules) that the spec's own traceability pattern doesn't cover. `spec_ids.py --pattern` lists the latter.
- **Fix:** add the checkpoint; ask whether the uncovered rules should be traced (they may be process rules on purpose).

## Model-judged behaviour

- **Detect:** requirements whose result depends on a model's judgment (ranking by a profile, the quality of advice or explanations, tone), verified only by tests that script the model. Such tests prove the plumbing, not the behaviour.
- **Fix:** name the verification that can fail on the real model: an `agent-evals` suite (golden cases, stability across runs) or a live check with a rubric. If the spec defers it, say where, as a known gap.

## Completeness

- **Detect:** missing scope or non-goals; no error behaviour; a user-facing UI with no accessibility requirement (WCAG 2.2 AA, verified with `ada-compatibility` and axe checks); no NFRs for latency, availability, security, privacy, data retention, observability where they apply; personal, payment or financial data, consent, tracking, AI decisions or EU users mentioned without the requirements those bring.
- **Fix:** `Q-n` per gap. For regulated areas, point to `compliance-check` or `digital-regulation-check` rather than drafting legal requirements.
