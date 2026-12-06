---
name: java-style
description: Apply the Google Java Style Guide - google-java-format via Spotless, Checkstyle google_checks, Error Prone, a CI gate, small fixes. Not for upgrades (java-modernizer). Args - [path] [--diff] [--fix]
license: Apache-2.0
---

# Java style

Makes a Java codebase follow the [Google Java Style Guide](https://google.github.io/styleguide/javaguide.html) and keeps it there:

- **formatting** by google-java-format, through Spotless, never by hand;
- **the rest of the guide** (naming, imports, Javadoc, programming practices) checked by Checkstyle's bundled `google_checks.xml`, with Error Prone catching the bug-prone patterns the guide warns about;
- **a CI gate** that fails on any violation, so the code stays professional after this run.

It follows the audit contract (`${CLAUDE_SKILL_DIR}/../AUDIT-CONTRACT.md`) for modes, ground rules, severity and return shapes. It builds by default, like `documenter`. Branch prefix: `style/`.

## Arguments

The contract's modes, plus:

- A path → that module (default: every Java module in the repository).
- `--diff [base]` → only the Java files the change touches. This is how `pr-review` calls it: report-only by default, returning `rows`. Nothing Java changed → `java-style: not applicable (no Java change)`.
- `--fix` → the default when run alone: set up the tools if missing, then fix.
- `--report-only` → report the setup gaps and violations; change nothing.

## Phase 1 – Inventory

1. **Build:** Maven (`pom.xml`, `./mvnw`) or Gradle (`build.gradle(.kts)`, `./gradlew`); single or multi-module. Read the release (`maven.compiler.release`, toolchains).
2. **Existing tooling:** Spotless, fmt-maven-plugin, google-java-format, Checkstyle (which config), Error Prone, PMD, SpotBugs, an `.editorconfig`, IDE settings committed to the repo. Never run two formatters: replace a different formatter only with the user's yes.
3. **Versions** come from Maven Central (`https://search.maven.org/solrsearch/select?q=g:<group>+AND+a:<artifact>&rows=1&wt=json`) and each tool's release notes, never from memory. Pick the newest release at least two weeks old that supports the project's JDK. google-java-format and Error Prone need `--add-exports` flags on JDK 16 and later: read their install docs for the exact list.
4. **Baseline:** run the build once with the checks in report mode, and count violations by rule. Those counts set the plan and appear in the report.

## Phase 2 – Set up (once per project)

Read `references/setup.md` now. It has the Maven and Gradle snippets.

1. **Spotless** with `googleJavaFormat()` (the default style, not AOSP), `removeUnusedImports()`, and `importOrder()` left to google-java-format. Bind `spotless:check` to `verify` (Maven) or `check` (Gradle).
2. **Checkstyle** with the bundled `google_checks.xml` (`configLocation` = `google_checks.xml`). Fail the build: `failOnViolation` true and `violationSeverity` = `warning`, because google_checks reports at warning level. Keep any project suppressions in a committed `checkstyle-suppressions.xml`, each with a reason.
3. **Error Prone** through the compiler plugin (Maven: `-XDcompilePolicy=simple`, `-Xplugin:ErrorProne` and the `--add-exports`/`--add-opens` in `.mvn/jvm.config`; Gradle: the `net.ltgt.errorprone` plugin). Errors fail the build; warnings are reported and fixed in Phase 4.
4. **CI:** the existing build workflow already runs `verify` or `check`, so the gate comes for free. Otherwise add the step to it rather than a new workflow, and keep actions SHA-pinned.
5. **Editor:** an `.editorconfig` with 2-space indent and a 100-column limit, so editors match the formatter.

Commit the setup alone: `Style: set up google-java-format, Checkstyle and Error Prone`.

## Phase 3 – Format

If Error Prone errors stop the build, fix them first, each in its own commit (Phase 4's rules): the formatting commit must be proved by a green test run, and it can't be while the build fails.

Run `spotless:apply` (or `spotlessApply`) once over the whole scope, build, and run the tests. google-java-format 2.0 and later also run a small cleanup pass (redundant semicolons, `@Foo()` → `@Foo`, parentheses around a single lambda parameter); those changes belong in this commit too, and they don't change behaviour. Commit it alone, `Style: apply google-java-format`, with no other change, so reviewers can skip it. Then add that commit's SHA to `.git-blame-ignore-revs`, so `git blame` skips it, in a second commit.

## Phase 4 – Fix the rest

Read `references/google-java-style.md` now: the rules by section, which tool checks each, and the ones only a reviewer can judge.

Fix by rule, one rule per commit (`Style: <rule> - <summary>`), highest severity first:

| Severity | What |
|---|---|
| High | An Error Prone error, or a pattern the guide forbids for correctness: a caught exception ignored without a comment, a missing `@Override`, a `switch` falling through without a comment, `finalize()` |
| Medium | Naming against the guide (packages, classes, methods, constants, parameters, type variables); wildcard imports; missing braces; more than one top-level class per file; missing Javadoc on a public type or member that isn't self-explanatory |
| Low | Javadoc form (a summary fragment, the block-tag order), line length the formatter couldn't fix, one variable per declaration, `long` literals with a lowercase `l` |

- **Behaviour first.** Renames update every caller. A rename of public API, a serialized field, a JSON or wire name, a reflection or DI target, or a config key is not done here: list it under Needs a decision.
- **Javadoc** content belongs to `documenter`. Report missing Javadoc here and hand the writing to `documenter` (`--fix` on the same scope) rather than writing it twice.
- **Suppressions** need a reason: `@SuppressWarnings("checkstyle:<Check>") // <why>` or an entry in the suppressions file. Never suppress just to pass.
- After each commit, build and run the tests of the changed modules. A rule that would need a behaviour change stays Open with the reason.

## Phase 5 – Report

The contract's table, one row per rule (counts before and after, files touched), plus:

- **Setup:** the tools and versions added, and the CI step that gates them.
- **Baseline and final** violation counts by tool.
- **Needs a decision:** API renames, formatter replacement, large Javadoc gaps for `documenter`.

Run alone, ship it as one PR through `pr-review`: setup, format and fixes as separate commits. Under `pr-review` (`--diff --report-only`), return `rows` for violations in the changed lines only. Pre-existing violations elsewhere in a touched file are Low, and don't block the PR.

**Not for:** moving code to newer language features (`java-modernizer`), design smells (`design-patterns`), or writing doc comments (`documenter`).
