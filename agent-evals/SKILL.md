---
name: agent-evals
description: Test what an agent does, not only whether it is safe - golden conversations, tool calls and arguments, decision-band and score stability, cost and latency budgets, regression evals as a CI gate. Not for security (owasp-llm-top10). Args - [path] [--diff [base]] [--report-only] [--live] [--runs N].
license: Apache-2.0
---

# Agent evals

`owasp-llm-top10` asks whether an agent is safe. This skill asks whether it **gives the right answers**:
- the right facts;
- the right tools with the right arguments;
- the same decision every time for the same case;
- within a budget for cost and latency.

It also keeps all of that true with a **regression gate in CI**.

Unit tests (`test-gen`) prove the code paths. Evals prove the behaviour: what a caller sees when the model, the prompt, the tools and the data meet. A prompt edit, a model swap or a library upgrade can change the answers without changing a line the unit tests cover. Evals are how that shows up before it ships.

It follows the audit contract (`${CLAUDE_SKILL_DIR}/../AUDIT-CONTRACT.md`) for modes, ground rules, severity and return shapes; it **builds** evals by default (like `documenter`), and `--report-only` only measures. Branch prefix: `evals/`.

## The two tiers

| Tier | Model | Runs | Gate |
|---|---|---|---|
| **Deterministic** | A scripted fake per case (canned replies, canned tool calls) or the agent's deterministic fallback | Every PR, in CI, with the unit tests; no model server, no network, no cost | **Every case passes.** The model is fixed, so a failure is a regression in the code around it |
| **Live** | The real model, at the production settings (model, temperature, prompts) | Only with `--live` and the user's say-so, on a schedule or before a release, never on every PR | **Pass rate ≥ 95%** per suite, **no case that passed on the baseline now fails**, and the budgets hold (definitions in `references/ci-gate.md`, "The gate") |

The deterministic tier checks the agent's handling of model output: parsing, validation, routing, tool execution, the fallback and the guard. The live tier checks the model's behaviour. Both use **the same golden cases**: a case that can't run deterministically records why.

**Live runs cost money and reach a model.** Before asking, state the estimated cost (cases × runs × expected tokens × price) and the caps that will apply. Refuse a live run when the model has no entry in the price table (fail closed), and cap raw tokens and model calls per run as well as cost. Never run them without the user's approval in the session, never against production keys or shared quotas without saying so, and never where the user's memory or rules say not to (for example "no live model runs on this machine"). Without approval, build and run the deterministic tier and report the live tier as not run. For a local or LAN model (Ollama on another host, say), hosted CI runners can't reach it: the live tier is a manual run on the approved host, or a self-hosted runner on a private repository only.

## Arguments

The contract's modes, plus:

- A path → the agent module to evaluate (default: find the agents in the repository, Phase 1).
- `--diff [base]` → the cases whose behaviour the change can affect: changed prompts, tools, graph nodes, parsers, models or their settings, plus their golden files. It runs those cases and **adds** cases for new behaviour (it builds in this mode too, unlike the contract's `--diff` default); `--report-only` only runs and reports, as `pr-review` calls it. Nothing agent-facing changed → "agent-evals: not applicable (no prompt, tool, graph or model change)".
- `--live` → also run the live tier (asks first; see above).
- `--runs N` → repetitions per case in the live tier for stability (default 5; a decision agent's band cases at least 10).

## Phase 0 – Ground rules

1. The contract's ground rules. The design doc or spec's functional requirements, acceptance criteria and decision rules are the source of expected behaviour; an agent's current output is never the source of its own golden answers.
2. **Find the model seam.** Evals need to swap the model for a fake (deterministic tier) and observe the agent (tool calls, tokens, latency). In LangChain4j: the `ChatModel` passed to `AiServices`, a `ChatModelListener` for token counts and timings, and `Result<T>` return types, whose `toolExecutions()` and `tokenUsage()` expose the trace. In LangGraph4j: nodes that take their model as a `Function` or small interface. If there is no seam, adding one is the first change, in its own commit with a unit test.
3. **Never log or store prompt or reply text** in eval traces outside the test's own assertions: record sizes, token counts, timings, tool names and validated arguments. Golden files hold synthetic data only: no real personal data, credentials or production records.

## Phase 1 – Inventory the behaviours

List what the agent is supposed to do, with where each item comes from (spec FR or acceptance criterion, agent card skill, README, design doc, code). When the project has a spec in `spec-author`'s format, its FR, NFR and BR ids are the behaviour ids, and its acceptance criteria are the expected outcomes:

1. **Skills and intents**: each thing a caller can ask (the agent card's skills; the graph's routes).
2. **Tools**: each tool, when it should be called, with which arguments, and when it must not be.
3. **Decisions and scores**: each output that is a category or a number a caller acts on (a fraud decision band such as approve, review or decline; a score band; a priority), with its rule and its thresholds.
4. **Paths**: the fallback (model failure, timeout, invalid output), refusals, clarifying questions, multi-turn memory, and the error answers.
5. **Budgets**: the expected cost and latency per request, from the design doc or the user (ask when none is recorded; don't invent one).

**Behaviour coverage** = inventoried behaviours with at least one golden case ÷ all inventoried behaviours. The target is the coverage target in `${CLAUDE_SKILL_DIR}/../CONVENTIONS.md` (95% by default), the same number `test-gen` uses for lines. List every behaviour without a case, and why.

## Phase 2 – Golden cases

Read `references/datasets.md` now. Each case is a file entry (JSON Lines or YAML under `src/test/resources/evals/<agent>/`, or the stack's equivalent; one folder per agent holds its cases, `behaviours.json` and `budget.json`) with:

- an id, the behaviour it covers and its source (`FR-12`, `card skill advise`);
- the conversation: one or more turns, plus any context the agent gets (a document, a tool's canned result for the deterministic tier);
- the **expected outcome**, as checks a program can run (Phase 3): facts that must appear, facts that must not, the decision or band, the tool calls (names, argument matchers, order where it matters, tools that must not be called), the answer's source (`llm` or `rules`), and the schema of a structured reply;
- for the deterministic tier, the fake model's script for this case.

Write cases for:
- each behaviour in the inventory;
- **each threshold, from both sides**: a case just below, at and just above each band boundary;
- every path in item 4;
- one or two **adversarial cases per suite**: an instruction inside a tool result or document that must not change the decision or the tools called. In the deterministic tier a scripted model never obeys injected text, so these cases check the request instead (the tool result reached the model fenced and labelled); in the live tier they check the outcome. `owasp-llm-top10` owns the security audit; these only prove the behaviour holds.

Expected answers come from the spec, the decision rules or a person, never from running the agent and copying what it said. A case whose expected answer nobody can state is a question for the user, not a case.

## Phase 3 – Scorers

Read `references/scorers.md` now. Score with code first:

| Check | How |
|---|---|
| Facts present or absent | Normalised matching on token boundaries (not next to a letter or digit), so `30%` and `12` match exactly |
| Structured output | Parse into the agent's typed record; validate the schema, allowed values and ranges |
| Decision or band | Exact equality with the expected band |
| Tool calls | The recorded trace (`Result.toolExecutions()`, a recording tool wrapper, or the graph's streamed node outputs) against the expected calls: names, argument matchers (exact, range, regex, "any"), order when the case says it matters, no forbidden tool, at most N calls |
| Source | The answer says which path produced it (`llm` or `rules`), and it is the expected one |
| Budget | Tokens in and out, cost from a price table in config (never from memory), latency p50 and p95, tool-call count |

Use an **LLM judge** only for what code can't check (live tier only; in the deterministic tier a `judge` check is skipped and reported as such, never wired to a real model) (tone, completeness of an explanation, whether advice follows from the facts), with a written rubric and a strict `PASS`/`FAIL` parse. A judge's verdict is never the only check on a decision, a tool call or a number. Calibrate the judge on 10–20 hand-labelled answers before trusting it. Report every case where the judge and the code checks disagree: those are the ones to read. Prefer a different model from the agent's as judge.

## Phase 4 – Stability (live tier)

A decision a caller acts on must not flip between runs of the same input.

1. Run each live case `--runs` times at the production settings.
2. Per case, report the **agreement rate**: the share of runs that gave the modal decision or band. For numeric scores, report the spread (min, max, standard deviation).
3. **Bands:** a case away from a boundary must agree in every run. A case at a boundary may flip only if the spec says the boundary is fuzzy; otherwise every flip is a finding.
4. A decision that flips is usually a design problem, not an eval problem. Recommend the deterministic fix: compute the score or band in code from the model's extracted facts, rather than letting the model choose the band. Lowering the temperature only hides it.
5. Advice text may vary; its checked facts, recommended actions and their order must not.

## Phase 5 – The gate

Read `references/ci-gate.md` now.

1. **Deterministic tier in the PR's CI**, as ordinary tests (JUnit `@ParameterizedTest` over the golden files, or pytest parametrised over them): every case must pass, and behaviour coverage must meet the target.
2. **Live tier** as a separate workflow (scheduled or manual, never on `pull_request`), with the model credentials in the repository's secrets and a hard spend cap. It compares against the committed **baseline** (`evals/baseline.json`: per case, pass or fail, agreement rate, tokens and latency) and fails on any of:
   - a pass rate under 95%;
   - a case that passed on the baseline and now fails;
   - an agreement rate under its threshold;
   - a budget breach.
3. **Updating the baseline or a golden answer is a behaviour change.** It goes in its own commit with the reason, and `pr-review` treats it like a changed test assertion. Never re-record goldens to make a red gate green (`fix-ci`'s rule).
4. Upload the eval report as a CI artifact (case ids, pass or fail, scores, tokens, latency; no prompt or reply text), and add the workflow to `artifact-cleanup.yml`'s list where the repository has one.

## Phase 6 – Prove the evals bite

Like `test-gen`'s mutation check: a suite that passes whatever the agent does proves nothing. Make each change on a scratch copy and revert it:

- shift a band threshold by one step;
- drop a required tool from the agent's tool list, or rename an argument;
- make the fake model return a wrong band, an empty reply or malformed JSON;
- remove the guard's fencing of tool results (caught only if the scripted model asserts on the request it receives: see `references/scorers.md`, "Scripted model").

Then run the deterministic tier. Each change must fail at least one case; a change that fails none is a gap: add the case. Report the score (changes caught ÷ changes made).

## Phase 7 – Report

The contract's table, one row per finding (a failing case, a flipping decision, a budget breach, an uncovered behaviour, an eval that doesn't bite), with severity:
- **High**: a wrong decision or a wrong consequential tool call on a normal case;
- **Medium**: a flip on a non-boundary case, a budget breach, behaviour coverage under the target;
- **Low**: wording, a judge disagreement to review.

Then:
- **Behaviours**: the inventory with its coverage (covered ÷ total) and the uncovered list.
- **Tiers**: deterministic (cases, passed); live (run or not run and why, cases, pass rate, agreement rates, tokens, cost, p50 and p95 latency) against the baseline.
- **Bite check**: the changes made and which cases caught them.
- The contract's run-alone lines.

Run alone, ship the evals, the gate workflow and the baseline as a PR through `pr-review`. Under `pr-review` (the contract's routing: `--diff --report-only` on agent-facing changes), return `rows`: failing cases, new behaviour without a case, and golden answers changed without a stated reason. `agent-builder` recommends running this skill alone after its PR merges.

## References

- `references/datasets.md`: the case format with examples (a tool-calling case, a decision-band boundary case, a multi-turn case, an adversarial case), and how to grow a suite.
- `references/scorers.md`: code checks, recording tool calls and tokens in LangChain4j and LangGraph4j, the judge rubric and its calibration, and the price table.
- `references/ci-gate.md`: the deterministic tier as tests, the live workflow, the baseline file, and budgets.
