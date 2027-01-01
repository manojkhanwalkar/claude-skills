---
name: ui-optimizer
description: Speed up a web UI - heavy images, blocking code, lazy loading; create and run Lighthouse tests and CI budgets. Use for "Lighthouse". Args - [path] [--url URL] [--diff [base]] [--fix] [--ci]
license: Apache-2.0
---

# UI optimizer

Make a web UI load and respond faster, measured by Lighthouse and the Core Web Vitals, with **the smallest change that moves a number**. Three levers carry most of the gain: images (bytes, dimensions, format, priority), what runs before the first paint (render-blocking scripts, CSS and fonts), and where the fold falls (above it: load early and at high priority; below it: lazy-load and defer).

Targets, at the 75th percentile of real visits: **LCP 2.5 s or less, INP 200 ms or less, CLS 0.1 or less**. Lab runs can't measure INP; Total Blocking Time (TBT) is its lab proxy. A Lighthouse performance score of 90+ on the mobile preset is the default lab goal.

Owned elsewhere: server latency, APIs and caches behind the page (`perf-review`; its `frontend` focus points here); accessibility (`ada-compatibility`: a speed fix never removes alt text, focus styles or captions, and new markup stays accessible); timeouts and retries (`resiliency`).

It follows the audit contract (`${CLAUDE_SKILL_DIR}/../AUDIT-CONTRACT.md`): modes, ground rules, severity, fixing and return shapes are defined there; this file holds only what is specific to UI performance. Branch prefix: `ui/`.

## Arguments

The contract's modes, plus:

- A path → the UI's source root (default: detect it, Phase 0). `--url URL` → the page or pages to measure (repeat it; default: the app's local server, Phase 2).
- `--diff [base]` → only changed UI files, with the scanner and a Lighthouse run of the pages they render. No UI file changed → "ui-optimizer: not applicable (no UI changed)".
- `--ci` → also add Lighthouse CI to the repository (Phase 5): config, budgets and a workflow.
- `--out FILE` → the header also names the Lighthouse version.

## Phase 0 – Ground rules

1. The contract's ground rules, with the serve command alongside build and test. The design doc's performance budgets and supported browsers settle the findings they cover.
2. **Downloads.** Lighthouse, `@lhci/cli`, `sharp` and Playwright come from npm: the contract's download rule applies to the first `npx` of each, unless the project already depends on it. A CI workflow or build plugin is a new dependency.
3. **Measure only what you may load.** Local builds and preview servers by default. A staging or production URL only when the user names it; Lighthouse sends real requests, so never point it at a page that changes state (checkout, forms) or at someone else's site.
4. Learn the stack: framework and renderer (static HTML, React with Vite or Next.js, Vue or Nuxt, Angular, Svelte or SvelteKit, Astro, server templates such as Thymeleaf or Jinja), its image component (`next/image`, `@nuxt/image`, Angular `NgOptimizedImage`, Astro `<Image>`), its build tool and how assets are served (CDN or image service, cache headers). `references/frameworks.md` has each one's idioms.

## Phase 1 – Static scan

Read `references/checklist.md` now. Then run the bundled lead finder over the UI source and static assets:

```bash
python3 -I "${CLAUDE_SKILL_DIR}/scripts/ui_scan.py" <ui dirs>              # --json for machine output
git diff --name-only <base>...HEAD | python3 -I "${CLAUDE_SKILL_DIR}/scripts/ui_scan.py" --files-from -
```

It reports heavy image files (over 200 KiB, SVG over 50 KiB), images wider or taller than 2560 px, large GIFs, `<img>` without width and height or without a loading decision, lazy plus high-priority conflicts, eager iframes, blocking `<script src>`, CSS `@import`, `@font-face` without `font-display`, and whole-library imports. It reports on stderr what it could not scan (over 2 MB, binary or UTF-16, unreadable, a tag longer than 4,096 characters, a tag it cannot read (an unpaired quote or brace), or a file you named that it leaves out), up to 50 names and then the count per reason: check those by other means and list them in the report. It leaves out other file types and test files in a folder or a list without a word. It exits 2 when a path on the command line doesn't exist; a deleted file in a `--files-from` list is only a note. Thresholds change with `--max-kib`, `--max-svg-kib` and `--max-px`. Every hit is a lead: confirm it by reading the code and, where it matters, by Lighthouse.

Also look, by reading, for what a scanner can't see: the LCP element and how it is discovered (in the HTML, or only after JavaScript or CSS runs), components rendered on every route that could load on interaction, third-party tags (analytics, chat, A/B testing, embeds), hydration of mostly static pages, and long synchronous work in event handlers.

## Phase 2 – Measure with Lighthouse

Read `references/lighthouse.md`. In short:

1. Build for production and serve it locally (`npm run build && npm run preview`, `next build && next start`, the project's own command). Never measure a dev server: unminified bundles and hot reload make every number wrong.
2. Pick the pages: the home or landing page, the busiest route, and the heaviest page (largest images or most JavaScript); with `--diff`, the pages the changed files render.
3. Run Lighthouse (version 13 needs Node 22.19+) on the **mobile preset** (the default, throttled) and once on `--preset=desktop`, **three runs per page**, and keep the median run's report. Save JSON reports under `.lighthouseci/` or the scratchpad, never committed unless `--ci` asks.
4. Record per page: performance score, LCP, TBT, CLS, FCP, Speed Index, total bytes, JavaScript bytes, image bytes, the LCP element and its phases (time to first byte, load delay, load time, render delay), and the failing insights (image delivery, render-blocking requests, LCP discovery, legacy JavaScript, unused JavaScript and CSS, layout-shift culprits, third parties). Lighthouse 13 replaced many audits with insight audits: read the ids from the report, don't assume old ones.
5. **Find the fold.** Lighthouse's viewport is 412 × 823 on mobile and 1350 × 940 on desktop. Above-the-fold elements are those whose box starts inside that viewport on load; the LCP element is always above it. Use the report's LCP element and screenshot, and for a list of images, the box positions from a Playwright or Puppeteer script (`references/lighthouse.md`, "Fold map") when the project already has one of them; otherwise judge from the layout.

## Phase 3 – Decide what to change

Map each lead and each failing insight to a fix in `references/checklist.md`, then rank by **expected gain on the failing metric**. Lighthouse estimates savings per insight (bytes and milliseconds); use them, and say they are estimates.

**Severity**, on the contract's scale: **High** when a page fails a Core Web Vital by a wide margin on the mobile preset (LCP over 4 s, TBT over 600 ms, CLS over 0.25) because of a fixable cause, or one asset over 1 MB on a landing route; **Medium** for a failing metric, an LCP image that is lazy-loaded or discovered late, a render-blocking third-party script, images two or more times larger than displayed on a key route, or no width and height on above-the-fold images; **Low** for the rest. Accessibility regressions are never traded for speed.

**Above versus below the fold** decides most image and component fixes:

| | Above the fold | Below the fold |
|---|---|---|
| Images | Eager (no `loading="lazy"`); the LCP image only gets `fetchpriority="high"` (and a `<link rel="preload">` when it is a CSS background or discovered late); correct `srcset`/`sizes`; width and height | `loading="lazy"`, `decoding="async"`, width and height, `srcset`/`sizes` |
| Code | Rendered in the initial HTML (server or static render); critical CSS inline or first | Loaded on demand: dynamic `import()`, framework lazy components, `@defer`, hydration on visible or idle |
| Iframes and embeds | Rare; if needed, a static poster | `loading="lazy"` or a click-to-load facade |
| Long sections | Rendered normally | `content-visibility: auto` with `contain-intrinsic-size` |

With `--report-only` (or `--diff` without `--fix`), go to Phase 6.

## Phase 4 – Fix (with `--fix`)

Most valuable first, under the contract's **Fixing** rules. For each change:

1. **Images**: resize to the largest displayed size × 2 (device pixel ratio), serve AVIF or WebP with a fallback through `<picture>` or the framework's image component, compress (quality about 60-75 for photos), add `srcset` and `sizes`, set width and height, apply the fold rules above, replace large GIFs with muted looping video, and keep `alt` text. Commit the optimized files beside or instead of the originals as the project prefers; never delete an original the user may need without asking. Use the project's own pipeline (image component, build plugin, CDN transforms) first; a one-off conversion with `sharp`, `squoosh-cli`, `cwebp` or `avifenc` asks first (Phase 0).
2. **Async and deferred code**: `defer` (keeps order) or `async` (independent tags) on scripts; `type="module"` scripts are deferred already; third-party tags after load or on interaction, or through a facade; route-level code splitting and dynamic `import()` for below-the-fold and interaction-only components; break long tasks in handlers with `scheduler.yield()` (feature-detected, with a `setTimeout` fallback, since Safari lacks it); move heavy pure computation to a Web Worker. Never make code async that the first paint or a synchronous contract depends on (inline config read by later scripts, polyfills, consent managers that must run first).
3. **CSS and fonts**: inline critical CSS only where the framework supports it, load the rest without blocking, remove `@import` chains, `font-display: swap` (or `optional`), preload only the one or two fonts used above the fold, subset and self-host where licensing allows.
4. **Layout stability**: dimensions or `aspect-ratio` on media, reserved space for ads, embeds and late banners, transforms instead of layout properties in animations.
5. **Prove it**: after each commit, rebuild and re-run Lighthouse on the same pages and presets (three runs, median). Keep the change only when its target metric improved or a byte budget dropped with no other metric worse beyond run-to-run noise (about ±5 score points); otherwise revert it and say why.
6. One concern per commit ("Lazy-load below-the-fold product images", "Defer analytics until load"), with before and after numbers. Run the project's UI tests and the `ada-compatibility` scanner on changed files; nothing new may fail.

Public behaviour stays the same: no removed content, no changed URLs, no consent or analytics logic skipped. A fix that changes what users see (a placeholder, a facade, a different crop) is listed under Needs a decision unless it is invisible.

## Phase 5 – Lighthouse CI (with `--ci`, after approval)

Add Lighthouse CI so regressions fail the build: `lighthouserc.json` (collect from the built app with `staticDistDir` or `startServerCommand`, three runs per URL, the pages from Phase 2), assertions on the metrics and categories that pass today (set each budget just under the current median for scores and just above it for time and size limits, so it holds, then tighten as fixes land), resource-size budgets for scripts, images and total bytes, and a GitHub Actions workflow with actions pinned to commit SHAs and a read-only token, uploading reports as artifacts (temporary public storage only with the user's approval, since it publishes the report). `references/lighthouse.md` has the templates. When the repo has `.github/workflows/artifact-cleanup.yml`, add the new workflow to its `workflows:` list.

## Phase 6 – Report

One table, most severe first:

| # | Page / `file:line` | Area | Fold | Problem and evidence | Severity | Fix | Before → after | Status |
|---|---|---|---|---|---|---|---|---|
| 1 | `/` · `src/Hero.tsx:12` | Images | Above (LCP) | Hero `hero.jpg` 1.8 MB, 4000 px wide, `loading="lazy"`; LCP 5.1 s | High | 1600 px AVIF + `srcset`, eager, `fetchpriority="high"` | LCP 5.1 → 2.3 s; score 61 → 88 | Fixed `a1b2c3d` |

Then:

- **Scores**: per page and preset, before and after (score, LCP, TBT, CLS, total and JS bytes), with the Lighthouse and Chrome versions.
- **Needs a decision**: visible changes, new dependencies, CDN or hosting changes, framework upgrades, each with a recommendation.
- **Lighthouse CI**: added (files) or not, and the budgets set.
- The contract's other run-alone lines.

Under a caller, return the contract's `table` with the scores.

## References

- `references/checklist.md`: images, fold rules, scripts and async loading, CSS and fonts, layout stability, INP, third parties and caching, each with what to look for and the fix.
- `references/lighthouse.md`: running Lighthouse (CLI, presets, runs, reading reports and insights), the fold map script, and Lighthouse CI templates (config, budgets, workflow).
- `references/frameworks.md`: idioms per framework (Next.js, Nuxt, Angular, Vite with React or Vue, SvelteKit, Astro, server templates).
- `references/sources.md`: the sources behind this skill.
- `scripts/ui_scan.py`: the static lead finder (standard library only).
