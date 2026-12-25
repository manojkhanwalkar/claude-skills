---
name: java-style
description: Apply the Google Java Style Guide - google-java-format via Spotless, Checkstyle google_checks, Error Prone, a CI gate, small fixes. Not for upgrades (java-modernizer). Args - [path] [--diff] [--fix]
license: Apache-2.0
---

# Java style

Makes a Java codebase follow the [Google Java Style Guide](https://google.github.io/styleguide/javaguide.html) and keeps it there:

- **formatting** by google-java-format, through Spotless, never by hand;
- **the rest of the guide** (naming, imports, Javadoc, programming practices) checked by Checkstyle's bundled `google_checks.xml`, with Error Prone catching the bug-prone patterns the guide warns about;
- **a gate** in the build (and CI) that fails on any violation, so the code stays professional after this run.

It follows the audit contract (`${CLAUDE_SKILL_DIR}/../AUDIT-CONTRACT.md`) for modes, ground rules, severity and return shapes. Run alone it builds by default, like `documenter`, after the one approval below. Branch prefix: `style/`.

## Arguments

The contract's modes, plus:

- A path → that module (default: every Java module in the repository).
- `--diff [base]` → only the Java files the change touches. This is how `pr-review` calls it: report-only, returning `rows`. Nothing Java changed → `java-style: not applicable (no Java change)`. See **Under pr-review** for a project without the setup.
- `--fix` → the default when run alone: set up the tools if missing, then fix.
- `--report-only` → report the setup gaps and violations by reading the code; change nothing and download nothing.

## Approval

The setup adds build plugins (Spotless, Checkstyle, Error Prone), changes the compiler's annotation-processor path, adds JVM flags in `.mvn/jvm.config`, and downloads those tools on the first build: the contract's "Downloads ask first" and its Fixing rules. Ask once, before Phase 2, naming the tools and the files they change. A standing rule in the user's `CLAUDE.md` that asks for this setup (for example "Java follows the Google Java Style Guide; every Java project gets java-style's setup") is that approval; say which rule you are acting on.

## Phase 1 – Inventory

1. **Build:** Maven (`pom.xml`, `./mvnw`) or Gradle (`build.gradle(.kts)`, `./gradlew`); single or multi-module. Read the release (`maven.compiler.release`, toolchains) and whether the compiler forks or uses toolchains (Error Prone's flags then move, see `references/setup.md`).
2. **Existing tooling:** Spotless, fmt-maven-plugin, google-java-format, Checkstyle (which config), Error Prone, PMD, SpotBugs, annotation processors on the classpath (Lombok, MapStruct, AutoValue), an `.editorconfig`, IDE settings committed to the repo. Never run two formatters: replace a different formatter only with the user's yes.
3. **Versions** come from Maven Central (`https://repo1.maven.org/maven2/<group path>/<artifact>/maven-metadata.xml`, with each release's date from its POM's `Last-Modified`) and each tool's release notes, never from memory. Pick the newest release at least two weeks old that supports the project's JDK. google-java-format and Error Prone need `--add-exports` flags on JDK 16 and later: read their install docs for the exact list.
4. **Baseline:** the tests' status and coverage (from green CI, or one run). Violation counts come after setup (Phase 2), since counting needs the tools.

## Phase 2 – Set up (once per project)

Read `references/setup.md` now. It has the Maven and Gradle snippets.

1. **Spotless** with `googleJavaFormat()` (the default style, not AOSP), `removeUnusedImports()`, and import order left to google-java-format. Bind `spotless:check` to `verify` (Maven) or `check` (Gradle).
2. **Checkstyle** with the bundled `google_checks.xml` (`configLocation` = `google_checks.xml`). Fail the build: `failOnViolation` true and `violationSeverity` = `warning`, because google_checks reports at warning level.
3. **Error Prone** through the compiler plugin (Maven: `-XDcompilePolicy=simple`, `--should-stop=ifError=FLOW`, `-Xplugin:ErrorProne` and the `--add-exports`/`--add-opens` flags; Gradle: the `net.ltgt.errorprone` plugin). Errors fail the build. Warnings don't by default, so once Phase 4 has cleared them, make them fail too: `<failOnWarning>true</failOnWarning>` in the compiler plugin (Gradle: `options.compilerArgs.add("-Werror")`), in its own commit. Without it a new Error Prone warning lands silently and the gate only covers Checkstyle and formatting. If a warning can't be fixed yet, suppress it where it occurs with a reason (`@SuppressWarnings("<CheckName>") // <why>`) rather than leaving the gate off. Keep every annotation processor the project already uses in `annotationProcessorPaths`, since setting it turns off discovery on the classpath.
4. **CI:** the existing build workflow already runs `verify` or `check`, so the gate comes for free. Otherwise add the step to it rather than a new workflow, and keep actions SHA-pinned. A project with no CI at all: the build is the gate for now, and setting up CI is a separate change; say so in the report.
5. **Editor:** an `.editorconfig` with 2-space indent and a 100-column limit for Java, so editors match the formatter.
6. **Fast loop (Maven projects, rule 13):** with the style gates in place, coders still need a quick way to test and mutate. Copy the claude-skills repo's `templates/fast-loop/` folder (in a clone it is under the clone's `templates/`; in a plugin install, the `templates/` folder beside the skills folders) into the project (its tools folder, or the session scratchpad when the repo should not carry it) and add a short "Fast loop" section to the project's `AGENTS.md` using `references/setup.md`'s text. The gates stay Maven's: `spotless:apply`, `checkstyle:check` with Error Prone, the touched tests and one `verify` per batch. Skip it for Gradle (the scripts assume Maven's layout and a surefire report) and say so in the report.

Then count violations by rule (`checkstyle:check`, the Error Prone warnings of a clean compile): those counts set the plan and appear in the report.

## Phase 3 – Ship in three PRs

A squash merge (the PR-policy convention) rewrites commits, so a formatting commit's SHA on a branch never reaches the default branch, and a squash of formatting plus fixes can't be skipped in `git blame` without hiding the fixes. So the work ships in order:

1. **Format PR** (`style/google-java-format`): the formatter alone. Run google-java-format over the whole scope without committing the build setup (add Spotless to the build file, `spotless:apply`, restore the build file), so this PR changes Java sources only. google-java-format 2.0 and later also run a small cleanup pass (redundant semicolons, `@Foo()` → `@Foo`, parentheses around a single lambda parameter): those belong here too, and they don't change behaviour. Prove it: the tests pass, and the compiled classes match the default branch's (`javap -c -p -constants`, without line tables). Take it through `pr-review` and merge it first.
2. **Setup and fixes PR** (`style/google-java-style`), branched from the default branch after the format PR merged: the setup commit (Phase 2), then `.git-blame-ignore-revs` holding the format PR's squash commit (`gh pr view <n> --json mergeCommit --jq .mergeCommit.oid`), then the fixes (Phase 4), each in its own commit. If Error Prone errors stop the build, fix them first: no other commit can be verified while the build fails.
3. Record `Java style setup: <date>, <merge sha>` in the project memory once the second PR merges (`pr-review` reads it).

## Phase 4 – Fix the rest

Read `references/google-java-style.md` now: the rules by section, which tool checks each, and the ones only a reviewer can judge.

Fix by rule, one rule per commit (`Style: <rule> - <summary>`), on the contract's severity scale:

| Severity | What |
|---|---|
| Medium | An Error Prone error-level finding; a caught exception ignored without a comment in production code; a `switch` that falls through without a comment; `finalize()` |
| Low | Everything else the guide and its tools check: naming, wildcard imports, braces, one top-level class per file, a missing `@Override`, missing or malformed Javadoc (the same Low `pr-review` gives missing doc comments), line length, declarations, `long` literals |

The gate enforces every rule from the setup PR on, so a Low still has to be fixed or suppressed before that PR merges.

- **Behaviour first.** Renames update every caller. A rename of public API, a serialized field, a JSON or wire name, a reflection or DI target, or a config key is not done here: list it under Needs a decision, and keep the build green with a suppression that cites it (`<suppress checks="AbbreviationAsWordInName" files="Foo.java"/> <!-- public API: renaming waits for the owner, see PR #n -->`). The suppression goes when the decision lands.
- **Javadoc** content belongs to `documenter`. Report missing Javadoc here and hand the writing to `documenter` (`--fix` on the same scope) rather than writing it twice; check that its comments also satisfy the google_checks Javadoc rules.
- **Suppressions** need a reason: `@SuppressWarnings("checkstyle:<checkname in lowercase>") // <why>` (the check's own name, such as `checkstyle:googlemethodname`) or an entry in `checkstyle-suppressions.xml`. Never suppress just to pass.
- After each commit, build and run the tests of the changed modules. A rule that would need a behaviour change gets a cited suppression and an Open row.

## Phase 5 – Report

The contract's table, one row per rule (counts before and after, files touched), plus:

- **Setup:** the tools and versions added, the CI step that gates them (or "no CI: the build gates"), that Error Prone warnings fail the build, and whether the fast loop was copied and documented in `AGENTS.md` (or skipped, with the reason).
- **Baseline and final** violation counts by tool, and the tests and coverage before and after.
- **Needs a decision:** API renames (with their suppressions), formatter replacement, large Javadoc gaps for `documenter`.

## Under pr-review

`pr-review` calls `java-style --diff origin/<base> --report-only` on any PR that changes Java, and returns `rows` for violations in the changed lines only:

- **With the setup in place:** the build already ran the checks; report what they say about the changed lines. Pre-existing violations elsewhere in a touched file are Low.
- **Without it** (no Spotless, Checkstyle or Error Prone in the build): never set it up or download the tools in this mode. Check the changed lines by eye against `references/google-java-style.md`, and add one row: `Java style setup missing` (Low, Open), pointing to the setup that `pr-review` starts (its Java style setup step).

**Not for:** moving code to newer language features (`java-modernizer`), design smells (`design-patterns`), or writing doc comments (`documenter`).
