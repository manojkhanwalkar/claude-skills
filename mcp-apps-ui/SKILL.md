---
name: mcp-apps-ui
description: Add MCP Apps UIs to existing MCP tools - self-contained CSP-safe templates, masked PII, never built from model output, text fallback. Not for new servers (mcp-builder). Args - [path] [--tools LIST]
license: Apache-2.0
---

# MCP Apps UI

Adds interactive UIs (the MCP Apps extension) to an existing MCP server's tools: a score shown as a chart, a toggle for a state the user changes, results compared side by side. Templates are self-contained and CSP-safe, show no personal data beyond what the text result already shows (masked to the last four digits for identifiers), and every tool still returns a complete text result for clients without UI support.

`mcp-builder` builds servers and tools without UIs; this skill adds the UI layer to tools that already work.

Branch prefix: `mcp-ui/`. Ships as a PR through `pr-review`.

## Arguments

- A path → the MCP server module (default: find it; several → ask).
- `--tools LIST` → only these tools (default: the ranked list from Phase 1, confirmed with the user).
- `--report-only` → the ranking and plan only.

## Phase 1 – Choose the tools

List the server's tools and rank how much a view adds:
- **numbers best seen as a picture** (a score on a scale, a trend, a breakdown);
- **a state the user toggles** (locked or unlocked, on or off), where a control beats typing;
- **results to compare** (several sources side by side).

Skip tools whose text result already reads well. Confirm the list with the user.

## Phase 2 – Check the platform

Read the current MCP Apps specification and the server SDK's release notes (fetched once, cited): how a tool declares its UI resource (a `ui://` resource and the tool's `_meta` pointing to it), the resource MIME type, the host-to-UI messaging, and the CSP the host applies. Where the server's SDK lacks MCP Apps support, serve the `ui://` resource and the tool metadata by hand through the SDK's resource and metadata APIs, and record the gap in the README. Note which target hosts support MCP Apps today.

## Phase 3 – Templates

One self-contained HTML file per tool, committed as a fixed resource:
- inline CSS and JS only, **no outside requests** (no CDNs, fonts or images by URL), no `eval` or inline event-handler strings. The template's one fixed script is allowed by its hash (`script-src 'sha256-…'`, recomputed when it changes) or by the host's documented CSP, never by `'unsafe-inline'`; record which;
- data comes **only from the tool's structured result** (`structuredContent`), delivered by the host; rendered with `textContent` or DOM APIs, never `innerHTML` with result values;
- accessible: native controls, labels, keyboard use, visible focus, contrast (WCAG 2.2 AA, as `ada-compatibility` checks), and both light and dark themes from the host's theme.

## Phase 4 – Guardrails

- **Templates are fixed files, never generated or altered from model output** at run time.
- **Personal data:** the UI shows nothing the text result doesn't, and identifiers (SSNs, account and card numbers) only as the last four digits. The structured result is masked on the server, not in the template.
- **Actions** a user takes in the UI (unlocking a report, changing a setting) go back through the tool call with the same authorization, validation and confirmation the text path uses; the UI never calls the backend directly and never holds tokens. A tool that exists only for the UI's actions is declared with `visibility: ["app"]`, so the model cannot call it on its own; tools point to their view with `_meta.ui.resourceUri` (the flat `ui/resourceUri` key is deprecated).
- Treat everything from the host as untrusted input to the template.

## Phase 5 – Text fallback

Every tool still returns a complete, useful text `content` result alongside the structured one, so clients without UI support (and the model itself) lose nothing.

## Phase 6 – Tests

- Render each template in a headless browser (Playwright) under the same CSP (the hash-based policy or the host's): correct values shown, no console errors, no network requests, and an injected inline script or handler is blocked while the template's own hashed script runs. Ask before adding Playwright or axe when the project doesn't already use them, and pin their versions.
- A result containing HTML or script in a string field renders as text.
- No unmasked identifier appears in the DOM for a sample result with full values on the server side.
- axe checks on each template.
- The server's existing end-to-end test extended to fetch each `ui://` resource and check the tool metadata, plus one manual or automated check in a host that supports MCP Apps, recorded with the host and version.

## Phase 7 – Ship

Run `owasp-llm-top10 --diff` on the change (its MCP checks) and `ada-compatibility --diff`, fix their Critical, High and Medium findings, add a README section with a screenshot per UI and the supported hosts, and open the PR through `pr-review`.

**Not for:** building a new MCP server or client (`mcp-builder`), MCP security audits (`owasp-llm-top10`), or standalone web UIs (`ui-optimizer`, `ada-compatibility`).
