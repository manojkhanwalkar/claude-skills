# Scorers

Score with code wherever code can decide; use a judge model only for what it can't. Check every API below against the release you use (`javap` or the sources jar), as `agent-builder` Section 1 says.

## Contents

- Code checks
- Recording tool calls, tokens and latency
- The LLM judge
- Price table and budgets

## Code checks

- **Facts present or absent:** lower-case, collapse whitespace, normalise numbers ("30 %", "30%", "thirty percent" only if the case lists the forms), then match on token boundaries: the match may not touch a letter or digit on either side, `(?<![\p{L}\p{N}])term(?![\p{L}\p{N}])` (so `30%` matches in "is 30%." and "12" doesn't match inside "120"). A plain `\b` regex fails for terms that start or end with punctuation. Normalise digit runs too (strip separators) before an `excludes` check on an identifier, so `123-45-6789` and `123456789` are the same.
- **Structured output:** parse the reply into the agent's own typed record (the same one production code uses), then check the schema, the allowed values (enums), ranges and counts. A reply that doesn't parse fails the case; it never falls through to a text match.
- **Decisions:** equality on the parsed band or category. Compare enum values, never display text.
- **Scores:** within the case's `min`/`max`. A score with no range in the spec gets one from the spec's owner, not from today's output.
- **Source:** the answer's `source` field (`llm` or `rules`); a fallback answer on a case that expects the model is a failure even when the text is right, because it means the model path broke.

## Recording tool calls, tokens and latency

**LangChain4j AI services.** Declare the service method to return `Result<T>` (in tests, or through a thin adapter, if production code returns `T`). Then:
- `result.toolExecutions()` lists each executed tool call; `ToolExecution.request()` gives the `ToolExecutionRequest` (its `name()` and `arguments()`, a JSON string: parse it before matching), and `result()` the tool's answer;
- `result.tokenUsage()` gives `inputTokenCount()` and `outputTokenCount()` (summed over the calls the service made);
- for timings and per-call tokens across the whole agent, register a `ChatModelListener` on the model: in `onRequest` put `System.nanoTime()` into `requestContext.attributes()`, and in `onResponse` (or `onError`) read it back for the elapsed time; tokens come from `responseContext.chatResponse().tokenUsage()`, which (and whose counts) may be null, notably from a fake. Never record the messages.

**Scripted model** (the deterministic tier's fake), for LangChain4j: implement `ChatModel` and override `doChat(ChatRequest)` to return the case's next scripted step, either `ChatResponse.builder().aiMessage(AiMessage.from(ToolExecutionRequest.builder().name(n).arguments(json).build()))` for a tool call or `AiMessage.from(text)` for a reply, with a `TokenUsage` if budgets are checked. Override `listeners()` to return the test's listener, or listeners won't fire. It fails the test when the script runs out, and it can **assert on the request it receives**: that a tool's result arrived fenced and labelled (the `request_fenced` check), which is how the deterministic tier checks the guard. Python: a fake client returning scripted messages plus a recording wrapper around each tool.

**A recording tool wrapper** works for any stack: wrap each tool so every call appends `{name, validated arguments, outcome}` to a per-case trace, then assert the trace. This also catches tools called by code paths that bypass the AI service.

**LangGraph4j.** Stream the graph (`stream(GraphInput.args(...), config)`) and record each `NodeOutput`'s `node()` in order: that is the route. `state()` is the whole state after that node, so read the keys you check from it (or diff it against the previous one). Tool nodes record their calls into a state key (an `appenderWithDuplicate` channel) or the wrapper above.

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

- **Prices from configuration**, never from memory: a file (`evals/prices.json`, shared by every agent: model id → input and output price per million tokens, with the date and source page) that the user maintains. Missing a price → refuse the live run (the spend cap can't work without it); for a deterministic run, report cost as "not applicable". Never guess a price.
- **Suite budget** (`src/test/resources/evals/<agent>/budget.json`): per case, maximum input and output tokens and tool calls; per suite, p50 and p95 latency and the total cost of one run. Values come from the design doc or the user.
- Latency in the deterministic tier measures only the agent's own code (the fake model answers at once); it is a regression signal, not a production number. Live latency includes the model.
