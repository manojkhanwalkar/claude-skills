---
name: design-patterns
description: Review and refactor code design (GoF, SOLID, DDD, Effective Java) - smells with file:line evidence, small tested refactors. Use for "design patterns", "code smells". Not for bugs (pr-review). Args - [path] [--diff [base]] [--report-only] [--fix] [--out FILE].
license: Apache-2.0
---

# Design patterns

Find the places where the code's design makes change, testing or reasoning harder than it needs to be, and fix them with **the simplest design that removes the problem**: sometimes a Gang of Four pattern, often a modern language idiom (a record, a sealed type, a lambda, constructor injection), and sometimes the removal of a pattern nobody needed.

Patterns are answers to recurring problems, not goals. A pattern earns its place only when it removes a problem that is **present now**: duplication, a change that keeps recurring in several places, a coupling that makes tests hard, a boundary that keeps leaking. **"No pattern needed" is a valid, often the best, result**, and this skill says so. Introducing patterns early or everywhere ("patternitis") is itself a finding.

Refactoring here means Fowler's definition: change the internal structure, keep the observable behaviour, in small steps with the tests green after each one.

It follows the audit contract (`${CLAUDE_SKILL_DIR}/../AUDIT-CONTRACT.md`): modes, ground rules, severity, fixing and return shapes are defined there; this file holds only what is specific to design. Branch prefix: `design/`.

## Arguments

The contract's modes, plus:

- `--diff [base]` → only the changed code and what it touches directly: its callers, and the types it implements or extends.
- `--out FILE` → for example `docs/DESIGN-REVIEW.md`.

## Phase 0 – Ground rules

1. The contract's ground rules. Also read the architecture docs and ADRs. A rule or decision that keeps a design on purpose ("keep the Java quirks", "no DI framework here") settles that finding.
2. Learn the project's idiom before judging it: language level (Java 17+ has records and sealed types; 21+ has pattern-matching `switch` and record patterns, so on 17 a type switch becomes polymorphism instead), framework (Spring's DI, AOP and events change which patterns are hand-written), and the patterns the code already uses on purpose. Match them; don't introduce a second way of doing the same thing.

## Phase 1 – Map

Size the map to the scope; with `--diff` this is a few minutes.

- **Modules and layers**: packages, what depends on what, where the domain, application, persistence and integration code live.
- **Hot spots of change**: `git log --format= --name-only --since="12 months ago" -- <scope> | sort | uniq -c | sort -rn | head -20`. A smell in a file that changes every week matters; the same smell in a file untouched for two years rarely does.
- **Tests**: which classes have unit tests, and how hard they are to construct in a test (a class that needs a database, a clock or a network to instantiate has a missing seam).
- **Size**: files over about 300 lines, classes with many fields or collaborators, methods over about 40 lines.

## Phase 2 – Detect

Read `references/catalogue.md` now: for each smell it gives the signs to grep for, the questions that confirm it, the pattern or principle that fixes it, the modern-Java form, and when to leave it alone. For a module or the whole project, grep for the signs first and read the candidate files.

Look for at least these, each with `file:line` evidence:

| Smell | Usually fixed by |
|---|---|
| Long `switch` or `if`-chain on a type code, `instanceof` or an enum, repeated in several places | Polymorphism, Strategy, or a sealed interface with an exhaustive pattern-matching `switch` |
| The same algorithm skeleton copied with small differences | Template Method, or composition: one method taking the varying step as a lambda |
| Telescoping constructors, many optional parameters, `null` placeholders in calls | Builder, a record with a compact constructor, static factory methods |
| `new` of concrete services, clients or clocks inside business code | Constructor injection (DI), a Factory where creation varies |
| God class, feature envy, divergent change, shotgun surgery | Extract Class, Move Function, SRP, GRASP Information Expert |
| Primitive obsession: money as `double`, IDs and codes as `String`, data clumps | Value Object (a record with validation), Introduce Parameter Object |
| Anemic domain model with all rules in services | Move behaviour onto the entity or aggregate; keep the service layer thin |
| An external API's types and errors leaking through the codebase | Adapter, Gateway, or an anti-corruption layer at the boundary |
| Logging, metrics, retries, auth or transactions copied into many methods | Decorator or Proxy; in Spring, AOP or interceptors |
| Hard-coded fan-out: one method calling every interested party in turn | Observer, or domain events (Spring application events, an outbox for other services) |
| A state machine as boolean flags and status checks scattered through methods | State, or an enum or sealed type of states with explicit transitions |
| `null` returned and checked in many places | Special Case / Null Object, `Optional` as a return type, empty collections |
| Mutable shared state, setters on shared objects, mutable statics | Immutability: records, `List.copyOf`, final fields, defensive copies |
| Callers reaching deep into a subsystem; no clear module entry point | Facade, package-private internals, a module boundary test (ArchUnit) |
| No seam for testing: static calls, singletons, `LocalDateTime.now()` in logic | An interface plus DI, an injected `Clock`, Branch by Abstraction |

Also look the other way, using `references/anti-patterns.md`: **pattern overuse** (an interface with one implementation and no test double, a factory that builds one class, a Strategy with one strategy, a Visitor over a closed hierarchy that a sealed `switch` would cover, a hand-written Singleton or Service Locator beside a DI container, abstract base classes with one subclass), speculative generality, and layers that only forward calls (Middle Man). Recommend simplifying them.

For the Gang of Four patterns and their modern-Java equivalents, read `references/gof.md` when a finding needs one.

## Phase 3 – Judge before prescribing

For each candidate, answer before writing it down:

1. **Is the problem real and present?** Name the cost: the duplication (`file:line` of each copy), the change that recurred (commits that touched all the branches of the switch), the test that can't be written, the bug the design invites. No concrete cost → drop it, or mention it in "checked and fine".
2. **What is the simplest fix?** Prefer, in order: deleting or inlining; a language idiom (record, enum with behaviour, sealed type plus `switch`, lambda, `Optional`); a small refactoring from Fowler's catalogue (Extract Class, Move Function, Replace Primitive with Object); and only then a named pattern with new types. A `switch` over three stable cases in one place is fine; Kent Beck's simple design rules (tests pass, no duplication, reveals intention, fewest elements) are the tie-breaker.
3. **Does the framework already do it?** Spring DI replaces hand-written factories and singletons, AOP replaces hand-written proxies, application events replace hand-rolled observer lists, `ServiceLoader` replaces plugin registries.
4. **What does it cost?** New types, indirection, a learning cost for the team. If the pattern costs more than the problem, say "no pattern needed" and why.

**Severity**, on the `pr-review` scale, so design findings sit in the same table as any other:

- **Medium**: the design blocks safe change or testing, or creates a bug risk: a type switch duplicated in several places where a missed branch is a likely bug, shared mutable state reachable from concurrent code, an external API leaking so that a provider change touches many files, logic that cannot be unit tested without a network or database, money in floating point.
- **Low**: everything else: readability, a pattern that would help later, a mild smell in stable code, overuse that costs reading time.
- **High or Critical** only when the design flaw **causes** a correctness or security defect, shown with a failing scenario (for example a mutable shared object that leaks one user's data to another). Report it as that defect, which review rules never suppress; the design fix is its remedy.
- **Effort**: S, M or L, as the contract defines.

With `--report-only` (or `--diff` without `--fix`), go to Phase 5.

## Phase 4 – Fix (with `--fix`)

Read `references/catalogue.md` ("Mechanics") for the step lists. Apply the fixes most valuable first (Medium before Low, hot files before cold ones), under the contract's **Fixing** rules, each as a sequence of small behaviour-preserving refactorings:

1. **Pin the behaviour first** with a characterisation test (Feathers): record what the code does today for representative inputs, including edge cases.
2. **One refactoring step at a time**, following Fowler's mechanics: for example, for Replace Conditional with Polymorphism, create the types, move one branch, run the tests, move the next. Run the tests of the changed module after each step; when a step breaks them, undo it rather than debug forward. One concern per commit ("Extract Money value object", "Replace bureau switch with sealed type").
3. **Never mix behaviour changes into a refactoring.** A bug found on the way becomes a separate finding and a separate commit with its own failing test, after the refactoring.
4. For a seam in widely used code, use Branch by Abstraction (introduce the interface, move callers, swap the implementation, remove the old one) so each step ships alone.
5. New types get their own tests. Lombok, MapStruct and state-machine libraries are new dependencies.

## Phase 5 – Report

One findings table, most severe first:

| # | `file:line` | Smell | Principle or pattern | Severity | Suggested change | Effort |
|---|---|---|---|---|---|---|
| 1 | `billing/PaymentService.java:88` | Type switch on `provider` in 4 places | OCP; Strategy via sealed interface | Medium | `PaymentProvider` sealed interface, one record per provider, exhaustive `switch` in the one place that selects it | M |
| 2 | `alerts/AlertFactory.java:12` | Factory that builds one class | Speculative generality | Low | Inline the factory; call the constructor | S |

Then the contract's run-alone lines: **Checked and fine** (for example "DI is constructor-only; records used for DTOs; no type switches outside the parser"), the commits with the test results before and after, **Needs a decision** (public API or persisted-data changes, new dependencies, L-effort redesigns) and **Suppressed by review rules**.

Under a caller, return the contract's `rows` (the defect is the smell and its principle, the scenario its concrete cost) or `table`.

## References

- `references/catalogue.md`: each smell, its signs, the fix, the modern-Java form, when to leave it, and the refactoring mechanics.
- `references/gof.md`: the 23 Gang of Four patterns, when each applies, and their modern-Java equivalents; plus the enterprise and DDD patterns used here.
- `references/anti-patterns.md`: pattern overuse, speculative generality, god objects, anemic models, Service Locator, and how to simplify each.
- `references/sources.md`: the sources behind this skill.
