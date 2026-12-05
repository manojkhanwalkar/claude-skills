---
name: observability
description: Add OpenTelemetry traces across HTTP, A2A and MCP, RED metrics, masked logs, LLM and tool spans, proved by a trace test. Not for speed (perf-review) or alerts (slo-runbook). Args - [path] [--agents]
license: Apache-2.0
---

# Observability

Adds OpenTelemetry tracing that follows one request across HTTP, A2A and MCP hops, RED metrics for every endpoint and outbound call, structured logs with personal data masked, and spans for each LLM and tool call. A test proves that one trace covers every hop.

`agent-evals` needs cost and latency from real runs, `perf-review` needs a hot path to start from, and an incident needs to know which hop failed: all three come from here.

It follows the audit contract (`${CLAUDE_SKILL_DIR}/../AUDIT-CONTRACT.md`) for modes, ground rules and severity. Run alone it reports first, then asks before building (`--fix` builds straight away). Branch prefix: `observability/`.

## Arguments

- A path → the services in scope (default: every deployable module).
- `--traces`, `--metrics`, `--logs` → one signal only (default: all three).
- `--agents` → also add the GenAI spans for model and tool calls (on by default when the code calls a model).
- `--report-only` → what exists and what is missing; no changes.
- `--fix` → build without asking first.

## Phase 1 – Inventory

List each service: its entry points, its outbound clients (HTTP, gRPC, A2A, MCP, database, queue, cloud SDK, model), and what tracing, metrics and logging it already has (OpenTelemetry agent or SDK, Micrometer, a logging encoder, MDC fields). Reuse what is there: one tracing setup per service, never two.

## Phase 2 – Traces

- **Java:** the OpenTelemetry Java agent, or Micrometer Tracing with the OTLP exporter in Spring Boot. Pick the one the project already leans toward; otherwise the Spring Boot starter for Spring, the agent elsewhere. With Micrometer, Boot reads the exporter endpoint from `management.otlp.*` properties (set them from the environment), and HTTP metrics keep Micrometer's names (`http.server.requests`) unless the OpenTelemetry semantic-convention observation conventions are configured: check the Boot version's docs and record which names the dashboards use.
- One `service.name` per deployable module, set from configuration, plus `service.version` and `deployment.environment.name` (the older `deployment.environment` is deprecated).
- **Propagation:** W3C `traceparent` and `tracestate` on every outbound HTTP client (including clients built by hand, which auto-instrumentation can miss), on A2A messages, and on MCP messages in `params._meta` (`traceparent`, `tracestate`, `baggage`, unprefixed, as the OpenTelemetry MCP conventions say) on every transport, plus the HTTP headers on Streamable HTTP; headers alone miss requests sent inside the stream. Queue producers put the context in message headers and consumers continue it (a link, not a parent, for batch consumers).
- Sampling: parent-based, with a ratio from configuration (100% locally, lower in production). A head sampler decides before the outcome is known, so keeping every error trace needs tail sampling in an OpenTelemetry Collector (`tail_sampling` with a `status_code` policy); say which one is in place, and never claim errors are kept without it.
- The exporter endpoint comes from `OTEL_EXPORTER_OTLP_ENDPOINT`; export failures never fail a request, and the exporter has a timeout and a bounded queue.

## Phase 3 – Metrics

- **RED** per endpoint and per outbound call: request rate, error rate, duration histogram. Use the semantic-convention names (`http.server.request.duration`, `http.client.request.duration`) so dashboards work unchanged.
- Gauges for pools and queues that exist: connection pools, executor queues, consumer lag.
- Labels have bounded values: the route template, never the raw path, user id or request id (each new value is a new time series).

## Phase 4 – Logs

- Structured JSON with `trace_id` and `span_id` on every line (MDC or the logging bridge).
- **Mask personal data and secrets** before the encoder: SSNs, card numbers, tokens, passwords, API keys, `Authorization` headers. Reuse `compliance-check`'s patterns and its scanner to find logs that print them.
- Never log prompt or reply text, request bodies or tool arguments by default; sizes, ids and outcomes only.

## Phase 5 – Agent spans (`--agents`)

Follow the OpenTelemetry GenAI semantic conventions:
- a span per model call: `gen_ai.operation.name`, `gen_ai.request.model`, `gen_ai.usage.input_tokens`, `gen_ai.usage.output_tokens`, latency, finish reason, and a cost attribute computed from a price table in configuration (never from memory);
- a span per tool call: tool name, outcome, duration; no arguments or results;
- a span per graph node or agent step, so a slow or looping step shows.

Prompt and response content stays off by default (the conventions' opt-in content capture is never turned on in shared environments). In LangChain4j a `ChatModelListener` gives the model call's tokens and timings; in LangGraph4j a node wrapper gives the step span.

## Phase 6 – Local backend

Add Jaeger, or Grafana's `otel-lgtm` image, to the local stack: to `compose.e2e.yml` when `e2e-harness` built one, or a small `compose.observability.yml` otherwise. Pin the image by digest. Optionally commit a starter dashboard (RED per service, model tokens and cost per agent).

## Phase 7 – Prove it

1. A test that sends one request through the entry point and checks, with an in-memory span exporter (or the local backend's API in an e2e run), that **one trace id covers every hop**, each service's spans have the right parent, and model and tool spans carry their attributes.
2. A test that a log line during that request carries the trace id and that a planted test SSN or token is masked.
3. Build and run the touched modules' tests.

## Phase 8 – Report

Write `docs/observability.md`: the signals, span and metric names, the masked fields, sampling, and how to see a trace locally. Ship as a PR through `pr-review`, with the contract's findings table for missing signals (High for an unmasked secret or PII in logs, Medium for a hop that breaks the trace, Low for a missing metric).

**Not for:** making code faster (`perf-review`), retries and timeouts (`resiliency`), or judging whether an agent's answers are right (`agent-evals`).
