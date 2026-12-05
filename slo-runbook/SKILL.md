---
name: slo-runbook
description: Turn NFRs into SLOs, burn-rate alerts and runbooks, with a fault drill that proves each alert fires. Not for adding telemetry (observability). Args - [spec] [path] [--drill] [--report-only]
license: Apache-2.0
---

# SLOs and runbooks

Turns the spec's NFRs into SLOs with error budgets, multi-window burn-rate alerts on `observability`'s metrics, and a runbook for each alert. A fault drill on the `e2e-harness` stack shows that each alert fires and its runbook leads to the cause.

Latency and availability NFRs mean nothing until something measures them. Once `observability` emits metrics, this is the step that turns them into alerts someone can act on.

Branch prefix: `slo/`. It writes configuration and docs, and ships as a PR through `pr-review`.

## Arguments

- A spec path or doc link → the NFRs (default: the spec named in the project memory or `CLAUDE.md`; none → ask).
- A path → the services in scope (default: all).
- `--services LIST` → only these services.
- `--drill` → run the fault drill (Phase 6) on the local stack.
- `--report-only` → the SLO plan and gaps only; no files.

## Phase 1 – The NFRs

Read the NFRs (in `spec-author`'s format when there is one) and keep those about availability, latency, freshness, correctness and cost. For each, note the number, the window and who it is promised to. **An NFR with no number is a finding** and an open question for the user, never a number you pick; propose one from current measurements if they exist, as Proposed.

## Phase 2 – SLIs and SLOs

For each kept NFR:

- an **SLI** as a ratio of good events to valid events, from metrics `observability` already emits (`http.server.request.duration` buckets for latency, status classes for availability, a freshness gauge for data age). A missing metric goes back to `observability` as a gap, not a new ad-hoc metric here.
- an **SLO**: target, window (28 or 30 days rolling by default) and the error budget it implies.

Write them as the project's format: OpenSLO YAML, or Prometheus recording rules (Sloth or Pyrra specs when the project uses them), or the cloud provider's SLO resources in IaC. Exclude health checks and synthetic traffic from the SLI.

## Phase 3 – Alerts

Multi-window, multi-burn-rate alerts per SLO (the Google SRE workbook's defaults, adjusted to the window):

| Burn rate | Long window | Short window | Budget spent | Action |
|---|---|---|---|---|
| 14.4 | 1 h | 5 min | 2% | page |
| 6 | 6 h | 30 min | 5% | page |
| 1 | 3 days | 6 h | 10% | ticket |

Each alert has a severity, a route (from the project's on-call config, or ask), and a link to its runbook. No alerts on causes (CPU, memory, pod restarts) unless an NFR calls for them; dashboards show causes, alerts page on symptoms.

## Phase 4 – Agents

For agents and LLM features, also:
- tool-call success rate and model-provider error rate as SLIs;
- latency SLOs per agent step where the NFRs give one;
- a cost-per-request budget from the NFRs or `agent-evals`' budgets, fed by `llm-cost-optimizer`'s figures, alerted as a ticket, not a page.

## Phase 5 – Runbooks

One page per alert in `docs/runbooks/<alert>.md`: what it means for users, the dashboard and trace query to open first, the likely causes in order, how to mitigate each (with the exact command or setting), when and to whom to escalate, and how to confirm recovery. No secrets or customer data in runbooks.

## Phase 6 – Drill (`--drill`)

On the `e2e-harness` stack (never a shared or production environment; ask before anything outside the local stack), for each alert:

1. inject the fault: added latency (a proxy such as Toxiproxy), injected errors, or a stopped dependency. Pin any image by digest, and ask before pulling an image or adding a tool the project doesn't already use;
2. drive traffic until the burn rate crosses the threshold (use shortened windows in the drill's copy of the rules, recorded as such);
3. confirm the alert fires, routes to the drill receiver, and its runbook's first steps find the injected cause;
4. remove the fault and confirm the alert resolves.

Report each alert as fired, did not fire (High: an alert that cannot fire protects nothing), or not drilled and why.

## Phase 7 – Report

SLO definitions, alert rules, runbooks, drill results, and the NFRs updated through `spec-author` with links to their SLOs. The contract's severity scale (`${CLAUDE_SKILL_DIR}/../AUDIT-CONTRACT.md`) for gaps: High for an alert that did not fire, Medium for an NFR with no number or no SLI, Low for missing runbook detail.

**Not for:** adding traces, metrics or logs (`observability`), retries and timeouts (`resiliency`), or performance tuning (`perf-review`).
