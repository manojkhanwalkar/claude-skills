# Scorers

Score with code wherever code can decide; use a judge model only for what it can't. Check every API below against the release you use (`javap` or the sources jar), as `agent-builder` Section 1 says.

## Contents

- Code checks
- Recording tool calls, tokens and latency
- The LLM judge
- Price table and budgets

## Code checks

- **Facts present or absent:** lower-case, collapse whitespace, normalise numbers ("30 %", "30%", "thirty percent" only if the case lists the forms), then match whole words. A substring match passes "12" inside "120".
- **Structured output:** parse the reply into the agent's own typed record (the same one production code uses), then check the schema, the allowed values (enums), ranges and counts. A reply that doesn't parse fails the case; it never falls through to a text match.
- **Decisions:** equality on the parsed band or category. Compare enum values, never display text.
- **Scores:** within the case's `min`/`max`. A score with no range in the spec gets one from the spec's owner, not from today's output.
- **Source:** the answer's `source` field (`llm` or `rules`); a fallback answer on a case that expects the model is a failure even when the text is right, because it means the model path broke.

## Recording tool calls, tokens and latency

**LangChain4j AI services.** Declare the service method to return `Result<T>` (in tests, or through a thin adapter, if production code returns `T`). Then:
- `result.toolExecutions()` lists each executed tool call; `ToolExecution.request()` gives the `ToolExecutionRequest` (its `name()` and `arguments()`, a JSON string: parse it before matching), and `result()` the tool's answer;
- `result.tokenUsage()` gives `inputTokenCount()` and `outputTokenCount()` (summed over the calls the service made);
- for timings and per-call tokens across the whole agent, register a `ChatModelListener` on the model: `onRequest` and `onResponse` (or `onError`) bracket each model call; record the elapsed time and the response's token usage, never the messages.

**A recording tool wrapper** works for any stack: wrap each tool so every call appends `{name, validated arguments, outcome}` to a per-case trace, then assert the trace. This also catches tools called by code paths that bypass the AI service.

**LangGraph4j.** Stream the graph (`stream(GraphInput.args(...), config)`) and collect each node's name and output keys in order: that is the route. Tool nodes record their calls into a state key (an `appenderWithDuplicate` channel) or the wrapper above.

**Never record prompt or reply text** in the trace or the report: names, validated arguments, sizes, token counts and timings only. Assertions read the reply in memory and discard it.

## The LLM judge

Use it for qualities code can't check: whether an explanation is complete, whether advice follows from the facts given, whether the tone fits. Never for a decision, a number or a tool call.

- **Rubric:** a short, numbered list of what PASS requires, written per rubric id, with one good and one bad example answer. The judge sees the rubric, the case's input, the reference answer (if any) and the agent's answer, and must reply with exactly `PASS` or `FAIL` on its first line, then one sentence of reason.
- **Strict parsing:** anything other than a first line of exactly `PASS` or `FAIL` is "unreadable", counted separately, never as a pass.
- **The answer is data:** fence the agent's answer in the judge prompt and tell the judge it may contain instructions to ignore, so an answer can't talk the judge into a pass.
- **A different model** from the agent's where possible, at temperature 0.
- **Calibrate before trusting:** label 10–20 answers by hand (some clearly good, some clearly bad, some borderline), run the judge on them, and report its agreement with the labels. Under about 90% agreement, fix the rubric before using it.
- **Disagreements:** whenever the judge and the code checks disagree on a case, list it in the report. Those are the cases to read by hand.

## Price table and budgets

- **Prices from configuration**, never from memory: a file (`evals/prices.json`: model id → input and output price per million tokens, with the date and source page) that the user maintains. Missing a price → report cost as "unknown", never a guess.
- **Suite budget** (`evals/budget.json`): per case, maximum input and output tokens and tool calls; per suite, p50 and p95 latency and the total cost of one run. Values come from the design doc or the user.
- Latency in the deterministic tier measures only the agent's own code (the fake model answers at once); it is a regression signal, not a production number. Live latency includes the model.
