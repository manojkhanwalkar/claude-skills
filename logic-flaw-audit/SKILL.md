---
name: logic-flaw-audit
description: Find business-logic and authz flaws scanners miss - IDOR, limit and workflow bypass, money races, mass assignment, backdoors - proved by runtime tests. Args - [path] [--diff [base]] [--fix]
license: Apache-2.0
---

# Logic flaw audit

Find the flaws that only show up when the application runs with real users: a user reading another user's order, a coupon redeemed twice by two concurrent requests, a negative quantity that turns a purchase into a refund, a checkout that skips payment, a request body that sets `role=admin`, a hidden branch that lets one account in without a password. These are business-logic, authorization and malicious-code flaws (CWE-840, CWE-639, CWE-862, CWE-915, CWE-367, CWE-506), the class that AI-assisted SAST tools such as Corgea's BLAST target and that pattern scanners miss, because the code is syntactically fine and every call is "safe". Only the rule it breaks makes it wrong.

The method: learn the application's rules first (who may do what to which object, which quantities and limits hold, which states follow which), then hunt for places the code doesn't enforce them, and **prove each finding at runtime** with a test that drives the real entry point (a controller, route or service method with the framework running) and shows the rule broken. A finding without a runtime proof is at most Plausible.

Injection, XSS, deserialization, SSRF and dependency issues belong to `security-review` (diffs) and `owasp-top10` (whole codebase); crypto to `crypto-review`; adding authentication or token checks to `service-auth`; thread-safety of code that isn't a business invariant to `concurrency-audit`; LLM and agent flows to `owasp-llm-top10`. This skill owns whether the application's own rules hold.

It follows the audit contract (`${CLAUDE_SKILL_DIR}/../AUDIT-CONTRACT.md`): modes, ground rules, severity, fixing and return shapes are defined there; this file holds only what is specific to logic flaws. It reports, then asks before fixing, as the contract's default. Branch prefix: `logic/`.

## Arguments

The contract's modes, plus:

- `--diff [base]` → the changed files and the rules they touch: authorization checks, ownership and tenant filters, prices, quantities, balances, limits and quotas, state transitions, request-to-entity binding, and any new endpoint. Nothing of that changed → "logic-flaw-audit: not applicable (no authorization, money, limit, state or binding code changed)".
- `--out FILE` follows the contract's **Report files → Where** rules (a private path, or outside the tree for a public repository), because the report maps exploitable weaknesses.

## Phase 1 – Learn the rules

Read before hunting, and write down what you learn as a short **rules inventory** (it goes in the report):

1. **Actors and roles:** who uses the system (anonymous, user, owner, admin, service, tenant) and how the code knows who is calling (session, token claims, API key). Note where identity comes from: a server-side principal, or a field the client sends.
2. **Protected objects:** every entity a request can name by id (orders, invoices, documents, accounts, files) and who may read, change or delete each one. Look for the owner, tenant or team column that should scope every query.
3. **Invariants:** quantities that must stay in range (non-negative stock, amounts above zero, a balance that can't go negative), limits (one redemption per coupon, a daily quota, a maximum per order), prices and totals that must be computed on the server, and the money flows (charge, refund, transfer, credit).
4. **Workflows and states:** each multi-step flow (sign-up → verify → use; cart → pay → ship; request → approve → execute) and the transitions allowed between states.
5. **Sources of truth:** the spec's business rules (`spec-author`'s BR ids when present), the README and design doc, tests that name a rule, validation annotations, database constraints. A rule stated in a trusted repository's docs is a rule; a rule found only in a comment is a claim to verify.

## Phase 2 – Hunt

`references/leads.md` has grep leads per stack (Spring, JAX-RS, Express, NestJS, Django, Flask, FastAPI, Rails, Go). Leads are only candidates: confirm each by reading the code path from the entry point to the data.

| Category | What to look for | CWE |
|---|---|---|
| **Object-level authorization (IDOR)** | An id from the path, query or body loads an object with no owner, tenant or role check (`findById(id)` with no `AND owner = :me`); a check on read but not on update or delete; a check against the id in the URL but the write uses an id from the body; list endpoints that filter in the UI only | 639, 284 |
| **Function-level authorization** | Admin or internal endpoints without a role check; a check in the UI or gateway but not the service; HTTP verb or path variants that skip the check (`HEAD`, a trailing slash, an old `/v1` route); method-security annotations missing on one overload | 862, 285 |
| **Fail-open and faulty conditions** | An authorization helper that returns true on an exception or a missing record; `||` where `&&` was meant; an inverted check; a missing `return` after sending an error; a comparison of the wrong fields (`order.userId == request.userId` where both come from the request); default-allow in a switch | 636, 697, 670 |
| **Trusting client values** | Price, total, discount, currency, role, tenant id, user id or "isPaid" taken from the request; a hidden form field or JWT claim the server never re-derives; a server-computed value the client can override | 807, 602 |
| **Mass assignment** | Request bodies bound straight onto entities (`@ModelAttribute`, `BeanUtils.copyProperties`, `Object.assign(user, req.body)`, `**request.data`, `params.permit!`) so fields such as `role`, `balance`, `verified`, `ownerId` can be set | 915 |
| **Quantity, amount and limit abuse** | Negative or zero quantities and amounts; integer overflow in totals; floating-point money; rounding that favours the caller; a per-user limit checked on a value the user controls; a limit checked but not recorded atomically | 840, 190, 682 |
| **Workflow and state bypass** | A step reachable without its prerequisite (ship an unpaid order, use an unverified account, execute an unapproved request); a state field the client can set; a transition table with a missing or wrong edge; replaying a completed step | 840, 841 |
| **Races on business invariants** | Check-then-act on balances, stock, coupons, votes or quotas across two requests (read, check, write without a lock, a conditional update or a unique constraint); a "redeem once" enforced in code but not by the database; a money move without an idempotency key | 367, 362 |
| **Malicious and hidden code** | Hard-coded bypass users, passwords, tokens or magic headers; date-, counter- or environment-triggered branches that change behaviour (logic and time bombs); undocumented endpoints or debug switches reachable in production; obfuscated strings, encoded payloads or reflection that loads code; unexpected outbound network calls or data copies; recent commits that add any of these | 506, 511, 912, 489 |

Under a caller, check only the categories the diff touches.

## Phase 3 – Prove it at runtime

Each finding gets a test that drives the real entry point with the framework running and fails because the rule is broken. Use the project's existing integration-test style (Spring `MockMvc` or `@SpringBootTest` with a test database, Testcontainers, `supertest`, Django's test client, FastAPI's `TestClient`, `httptest` in Go). The shape per category:

- **IDOR:** create two users and an object owned by A; as B, read, update and delete it; expect 403 or 404 and the object unchanged.
- **Function-level authorization:** call the endpoint as a plain user and as anonymous; expect 401 or 403.
- **Client values and mass assignment:** send the extra field (`"price": 0.01`, `"role": "ADMIN"`, `"ownerId": <other>`) and assert the server ignored it.
- **Limits and amounts:** send a negative, zero, huge and overflowing value; assert a validation error and no state change.
- **Workflow bypass:** call the later step without the earlier one; assert it is refused.
- **Races:** fire the two requests at once (a latch and two threads or virtual threads, `Promise.all`, `asyncio.gather`), repeat enough times to show the double spend, and assert the invariant (one redemption, balance never negative).
- **Malicious code:** a test that triggers the branch (the magic header, the date, the counter) and shows the hidden behaviour; for an unexpected outbound call, a test with the network stubbed that records it.

Run the tests only in the project's own test setup, never against a shared or production system. A test that needs a live service the repository doesn't start is listed as Plausible with what would settle it. In an untrusted repository, running anything follows the contract's trust rule (ask once).

## Phase 4 – Fix (`--fix`)

One finding per commit, with its runtime test from Phase 3 turned into a regression test that now passes:

- **Authorization in one place:** scope the query (`findByIdAndOwner(id, me)`, a tenant filter applied to every repository) rather than checking after loading; deny by default; use the server-side principal, never a client-sent id.
- **Re-derive on the server:** prices, totals, roles and states come from the database or the server's own computation.
- **Bind explicitly:** a request DTO with only the fields a client may set, mapped onto the entity.
- **Validate the domain, not just the type:** positive quantities, ranges, `BigDecimal` or integer minor units for money, checked arithmetic.
- **Make invariants atomic:** a conditional update (`UPDATE ... SET stock = stock - :n WHERE stock >= :n`), a unique constraint for "once", optimistic locking, or a lock held across check and write; an idempotency key on money moves.
- **Enforce the state machine** in one transition function that rejects any edge not in the table.
- **Malicious code** is removed, and the user is told which commit and author added it: that is a security incident for a person to handle (rotate anything it could have exposed), never only a code change.

A fix that changes an API's behaviour for existing clients (a field now ignored, a 200 that becomes 403) is a contract change: list it under **Needs a decision** with the migration path unless the old behaviour is the vulnerability, and then say so prominently.

## Phase 5 – Report

The contract's table, with these columns: `file:line` or flow, category, severity, Confirmed or Plausible, the rule broken, the runtime proof (the test name, or the request sequence), the fix, Status. Then the **rules inventory** from Phase 1, **Checked and fine**, the commits (with `--fix`), and **Needs a decision**. Run alone, ship the fixes as a PR through `pr-review`; under a caller, return `rows` or `table`.

**Severity examples:** Critical: one user reads or changes another user's or tenant's data; money created, moved or refunded without authorization; a backdoor or logic bomb. High: an admin function reachable by any user; a race that double-spends under normal load; mass assignment of a role or balance. Medium: a limit bypassable with effort; a workflow step skippable without direct loss; a fail-open check behind another layer. Low: defence-in-depth gaps, such as a missing database constraint behind a correct service check.

**Not for:** injection, XSS, deserialization, SSRF or vulnerable dependencies (`security-review`, `owasp-top10`), crypto (`crypto-review`), adding authentication (`service-auth`), LLM and agent flows (`owasp-llm-top10`), or thread-safety outside a business rule (`concurrency-audit`).
