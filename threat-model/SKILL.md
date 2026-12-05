---
name: threat-model
description: Threat-model a design before code - trust boundaries, data flows, STRIDE and agent threats, each risk a spec NFR. Not for code (owasp-top10). Args - [spec] [--update] [--diff] [--out FILE]
license: Apache-2.0
---

# Threat model

Finds security risks in a **design**, before the code exists, and turns each accepted risk into a numbered, testable NFR in the spec. The audit skills (`owasp-top10`, `owasp-llm-top10`, `compliance-check`) can then check the code against those NFRs later.

The gaps that cost the most to fix (no user authentication, no service-to-service authentication, plaintext traffic between services) are design gaps. Code audits find them only after the code is written around them; a threat model finds them while they are still a line in a spec.

It follows the audit contract (`${CLAUDE_SKILL_DIR}/../AUDIT-CONTRACT.md`) for ground rules and severity, and its **Report files** rules for where the threat table goes (Phase 5): a table of Open threats maps exploitable weaknesses. It writes a document and spec items, not code. Branch prefix: `threat-model/`.

## Arguments

- A spec path, doc link or system diagram → the design to model (default: the spec and diagram named in the project memory or `CLAUDE.md`; none found → ask).
- `--update` → re-run against a changed spec or design and touch only the threats whose elements or flows changed; keep every threat id.
- `--diff [base]` → the design changes implied by a code diff (new services, endpoints, queues, external calls, data stores, model or tool calls); `--update` on those elements only.
- `--out FILE` → where the threat table goes (default: Phase 5's path for the repository's visibility).

## Phase 1 – Model the system

Read the spec (in `spec-author`'s format when there is one), the system diagram, `README*`, `CLAUDE.md` and the deployment files (Compose, Helm, IaC) for what the design leaves out. List:

1. **Elements**: components (services, agents, front ends, jobs), data stores, queues, external actors (users, admins, partners, LLM providers, cloud services).
2. **Flows**: each call between them, with the protocol (HTTP, gRPC, A2A, MCP, queue, file) and the direction.
3. **Trust boundaries**: browser to server, service to service, agent to agent (A2A), agent to tool (MCP), app to LLM provider, app to cloud, tenant to tenant, admin to user.
4. **Data on each flow**: PII, credentials and tokens, payment or financial data, model prompts and outputs, other users' data.
5. **Existing controls** the design states (authentication, TLS, encryption at rest, rate limits, validation). A control the design does not state is absent until the code shows it.

A fact the design does not give (does this flow cross the internet? who can call this admin endpoint?) is an open question for the user, not an assumption.

## Phase 2 – Find threats

For each element and each flow that crosses a boundary, apply **STRIDE**:

| Letter | Threat | Typical question |
|---|---|---|
| S | Spoofing | Can a caller claim to be another user, service or agent? |
| T | Tampering | Can data be changed in transit, in a queue, or at rest? |
| R | Repudiation | Can an actor deny an action because nothing recorded it? |
| I | Information disclosure | Can data reach someone it shouldn't: logs, errors, other tenants, the model provider? |
| D | Denial of service | Can one caller exhaust a shared resource: threads, tokens, quota, budget? |
| E | Elevation of privilege | Can a caller reach a function or data beyond its role? |

For **agents and LLM features**, also check:
- prompt injection carried across A2A hops, tool results and retrieved documents;
- tool misuse and excessive agency (a tool that can do more than the task needs; no human approval on consequential actions);
- PII or secrets reaching the model or its logs;
- unsafe handling of model output (executed, rendered as HTML, used in a query);
- a user's token passed through to a tool or downstream agent instead of a scoped one;
- runaway cost (unbounded loops, retries, or context growth).

For every flow or store whose data must stay secret or authentic past about 2030, add a **harvest now, decrypt later** threat when its key exchange, key wrapping or signatures are quantum-vulnerable (RSA, DH, ECDH, ECDSA, EdDSA). Its owner skill is `crypto-review --pqc`, and its NFR names the post-quantum algorithm (for example hybrid `X25519MLKEM768` on that hop).

Keep threats the design already mitigates as **Mitigated** rows naming the control, so removing that control later reopens them.

## Phase 3 – Rate and assign

Rate each threat by **likelihood** (low, medium, high: who can reach it, how hard it is) and **impact** (low, medium, high: what it exposes or breaks), and map the pair to the contract's severity:

| Impact \ Likelihood | High | Medium | Low |
|---|---|---|---|
| **High** | Critical | High | Medium |
| **Medium** | High | Medium | Low |
| **Low** | Medium | Low | Low |

Impact sets a floor: a threat whose impact the contract's scale calls Critical on its own (data exposed across users or tenants, money lost, code run by an attacker) is at least **High** whatever its likelihood.

Give each threat:
- a **mitigation** that a test can prove (not "be careful");
- an **owner skill** that will build or check it: `service-auth` (authentication and authorization), `crypto-review` (primitives, and post-quantum migration with `--pqc`), `resiliency` (limits, timeouts), `compliance-check` (PII, PCI, audit trails), `owasp-llm-top10` (agent risks), `observability` (audit and tracing), or plain code;
- a status: Open, Accepted (the user accepts the risk, with a reason), Mitigated (the control or test that does it), or Retired (its element or flow no longer exists).

Only the user accepts a risk. A Critical, High or Medium threat stays Open until it has a mitigation or the user's acceptance.

## Phase 4 – Write the NFRs

For each threat that needs a mitigation, write a numbered NFR with a Given/When/Then acceptance criterion into the spec through `spec-author` (its id rules: never renumber a cited id; new items are Proposed until the user confirms). Example: *NFR-31: a call to the ledger service without a valid service token is refused. Given no token, when the scoring service calls `POST /entries`, then the response is 401 and nothing is written.* Link the NFR id from the threat row.

## Phase 5 – Report

Decide where the threat table goes first, as the contract's **Report files** say (`gh repo view --json visibility`; a failure, a fork or another host counts as public):

- **Private:** `docs/threat-model.md`, committed in the PR.
- **Public or unknown:** the full table outside the tree, at `~/.claude/security-reports/<repo>/THREAT-MODEL.md`. Commit only `docs/threat-model.md` with the diagram and the Mitigated and Retired rows, plus the NFRs, worded as requirements ("calls to the ledger service carry a service token"), never as a description of a current gap. Open and Accepted threats never go in a public commit, PR text or issue.

Write it with `Commit:` and the date at the top:

1. A data-flow diagram in Mermaid: elements, flows labelled with protocol and data, trust boundaries as subgraphs.
2. The threat table: ID (`TM-<n>`, never reused), element or flow, STRIDE letter or agent category, likelihood, impact, severity, mitigation, owner skill, NFR id, status.
3. Open questions, each with who can answer it.

`--update` keeps every existing row and id, marks removed elements' threats Retired, and adds new ones after the last id.

Run alone, ship the committed part and the spec changes as a PR through `pr-review`. Then recommend the owner skills in order of severity.

**Not for:** auditing existing code (`owasp-top10`, `owasp-llm-top10`), or legal and regulatory review (`digital-regulation-check`).
