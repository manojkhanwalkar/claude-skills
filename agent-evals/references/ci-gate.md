# The eval gate in CI

Two tiers, two places: the deterministic tier runs with the unit tests on every PR; the live tier runs in its own workflow, on a schedule or by hand, never on `pull_request`.

## Contents

- Deterministic tier as tests
- Live tier workflow
- The baseline file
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
- A second test computes **behaviour coverage** from the inventory file (`evals/<agent>/behaviours.json`: behaviour id and source) and the suites' `covers` fields, and fails under the target.
- pytest: `@pytest.mark.parametrize` over the loaded cases, the same shape.
- These are unit tests: they count toward the project's coverage and run in the normal `mvn verify` or `pytest`.

## Live tier workflow

`.github/workflows/agent-evals-live.yml`:

- **Triggers:** `schedule` (for example nightly or weekly) and `workflow_dispatch`. Never `pull_request` or `pull_request_target`: a PR from a fork must never reach the model credentials.
- **Permissions:** `contents: read`; actions pinned to commit SHAs (the user's rules).
- **Secrets:** the model key from the repository's or an environment's secrets, with a required reviewer on the environment if the spend matters. A hard cap: the workflow stops after the suite's cost budget is spent (tracked from token counts and the price table).
- **Steps:** build; run the live suite `--runs` times per case; write `evals/report.json` (case ids, pass or fail, agreement rates, tokens, cost, latency; no prompt or reply text); compare with `evals/baseline.json`; fail on a gate breach; upload the report as an artifact with a short retention.
- Add the workflow to `.github/workflows/artifact-cleanup.yml`'s `workflows:` list where the repository has one.

## The baseline file

`evals/baseline.json`, committed:

```json
{"model":"<model id>","date":"2026-12-05","runs":5,
 "cases":{"advise-high-utilisation":{"pass":true,"agreement":1.0,"tokens_in":1830,"tokens_out":410,"p95_ms":2900},
          "band-review-at":{"pass":true,"agreement":0.8}},
 "suite":{"pass_rate":0.97,"cost_usd":0.42,"p50_ms":1700,"p95_ms":3100}}
```

The gate fails when any of these holds:
- the suite pass rate is under 95%;
- a case that passed on the baseline fails;
- a case's agreement rate is under 1.0, or under its spec-allowed level for a fuzzy boundary;
- the cost, p95 latency or token budget is breached by more than the stated tolerance (for example 10%).

## Rules

- **Re-baselining** (a new model, a new prompt) is its own PR: the old and new reports side by side, every case that changed listed with the reason, reviewed through `pr-review`.
- **Never edit a golden answer or the baseline to turn a red gate green.** That is weakening a check (`fix-ci`). Find out what changed in the agent.
- A flaky live case is a stability finding (a decision that flips), not a reason to drop the case.
- Report the live tier as "not run" whenever it didn't run, never as passed.
