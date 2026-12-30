---
name: service-auth
description: Add auth for users, services and agents - OIDC, service tokens or mTLS, JWT checks, scoped A2A/MCP tokens, negative tests. Not for audits (owasp-top10) or crypto (crypto-review). Args - [path]
license: Apache-2.0
---

# Service auth

Adds authentication and authorization for **users**, **between services**, and **between agents**, with tests that prove unauthenticated, expired, wrongly addressed and wrongly scoped calls are refused. Other skills find missing authentication; this one puts it in place.

It follows the audit contract (`${CLAUDE_SKILL_DIR}/../AUDIT-CONTRACT.md`) for modes, ground rules and severity. Run alone on a path or project it reports first, then asks before building (`--fix` builds straight away). Branch prefix: `auth/`.

## Arguments

- A path → the services or modules in scope (default: the whole repository).
- `--users`, `--services`, `--agents` → one layer only (default: all three, one PR per layer).
- `--mtls` → service-to-service authentication by mutual TLS instead of client-credentials tokens.
- `--report-only` → the authentication matrix and gaps; no changes.
- `--fix` → build without asking first.

## Phase 1 – Map who calls whom

List every inbound entry point (HTTP routes, gRPC methods, A2A endpoints, MCP servers, queue consumers, webhooks) and every outbound call, and record how each authenticates today: none, API key, session, JWT, mTLS. Note what each endpoint should allow (public, any signed-in user, the owner only, an admin, one named service).

When a threat model exists, mark each gap against its NFRs: the threat table is in `docs/threat-model.md` or, for a public or unknown repository, `~/.claude/security-reports/<repo>/THREAT-MODEL.md` (`threat-model` Phase 5). When a spec exists, its auth NFRs are the target.

Ask the user before choosing an identity provider, a token issuer or a certificate authority: those are design decisions with operational cost.

## Phase 2 – Users (`--users`)

- OIDC login (authorization code with PKCE) through the stack's framework (Spring Security's OAuth2 client and resource server; the equivalent elsewhere).
- Sessions or tokens: server sessions with `HttpOnly`, `Secure`, `SameSite` cookies, or short-lived access tokens with refresh rotation. CSRF protection wherever cookies authenticate a state-changing request.
- Authorization on every route by default (deny unless allowed), with object-level checks (the caller owns the record) in the service layer, not just the route.
- Login, logout and failed attempts recorded without credentials.

## Phase 3 – Services (`--services`)

- **Tokens** (default): OAuth2 client credentials, one client per calling service, tokens checked for `iss`, `aud` (the callee, never a shared audience) and scope on every call; tokens cached until shortly before `exp`.
- **mTLS** (`--mtls`): a private CA, one certificate per service, the callee checks the client certificate's identity against an allow list; rotation before expiry.
- TLS on every hop between services, including inside the cluster or a deployed Compose network. A plaintext hop is a finding even when the network is "private". Local test-only stacks (`compose.e2e.yml`, `compose.observability.yml`) are exempt; the production hop is what counts.

## Phase 4 – Agents (`--agents`)

- A2A and MCP calls carry a token scoped to that hop: its own audience, the smallest scope that does the task, a short life.
- **Never pass the user's token through to a tool or downstream agent.** Exchange it (RFC 8693 token exchange) or use the agent's own identity with the user named as a claim.
- The agent card declares its authentication schemes; the server enforces them, including on task lookup and cancel (a task id is not a credential).
- MCP servers over HTTP follow the MCP authorization spec (OAuth 2.1, resource indicators); `owasp-llm-top10`'s MCP checks cover the rest.

## Phase 5 – Tokens, secrets and webhooks

- **JWT:** pin the algorithm (refuse `none` and HS/RS confusion); check `exp`, `nbf`, `iss` and `aud` with a small clock skew; keys published through JWKS and rotated, with the old key accepted only until its tokens expire.
- **Client secrets and API keys:** stored hashed (a slow hash, or HMAC with a server key for high-entropy keys), compared in constant time, shown once at creation, revocable.
- **Webhooks:** HMAC-SHA256 over the timestamp and raw body, compared in constant time; a timestamp window (five minutes); and delivery ids kept for the window plus clock skew in a store shared by every instance and expiring entries by TTL (bounded memory), to refuse replays. The receiver verifies before parsing.
- Secrets come from the environment or a secret store, never the repository.

## Phase 6 – Tests

For every protected endpoint, tests that send and expect refusal for:
- no token or credential (401);
- an expired token, a token for another audience, a token signed with an unknown key or `alg: none` (401);
- a valid token with the wrong scope or role, and another user's object id (403 or 404);
- a webhook with a bad signature, an old timestamp, or a replayed id (refused, nothing processed);
- for mTLS, a client certificate not on the allow list.

Plus one test per endpoint that the right caller still succeeds. Use the real security filter chain (a test server, not a mock that skips filters). **Never weaken an existing check to make a test pass**; stop and report instead.

## Phase 7 – Verify and report

1. Build and run the touched modules' tests; CI runs the full suite.
2. Run `security-review` on the diff, plus `owasp-llm-top10 --diff` when A2A or MCP auth changed, and fix their Critical, High and Medium findings (`owasp-top10` has no diff mode).
3. Write `docs/auth.md`: the authentication matrix (caller, callee, mechanism, audience, scopes), key and secret rotation steps, and how to get a token locally.
4. Add the ids of the tests that prove each auth NFR to its entry through `spec-author`; its status stays what the user set. When a threat model exists, mark the matching rows Mitigated with those tests, in the file that holds the full table (Phase 1); in a public or unknown repository, also add those rows to `docs/threat-model.md`, which lists only Mitigated and Retired ones.

Ship one PR per layer through `pr-review`, each with the contract's findings table for what was found and fixed.

**Not for:** a broad security audit (`owasp-top10`), PII and PCI controls (`compliance-check`), or LLM-specific risks (`owasp-llm-top10`).
