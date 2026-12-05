---
name: dynamodb-optimizer
description: Review and fix DynamoDB use - scans that should be queries, unused indexes, hot partitions, dropped batch items, TTL mistakes, capacity cost. Use for "dynamodb review", "GSI". Not for other databases (perf-review). Args - [path] [--report-only] [--fix] [--focus LIST] [--out FILE].
license: Apache-2.0
---

# DynamoDB optimizer

Find where a codebase uses DynamoDB in a way that loses data, costs more than it needs to, or will throttle under load, and fix it with **the smallest change that is correct, cheaper and proved by a test**.

DynamoDB rewards designing from access patterns: every frequent read should be a `GetItem` or a `Query` on a key the schema was built for. Most findings are a mismatch between the patterns the code has today and the keys and indexes the tables have. Correctness comes first (truncated pages, dropped batch items, lost updates), then cost and latency. **"No change needed" is a valid result.**

This skill runs as part of `deep-review` (whole project), not on every PR; `perf-review` covers DynamoDB basics on a PR's diff. Timeouts, retries and request limits belong to `resiliency`: flag their absence on DynamoDB clients and point there. General hot-path work (N+1 across services, per-request objects) belongs to `perf-review`; its `references/data-access.md` has the DynamoDB basics this skill builds on.

It follows the audit contract (`${CLAUDE_SKILL_DIR}/../AUDIT-CONTRACT.md`): modes, ground rules, severity, fixing and return shapes are defined there; this file holds only what is specific to DynamoDB. Branch prefix: `dynamodb/`.

## Arguments

The contract's modes (there is no `--diff`: `perf-review` covers DynamoDB basics on a PR), plus:

- A path or module → that scope, with the table definitions it uses even when they live outside it.
- `--focus keys,indexes,queries,ttl,capacity,consistency,transactions,cost,tests` → only those areas (default all).

## Phase 0 – Ground rules

1. The contract's ground rules. The design doc's data model and scale notes (expected traffic, accepted trade-offs) settle the findings they cover.
2. **Never touch real tables.** No calls to an AWS account (no `describe-table`, no scans of real data, no `update-table`) without the user's say-so. Work from code, IaC and DynamoDB Local or Testcontainers.
3. Learn the stack: SDK and version (Java v2 low-level `DynamoDbClient` or Enhanced Client, boto3 client or resource, JS v3 `DynamoDBDocumentClient`), where tables are defined, capacity mode, and how tests reach DynamoDB (Local, Testcontainers, LocalStack, mocks).

## Phase 1 – Inventory

Read `references/checklist.md` now; read `references/modeling.md` for keys and indexes, and `references/sdk-java.md` for the client code (it has boto3 and JS notes).

1. **Tables.** Find every definition: CDK (`new Table`, `TableV2`, `addGlobalSecondaryIndex`), CloudFormation and SAM (`AWS::DynamoDB::Table`, `AWS::Serverless::SimpleTable`), Terraform (`aws_dynamodb_table`), code (`createTable`, `CreateTableRequest`, `updateTimeToLive`, Enhanced `createTable`), and config (table names, endpoints). For each: partition and sort key with types, every GSI and LSI with its keys and projection, TTL attribute and whether TTL is enabled, streams and their consumers, capacity mode, global-table replicas. When IaC and code-created tables disagree, that is a finding.
2. **Access patterns.** Grep for every `getItem`, `query`, `scan`, `batchGetItem`, `batchWriteItem`, `transactWriteItems`, `transactGetItems`, `putItem`, `updateItem`, `deleteItem` (and Enhanced, boto3 and JS equivalents; `references/checklist.md` has the grep). For each call record `file:line`, table and index, key condition, filter, projection, consistency, condition expression, pagination handling and **frequency**: request path (name the entry point) or batch job, with an estimate ("login: once per session"; "nightly sweep").
3. **Readers and writers.** Per table, which modules read and write it, and which attributes each writes. A writer that sets an attribute another reader filters on (a TTL, a status that drives a sparse index) links the two.

## Phase 2 – Match access patterns to the schema

For every access pattern ask: is this the cheapest correct way to answer it with this schema, and is the schema right for it? Look for at least these, each with `file:line` evidence:

| Issue | Focus | Usually fixed by |
|---|---|---|
| Pagination ignored: one `query` or `scan` call, `LastEvaluatedKey` never read, so results past 1 MB or `Limit` are silently dropped | queries | The SDK paginator, or a loop on `LastEvaluatedKey`; a deliberate single page returns the cursor |
| `UnprocessedItems` or `UnprocessedKeys` from a batch call not retried | queries | Loop with exponential backoff and jitter, bounded; fail loudly when it gives up |
| Read-modify-write (get, change, put) with no condition: concurrent writers lose updates | transactions | A condition expression or a version attribute (Enhanced `@DynamoDbVersionAttribute`); `UpdateItem` with `SET`/`ADD` instead of get then put |
| A non-idempotent write retried (atomic counter `ADD`, append) by the SDK or the caller | transactions | A condition on the expected value, an idempotency key item, or `ClientRequestToken` on a transaction |
| `Scan` on a request path, or a scan with a filter that a key could answer | queries | `Query` on the base table or on a new GSI keyed for the pattern |
| A `FilterExpression` doing a key's job: a range on a time or a prefix that could be the sort key | queries, keys | `KeyConditionExpression` with `between`, `begins_with`, `<`, `>` on the sort key (or a GSI sort key) |
| No `ProjectionExpression` where a few attributes of large items are needed | queries, cost | A projection (saves bandwidth and parsing, not read units); a GSI with a narrow projection when it is hot |
| A GSI no code queries | indexes, cost | Remove it (needs approval; see Phase 4) |
| A GSI with `ALL` projection where `KEYS_ONLY` or `INCLUDE` would serve every query on it | indexes, cost | Narrow the projection (a new index plus a cut-over; projections can't be changed in place) |
| An LSI where a GSI fits: no strongly consistent need on it, or item collections that can grow past 10 GB | indexes | A GSI; LSIs are fixed at creation, share the table's throughput and cap each partition key at 10 GB |
| An index or a filter over "items in state X" (open, pending, unsent) | indexes | A sparse GSI: write its key attribute only while the item is in that state |
| Low-cardinality or time-bucketed partition key on a hot write path (status, today's date, one tenant, a global counter) | keys, capacity | Higher-cardinality keys, or write sharding with a calculated suffix (a data-model change) |
| Unbounded item collection: one partition key collecting items forever | keys | A time-bucketed key, TTL, or archiving; a hard stop if the table has an LSI (10 GB) |
| `TransactWriteItems` where one conditional write on one item would do | transactions, cost | `PutItem`/`UpdateItem` with a condition (half the cost) |
| `ConsistentRead(true)` where no read-your-own-write is needed; or eventual reads (or GSI reads) right after a write that the flow depends on | consistency | Eventual reads (half the cost); or a base-table strongly consistent read, or return the written item (`ReturnValues`) |
| Items or attributes near 400 KB, or large rarely-read blobs read on hot paths | cost | S3 with a pointer, a separate item under the same key, or compression (loses filtering) |
| TTL attribute stored in milliseconds, as a string, or as an ISO date; TTL not enabled on a table whose code sets it; TTL enabled on an attribute nobody writes | ttl | A Number in epoch seconds; enable TTL in IaC or table-creation code |
| Reads that return expired items TTL hasn't deleted yet (deletion can lag days) | ttl | A filter or a check on the TTL attribute on every read that must not see expired items; a condition on updates |
| A client built per request, no call timeouts, unbounded SDK retries, Enhanced `TableSchema` built per call | capacity | One shared client and schema; timeouts and retry mode per `resiliency` |
| Tests that mock away the request shape, or no test reaches real DynamoDB semantics | tests | DynamoDB Local or Testcontainers tests for conditions, pagination and TTL filtering; request-shape assertions otherwise |

Also check the other way: needless complexity (single-table design forced onto a few unrelated entities, DAX in front of a write-heavy or strongly consistent workload, manual sharding of a table with tiny traffic). Recommend removing it.

## Phase 3 – Estimate the impact

Read `references/costs.md` now. For each finding, put a number on it with stated assumptions:

- **Read and write units per call**, and calls per request or per run ("Scan of a 2 GB table with a filter: about 262,000 RCU eventually consistent per run, whatever the filter returns"; "Query on a GSI: 1 RCU for up to 8 KB").
- **Cost per month** where traffic is known (on-demand request prices or provisioned units from the design doc or a stated assumption), and **latency** (round trips × about 5–10 ms).
- **Correctness exposure**: how many items or requests can be lost ("users with more than about 250 sessions at 4 KB lose the rest").

Never invent a figure: an estimate is labelled as one, with its inputs.

**Severity**, on the `pr-review` and `deep-review` scale:

- **Critical**: an access that exposes or destroys data across users or tenants, shown with a scenario: a read or write whose key comes from the client without being bound to the caller's id (another user's items returned or changed), or a delete, key change or TTL enablement that removes live items. Report it as that security or data-loss defect.
- **High**: data loss or truncation (pagination ignored, unprocessed items dropped, read-modify-write races without a condition, non-idempotent writes retried), or a scan on a hot request path that can throttle the table.
- **Medium**: cost or latency multiplied: filters instead of keys, unused or over-projected GSIs, strongly consistent reads where eventual would do, transactions where a conditional write would do, wrong TTL type or TTL not enabled, expired items served, a hot partition key under expected load, a scan on a warm path.
- **Low**: everything else.
- **Effort**: S (under an hour, one file), M (a few files, one PR), L (a schema or key change with a migration; list it under "Needs a decision").

With `--report-only`, go to Phase 5.

## Phase 4 – Fix (with `--fix`)

High first, then Medium, then Low, under the contract's **Fixing** rules (a pinning test covers more than one page and a conflicting write), plus:

1. **Each fix needs a test that fails without it.** Prefer the project's DynamoDB Local or Testcontainers integration tests (they enforce conditions, key schemas and pagination); otherwise a mocked-client test that asserts the request shape (the key condition, the projection, `ConsistentRead`, the condition expression) or the behaviour (a second page is fetched; unprocessed items are re-sent). `references/sdk-java.md` has the test recipes. DynamoDB Local differs from the service in places (no throughput limits, sequential parallel scans, no `TransactionConflictException`, indexes `ACTIVE` at once, reads that look strongly consistent so GSI lag never shows), so don't test those there.
2. **Never trade correctness for cost.** A cheaper read that can return stale or expired data where the flow can't accept it is not a fix. Keep error handling per item.
3. **Schema changes** (a new or removed GSI, a new key, TTL) go in the IaC or table-creation code, never only in the console. Then:
   - **Add a GSI**: online, with a backfill DynamoDB runs itself; writes can throttle during the backfill if the index is under-provisioned. Ship the index first and switch readers to it in a later change, or guard the reader until the index is `ACTIVE`.
   - **Enable TTL**: safe, but it starts deleting every item whose attribute is already in the past (up to five years back); check what that removes first.
   - **Irreversible or breaking**: dropping a GSI, LSI or table; changing a key or a projection (a new index or table plus a migration); changing the TTL attribute's meaning. List each under "Needs a decision" with the migration plan (dual write, backfill, cut over readers, remove the old one) and the rollback. Apply them only when the user approves in the session, or when the repo's own rules (`CLAUDE.md`, memory) say to proceed without sign-off; then apply them in their own commit and describe them at the top of the PR body under "Schema changes".
4. Persisted attribute names are part of the contract's "persisted data". DAX and Testcontainers are new dependencies.

## Phase 5 – Report

**Inventory** (one row per table):

| Table | Keys (PK / SK) | Indexes (keys, projection) | TTL | Streams | Readers | Writers |
|---|---|---|---|---|---|---|
| `orders` | `customerId` S / `createdAt#orderId` S | GSI `open-orders` (`status` / `createdAt`, KEYS_ONLY, sparse) | `expiresAt` (on) | on → `OrderEvents` | `OrderController`, `ReportJob` | `OrderService` |

**Findings**, most severe first:

| # | `file:line` | Table | Issue | Evidence and estimate | Severity | Fix | Effort |
|---|---|---|---|---|---|---|---|
| 1 | `sessions/SessionStore.java:142` | `sessions` | `scan` with `userId = :u` filter on sign-out-everywhere | Reads the whole table per call: 1 GB → about 131,000 RCU eventually consistent (estimate) | High | GSI `by-user` (`userId`, KEYS_ONLY) and a paginated `Query` | M |

Then the contract's run-alone lines: **Checked and fine** (for example "all queries paginate; batch writes retry unprocessed items; TTL in epoch seconds and enabled; clients shared"), the commits with the test that proves each, **Needs a decision** (schema and key changes, index removals, migrations, L-effort work, each with its rollback) and **Suppressed by review rules**.

Under a caller, return the contract's `table` with the inventory table. `deep-review` files the correctness findings (pagination, unprocessed batch items, races without conditions) under Correctness, the rest under Performance.

## References

- `references/checklist.md`: greps and questions by focus area (keys, indexes, queries, ttl, capacity, consistency, transactions, cost, tests).
- `references/modeling.md`: access-pattern-first design, partition and sort keys, GSI and LSI choice, projections, sparse and overloaded indexes, write sharding, time series, many-to-many, single-table trade-offs.
- `references/sdk-java.md`: SDK for Java v2 low-level and Enhanced Client (client reuse, timeouts, retry mode, paginators, batch retry, conditions, versioning, transactions, TTL types, tests), with boto3 and JS SDK v3 notes.
- `references/costs.md`: read and write unit arithmetic, index and transaction costs, capacity modes, worked estimates.
- `references/sources.md`: the sources behind this skill.
