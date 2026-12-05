# Checking code against the spec

`--check` treats the spec and the code as two sources of truth and reports where they differ, as `port-parity` does for a port and its source. The spec doesn't win automatically: drift is reported, and the user decides which side changes. Severity follows SKILL.md Phase 6 step 4.

## Contents

- Mapping items to code and tests
- Status rules
- The reverse check
- Tagging tests with ids
- Scope and baseline

## Mapping items to code and tests

For each FR, NFR and BR:

1. **Find the implementation.** Search by id first (comments, test names, tags); then by the item's nouns and verbs (endpoint paths, error codes, state names, config keys, rule constants). Read the code you find; a name match is a lead, not evidence.
2. **Find the tests** that check its acceptance criterion: a test that exercises the behaviour and asserts the outcome the criterion names. A test that only runs the code path, or asserts something else, doesn't count.
3. **Compare** the code's behaviour with the criterion and with any `BR-n` it cites: values, boundaries (inclusive or exclusive), status codes, side effects, what must not happen.

Read files over about 300 lines by range after a grep. On a large codebase, up to about 3 parallel Explore agents may locate candidates per section of the spec; confirm each mapping by reading the code.

## Status rules

| Status | When |
|---|---|
| Implemented and tested | The code meets the criterion, and a test asserts it that is enabled and passed in the latest CI run (or the local run of the changed modules). A disabled, skipped or failing test makes it "Implemented, untested", with the reason |
| Implemented, untested | The code meets it; no test asserts it |
| Partial | Some of the criterion is met (one error case missing, a boundary off) |
| Divergent | The code does something the criterion contradicts: cite the spec line and `file:line` |
| Missing | No code implements it |
| Not checkable here | An NFR needing a load test, production data or a manual step; say how to measure it |


## The reverse check

List what the code does that no item specifies:
- public endpoints, events and CLI commands;
- states and transitions;
- error codes;
- config keys;
- agent tools and skills (the agent card);
- scheduled jobs.

For each, ask the user whether it's a missing requirement (add a Proposed FR) or unwanted code (a task to remove it). Generated, test-only and framework code is out of scope.

## Tagging tests with ids

Recommend the stack's way, so the next check is mechanical:
- JUnit 5: `@Tag("FR-12")` or `@DisplayName("FR-12 suspended tenant gets 403")`;
- pytest: `@pytest.mark.spec("FR-12")` (registered in `pytest.ini`) or `test_fr12_…`;
- Jest: `test("FR-12 …")`.

`agent-evals` cases cite FR, NFR and BR ids in their `covers` field, exactly or with a `.<case>` suffix (`FR-7.bands` counts toward `FR-7`), so a behaviour checked by a passing eval case counts as tested.

## Scope and baseline

- `--check <path>` limits the code side to that module. The spec side is still the whole spec; items outside the module are "not in scope".
- With `--fix`, after a full (unscoped, non-`--diff`) check, write `Checked against: <full sha> (<date>)` in the spec's header through its normal edit path. The next check can then start with the code changed since that commit (`git diff --name-only <sha>..HEAD`) and the spec items changed since that date, and re-run the rest less often.
