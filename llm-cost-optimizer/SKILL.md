---
name: llm-cost-optimizer
description: Cut model spend in LLM code - prompt caching, cheaper models, batching, trimmed context, output caps - kept only if agent-evals holds. Not for Claude Code (token-efficiency-review). Args - [path]
license: Apache-2.0
---

# LLM cost optimizer

Lowers what an application's agents and LLM features spend on model calls: prompt caching, routing easy steps to a cheaper model, batching offline work, trimming context and tool output, and capping output. **Each change is kept only if `agent-evals` shows quality held.**

`agent-evals` sets cost budgets and `token-efficiency-review` measures your own Claude Code sessions; nothing else lowers what the applications themselves spend.

It follows the audit contract (`${CLAUDE_SKILL_DIR}/../AUDIT-CONTRACT.md`) for modes, ground rules and severity. Run alone it reports first, then asks before changing code (`--fix` changes straight away). Branch prefix: `llm-cost/`.

## Arguments

- A path → the modules in scope (default: every module that calls a model).
- `--diff [base]` → the call sites the change adds or touches.
- `--target PERCENT` → the saving to aim for (default: none; take every saving that keeps quality).
- `--report-only` → the spend table and proposals only.
- `--fix` → apply without asking first.

## Ground rules

- **Quality is the gate.** No change ships without an `agent-evals` run against its baseline that stays within tolerance. A project with no eval suite gets one first through `agent-evals` (at least the deterministic tier and the affected behaviours); without evals this skill only reports.
- **Live evals cost money**: they follow `agent-evals`' approval and cost rules, and never run where the user's rules say no live model runs on this machine. Then the deterministic tier checks what it can (prompt structure, routing logic, caps) and the live comparison is reported as not run. **Without a live run, only structural levers are committed** (prompt order for caching, batching, exact-match response caching); levers that change the model, the prompt's content or the output (routing, trimming, caps) stay as proposals, because a scripted model cannot see quality loss.
- **Prices from configuration or the provider's current price page**, fetched once and cited with its date, never from memory.
- Never log prompt or reply text while measuring: token counts, sizes and timings only.

## Phase 1 – Inventory the call sites

For every model call: the model, the system prompt and fixed context size, the tool definitions sent, the history kept, the output limit, temperature, and how often it runs (per request, per user action, per batch). Take real token counts from `observability`'s GenAI spans or the provider's usage fields when they exist; otherwise estimate from the code (about 4 characters a token) and say so.

## Phase 2 – Rank by spend

A spend table: call site, input and output tokens per call, calls per day, cost per day (input, cached input and output priced separately). Show the top call sites with figures; work down from the biggest.

## Phase 3 – The levers

Apply in this order (cheapest to verify first), each on one call site at a time:

1. **Prompt caching.** Put the stable part first and the variable part last, within the provider's fixed order (Anthropic caches in the order tools, system, messages; changing a tool definition invalidates everything after it). Use the provider's mechanism: Anthropic's automatic caching or `cache_control` breakpoints; automatic prefix caching elsewhere. A timestamp, request id or user name before the fixed part defeats caching: move it after. Check the prefix is above the provider's minimum length. **Price writes and reads separately** (Anthropic: cache writes cost more than base input, 1.25x for the 5-minute TTL and 2x for 1 hour; reads about 0.1x): cache only prefixes reused within the TTL, since a call site that runs less often than once per TTL pays the write premium every time.
2. **Output caps.** A `max_tokens` on every call sized to the longest valid answer, structured output where the reply is parsed, and "answer only" instructions where prose is thrown away.
3. **Trimming.** Send only the tools a step can use; shorten tool results before they reach the model (fields the model needs, capped lists); cap or summarise history; drop duplicated instructions.
4. **Routing.** Send classification, extraction, routing and formatting steps to a smaller model; keep the larger one for reasoning and anything a caller acts on. A cascade (small first, escalate on low confidence or failed validation) where one step mixes both.
5. **Batching.** Work that doesn't need an immediate answer (nightly scoring, report summaries, backfills) goes to the provider's batch API, with idempotent result handling and a timeout per batch.
6. **Response caching.** Exact matches only, on a normalised key built from everything that changes the answer (including the user's permissions), with a bounded size and TTL. Semantic (near-match) caching is a separate lever: only with an eval-gated similarity threshold and a permission-scoped key, since "refund order 123" must never get order 128's answer.

## Phase 4 – Prove each change

After each change, run `agent-evals` against the baseline:
- the deterministic tier always;
- the live tier where approved, with the same cases, runs and budgets.

Keep the change only if the pass rate, agreement rates and decisions stay within the suite's tolerance, and record the saving (tokens and cost per call, before and after). A change that loses quality is reverted and reported with its eval result.

## Phase 5 – Report

The contract's table for findings (Medium: a high-volume call with no caching or output cap, or a large model doing a small model's job; Low: smaller savings), then:
- the spend table, before and after, with the total saving and against `--target`;
- one commit per change, each naming its eval result;
- levers not applied and why (quality lost, not applicable, needs a decision).

Ship as a PR through `pr-review`; `owasp-llm-top10 --diff` runs there as for any LLM code.

**Not for:** Claude Code session spend (`token-efficiency-review`), latency of code that doesn't call models (`perf-review`), or answer quality alone (`agent-evals`).
