# Versions

Check versions from the registry and the code on every build (SKILL.md, Section 1). This file records the last-checked set and the changes that broke a real build, so the next build knows where to look.

## Last checked: 2026-12-04 (Maven Central)

| Library | Coordinates | Newest GA | Notes |
|---|---|---|---|
| a2a-java SDK | `org.a2aproject.sdk:a2a-java-sdk-*` | 1.5.1.Final | The old group `io.github.a2asdk` stopped at 1.0.0.Alpha3; it still resolves, so a stale snippet silently pulls a pre-1.0 SDK |
| LangChain4j | `dev.langchain4j:langchain4j-bom` | 1.24.1 | |
| LangChain4j community and beta | `dev.langchain4j:langchain4j-community-bom` | 1.24.1-beta34 | Beta-only; holds `langchain4j-agentic-a2a`. Use the beta that matches the stable BOM |
| LangGraph4j | `org.bsc.langgraph4j:langgraph4j-bom` | 1.9.11 | 2.0.0-beta1 and beta2 exist, and Maven's `<release>` tag points at the beta. Stay on 1.x unless asked |
| Spring Boot | `org.springframework.boot:spring-boot-starter-parent` | 4.2.0 | Boot 4 moves Jackson to `tools.jackson` |

## Changes that broke builds

| Release | Change | Effect |
|---|---|---|
| a2a-java 1.x | Group moved from `io.github.a2asdk` to `org.a2aproject.sdk`; packages to `org.a2aproject.sdk.*` | Old imports and snippets stop compiling |
| a2a-java 1.x | `DefaultRequestHandler` gained a builder; the CDI constructor path is for the Quarkus servers | Registering it as a Spring bean breaks start-up (`a2a-spring-boot.md`, trap 1) |
| a2a-java 1.x | `AgentCardValidator` checks the card's transports against the registered `TransportMetadata` | HTTP 500 on the card without a `META-INF/services` entry (trap 2) |
| a2a-java 1.x | Task authorization defaults to required | `TaskNotFoundError` on every `GetTask` without a provider (trap 3) |
| A2A protocol 1.0 | JSON-RPC methods named `SendMessage`, `GetTask`, `CancelTask`, `ListTasks`; an `A2A-Version` header | 0.x method names (`message/send`) fail with -32601 |
| LangGraph4j 1.9 | `Map`-taking `invoke` and `stream` deprecated for removal | Use `GraphInput.args(map)` |

## How to check from source

```bash
# Versions, newest last
curl -s https://repo1.maven.org/maven2/<group path>/<artifact>/maven-metadata.xml | grep -o '<version>[^<]*' | cut -d'>' -f2 | tail

# Signatures and defaults in the release you resolved
./mvnw -q dependency:resolve dependency:sources
javap -cp ~/.m2/repository/<group path>/<artifact>/<v>/<artifact>-<v>.jar <fully.qualified.Class>
unzip -p ~/.m2/repository/<group path>/<artifact>/<v>/<artifact>-<v>-sources.jar <path/To/Class.java> | less
unzip -l ~/.m2/repository/<group path>/<artifact>/<v>/<artifact>-<v>.jar | grep META-INF/services

# The reference server for that release
gh api "repos/a2aproject/a2a-java/git/refs/tags" --jq '.[].ref' | tail
gh api "repos/a2aproject/a2a-java/contents/<path>?ref=<tag>" --jq .content | base64 -d
```

When the build breaks after an upgrade, read the release notes and the diff between the two tags (`gh api repos/<owner>/<repo>/compare/<old>...<new>`) before changing code.
