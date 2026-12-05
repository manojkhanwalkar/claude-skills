---
name: perf-review
description: Find and fix proven performance costs - hot paths, N+1 calls, scans, unbounded memory, blocking - with estimates and JMH or load-test proof. Use for "make it faster", "latency". Not for retries (resiliency). Args - [path] [--diff [base]] [--report-only] [--fix] [--focus LIST] [--out FILE].
license: Apache-2.0
---

# Performance review

Find where the code spends time, memory, connections or money that it doesn't need to, on the paths that run often, and fix it with **the smallest change that removes the cost, proved by a measurement**.

Cost × frequency decides what matters. A 2 ms waste in code that runs once at start-up is fine; the same 2 ms on every request at 500 requests a second is a core. Knuth's rule is about both halves: forget small efficiencies about 97% of the time, but don't pass up the critical 3%. This skill finds the 3% and leaves the rest alone. **"No change needed" is a valid result**, and an optimisation that complicates code without a measured or clearly large benefit is rejected, not applied.

Timeouts, retries, backoff and rate or concurrency limits belong to the `resiliency` skill. This skill flags their absence where it causes a performance problem (a hung call holding a thread) and points there; it doesn't duplicate that checklist.

It follows the audit contract (`${CLAUDE_SKILL_DIR}/../AUDIT-CONTRACT.md`): modes, ground rules, severity, fixing and return shapes are defined there; this file holds only what is specific to performance. Branch prefix: `perf/`.

## Arguments

The contract's modes, plus:

- `--diff [base]` → the changed code and the hot paths it sits on: its callers up to the request entry point, and the loops it runs in. Nothing on a request path, data access or loop changed → "perf-review: not applicable (no hot-path code changed)".
- `--focus latency,memory,throughput,startup,io,db,frontend` → only those areas (default all).

## Phase 0 – Ground rules

1. The contract's ground rules. The design doc's performance and scale notes (latency budgets, expected load, trade-offs already recorded) settle the findings they cover.
2. **Never measure against shared or production systems** without the user's say-so. Load tests run against a local or dedicated environment; profilers attach to local processes.
3. Learn the stack before judging: language and runtime version (Java 21 has virtual threads; from JDK 24, JEP 491, `synchronized` no longer pins them, so a pinning finding depends on the JDK the service runs on), framework (Spring MVC or WebFlux, Express, FastAPI), data stores, the HTTP clients in use, and how it is deployed (container memory and CPU limits change GC and pool advice).

## Phase 1 – Find the hot paths

Size the map to the scope; with `--diff` this takes minutes.

- **Entry points**: controllers and handlers (`@RestController`, `@*Mapping`, route tables), message listeners, MCP and A2A tool handlers, `@Scheduled` jobs, batch loops, CLI main loops.
- **Per-request code**: follow each entry point down: filters and interceptors (they run on every request), services, repositories, remote clients. Note every remote call and data-store call on the path, and whether it sits inside a loop.
- **Frequency**: from the design doc, metrics, access logs or a stated assumption ("login: about 1 per user session; report view: about 10 per session"). Say which.
- **Cold code**: start-up, admin endpoints, one-off migrations, error paths. Note them and skip them unless `startup` is in focus.

## Phase 2 – Detect

Read `references/checklist.md` now (signs to grep for, by area), plus `references/jvm.md` for JVM code and `references/data-access.md` for SQL, JPA or DynamoDB. For a full DynamoDB review (schema, indexes, TTL, transactions) point to `dynamodb-optimizer` rather than going deeper here. When `deep-review` says its DynamoDB area ran, skip DynamoDB items entirely (they are already in its report); keep general hot-path findings that happen to sit next to a DynamoDB call, such as a client built per request. With `--diff`, also read the hot path around each changed file.

Look for at least these, each with `file:line` evidence:

| Inefficiency | Usually fixed by |
|---|---|
| N+1: a remote or data-store call inside a loop over results | One batched call (`BatchGetItem`, `IN (...)`, `JOIN FETCH`, a bulk endpoint), or a parallel fan-out with a bound |
| `Scan` or an unindexed query on a request path | A `Query` on a key or index; a GSI with a small projection; a SQL index |
| A query or list with no limit or pagination | Pagination (keyset over OFFSET), a cap, a projection of the fields needed |
| Unbounded memory: a static map or list that only grows, a cache with no size or expiry, reading a whole file or result set into memory | A bounded cache (Caffeine `maximumSize` plus expiry), streaming, a cap |
| Expensive objects built per request: HTTP or SDK clients, `ObjectMapper`, `Pattern`, `DateTimeFormatter`, `JAXBContext`, template engines | Build once and share them (all thread-safe); inject the shared bean. Not `MessageDigest`, `Cipher` or `Mac`: those are not thread-safe, so per use (cheap after warm-up) or per thread is right |
| Sequential independent remote calls on one request | A bounded parallel fan-out with a deadline: a virtual-thread-per-task executor, a timeout per call, each call failing soft, no shared mutable state |
| Blocking I/O on an event loop (Node, WebFlux, Netty); on virtual threads, long blocking inside `synchronized` before JDK 24, or (any JDK) inside a native call or a static initializer | Async APIs, `boundedElastic` or a worker pool; `ReentrantLock` before JDK 24 (or upgrade); move the blocking out of the native frame or initializer |
| Chatty remote calls: many small requests where one would do; the same call repeated in one request | A batch endpoint, request-scoped memoisation, a cache |
| No connection reuse: a client per call, responses not closed, keep-alive off, pool too small for the concurrency | One shared client; close or fully read bodies; pool sized from Little's Law |
| Repeated serialisation: the same object to JSON several times; `writeValueAsString` then bytes | Serialise once; write to the stream; reuse `ObjectReader`/`ObjectWriter` |
| Logging cost: string concatenation or `toString()` of big objects at a disabled level; logging every item in a hot loop | Parameterised logging (`{}`), a level guard for expensive arguments, a summary line |
| Algorithmic: O(n²) such as `list.contains` or a nested loop over two collections on a request path; sorting inside a loop | A `HashSet` or `HashMap` index; sort once |
| Regex compiled in a loop (`String.matches`, `replaceAll`, `split` with a regex) | A precompiled `static final Pattern`; `indexOf` for plain text |
| Boxing in hot loops; streams over tiny collections in very hot code | Primitive arrays or primitive streams; a plain loop, only where measured |
| Lock contention: `synchronized` around I/O or a whole method on a shared bean | Narrow the lock, use concurrent collections, or remove shared state |
| Large payloads: full objects where a few fields are needed, no compression on large text responses, items near DynamoDB's 400 KB limit | Projections and DTOs, gzip or br for text, large blobs in S3 with a pointer |
| Front end (served UI): large bundles, no cache headers on static assets, render-blocking scripts | Code splitting, `Cache-Control: max-age=31536000, immutable` on hashed files, `defer` |

Also check the other way: optimisations that cost more than they save (a hand-rolled cache in front of a fast local lookup, a parallel stream on a small list, an object pool for cheap objects, a premature async rewrite). Recommend removing them.

## Phase 3 – Estimate and prove

For each candidate:

1. **Is the path hot?** Name the entry point and its frequency. Not hot → drop it or list it under "checked and fine".
2. **Estimate the cost in numbers, with assumptions stated**: calls per request ("1 + N DynamoDB reads, N = 20 accounts → 21 round trips at about 5 ms = about 100 ms"), bytes ("a 1 MB Scan page per login"), allocations, threads held. Use Little's Law (in-flight = rate × latency) for pools and concurrency, and Amdahl's Law to check what share of the total the fix can remove. Never invent a figure: an estimate is labelled as one, with its inputs.
3. **Prove it where practical**, with `references/measurement.md`: a JMH benchmark for CPU and allocation claims in Java code; a timed test or call-counting test (count repository or client calls with a spy) for N+1 and chattiness; JFR or async-profiler for "where does the time go"; a load test (k6 with an arrival-rate executor, or Gatling) for latency and throughput claims, reporting p50, p95 and p99, not the mean. A finding without a measurement keeps its estimate and says "not measured".
4. **What is the simplest fix?** Prefer deleting work, then doing it once, then batching it, then doing it in parallel, then caching it. Caching comes last because invalidation and staleness are new problems.

**Severity**, on the `pr-review` scale, so performance findings sit in the same table as any other:

- **Critical**: an optimisation that exposes or corrupts data, shown with a scenario: a cache or shared object that serves one user's personal data to another, or a batch or parallel change that loses writes. Report it as that security or data-loss defect.
- **High** only if it can take a service down: unbounded growth that ends in `OutOfMemoryError`, thread or connection pool exhaustion, an event loop blocked for seconds. Show the failing scenario.
- **Medium**: an unbounded resource (memory, queue, cache) that won't yet take the service down, O(n²) or worse on a request path, N+1 remote calls on a hot path, a `Scan` (or an unindexed full read) on a request path.
- **Low**: everything else.
- **Effort**: S, M or L, as the contract defines.

With `--report-only` (or `--diff` without `--fix`), go to Phase 5.

## Phase 4 – Fix (with `--fix`)

Most valuable first (High, then Medium, then Low; hot paths before warm ones), under the contract's **Fixing** rules, plus:

1. **Same results, same errors, same ordering** unless it was never promised. Batching must keep per-item error handling (DynamoDB `UnprocessedKeys` retried with backoff); parallelism must keep a bound and a deadline; a cache must have a size, an expiry and a stated staleness the caller accepts.
2. **Show the gain** where practical: a call-count assertion (the N+1 test asserts one batch call), a JMH result before and after, or a timing test with a generous bound so it isn't flaky. Put the numbers in the commit message ("Batch account reads in AlertService").
3. **Never trade correctness, security or readability for a micro-gain.** No removing validation, auth checks or logging that audits need; no `Unsafe`, hand-rolled concurrency or caching of personal data across users to save microseconds. For a CPU or latency micro-optimisation whose honest gain is under about 1% of the request's time, drop the change (fixes for unbounded resources, pool exhaustion or scans stay, whatever their latency gain).

## Phase 5 – Report

One findings table, most severe first:

| # | `file:line` | Area | Issue | Evidence or estimate | Severity | Fix | Effort |
|---|---|---|---|---|---|---|---|
| 1 | `alerts/AlertService.java:57` | db | `getItem` per account in a loop at login | 1 + N reads, N ≈ 20 → about 100 ms at 5 ms each (estimate); spy test counts 21 calls | Medium | One `BatchGetItem` (≤ 100 keys), retry `UnprocessedKeys` | S |
| 2 | `web/ReportController.java:40` | latency | `new ObjectMapper()` per request | JMH: 48 µs → 3 µs per call | Low | Inject the shared mapper | S |

Then the contract's run-alone lines: **Checked and fine** (for example "clients shared and pooled; queries keyed; login fan-out parallel with a deadline; caches bounded"), the commits with before and after numbers, **Needs a decision** (schema, index, API or infrastructure changes, new dependencies, L-effort work) and **Suppressed by review rules**.

Under a caller, return the contract's `rows` (the scenario is the cost estimate or measurement) or `table`.

## References

- `references/checklist.md`: signs to grep for and questions to confirm, by area (latency, memory, throughput, startup, io, db, frontend), plus Python and Node.
- `references/jvm.md`: GC choice, allocation, escape analysis, boxing, strings, collections, streams, virtual threads and pinning (before and after JDK 24), thread and connection pools, Spring Boot and Jackson costs.
- `references/data-access.md`: N+1, batching, pagination, projections and indexes in SQL and JPA, and DynamoDB (Query versus Scan, hot partitions, batch APIs, read consistency, item size, GSI cost).
- `references/measurement.md`: methodology (USE, RED, percentiles, tail latency, Little's and Amdahl's laws), JMH, JFR, async-profiler, heap dumps, k6 and Gatling recipes, and Python and Node profilers.
- `references/sources.md`: the sources behind this skill.
