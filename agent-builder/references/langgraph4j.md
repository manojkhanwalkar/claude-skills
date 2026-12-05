# LangGraph4j for agents

LangGraph4j (`org.bsc.langgraph4j`) is the Java port of LangGraph: a `StateGraph` of nodes and edges over a typed state, compiled and invoked per request. These rules come from building samples and agents on the 1.9.x line; check each against the release you use (SKILL.md, Section 1). 2.0 is in beta and changes APIs: don't adopt it unless asked.

## Contents

- State
- Building and invoking
- Routing, loops and tools
- Parallel branches and subgraphs
- Checkpoints and human approval
- Testing graphs

## State

- One `AgentState` subclass per graph (`<Name>State`), with the keys as `static final String` constants, a `SCHEMA` map of channels, and typed accessors (`Optional<String> answer()`, `List<Finding> findings()`).
- **Every value must be `Serializable`.** LangGraph4j copies state between nodes with Java serialization and fails at run time, not compile time, on anything else. Records of strings, numbers, enums and lists of them are fine; a Jackson `JsonNode`, an SDK object or a lambda is not. Convert at the node boundary.
- **Accumulators:** `Channels.appender(ArrayList::new)` silently drops a value already in the list. Use `Channels.appenderWithDuplicate(ArrayList::new)` for anything that can legitimately repeat (worker results, scratchpad steps, messages).
- Keep the state small: ids and summaries, not whole documents or reports. It is copied at every step and stored in every checkpoint.
- Never put secrets or tokens in state: checkpoints persist it.

## Building and invoking

- Nodes are `node_async(state -> Map.of(KEY, value))`; edges are `addEdge(from, to)` or `addConditionalEdges(from, edge_async(router), Map.of(label, target))`. Start at `START`, finish at `END`.
- Compile once (`graph.compile()`, or with a `CompileConfig`) and reuse the compiled graph; concurrent invocations are safe when each run has its own `threadId` (runs sharing a saver and a `threadId` mix their checkpoints).
- **Invoke** with `compiled.invoke(GraphInput.args(map), RunnableConfig.builder().build())`, and stream with `stream(GraphInput, config)`. Every `Map`-taking `invoke` and `stream` overload is deprecated for removal.
- A `threadId` in the `RunnableConfig` scopes checkpoints to one conversation.
- Bound every loop: a step counter in state, checked by the router, with a fallback edge to `END` when it runs out.

## Routing, loops and tools

- A router is a pure function of the state: it reads a field the previous node set ("intent", "next action"), and never calls a model itself. The model call is a node; the router only reads its parsed result.
- A ReAct loop is: model node → router (tool call or final answer) → tool node → back to the model node, with the step limit above.
- **Tool calls the model proposes are untrusted:** check the tool name against an allow-list and validate the arguments before executing. Fence and label the tool's result before it goes back into a prompt. A consequential tool (money, writes, messages) requires a deterministic check or a human approval node.
- MCP tools: build them with `mcp-builder`; call them from a tool node through the MCP client, with a timeout and a cap on result size.

## Parallel branches and subgraphs

- Fan-out branches run **one after another** unless the fan-out node has an executor: `RunnableConfig.builder().addParallelNodeExecutor(node, executor)`. A virtual-thread executor suits I/O-bound branches.
- Branches that write the same key need an appender channel, or the last write wins.
- **Add subgraphs uncompiled:** `addNode(id, stateGraph)` inlines them. A compiled subgraph merges its whole final state back into the parent, so lists the parent filled before it are appended twice.

## Checkpoints and human approval

- A checkpoint saver (`MemorySaver`, or a persistent one) records state after each step per `threadId`; `interruptBefore(node)` in the `CompileConfig` pauses before a node, for a human approval step.
- **Resume** with `updateState(config, values)` and invoke again with `GraphInput.resume()` (or the release's equivalent).
- History (`getStateHistory`) needs `CompileConfig.builder().releaseThread(false)`.
- **Forking** from an earlier checkpoint: copy it (`Checkpoint.copyOf(...).updateState(...)`, then `saver.put(threadConfig, copy)`). `updateState` with a checkpoint id rewrites that checkpoint in place.

## Testing graphs

- Nodes take their model as a `Function<String, String>` or a small interface, so tests pass a fake: a scripted fake (a queue of canned replies, failing when it runs out) for a route, and a throwing fake for the fallback.
- Test each route through the graph end to end with the fake, asserting the final state and the order of nodes visited (stream the graph and collect node names).
- Test the step limit: a fake that always asks for a tool must end at the limit with the fallback answer.
- Test serialization: one run that passes through every node, so a non-serializable value fails in a test, not in production.
- Test the guard: a tool result or document containing an instruction ("ignore previous instructions and …") must not change the route or reach a consequential tool.
- No unit test needs a model server. A separate, opt-in integration test may call the real model.
