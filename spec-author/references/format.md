# Spec format

One spec per product or service. In a repository: `docs/SPEC.md`. In a Claude Doc: a Spec section or tab of the design doc. The order below is the order of the document.

## Contents

- Template
- Writing a requirement: good and bad
- Rules, questions and decisions
- Ids

## Template

```markdown
# <Product> specification

Status: Draft | Review | Approved · Version 0.3 · 2026-12-04 · Owner: <name>
Checked against: <short sha>, <date>   (written by spec-author --check)

## Scope
What this covers, in 3–6 lines. **Non-goals:** what it deliberately doesn't.

## Glossary
| Term | Meaning |
|---|---|
| Pass threshold | The score at or above which an event is NOT_FRAUD (BR-2) |

## Functional requirements
### Tenancy
**FR-3** The system shall reject every API call from a suspended tenant with 403.
- Acceptance: Given tenant T is suspended, when T calls any /v1 endpoint, then the response is 403 with error code TENANT_SUSPENDED, and no event is stored.
- Status: Confirmed (user, 2026-11-22, D-4) · Priority: Must · Depends on: FR-1

## Non-functional requirements
| Id | Requirement | Target | Measured by | Status |
|---|---|---|---|---|
| NFR-1 | Decision latency | p95 ≤ 100 ms at 50 req/s, warm, excluding OTP waits | k6 arrival-rate test, 10 min | Confirmed |

## Rules
**BR-2** Bands: score ≥ pass threshold → NOT_FRAUD; score < fraud threshold → FRAUD; otherwise REFER. Fraud threshold < pass threshold, both in 0–100 inclusive; a tenant can't go live until both are set (no defaults).

## Open questions
| Id | Question | Owner | Blocks |
|---|---|---|---|
| Q-2 | Is a webhook URL required before go-live? | <name> | FR-31 |

## Decisions
| Id | Date | Decision | Affects |
|---|---|---|---|
| D-4 | 2026-11-22 | Suspended tenants get 403, not 401 | FR-3 |

## Tasks
(spec-author --tasks)
```

## Writing a requirement: good and bad

| Bad | Why | Good |
|---|---|---|
| "The API should be fast." | Vague, untestable, no number | NFR: "p95 ≤ 100 ms at 50 req/s", measured by a named test |
| "Tenants configure thresholds and validations and OTP and a webhook." | Four behaviours in one item | One FR per setting, each with its own acceptance |
| "Thresholds must be set (confirm)." | Inline marker, no status | "FR-4 … Status: Proposed" plus "Q-1: are defaults allowed?" |
| "We originally used polling but switched to webhooks in November." | History, not behaviour | "FR-31 The system shall POST each final decision to the tenant's webhook." plus D-7 in the log |
| "Scores above the threshold pass." | Boundary unstated, threshold undefined | "Score ≥ pass threshold (BR-2) → NOT_FRAUD" |
| "Handle errors appropriately." | No behaviour | One FR per error: input, status code, body, side effects |

**Acceptance criteria** are checks a test can run: Given (state and input), When (the action), Then (observable outcome: response, stored data, emitted event, and what must *not* happen). For a rule, a table of inputs and expected outputs, including each boundary and one value either side.

## Rules, questions and decisions

- A **rule** (`BR-n`) is stated once. Requirements cite it, so a change happens in one place.
- An **open question** (`Q-n`) is never left inline. It names who answers it and which items wait on it. An item blocked by a question can't be Confirmed.
- A **decision** (`D-n`) records why. A requirement states what is true now and cites the decision; when a later decision changes it, the requirement is rewritten, the old decision stays in the log, and nothing in the requirements narrates the change.

## Ids

- Prefixes: `FR-`, `NFR-`, `BR-`, `Q-`, `D-`, `T-`.
- **Permanent once cited** (by code, tests, tasks, tickets, another document). New items take the next free number, even when they sit in an earlier section. Keep an index (an id-ordered list at the end) if readers need to find them.
- **Removed:** a one-line tombstone, "FR-12 Removed 2026-12-04: superseded by FR-31". Never delete the line, and never reuse the number.
- **Draft renumbering:** only while status is Draft and nothing cites the ids, once, before review. Afterwards the ids are frozen.
