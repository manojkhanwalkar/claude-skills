---
name: e2e-harness
description: Run the whole system locally and test it end to end - Compose stack with AWS Emulator, journey tests, CI smoke job. Not for unit tests (test-gen). Args - [path] [--journeys LIST] [--ci]
license: Apache-2.0
---

# End-to-end harness

Starts the whole system locally, with AWS Emulator in place of real AWS, and adds end-to-end tests that follow a user journey across every service, plus a smoke job in CI.

`test-gen` covers units and `agent-evals` covers one agent's behaviour; nothing else proves that the services work together. The same stack lets `fix-ci` reproduce a failure locally and `observability` show a trace across every hop.

It follows the audit contract's ground rules (`${CLAUDE_SKILL_DIR}/../AUDIT-CONTRACT.md`). It builds by default; `--report-only` lists services, dependencies and journeys without writing files. Branch prefix: `e2e/`.

## Arguments

- A path → the repository or the services in scope (default: every deployable module).
- `--journeys LIST` → the journeys to build, by name or spec id (default: every journey from the spec's acceptance criteria).
- `--ci` → also add the CI smoke job and the nightly full run.
- `--report-only` → the inventory and journey plan only.

## Phase 1 – Inventory

For each service: how it builds (Dockerfile, Jib, buildpack), its port, health endpoint, environment variables, the services it calls, and the cloud services it uses (DynamoDB, S3, SQS, SNS, Secrets Manager, and so on). Note start-order dependencies and anything that needs seed data. A service with no health endpoint gets one, in its own commit with a test.

## Phase 2 – The stack

Write `compose.e2e.yml`:

- every service built from the repository, with its environment from a committed `.env.e2e` holding **test-only values**;
- **AWS Emulator** for the AWS services the code uses, with clients pointed at it through endpoint overrides from the environment (never code that only exists for tests). It ships as a signed rpm or deb, not an image, so:
  - fetch the package and its signature and verify them exactly as `emulator-fidelity` Phase 1 does (a failed check stops the run), and **pin a version** for the stack (`versions.json`), raised on purpose rather than always the newest;
  - build a small image that extracts it (no install), runs `aws-emulator -p <port> -t off`, and binds `0.0.0.0` inside the container so other services can reach it; publish the port to the host only on `127.0.0.1`;
  - keep `AWS_ENDPOINT_URL=https://127.0.0.1:<port>` in every service, never the service name: with a host name the SDKs for Java, JavaScript and Go put the S3 bucket in it (`bucket.aws-emulator`), which the emulator refuses, and its certificate covers only `localhost` and `127.0.0.1`. `127.0.0.1` is each container's own loopback, so give each service a small TCP forwarder container that listens on `127.0.0.1:<port>` and passes the bytes to `aws-emulator:<port>` (for example nginx's `stream` module: `listen 127.0.0.1:<port>; proxy_pass aws-emulator:<port>;`). Run the service with `network_mode: "service:<its forwarder>"`, and put the service's network alias and published ports on the forwarder, whose network it shares;
  - share the emulator's per-run `ca.pem` and `emulator_credentials` through a volume: mount the CA and trust it in each service (`AWS_CA_BUNDLE`, or the JVM truststore), and read the keys from that file at start, never committed;
  - the CI job repeats the same fetch, verification and build steps;
- other dependencies (a database, a broker, an identity provider stub) as pinned images, by digest;
- health checks and `depends_on: condition: service_healthy` for start order;
- a seed step (a one-shot container or init script) that creates tables, buckets and synthetic records.

**No real credentials, PII or production data**: synthetic names, SSNs from reserved test ranges, card numbers from the networks' test sets, keys generated for the test. Ask before pulling any image the project doesn't already use.

## Phase 3 – Journeys

Take the journeys from the spec's acceptance criteria (`spec-author` format: one journey per FR or acceptance flow that crosses services), for example registration → report → score → advice. For each journey, write:

- one test using Testcontainers' Compose module (`ComposeContainer`) against the stack, driving it from the outside (HTTP, the UI through Playwright when the journey starts in the browser);
- assertions on what a caller sees at each step, and on side effects the spec requires (a record written, a message published, an email captured by a local mail sink);
- one failure path per journey (a dependency down, an invalid input) where the spec says what should happen.

Tests are independent (each creates its own user and data) and share one stack per run.

## Phase 4 – The model

Stub or record the LLM provider by default, so runs are deterministic and cost nothing: a small stub server speaking the provider's API with canned replies per journey, or the agent's own scripted model through configuration. Real-model runs go through `agent-evals --live`, with its approval and cost rules; this skill never calls a paid or remote model on its own.

## Phase 5 – CI (`--ci`)

- A **smoke job** on every PR: build the images, start the stack, run the critical journeys (the ones the user names, or one happy path per service), within a time budget (ten minutes by default), then dump each container's logs as an artifact on failure.
- A **nightly job** for the full set.
- Actions pinned to SHAs, least-privilege `permissions`, a job timeout, and the workflows added to `artifact-cleanup.yml`'s list.

## Phase 6 – Traces

When `observability` is in place, each journey test also checks that one trace id covers its whole journey, and the stack includes the local tracing backend.

## Phase 7 – Report

Write `docs/e2e.md`: how to start the stack, run one journey, see the logs and traces, and reset the data. Run the journeys once in a shuffled (or reversed) order on a fresh stack to catch order dependence, then once more on the same stack to catch data collisions between runs. Ship as a PR through `pr-review`, listing journeys built, journeys left out and why, and the smoke job's run time.

**Not for:** unit-test coverage (`test-gen`), an agent's answer quality (`agent-evals`), load testing (`perf-review`), or finding where AWS Emulator differs from AWS (`emulator-fidelity`).
