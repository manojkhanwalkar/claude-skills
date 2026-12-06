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
        <!-- only when the project has reasoned suppressions -->
        <suppressionsLocation>checkstyle-suppressions.xml</suppressionsLocation>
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
        <annotationProcessorPaths>
          <path>
            <groupId>com.google.errorprone</groupId>
            <artifactId>error_prone_core</artifactId>
            <version>${errorprone.version}</version>
          </path>
          <!-- keep any existing processors (Lombok, MapStruct) in this list -->
        </annotationProcessorPaths>
      </configuration>
    </plugin>
  </plugins>
</build>
```

Error Prone on JDK 16 and later also needs `--add-exports` and `--add-opens` for `jdk.compiler` in `.mvn/jvm.config`: copy the current list from Error Prone's installation page for the chosen version, not from memory. Check the flags above against that page too, since they change between releases.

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
    config = resources.text.fromArchiveEntry(configurations.checkstyle.get().first(), "google_checks.xml")
    isIgnoreFailures = false
    maxWarnings = 0
}

dependencies {
    errorprone("com.google.errorprone:error_prone_core:<error-prone-version>")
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

```text
# Style: apply google-java-format
<full sha of the formatting commit>
```

Tell the user that GitHub reads this file automatically; local `git blame` needs `git config blame.ignoreRevsFile .git-blame-ignore-revs`.
