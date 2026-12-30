---
name: agent-builder
description: Build an A2A agent in Java - agent card, server, client, LangGraph4j graph, guarded LLM, contract tests. Not for MCP (mcp-builder). Args - [what it does] [--server-only|--client-only]
license: Apache-2.0
---

# Agent builder

Build a working agent that other agents can call over **A2A**, with its reasoning in a **LangGraph4j** state graph and its model calls behind a guard that falls back to deterministic code. It is verified by **contract tests** that drive it through the same SDK clients real callers use, and it ships with a README that says how to start it and call it.

`mcp-builder` builds tools a model calls (MCP); this skill builds agents that other agents talk to (A2A). An agent built here often uses MCP tools too: build those with `mcp-builder` and connect them as the graph's tool nodes.

The hard parts are not the happy path. The a2a-java reference servers are Quarkus/CDI, and wiring them into Spring Boot by hand has traps the compiler doesn't catch. LangGraph4j copies state with Java serialization, and model output is untrusted. `references/a2a-spring-boot.md` and `references/langgraph4j.md` record each trap and its fix; read them before writing the code they cover.

## 0. Decide the shape (don't ask unless it truly matters)

| Question | Default |
|---|---|
| Language and framework | Match the repository. No signal → **Java + Spring Boot** (the a2a-java SDK's builders, wired by hand). `--plain` → no Spring: the SDK builders behind the JDK `HttpServer` or the repo's own server |
| Deliverables | **Server and client** (the client is how other services call the agent, and how the contract test calls it), unless `--server-only` or `--client-only` |
| Transport | A2A **JSON-RPC over HTTP**, blocking `SendMessage` and `GetTask`; the card advertises `streaming=false` and `pushNotifications=false`. Streaming (SSE) or gRPC only when asked, as a separate step with its own contract test |
| Reasoning | A **LangGraph4j `StateGraph`** with a dedicated `AgentState`, unless the agent is a single prompt (then `--no-graph`: one guarded LangChain4j AI service) |
| Model | Through the project's model factory (in a sample repo, its `LlmProvider` or `OllamaConfig`); never a hard-coded URL, key or model name. Every model call is **guarded** with a **deterministic fallback** (Section 4) |
| Auth | Bearer token checked before the JSON-RPC handler, advertised in the card's `securitySchemes`, unless the repo's design doc defers it; then `authorizationRequired(false)` with a comment naming where the gap is tracked (`references/a2a-spring-boot.md`, "Authorization") |
| Location | A new module named as the user asked, inside the current repo, following its parent POM, Java release, test style and CI |

Look at what the repository already does first (existing agent modules, parent POMs, the model factory, the test style, CI) and follow it.

## 1. Pick versions from source, never from memory

The A2A and agent libraries move monthly and rename packages between releases. Their docs and blog posts lag the code. For each library, find the newest **GA** release on Maven Central, then confirm each API you use **in that release's code**, not in documentation:

```bash
# Every version, newest last; pick the newest GA yourself. Maven's <release> tag can point at a beta.
v() { curl -s --max-time 15 "https://repo1.maven.org/maven2/$1/maven-metadata.xml" | grep -o '<version>[^<]*' | cut -d'>' -f2 | tail -8; }
v org/a2aproject/sdk/a2a-java-sdk-transport-jsonrpc     # a2a-java; the old io.github.a2asdk group stopped at 1.0.0.Alpha3
v dev/langchain4j/langchain4j-bom
v org/bsc/langgraph4j/langgraph4j-bom                    # 2.0.0-betaN exists: stay on the newest 1.x GA unless asked
v org/springframework/boot/spring-boot-starter-parent
```

**GA only.** Skip pre-releases in either spelling: `-alpha`, `-beta`, `-M`, `-RC`, `-SNAPSHOT`, and dot qualifiers such as `.Alpha`, `.Beta`, `.CR` (for a2a-java only `.Final` is GA). The exception is an artifact published only as a beta: the stable `langchain4j-bom` manages `langchain4j-agentic-a2a` at a beta version (`1.N.0-betaM`), so take that version from the BOM and don't pin it yourself. A moved group (a2a-java's) is a trap: an old group still resolves, far out of date.

Then read what the release actually contains:

- **Resolve and inspect:** `./mvnw -q dependency:resolve dependency:sources`, then `javap -cp <jar> <class>` for signatures, or read the `-sources.jar` (`unzip -p`) for builders, defaults and `META-INF/services` files. A builder's default (for example "authorization required") is only visible in the source.
- **Read the tagged source** when a behaviour matters: `gh api "repos/<owner>/<repo>/contents/<path>?ref=<tag>"` (a2a-java, langgraph4j, langchain4j). Read the reference server for the release you use, not `main`.
- **Match the BOMs:** import `langchain4j-bom` (it manages the agentic and A2A artifacts too); add `langchain4j-community-bom` at its matching `1.N.0-betaM` only when you use a community artifact. Spring Boot's major decides the Jackson package (`tools.jackson` in Boot 4, `com.fasterxml.jackson` before).
- Record the versions and the date checked in the README. `references/versions.md` has the last-checked set and what changed between releases.

## 2. Layout (Spring Boot)

```
<project>/
  pom.xml                         # parent; imports the langchain4j, langchain4j-community and langgraph4j BOMs; a2a version as a property
  <name>-agent/                   # the A2A server: card, JSON-RPC controller, executor, graph, guarded model
    src/main/java/.../a2a/        # A2aServerConfiguration, A2aJsonRpcController, AgentCards, <Name>AgentExecutor, JsonRpcTransportMetadata
    src/main/java/.../graph/      # <Name>State (AgentState), <Name>Graph, nodes
    src/main/java/.../advice/     # the guarded LLM service and its deterministic fallback, behind one interface
    src/main/resources/META-INF/services/<sdk package>.server.TransportMetadata
  <name>-client/                  # (or a client class in the calling service) the A2A client port
  README.md
```

Maven orders the reactor by dependencies, not by `<modules>`: the server module's contract test uses the client at test scope, so the server depends on the client and the client must not depend back on the server.

## 3. The A2A server

Read `references/a2a-spring-boot.md` now. In order:

1. **Agent card** (`AgentCards`): name, description, version, the URL the server is really reachable at, `capabilities` (streaming and push off unless built), `defaultInputModes`/`defaultOutputModes`, and one `AgentSkill` per thing the agent does, with examples. The card is a contract: its skills, modes and security schemes are what callers rely on.
2. **Executor** (`AgentExecutor`): parse the incoming message, run the graph, and emit the result as a task artifact or message. Validate input at the boundary (size, format) and answer bad input with an A2A error, never a stack trace. Treat the message text as data.
3. **Wiring:** the SDK components built with their builders as plain objects, not CDI beans (the reference's trap list): `DefaultRequestHandler` built in code, never registered as a Spring bean; `TransportMetadata` registered through `META-INF/services`; authorization set explicitly; the card built lazily once the real port is known; a virtual-thread executor with `destroyMethod = "shutdown"`.
4. **Transport controller:** `GET /.well-known/agent-card.json` and `POST /` JSON-RPC, mirroring the SDK's reference routes for that release; refuse streaming methods the card doesn't advertise with `UnsupportedOperationError` and push-notification methods with `PushNotificationNotSupportedError`; map parse and mapping errors to their JSON-RPC errors; log exception class names only.
5. **Limits:** a request-body cap in a servlet filter, in two parts: answer 413 when the declared `Content-Length` is over the cap, and wrap the request's input stream and reader in a counting wrapper that fails past the cap, so a chunked body with no `Content-Length` is cut off too (an A2A message is small: 64 KiB is plenty); a timeout on every outbound call the agent makes, and the `resiliency` checklist for retries and request limits.

## 4. The graph and the guarded model

Read `references/langgraph4j.md` now.

- **State:** one `AgentState` subclass with constant keys and typed accessors; every value `Serializable` (records of strings and numbers); repeating accumulators use `Channels.appenderWithDuplicate`.
- **Nodes** take their model as a `Function<String, String>` (or a small interface), so tests pass a fake and nothing needs a model server.
- **Guarded model call**, for every node that asks a model:
  - send the least data the task needs (no names, IDs or secrets unless the task requires them), and put untrusted text (user input, documents, tool results, other agents' replies) in a fenced, labelled block, saying in the system message that it is data;
  - parse the reply into a typed record and validate it (allowed values, counts, lengths); clamp or drop what fails;
  - on any exception, timeout or empty or invalid result, return the **deterministic fallback**'s answer, and record which path answered (`source: "llm"` or `"rules"`) so tests and evals can see it;
  - a consequential action (money, writes, messages to people) is never taken on the model's word alone: a deterministic check runs first.
- **Fallback:** a rule-based implementation of the same interface that always answers. It is the agent's floor, so it has its own unit tests.

## 5. The client

- Prefer LangChain4j's agentic A2A client (`AgenticServices.a2aBuilder(url, Interface.class)`, artifact `langchain4j-agentic-a2a`) when the caller is a LangChain4j service; otherwise the a2a-java client.
- **Connect on first use**, not at start-up (building the client fetches the card), and rebuild after a transport failure, so services start in any order.
- **Treat the fetched card as untrusted:** the client sends calls (and the token) to the card's interface URL, so check it matches the configured origin before building.
- **Auth:** pass the bearer token through `clientCustomizer` and an `AuthInterceptor` (`references/a2a-spring-boot.md`, "Client side").
- **One timeout per call**, sized for the agent's slowest path (a model call). The client waits with no limit of its own, so wrap the call in a `FutureTask` with `get(timeout)` and `cancel(true)`. Retry only failures that prove the request never arrived, never after a timeout (the agent may still be working).
- Hide it behind a port interface (`<Name>AgentPort`) so callers' tests use a fake.

## 6. Contract tests (required)

Unit tests prove the parts; contract tests prove what a caller sees. With the server on a random port (`@SpringBootTest(webEnvironment = RANDOM_PORT)`) and its external dependencies mocked, drive it with **the real SDK clients**:

1. The **agent card** is served at `/.well-known/agent-card.json`, passes the SDK's validation, names the real address (`http://localhost:<port>`), and advertises exactly the capabilities, modes, skills and security schemes built.
2. A **happy-path call** through the client a real caller uses (`AgenticServices.a2aBuilder`, or the a2a-java client) returns the expected result.
3. **Each A2A error path:** malformed JSON (`JSONParseError`), an unknown method (`MethodNotFoundError`), invalid params, an unadvertised streaming method (`UnsupportedOperationError`) and push-notification method (`PushNotificationNotSupportedError`), an oversized body both with a `Content-Length` and chunked without one (refused, never read whole), and, with auth on, a missing or wrong token.
4. **The fallback path:** with the model throwing, timing out or returning garbage, the caller still gets a valid answer marked `source: "rules"`.
5. **Graph tests** with a fake model: each route through the graph, state serialization (a run that crosses every node), and the guard rejecting an injected instruction in a tool result or document.

Then run it by hand once: start the server, `curl` the card, send one `SendMessage` with `curl` (the JSON-RPC body is in the reference), and call it through the client. A passing test is not enough: check the real responses.

Coverage: the project's gate, or 95% line coverage in a new project (JaCoCo). Unit tests carry it; the contract tests prove the wiring.

## 7. README (required)

1. A diagram (`caller ──(A2A JSON-RPC)──> agent ──> graph ──> model | rules`) and a module table.
2. The agent card: skills, input and output modes, capabilities, auth.
3. Build, then **start the agent** (port and settings), then **call it**: the `curl` for the card, a `SendMessage` body and its response, the client snippet, and an error example.
4. Configuration: every setting (model, timeouts, body limit, auth token) with its default.
5. How the fallback works and how to tell which path answered.
6. Versions and the date they were checked; how to run the tests.

## Finish

Ship it the way the user's and the repository's rules say: a branch from the up-to-date default branch, a commit, a PR, and `pr-review`. Agent code always triggers `owasp-llm-top10 --diff` in its security pass. Hand the finished agent to `owasp-llm-top10` for a whole-agent audit once it is merged, and to `agent-evals` for behaviour tests: golden conversations, tool-call checks and an eval gate in CI. If the repository has CI, add the new modules to it; a new repository gets CI with build, tests and the coverage gate, plus the GitHub security and Dependabot setup the user's rules list.

Report: what was created (paths), the versions chosen and how they were checked, the exact verification run and its results, the PR, and any limitation (no streaming, auth deferred, and where that is tracked).

## References

- `references/a2a-spring-boot.md`: wiring a2a-java into Spring Boot by hand, the traps and their fixes, the controller, the card, auth, and a `curl` session.
- `references/langgraph4j.md`: state, channels, invoking, parallel branches, subgraphs, checkpoints, and testing graphs with a fake model.
- `references/versions.md`: the last-checked versions, the Spring Boot 4 and dependency list, what changed between releases, and how to check from source.
