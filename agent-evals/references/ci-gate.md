# The eval gate in CI

Two tiers, two places: the deterministic tier runs with the unit tests on every PR; the live tier runs in its own workflow, on a schedule or by hand, never on `pull_request`.

## Contents

- Deterministic tier as tests
- Live tier workflow
- The baseline file
- The gate
- Rules

## Deterministic tier as tests

JUnit 5, one parameterised test over the suite:

```java
@ParameterizedTest(name = "{0}")
@MethodSource("goldenCases")          // reads src/test/resources/evals/<agent>/*.jsonl
void behavesAsSpecified(String id, GoldenCase c) {
    var fake = ScriptedModel.from(c.fake());           // fails the test if the agent asks for more replies than scripted
    var agent = AgentUnderTest.with(fake, c.context()); // the production wiring, with the model seam swapped
    var run = agent.ask(c.turns());                     // returns the parsed answer plus the recorded trace
    Expectations.check(c.expect(), run);                // facts, band, score, schema, tools, source, budget
}
```

- The scripted model fails the test when it runs out of replies, so a regression that adds a model call shows up.
- A second test computes **behaviour coverage** from `src/test/resources/evals/<agent>/behaviours.json` (behaviour id, source, description) and the cases' `covers` ids, and fails under the target.
- pytest: `@pytest.mark.parametrize` over the loaded cases, the same shape.
- These are unit tests: they count toward the project's coverage and run in the normal `mvn verify` or `pytest`.

## Live tier workflow

`.github/workflows/agent-evals-live.yml`:

- **Triggers:** `schedule` (for example nightly or weekly) and `workflow_dispatch`. Never `pull_request` or `pull_request_target`: a PR from a fork must never reach the model credentials.
- **Permissions:** `contents: read`; actions pinned to commit SHAs (the user's rules).
- **Secrets:** the model key as an **environment** secret whose deployment-branch rule allows only the default branch (so `workflow_dispatch` on another branch can't read it), with required reviewers on the environment when the spend matters. Set a spend limit at the provider too.
- **Caps that fail closed:** `timeout-minutes` on the job; a maximum number of model calls and of input and output tokens per run; and the cost cap from token counts and the price table. A model with no price entry stops the run before the first call; it never runs with cost "unknown".
- **Steps:** build; run the live suite `--runs` times per case; write `evals/<agent>/report.json` (case ids, pass or fail, agreement rates, tokens, cost, latency; no prompt or reply text); compare with `evals/<agent>/baseline.json`; fail on a gate breach; upload the report as an artifact with a short retention.
- Add the workflow to `.github/workflows/artifact-cleanup.yml`'s `workflows:` list where the repository has one.

## The baseline file

`evals/<agent>/baseline.json` (live results, outside the test classpath), committed; the live report goes to `evals/<agent>/report.json`, and `prices.json` (shared by every agent) to `evals/prices.json`:

```json
{"model":"<model id>","date":"2026-12-05","runs":5,
 "cases":{"advise-high-utilisation":{"pass":true,"agreement":1.0,"tokens_in":1830,"tokens_out":410,"p95_ms":2900},
          "band-review-at":{"pass":true,"agreement":1.0}},
 "suite":{"pass_rate":0.97,"cost_usd":0.42,"p50_ms":1700,"p95_ms":3100}}
```

## The gate

**Definitions** (one way, so every run computes the same answer):
- a **run** is one execution of a case; a case runs `--runs` times;
- a case **passes** when its modal answer (the decision, band or tool trace most runs gave) passes every check, **and** its agreement rate (runs giving the modal answer ÷ runs) meets the threshold: 1.0, or the spec's allowance for a fuzzy boundary case;
- the **pass rate** is passing cases ÷ cases (not runs);
- **budgets** are checked against `budget.json` plus its stated tolerance; the baseline is used only for "passed before, fails now".

The gate fails when any of these holds:
- the suite pass rate is under 95%;
- a case that passed on the baseline fails;
- a case's agreement rate is under its threshold, even when the suite pass rate holds;
- the cost, p95 latency or token budget in `budget.json` is breached by more than its tolerance (for example 10%).

## Rules

- **Re-baselining** (a new model, a new prompt) is its own PR: the old and new reports side by side, every case that changed listed with the reason, reviewed through `pr-review`.
- **Never edit a golden answer or the baseline to turn a red gate green.** That is weakening a check (`fix-ci`). Find out what changed in the agent.
- A flaky live case is a stability finding (a decision that flips), not a reason to drop the case.
- Report the live tier as "not run" whenever it didn't run, never as passed.
