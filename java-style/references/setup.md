# Setup snippets

Read by `java-style` Phase 2. Replace every `<…-version>` with the release picked in Phase 1 (Maven Central, at least two weeks old, supporting the project's JDK). Never copy a version from this file: there is none on purpose.

## Maven

```xml
<properties>
  <spotless.version><spotless-maven-plugin-version></spotless.version>
  <google-java-format.version><google-java-format-version></google-java-format.version>
  <checkstyle-plugin.version><maven-checkstyle-plugin-version></checkstyle-plugin.version>
  <checkstyle.version><checkstyle-version></checkstyle.version>
  <errorprone.version><error-prone-version></errorprone.version>
</properties>

<build>
  <plugins>
    <plugin>
      <groupId>com.diffplug.spotless</groupId>
      <artifactId>spotless-maven-plugin</artifactId>
      <version>${spotless.version}</version>
      <configuration>
        <java>
          <googleJavaFormat>
            <version>${google-java-format.version}</version>
            <style>GOOGLE</style>
            <reflowLongStrings>true</reflowLongStrings>
          </googleJavaFormat>
          <removeUnusedImports/>
        </java>
      </configuration>
      <executions>
        <execution>
          <goals><goal>check</goal></goals>
          <phase>verify</phase>
        </execution>
      </executions>
    </plugin>

    <plugin>
      <groupId>org.apache.maven.plugins</groupId>
      <artifactId>maven-checkstyle-plugin</artifactId>
      <version>${checkstyle-plugin.version}</version>
      <dependencies>
        <dependency>
          <groupId>com.puppycrawl.tools</groupId>
          <artifactId>checkstyle</artifactId>
          <version>${checkstyle.version}</version>
        </dependency>
      </dependencies>
      <configuration>
        <configLocation>google_checks.xml</configLocation>
        <consoleOutput>true</consoleOutput>
        <failOnViolation>true</failOnViolation>
        <violationSeverity>warning</violationSeverity>
        <includeTestSourceDirectory>true</includeTestSourceDirectory>
        <!-- Only once the project has reasoned suppressions; the file must exist:
        <suppressionsLocation>checkstyle-suppressions.xml</suppressionsLocation>
        -->
      </configuration>
      <executions>
        <execution>
          <goals><goal>check</goal></goals>
          <phase>verify</phase>
        </execution>
      </executions>
    </plugin>

    <plugin>
      <groupId>org.apache.maven.plugins</groupId>
      <artifactId>maven-compiler-plugin</artifactId>
      <configuration>
        <compilerArgs>
          <arg>-XDcompilePolicy=simple</arg>
          <arg>--should-stop=ifError=FLOW</arg>
          <arg>-Xplugin:ErrorProne</arg>
        </compilerArgs>
        <!-- After Phase 4 clears the Error Prone warnings, so new ones fail the build: -->
        <failOnWarning>true</failOnWarning>
        <annotationProcessorPaths>
          <path>
            <groupId>com.google.errorprone</groupId>
            <artifactId>error_prone_core</artifactId>
            <version>${errorprone.version}</version>
          </path>
          <!-- Setting annotationProcessorPaths turns off processor discovery on the classpath:
               add EVERY processor the project uses (Lombok, MapStruct, AutoValue, ...) here too,
               with the versions it uses today, or those annotations stop working. -->
        </annotationProcessorPaths>
      </configuration>
    </plugin>
  </plugins>
</build>
```

Error Prone on JDK 16 and later also needs `--add-exports` and `--add-opens` for `jdk.compiler` in `.mvn/jvm.config`: copy the current list from Error Prone's installation page for the chosen version, not from memory. Check the flags above against that page too, since they change between releases. When the compiler runs in a separate JVM (`<fork>true</fork>`, or the toolchains plugin), `.mvn/jvm.config` doesn't reach it: pass the same flags as `-J--add-exports=…` / `-J--add-opens=…` entries in `compilerArgs` instead, as that page shows.

## Gradle (Kotlin DSL)

```kotlin
plugins {
    java
    checkstyle
    id("com.diffplug.spotless") version "<spotless-gradle-plugin-version>"
    id("net.ltgt.errorprone") version "<gradle-errorprone-plugin-version>"
}

spotless {
    java {
        googleJavaFormat("<google-java-format-version>").reflowLongStrings()
        removeUnusedImports()
    }
}

checkstyle {
    toolVersion = "<checkstyle-version>"
    // the Checkstyle jar itself, not whichever dependency happens to resolve first
    config = resources.text.fromArchiveEntry(
        configurations.checkstyle.get().first { it.name.startsWith("checkstyle-") }, "google_checks.xml")
    isIgnoreFailures = false
    maxWarnings = 0
}

dependencies {
    errorprone("com.google.errorprone:error_prone_core:<error-prone-version>")
}

// After Phase 4 clears the Error Prone warnings, so new ones fail the build:
tasks.withType<JavaCompile>().configureEach {
    options.compilerArgs.add("-Werror")
}
```

`./gradlew check` then runs `spotlessCheck`, `checkstyleMain`, `checkstyleTest`, and the compile with Error Prone.

## `.editorconfig`

```ini
root = true

[*.java]
indent_style = space
indent_size = 2
max_line_length = 100
insert_final_newline = true
trim_trailing_whitespace = true
```

## `.git-blame-ignore-revs`

Added in the setup-and-fixes PR, after the format PR merged (SKILL.md, Phase 3), with the format PR's squash commit on the default branch, never a branch commit:

```bash
gh pr view <format PR number> --json mergeCommit --jq .mergeCommit.oid
```

```text
# Style: apply google-java-format (PR #<n>)
<full sha of that squash commit>
```

Tell the user that GitHub reads this file automatically; local `git blame` needs `git config blame.ignoreRevsFile .git-blame-ignore-revs`.

## Fast loop (Maven projects)

Copy the claude-skills repo's `templates/fast-loop/` folder (in a clone, its `templates/` folder; in a plugin install, the `templates/` folder beside the skills folders) next to the work (the repo's `tools/fast-loop/`, or the session scratchpad when the repo should not carry scripts). It needs one earlier Maven build in the worktree (a surefire report) and Maven's `src/main/java` and `src/test/java` layout. Add this section to the project's `AGENTS.md` (adjust the path):

```markdown
## Fast loop and parallel agents

- Iterate and run mutation checks without Maven: `tools/fast-loop/fast-test.sh <worktree> <TestClass>...` compiles only the files that differ from `HEAD` with `javac` and runs the named JUnit classes in seconds; `tools/fast-loop/fast-mutate.py <worktree> <mutants.json> <TestClass>...` applies each mutant and prints `KILLED by <test>` or `SURVIVED`. Commit the code first: the baseline is `HEAD`, and a file with uncommitted changes is not mutated.
- A coder runs 8 mutation checks on the riskiest rules; a mutant counts as killed only by a named assertion failure. Independent reviewers run the rest.
- Maven is for the gates only: `./mvnw spotless:apply`, `checkstyle:check` (Checkstyle and Error Prone), the touched tests, and one full `verify` per example or batch. CI still runs the full suite and the coverage gate on every PR.
- Run independent work in parallel, one git worktree per agent (about 3 agents), and start every Maven call with `tools/fast-loop/mvnslot.sh` so at most two builds run at once (every copy of the script shares the same two slots).
```
