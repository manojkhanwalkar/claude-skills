# Google Java Style Guide, by rule

Read by `java-style` Phase 4. Section numbers are the guide's (https://google.github.io/styleguide/javaguide.html). Fetch the guide once per run and follow it where it differs from this summary. "Tool" says what catches each rule: **gjf** is google-java-format (fixed automatically), **CS** is Checkstyle `google_checks.xml`, **EP** is Error Prone, and **review** means only a reader can judge it.

## 2 Source files

| Rule | Tool |
|---|---|
| File name = the top-level class name + `.java`; UTF-8 | CS (OuterTypeFilename) |
| Only spaces (no tabs); special escapes (`\n`, `\t`) over octal or Unicode escapes for those characters | gjf, CS |
| Non-ASCII: the actual character or an escape, whichever reads better, with a comment for an escape | review |

## 3 Source file structure

| Rule | Tool |
|---|---|
| Order: license, package, imports, exactly one top-level class, each section separated by one blank line | gjf, CS |
| No wildcard imports, static or not | CS (AvoidStarImport) |
| Imports: all static in one block, then all non-static, ASCII-sorted, no line wrapping | gjf |
| Overloads kept together, never split by other members | CS (OverloadMethodsDeclarationOrder) |
| Class members in a logical order the author can explain (not "newest last") | review |

## 4 Formatting

| Rule | Tool |
|---|---|
| Braces on every `if`, `else`, `for`, `do` and `while`, even single statements | CS (NeedBraces) |
| K&R braces; an empty block may be `{}` | gjf |
| 2-space block indent, +4 for continuation lines, 100-column limit | gjf, CS (LineLength) |
| One statement per line; one variable per declaration (not `int a, b;`) | gjf, CS (MultipleVariableDeclarations) |
| Arrays: `String[] args`, not `String args[]` | CS (ArrayTypeStyle) |
| `switch`: every old-style group ends in `break`, `return`, `throw`, `continue` or a `// fall through` comment; every switch is exhaustive (a `default` where the cases don't cover every value, also for enums the compiler doesn't check) | CS (FallThrough, MissingSwitchDefault), EP |
| Annotations on their own lines for classes, methods and constructors | gjf |
| Modifiers in JLS order | CS (ModifierOrder) |
| `long` literals with uppercase `L` | CS (UpperEll) |
| Javadoc and `//` comment formatting | gjf (reflows Javadoc) |

## 5 Naming

| Identifier | Form | Tool |
|---|---|---|
| Package | all lowercase, words joined, no underscores (`com.example.deepspace`) | CS (PackageName) |
| Class, interface, enum, record | UpperCamelCase nouns; test classes end in `Test` | CS (TypeName) |
| Method | lowerCamelCase verbs; JUnit test methods may use `_` to separate logical parts | CS (GoogleMethodName) |
| Constant (`static final`, deeply immutable) | CONSTANT_CASE | review (google_checks has no constant-name check; AbbreviationAsWordInName still applies) |
| Field, parameter, local | lowerCamelCase; no one-letter parameters in public methods; no `m`/`s` prefixes | CS (GoogleNonConstantFieldName, ParameterName, LocalVariableName) |
| Type variable | one capital letter, optionally with a digit (`E`, `T2`), or a class-style name ending in `T` (`RequestT`) | CS (ClassTypeParameterName, MethodTypeParameterName) |
| Camel case from prose | treat acronyms as words: `XmlHttpRequest`, `customerId`, not `XMLHTTPRequest` | CS (AbbreviationAsWordInName) |

Renaming public API, serialized fields, JSON or wire names, reflection or DI targets, and config keys is a decision for the user, not a style fix.

## 6 Programming practices

| Rule | Tool |
|---|---|
| `@Override` whenever it is legal | EP (MissingOverride) |
| A caught exception is never ignored silently: handle, rethrow, log, or comment why ignoring is right (tests included; prefer `assertThrows` to a try/catch) | CS (EmptyCatchBlock), EP, review |
| Static members referenced through the class, not an instance | EP (StaticQualifiedUsingExpression) |
| No `finalize()` overrides | CS (NoFinalizer) |

## 7 Javadoc

| Rule | Tool |
|---|---|
| Every public class and every public or protected member has Javadoc, except self-explanatory members (simple getters) and overrides | CS (MissingJavadocMethod, MissingJavadocType), review for "self-explanatory" |
| Summary fragment first: a noun or verb phrase, not a full sentence, never "This method returns…" | CS (SummaryJavadoc), review |
| Block tags in order `@param`, `@return`, `@throws`, `@deprecated`, never empty | CS (AtclauseOrder, NonEmptyAtclauseDescription) |
| Traditional `/** … */` Javadoc: `<p>` before each new paragraph, immediately before the first word, with no space after | CS (JavadocParagraph) |
| Markdown Javadoc (`///`, JDK 23+) is the guide's preferred form for new comments where the project's JDK supports it; follow the project's existing form, as `documenter` does | review |

Write or rewrite Javadoc content through `documenter`. This skill reports the gap.

Suppress a check by its own name in lowercase: `@SuppressWarnings("checkstyle:googlemethodname")`, not the generic `checkstyle:methodname`, which google_checks doesn't use.

## What tools miss (review on every run)

- Names that are legal but misleading: a boolean without an `is`, `has` or `can` reading, a method whose name hides a side effect, abbreviations a newcomer can't expand.
- Member ordering that hides the class's logic.
- Comments that restate the code, or TODOs without an owner or issue.
- Mutable `static final` fields named like constants (a `List` that isn't immutable).
