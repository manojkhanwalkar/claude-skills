# manoj-quality

Design, performance, concurrency, APIs, Java style and modernization, resilience, docs, observability, end-to-end tests and SLOs. Generated from [https://github.com/manojkhanwalkar/claude-skills](https://github.com/manojkhanwalkar/claude-skills) by `tools/skill_index.py build-plugin`; change the skills there, not here.

Skills: `design-patterns`, `perf-review`, `concurrency-audit`, `api-audit`, `java-modernizer`, `java-style`, `ui-optimizer`, `dynamodb-optimizer`, `resiliency`, `microservices-refactor`, `document`, `observability`, `e2e-harness`, `slo-runbook`.

Install it beside `manoj-core` (pull request review, CI and merge upkeep), from the marketplace that lists every category:

```bash
claude plugin marketplace add manojkhanwalkar/claude-skills
claude plugin install manoj-quality@manoj-claude-skills
```

Or in a session: `/plugin marketplace add manojkhanwalkar/claude-skills`, then `/plugin install manoj-quality@manoj-claude-skills`. Its skills are run as `/manoj-quality:<skill>`. Enable it per project with `enabledPlugins` in `.claude/settings.json` so each project lists only the skills it uses.
