# a2a-java inside Spring Boot

The a2a-java SDK (`org.a2aproject.sdk`) ships reference servers built on Quarkus and CDI. Its components also have builders, which is the documented non-CDI path, and that is how an agent runs inside Spring Boot: build each component as a plain object, expose only plain objects as beans, and write a small controller that mirrors the reference server's routes. The traps below each cost a failed build or a 500 on a real project; check each against the release you use (SKILL.md, Section 1), since class and package names move between releases.

## Contents

- The components and how to wire them
- Traps and fixes
- The controller
- The agent card
- Authorization
- Client side
- Checking it by hand

## The components and how to wire them

One `@Configuration(proxyBeanMethods = false)` class, `A2aServerConfiguration`:

| Component | How | Notes |
|---|---|---|
| `AgentExecutor` | `@Bean`, your class | Runs the graph for one message; emits the artifact or message |
| `InMemoryTaskStore` | `@Bean` | Replace with a durable store if tasks must survive a restart |
| `MainEventBus` | `@Bean` | |
| `QueueManager` | `@Bean`, `new InMemoryQueueManager(taskStore, bus)` | |
| `MainEventBusProcessor` | `@Bean(initMethod = "start")`, `new MainEventBusProcessor(bus, taskStore, PushNotificationSender.NOOP, queueManager)` | `start` must run, or events are never processed; `NOOP` because push isn't offered |
| `ExecutorService` | `@Bean(destroyMethod = "shutdown")`, `Executors.newVirtualThreadPerTaskExecutor()` | Used for both `executor` and `eventConsumerExecutor` |
| `RequestHandler` | **built in a private static method, not a bean**: `DefaultRequestHandler.builder()…build()` | See trap 1 |
| `JSONRPCHandler` | `@Bean Supplier<JSONRPCHandler>`, created on first use | See trap 4 |
| `TransportMetadata` | `META-INF/services/org.a2aproject.sdk.server.TransportMetadata` naming your class | See trap 2 |
| Body limit | `FilterRegistrationBean` capping the request size before it is read | 64 KiB fits any text message |

## Traps and fixes

1. **`DefaultRequestHandler` as a Spring bean breaks start-up.** It carries CDI `@Inject` fields and a `@PostConstruct`. Spring tries to satisfy and run them, fails on the missing `A2AConfigProvider`, and would overwrite what the builder set. Build it with `DefaultRequestHandler.builder()` (agent executor, task store, queue manager, event-bus processor, both executors, `pushNotificationsEnabled(false)`, authorization) inside the configuration class, and pass the result to the `JSONRPCHandler`. Say why in a comment, so nobody "fixes" it back into a bean.
2. **The agent card is rejected (HTTP 500) by `AgentCardValidator`.** The validator checks that each transport the card advertises is offered by a registered `TransportMetadata`. Only the Quarkus reference servers register JSON-RPC's. Add a one-method class returning `TransportProtocol.JSONRPC.asString()`, and register it in `src/main/resources/META-INF/services/org.a2aproject.sdk.server.TransportMetadata`.
3. **Every `GetTask` returns `TaskNotFoundError`.** The builder defaults to requiring authorization, and with no `TaskAuthorizationProvider` it fails closed. Either set a provider (the auth section below), or set `authorizationRequired(false)` explicitly, with a comment naming where the missing authentication is tracked.
4. **The card names the wrong URL.** With `server.port=0` (tests) or behind a proxy, the address is only known once the server is up. Record the port from a `WebServerInitializedEvent` listener; build the `JSONRPCHandler` (which holds the card) lazily in a `Supplier` with double-checked locking on a `volatile` field; prefer a configured `public-url` when set.
5. **Jackson mismatch.** The SDK's JSON-RPC layer has its own JSON utilities (`JsonUtil`, `JSONRPCUtils`, proto conversion through `ProtoUtils`); Spring Boot 4 uses `tools.jackson`. Serialize protocol objects only with the SDK's utilities, and your own DTOs with Spring's `JsonMapper`. Never hand-roll the protocol JSON.
6. **Streaming methods hang or 500.** If the card says `streaming=false`, the controller refuses streaming methods with `UnsupportedOperationError` (code -32004) instead of routing them.
7. **Exception messages leak data.** Third-party exception messages (A2A, MCP, HTTP clients) can contain request content. Log `e.getClass().getSimpleName()` (or a safe-logging helper), and answer with a generic `InternalError`.

## The controller

`A2aJsonRpcController`, a `@RestController` modelled on the reference server for your release:

- `GET /.well-known/agent-card.json` → `JsonUtil.toJson(handler.get().getAgentCard())`.
- `POST /` (consumes and produces JSON) → parse with `JSONRPCUtils.parseRequestBody(body, null)`, build a `ServerCallContext`, then dispatch on the request type: `SendMessageRequest` → `onMessageSend`, `GetTaskRequest` → `onGetTask`; anything else → `UnsupportedOperationError`. Answer with `JSONRPCUtils.toJsonRPCResultResponse(id, ProtoUtils.ToProto.taskOrMessage(result))` or `toJsonRPCErrorResponse(id, error)`.
- **Error mapping** (HTTP 200 with a JSON-RPC error body, as the protocol says): parse failure → `JSONParseError` (-32700); not a request object or a bad id → `InvalidRequestError` (-32600); unknown method → `MethodNotFoundError` (-32601); bad params → `InvalidParamsError` (-32602); unsupported → -32004; an `A2AError` thrown by the handler → itself; anything else → `InternalError`, logged by class name.
- **Call context:** forward only protocol headers (`a2a-version`, `a2a-extensions`, `content-type`), never cookies or `Authorization`; put the headers, the method name and `TransportProtocol.JSONRPC` in the state map; pass the authenticated user (or `UnauthenticatedUser.INSTANCE`) and the `A2A-Version` header.

## The agent card

Build it in one place (`AgentCards`), from configuration where it varies:

- `name`, `description`, `version` (the agent's own, not the SDK's), and the URL from trap 4.
- `capabilities`: `streaming` and `pushNotifications` false unless built and tested; `stateTransitionHistory` as the task store supports.
- `defaultInputModes` and `defaultOutputModes` (`text/plain`, `application/json`): only what the executor really handles.
- `skills`: one `AgentSkill` per capability, each with an id, a description a calling agent can choose by, tags and two or three examples.
- `supportedInterfaces` (or the release's equivalent) naming JSON-RPC at the card's URL.
- `securitySchemes` and `security` when auth is on.

The card is what calling agents plan with, so a description is an instruction to them: keep it accurate and free of anything you wouldn't want a model to follow.

## Authorization

- Check a bearer token in a servlet filter in front of `POST /` (the card stays public), compare it in constant time, and answer 401 before the body is read.
- Advertise it in the card (`securitySchemes`: an HTTP bearer scheme; `security` requiring it).
- Pass the authenticated principal into the `ServerCallContext` and set a `TaskAuthorizationProvider` that lets a caller read only its own tasks, then leave `authorizationRequired` at its default.
- Contract-test the missing token, the wrong token and another caller's task id.

## Client side

- **LangChain4j agentic client:** `AgenticServices.a2aBuilder(url, MyAgent.class).build()`, where `MyAgent` is an interface with one `@Agent(description = …, outputKey = …)` method whose parameters carry `@V("name")`. Artifact `dev.langchain4j:langchain4j-agentic-a2a` (a beta; version from the community BOM).
- **Building fetches the card**, so build on first use behind a `volatile` field with double-checked locking, and drop and rebuild it after a transport failure. Services then start in any order.
- Timeouts and retries: SKILL.md Section 5 and the `resiliency` checklist. An agent call that may run a model is not safe to repeat after a timeout.

## Checking it by hand

```bash
curl -s localhost:<port>/.well-known/agent-card.json | jq .
curl -s localhost:<port>/ -H 'Content-Type: application/json' -H 'A2A-Version: 1.0' \
  -d '{"jsonrpc":"2.0","id":1,"method":"NoSuchMethod","params":{}}'          # expect error -32601
```

For a `SendMessage` body, don't write the JSON from memory: the message shape (roles, parts, ids) changed between protocol versions. Take it from the release you use: log the body the contract test's client sends (a test-only `RestClient` interceptor or a request-logging filter in the test profile), or serialize a `Message` with the SDK's utilities, and paste that into the README.
